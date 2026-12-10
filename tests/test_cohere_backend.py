"""CohereBackend（既定バックエンド / mlx-audio 実装）のユニットテスト。

実モデルを読み込まないよう、ローダーとモデルを偽物に差し替える。偽のモデルは、
プロンプトのあとに決まった台本どおりのトークンを最も高い logits で出す。
"""

import json
import os
import time

import numpy as np
import pytest

from asr import cohere_backend as cb

EOS = 0
PROMPT = {"ja": [1, 2, 3], "en": [1, 2, 4], "auto": [1, 2, 5]}
# トークン ID と文字列。10="▁"（単独の境界トークン）
VOCAB = {10: "▁", 11: "Git", 12: "Hub", 13: "は", 14: "便利", 15: "です", 16: "東京", 17: "<|ja|>", 18: "ab",
         19: "Hello", 20: "|>", 21: "あ", 22: "Git", 23: "안녕"}
TEXT_TO_IDS = {
    "GitHub": [10, 11, 12],
    "Hub": [12],
    "東京": [16],
    "の": [30],
    "のGitHub": [30, 22, 12],  # 文中の形は文頭と違うトークン（22）で始まる
}
AUDIO = np.full(16000, 0.1, dtype=np.float32)


class FakeTokenizer:
    def encode(self, text):
        return TEXT_TO_IDS.get(text, [99])

    def decode(self, ids):
        # 台本にない id は互いに異なる漢字にする（圧縮率の低い長い出力を作るため）
        return "".join(VOCAB.get(i, chr(0x4E00 + i)) for i in ids).replace("▁", "")


class FakeModel:
    """script: 1回の認識で出すトークン列。bias_flip: 加点されたらこのトークンに乗り換える。"""

    def __init__(self, script, margin=10.0, near=None):
        self.script = list(script)
        self.margin = margin
        self.near = near or {}  # 位置 -> (トークン, 差): 台本の次点に置くトークン
        self.prompts = []
        self.calls = 0

    def prompt(self, language):
        self.prompts.append(language)
        return list(PROMPT[language])

    def begin(self, audio):
        self.calls += 1
        return FakeSession(self)


class FakeSession:
    def __init__(self, model):
        self.model = model
        self.pos = 0

    def step(self, ids):
        logits = np.zeros(1024, dtype=np.float32)
        script = self.model.script
        token = script[self.pos] if self.pos < len(script) else EOS
        logits[token] = self.model.margin
        if self.pos in self.model.near:
            alt, gap = self.model.near[self.pos]
            logits[alt] = self.model.margin - gap
        self.pos += 1
        return logits


class FakeAdapter:
    eos_token_id = EOS
    boundary_ids = frozenset({10})

    def __init__(self, model):
        self.model = model
        self.tokenizer = FakeTokenizer()

    def prompt(self, language):
        return self.model.prompt(language)

    def begin(self, audio):
        return self.model.begin(audio)

    def tokenize(self, text):
        return self.tokenizer.encode(text)

    def detokenize(self, ids):
        return self.tokenizer.decode(ids)


def make_backend(tmp_path, model, words=None, language="ja", **kw):
    registry = tmp_path / "words.json"
    registry.write_text(json.dumps([{"word": w, "boost": 2.0, "note": "", "reading": ""} for w in (words or [])]))
    loads = []

    def loader(repo, revision):
        loads.append((repo, revision))
        return FakeAdapter(model)

    backend = cb.CohereBackend(language=language, registry_path=str(registry), loader=loader, **kw)
    return backend, loads, registry


def test_TC_027_1_default_model_and_revision(tmp_path):
    _, loads, _ = make_backend(tmp_path, FakeModel([13]))
    assert loads == [("mlx-community/cohere-transcribe-2.0-8bit", "062c60e1cbad7fdb2591235b569fb8ba6b709f8b")]


def test_TC_027_2_other_repo_is_not_pinned(tmp_path):
    _, loads, _ = make_backend(tmp_path, FakeModel([13]), model_name="mlx-community/cohere-transcribe-2.0-nano-8bit")
    assert loads == [("mlx-community/cohere-transcribe-2.0-nano-8bit", None)]


@pytest.mark.parametrize("language", ["ja", "en", "auto"])
def test_TC_028_1_language_and_result_shape(tmp_path, language):
    model = FakeModel([13, 14, 15])
    backend, _, _ = make_backend(tmp_path, model, language=language)
    expected = "ja" if language == "auto" else language  # auto は結果の文字から判定（TC-028-2）
    assert backend.transcribe(AUDIO) == {"text": "は便利です", "language": expected}
    assert model.prompts == [language]


def test_TC_029_1_silence_skips_model(tmp_path):
    model = FakeModel([13])
    backend, _, _ = make_backend(tmp_path, model)
    assert backend.transcribe(np.full(16000, 0.0009, dtype=np.float32))["text"] == ""
    assert model.calls == 0


def test_TC_030_1_prefix_boost_and_exclusions():
    variants = cb.build_variants(FakeTokenizer().encode, ["GitHub", "Hub", "東京"], boundary_ids={10})
    assert variants == [[11, 12], [22, 12]]  # 文頭の形（先頭の単独「▁」を外す）と文中の形。1トークン語は対象外
    # 語の先頭トークンは常に候補。途中まで一致していれば次のトークンも候補
    assert cb.boost_ids([5, 11], variants) == {11, 22, 12}
    assert cb.boost_ids([5], variants) == {11, 22}
    assert cb.boost_ids([5, 12], variants) == {11, 22}


def test_TC_030_1_bias_flips_close_choice(tmp_path):
    # 2トークン目で「Hub」と「ab」が僅差（1.5）。加点2.0で「Hub」に乗り換える
    model = FakeModel([11, 18, 15], near={1: (12, 1.5)})
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub"])
    assert backend.transcribe(AUDIO)["text"] == "GitHubです"


def test_TC_030_2_no_match_is_identical(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    plain, _, _ = make_backend(tmp_path / "a", FakeModel([13, 14, 15]), words=[])
    boosted, _, _ = make_backend(tmp_path / "b", FakeModel([13, 14, 15]), words=["GitHub"])
    assert plain.transcribe(AUDIO) == boosted.transcribe(AUDIO)


def test_TC_031_1_truncated_boost_falls_back_once(tmp_path):
    model = FakeModel([13] * 300)
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub"])
    result = backend.transcribe(AUDIO)
    assert model.calls == 2  # 加点あり → 加点なしの1回だけ
    assert result["text"] == "は" * 256


def test_TC_031_1_repetitive_boost_falls_back(tmp_path, monkeypatch):
    model = FakeModel([13, 14, 15])
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub"])
    biases = []
    real = cb.greedy_decode

    def spy(adapter, audio, language, variants, bias, max_tokens=cb.MAX_TOKENS):
        biases.append(bias)
        return real(adapter, audio, language, variants, bias, max_tokens)

    monkeypatch.setattr(cb, "greedy_decode", spy)
    monkeypatch.setattr(cb, "compression_ratio", lambda text: 3.0 if len(biases) == 1 else 1.0)
    backend.transcribe(AUDIO)
    assert biases == [cb.BIAS, 0.0]


def test_TC_031_1_no_vocabulary_no_second_pass(tmp_path):
    model = FakeModel([13] * 300)
    backend, _, _ = make_backend(tmp_path, model, words=[])
    backend.transcribe(AUDIO)
    assert model.calls == 1


def test_TC_032_1_word_cleaning():
    words = ["", "  ", "a" * 65, "a" * 64, "ベル\x07", "ゼロ​幅", "x<|y", "y|>x", "ガ", "Claude", "Claude"]
    words += [f"w{i}" for i in range(300)]
    cleaned = cb.clean_words(words)
    assert cleaned[:4] == ["a" * 64, "\u30ac", "Claude", "w0"]  # 重複の「Claude」は1つにまとめる
    assert len(cleaned) == cb.MAX_WORDS


def test_TC_033_1_registry_reload_and_broken_json(tmp_path):
    model = FakeModel([11, 18, 15], near={1: (12, 1.5)})
    backend, _, registry = make_backend(tmp_path, model, words=[])
    assert backend.transcribe(AUDIO)["text"] == "Gitabです"
    model.__init__([11, 18, 15], near={1: (12, 1.5)})
    registry.write_text(json.dumps([{"word": "GitHub", "boost": 2.0, "note": "", "reading": ""}]))
    os.utime(registry, (time.time() + 5, time.time() + 5))
    assert backend.transcribe(AUDIO)["text"] == "GitHubです"
    model.__init__([11, 18, 15], near={1: (12, 1.5)})
    registry.write_text("{broken")
    os.utime(registry, (time.time() + 10, time.time() + 10))
    assert backend.transcribe(AUDIO)["text"] == "GitHubです"


def test_TC_034_1_special_tokens_in_output_are_dropped(tmp_path):
    backend, _, _ = make_backend(tmp_path, FakeModel([17, 13]))
    assert backend.transcribe(AUDIO)["text"] == ""


def test_TC_036_1_partial_word_from_boost_falls_back(tmp_path):
    # 加点で「Git」が選ばれたが、その次は「Hub」でなく「ab」→「Gitab」は登録語でない。加点なしの結果に戻す
    model = FakeModel([13, 15], near={0: (11, 1.5)})
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub"])
    assert backend.transcribe(AUDIO)["text"] == "はです"
    assert model.calls == 2


def test_TC_036_1_complete_word_from_boost_is_kept(tmp_path):
    model = FakeModel([11, 18, 15], near={1: (12, 1.5)})
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub"])
    assert backend.transcribe(AUDIO)["text"] == "GitHubです"
    assert model.calls == 1


def test_TC_036_1_unchanged_output_is_not_redone(tmp_path):
    model = FakeModel([13, 14, 15])
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub"])
    backend.transcribe(AUDIO)
    assert model.calls == 1




def test_TC_028_2_auto_language_from_text(tmp_path):
    backend, _, _ = make_backend(tmp_path, FakeModel([19]), language="auto")
    assert backend.transcribe(AUDIO) == {"text": "Hello", "language": "en"}
    backend2, _, _ = make_backend(tmp_path, FakeModel([19, 13]), language="auto")
    assert backend2.transcribe(AUDIO)["language"] == "ja"


def test_TC_029_2_threshold_boundary(tmp_path):
    model = FakeModel([13])
    backend, _, _ = make_backend(tmp_path, model)
    assert backend.transcribe(np.full(16000, 0.00099, dtype=np.float32))["text"] == ""
    assert model.calls == 0
    assert backend.transcribe(np.full(16000, 0.0011, dtype=np.float32))["text"] == "は"
    assert model.calls == 1


def test_TC_031_2_low_compression_truncation_falls_back(tmp_path):
    model = FakeModel(list(range(100, 400)))
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub"])
    text = backend.transcribe(AUDIO)["text"]
    assert cb.compression_ratio(text) <= cb.COMPRESSION_LIMIT  # 圧縮率では引っかからない出力
    assert model.calls == 2


@pytest.mark.parametrize("ratio,calls", [(2.4, 1), (2.5, 2)])
def test_TC_031_2_compression_boundary(tmp_path, monkeypatch, ratio, calls):
    model = FakeModel([13, 14, 15])
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub"])
    monkeypatch.setattr(cb, "compression_ratio", lambda text: ratio)
    backend.transcribe(AUDIO)
    assert model.calls == calls


def test_TC_033_2_unreadable_registry_keeps_previous_words(tmp_path):
    model = FakeModel([11, 18, 15], near={1: (12, 1.5)})
    backend, _, registry = make_backend(tmp_path, model, words=["GitHub"])
    registry.unlink()
    registry.mkdir()  # 読めない（ディレクトリ）
    assert backend.transcribe(AUDIO)["text"] == "GitHubです"


def test_TC_034_3_closing_marker_alone_is_dropped(tmp_path):
    backend, _, _ = make_backend(tmp_path, FakeModel([13, 20]))
    assert backend.transcribe(AUDIO)["text"] == ""


def test_TC_036_2_single_token_word_does_not_excuse_partial_boost(tmp_path, monkeypatch):
    # 「は」は1トークン語（加点されない）。加点で「Git」が出たが「GitHub」にならなかった → 認識し直す
    monkeypatch.setitem(TEXT_TO_IDS, "は", [13])
    model = FakeModel([13, 14, 15], near={1: (11, 1.5)})  # 加点で「はGitです」になる
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub", "は"])
    backend.transcribe(AUDIO)
    assert model.calls == 2


def test_TC_036_3_other_whole_word_does_not_excuse_partial_boost(tmp_path):
    # 「GitHub」はまるごと出る位置（0〜1）とは別に、3つ目で加点により「Git」(11) が選ばれ「Hub」が続かない
    model = FakeModel([11, 12, 13, 15], near={2: (11, 1.5)})
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub"])
    backend.transcribe(AUDIO)
    assert model.calls == 2


def test_TC_028_3_other_scripts_keep_auto(tmp_path):
    backend, _, _ = make_backend(tmp_path, FakeModel([23]), language="auto")
    assert backend.transcribe(AUDIO) == {"text": "안녕", "language": "auto"}


def test_TC_030_3_mid_sentence_form_is_boosted(tmp_path):
    # 「は」の後、文中の形の「Git」(22) が台本の「ab」に僅差。文中の形への加点で「GitHub」になる
    model = FakeModel([13, 22, 18], near={2: (12, 1.5)})
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub"])
    assert backend.transcribe(AUDIO)["text"] == "はGitHub"


def test_TC_036_4_two_flips_one_partial_falls_back(tmp_path):
    # 位置0〜1で「GitHub」が加点でまるごと出る。位置3で「Git」が加点で選ばれるが「Hub」が続かない
    model = FakeModel([18, 12, 13, 14, 15], near={0: (11, 1.5), 3: (11, 1.5)})
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub"])
    backend.transcribe(AUDIO)
    assert model.calls == 2


def test_TC_036_4_boost_never_overrides_end(tmp_path):
    model = FakeModel([13], near={1: (11, 1.5)})  # 2つ目で終端が最大、「Git」は僅差
    backend, _, _ = make_backend(tmp_path, model, words=["GitHub"])
    assert backend.transcribe(AUDIO)["text"] == "は"
    assert model.calls == 1


@pytest.mark.parametrize("text,lang", [("ﾃｽﾄ", "ja"), ("café", "auto"), ("Ｈｅｌｌｏ", "auto"), ("123", "auto"), ("Hello, world!", "en"), ("Hello — world…", "en")])
def test_TC_028_4_language_guess_cases(text, lang):
    assert cb.guess_language(text) == lang
