"""Cohere Transcribe 2 backend（既定）— mlx-audio の MLX 実装。

asrlance の自声50文で CER 6.27%・0.11秒/文（Qwen3-ASR 1.7B は 8.67%・1.64秒/文）。
辞書（words.json）の登録語は、デコード時に登録語のトークン列へ前方一致で加点して反映する。
context として渡す方式は無関係な文を壊すため使わない（asrlance の実験）。

`asr/qwen_asr_backend.py` と同じく「numpy float32 @16kHz を受け取り Whisper 互換 dict を返す」契約に合わせる。
"""

from __future__ import annotations

import os
import unicodedata
import zlib

import numpy as np

DEFAULT_MODEL = "mlx-community/cohere-transcribe-2.0-8bit"
DEFAULT_REVISION = "062c60e1cbad7fdb2591235b569fb8ba6b709f8b"
BIAS = 2.0
MAX_TOKENS = 256
COMPRESSION_LIMIT = 2.4
SILENCE_PEAK = 0.001
MAX_WORDS = 200
MAX_WORD_CHARS = 64
MODEL_FILES = ["*.json", "*.safetensors", "*.jinja", "alignment_tokenizer/*"]  # 推論に要るファイルだけ
_JOINER = "の"  # 語の前に置いてトークン化し、文中に現れる形を得るための日本語の助詞


def clean_words(words) -> list[str]:
    """登録語を NFC に正規化し、使えない語と重複を外して、登録順に最大 MAX_WORDS 語を返す。"""
    out = []
    for word in words:
        if not isinstance(word, str):
            continue
        word = unicodedata.normalize("NFC", word).strip()
        if (
            not word
            or len(word) > MAX_WORD_CHARS
            or "<|" in word
            or "|>" in word
            or any(unicodedata.category(ch) in ("Cc", "Cf") for ch in word)
            or word in out
        ):
            continue
        out.append(word)
        if len(out) == MAX_WORDS:
            break
    return out


def build_variants(tokenize, words, boundary_ids=frozenset()) -> list[list[int]]:
    """各語の、文頭の形と文中の形のトークン列。先頭の単独境界トークンを外し、2トークン以上だけ残す。"""
    variants = []
    joiner = tokenize(_JOINER)
    for word in words:
        forms = [tokenize(word)]
        joined = tokenize(_JOINER + word)
        if joined[: len(joiner)] == joiner:
            forms.append(joined[len(joiner) :])
        for ids in forms:
            ids = list(ids)
            while ids and ids[0] in boundary_ids:
                ids = ids[1:]
            if len(ids) >= 2 and ids not in variants:
                variants.append(ids)
    return variants


def boost_ids(history, variants) -> set[int]:
    """直前までの出力が登録語の途中まで一致していれば、その次のトークンを返す。語の先頭トークンも返す。"""
    out = set()
    for ids in variants:
        out.add(ids[0])
        for k in range(1, len(ids)):
            if len(history) >= k and list(history[-k:]) == ids[:k]:
                out.add(ids[k])
    return out


def guess_language(text: str) -> str:
    """auto のときの言語（翻訳の向き・koepus の記録用）。

    かな・漢字（半角カナを含む）を含めば ja、文字がすべて ASCII の英字なら en、それ以外は auto（翻訳しない）。
    """
    letters = [ch for ch in text if ch.isalpha()]
    for ch in letters:
        code = ord(ch)
        if 0x3040 <= code <= 0x30FF or 0x3400 <= code <= 0x9FFF or 0xFF66 <= code <= 0xFF9F:
            return "ja"
    if letters and all(ch.isascii() for ch in letters):
        return "en"
    return "auto"


def compression_ratio(text: str) -> float:
    data = text.encode()
    return len(data) / len(zlib.compress(data)) if data else 0.0


def greedy_decode(adapter, audio, language, variants, bias, max_tokens=MAX_TOKENS):
    """貪欲デコード。返り値は (トークン列, 生成上限に達したか, 加点で選ぶトークンが変わった位置の集合)。"""
    session = adapter.begin(audio)
    ids = adapter.prompt(language)
    tokens: list[int] = []
    flips: set[int] = set()
    for _ in range(max_tokens):
        logits = np.array(session.step(ids), dtype=np.float32)
        plain = int(np.argmax(logits))
        if bias and variants and plain != adapter.eos_token_id:  # 加点は終端の選択を変えない
            for token in boost_ids(tokens, variants):
                logits[token] += bias
        token = int(np.argmax(logits))
        if token != plain:
            flips.add(len(tokens))
        if token == adapter.eos_token_id:
            return tokens, False, flips
        tokens.append(token)
        ids = [token]
    return tokens, True, flips


def flips_inside_whole_words(tokens, flips, variants) -> bool:
    """加点で変わった位置がすべて、登録語がまるごと出ている範囲の中にあるか（SPEC-036）。"""
    covered: set[int] = set()
    for seq in variants:
        n = len(seq)
        for start in range(len(tokens) - n + 1):
            if tokens[start : start + n] == seq:
                covered.update(range(start, start + n))
    return all(i in covered for i in flips)


class CohereBackend:
    """Cohere Transcribe 2 バックエンド（MLX）。transcribe(frame) -> {"text", "language"}。"""

    def __init__(self, model_name: str = DEFAULT_MODEL, language: str = "ja", registry_path: str | None = None, loader=None):
        self.model_name = model_name
        self.language = language
        self.registry_path = registry_path
        self._registry_mtime: float | None = None
        self.words: list[str] = []
        self.variants: list[list[int]] = []
        revision = DEFAULT_REVISION if model_name == DEFAULT_MODEL else None
        print(f"[Cohere/MLX] モデルをロード中: {model_name}")
        self.adapter = (loader or load_adapter)(model_name, revision)
        print("[Cohere/MLX] モデルのロードが完了しました")
        self._reload_if_changed()

    def _reload_if_changed(self):
        """words.json の mtime が変わっていたら加点対象を作り直す。読めなければ直前の語を使い続ける。"""
        if self.registry_path is None:
            return
        try:
            mtime = os.path.getmtime(self.registry_path)
        except OSError:
            mtime = 0.0
        if mtime == self._registry_mtime:
            return
        from .biasing import WordRegistry

        self._registry_mtime = mtime
        try:
            registry = WordRegistry.load(self.registry_path)
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"[Cohere/MLX] words.json を読めないため直前の辞書を継続: {e}")
            return
        self.words = clean_words(bw.word for bw in registry.all())
        self.variants = build_variants(self.adapter.tokenize, self.words, self.adapter.boundary_ids)
        print(f"[Cohere/MLX] 辞書を加点に反映: {len(self.words)}語")

    def transcribe(self, audio: np.ndarray) -> dict:
        self._reload_if_changed()
        audio = np.asarray(audio, dtype=np.float32)
        if audio.size == 0 or float(np.max(np.abs(audio))) < SILENCE_PEAK:
            return {"text": "", "language": self._language_of("")}
        tokens, truncated, flips = greedy_decode(self.adapter, audio, self.language, self.variants, BIAS)
        text = self.adapter.detokenize(tokens).strip()
        if self.variants and (
            truncated
            or compression_ratio(text) > COMPRESSION_LIMIT
            # 加点で変わった位置が語の途中で終わっている（「クロード」→「Cloud」など）。
            # 加点なしの出力なら読み置換で直せるので、そちらを使う
            or not flips_inside_whole_words(tokens, flips, self.variants)
        ):
            tokens, _, _ = greedy_decode(self.adapter, audio, self.language, [], 0.0)
            text = self.adapter.detokenize(tokens).strip()
        if "<|" in text or "|>" in text:
            text = ""
        return {"text": text, "language": self._language_of(text)}

    def _language_of(self, text: str) -> str:
        if self.language == "auto":
            return guess_language(text) if text else "ja"
        return self.language


class _MlxAdapter:
    """mlx-audio 0.6.10 の CohereAsrV2 を、デコードループ用に包む。"""

    def __init__(self, model):
        import mlx.core as mx

        self.mx = mx
        self.model = model
        self.tokenizer = model._tokenizer
        self.eos_token_id = model.config.eos_token_id
        self.boundary_ids = frozenset({self.tokenizer.token_to_id("▁")})
        self.dtype = model.model["encoder"].subsampler.layers[0].weight.dtype

    def prompt(self, language):
        return self.model.prompt_tokens(language, "verbatim")

    def begin(self, audio):
        mx, model = self.mx, self.model
        waveform = model._frontend._normalize_waveform(mx.array(audio, dtype=mx.float32))
        features, lengths = model._frontend([waveform])
        encoded, valid, _ = model.encode(features.astype(self.dtype), lengths, timestamps=False)
        memory = model.model["decoder"].proj(encoded)
        return _MlxSession(self, memory, valid, model.make_cache())

    def tokenize(self, text):
        return self.tokenizer.encode(text, add_special_tokens=False).ids

    def detokenize(self, tokens):
        return self.tokenizer.decode(tokens, skip_special_tokens=False)


class _MlxSession:
    def __init__(self, adapter, memory, valid, cache):
        self.adapter, self.memory, self.valid, self.cache = adapter, memory, valid, cache

    def step(self, ids):
        mx = self.adapter.mx
        logits = self.adapter.model.decode(mx.array([ids]), self.memory, self.valid, self.cache)
        return np.array(logits[0, -1].astype(mx.float32))


def load_adapter(model_name, revision):
    """モデルを読み込む。キャッシュにあればネットワークを使わない。"""
    from huggingface_hub import snapshot_download
    from mlx_audio.stt import load

    files = dict(revision=revision, allow_patterns=MODEL_FILES)
    try:
        path = snapshot_download(model_name, local_files_only=True, **files)
    except Exception:
        path = snapshot_download(model_name, **files)
    return _MlxAdapter(load(path))
