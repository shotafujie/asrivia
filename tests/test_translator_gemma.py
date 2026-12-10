"""TranslateGemma の呼び出し（mlx_lm をダミーに差し替え、実モデルを読み込まない）。"""

import sys
import types


def test_TC_038_1_chat_template_passed_as_token_ids(monkeypatch):
    seen = {}

    class Tokenizer:
        def apply_chat_template(self, messages, add_generation_prompt=False, **kw):
            seen["kw"] = kw
            if kw.get("return_dict", True):  # transformers 5 の既定は辞書型（BatchEncoding）
                return {"input_ids": [1, 2, 3]}
            return [1, 2, 3]

    def generate(model, tokenizer, prompt, max_tokens, verbose):
        assert prompt == [1, 2, 3]
        return "It's a nice day.<end_of_turn>"

    mod = types.ModuleType("mlx_lm")
    mod.load = lambda model_id: (object(), Tokenizer())
    mod.generate = generate
    monkeypatch.setitem(sys.modules, "mlx_lm", mod)
    monkeypatch.delitem(sys.modules, "asr.translator_gemma", raising=False)
    from asr.translator_gemma import GemmaTranslator

    assert GemmaTranslator().translate("いい天気", "ja", "en") == "It's a nice day."
    assert seen["kw"].get("return_dict") is False
