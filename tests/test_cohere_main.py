"""main.py の引数解析と、cohere バックエンドの扱い（既定・読み置換・仮字幕）。"""

import main


def test_TC_027_1_default_backend_is_cohere():
    args = main.parse_args([])
    assert args.backend == "cohere"
    assert args.model == "mlx-community/cohere-transcribe-2.0-8bit"


def test_TC_027_1_explicit_backends_kept():
    assert main.parse_args(["--backend", "qwen"]).model == "Qwen/Qwen3-ASR-1.7B"
    assert main.parse_args(["--backend", "mlx"]).model == "mlx-community/whisper-large-v3-turbo"
    assert main.parse_args(["--backend", "hf"]).model == "openai/whisper-large-v3-turbo"


def test_TC_034_2_reading_replacement_applies_to_cohere():
    assert "cohere" in main.READING_BACKENDS


def test_TC_035_1_live_captions_allowed_for_cohere():
    args = main.parse_args(["--live-captions", "--dynamic-vad"])
    assert main.check_live_captions(args) is True
    assert main.check_live_captions(main.parse_args(["--live-captions", "--dynamic-vad", "--backend", "hf"])) is False


# ---- 認識ループ（TC-034-4 / TC-037-1 / TC-033-3） ----

import json
import queue
import sys
import types

import numpy as np
import pytest


def _fake_cohere(monkeypatch, reply=None, fail=None):
    class FakeBackend:
        def __init__(self, model_name, language, registry_path):
            if fail:
                raise fail
            self.language = language

        def transcribe(self, frame):
            return reply

    mod = types.ModuleType("asr.cohere_backend")
    mod.CohereBackend = FakeBackend
    monkeypatch.setitem(sys.modules, "asr.cohere_backend", mod)


def test_TC_034_4_loop_applies_readings_and_labels_koepus(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "words.json").write_text(json.dumps([{"word": "Claude", "boost": 2.0, "note": "", "reading": "クロード"}]))
    _fake_cohere(monkeypatch, reply={"text": "クロードで翻訳します", "language": "ja"})
    written = []
    monkeypatch.setattr(main.koepus_writer, "write_pair", lambda d, frame, **kw: written.append(kw))
    audio_q, result_q, translate_q = queue.Queue(), queue.Queue(), queue.Queue()
    audio_q.put((1, np.full(16000, 0.1, dtype=np.float32)))
    audio_q.put(None)
    cfg = {"dir": tmp_path, "backend": "cohere", "model": "mlx-community/cohere-transcribe-2.0-8bit", "dynamic_vad": True}
    main.transcribe_audio_thread(audio_q, result_q, "auto", True, "cohere", cfg["model"], None, translate_q, cfg, None)
    assert result_q.get_nowait() == ("text", 1, "Claudeで翻訳します")
    assert written[0]["hypothesis"] == "Claudeで翻訳します"
    assert written[0]["asr_model"] == "cohere:mlx-community/cohere-transcribe-2.0-8bit"
    assert translate_q.get_nowait()[2:] == ("ja", "en")  # auto でも翻訳の向きが決まる


def test_TC_037_1_backend_failure_exits_with_reason(monkeypatch, capsys):
    _fake_cohere(monkeypatch, fail=RuntimeError("download failed"))
    exits = []
    monkeypatch.setattr(main.os, "_exit", lambda code: exits.append(code) or (_ for _ in ()).throw(SystemExit(code)))
    with pytest.raises(SystemExit):
        main.transcribe_audio_thread(queue.Queue(), queue.Queue(), "ja", False, "cohere", "m", None, None, None, None)
    assert exits == [1]
    err = capsys.readouterr().err
    assert "--backend mlx" in err and "download failed" in err


def test_TC_033_3_broken_registry_at_startup_does_not_raise(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "words.json").write_text("{broken")
    assert main.load_shared_registry("cohere") is None
    assert "辞書" in capsys.readouterr().err
    (tmp_path / "words.json").write_text("[]")
    assert main.load_shared_registry("cohere") is not None
    assert main.load_shared_registry("mlx") is None


def test_TC_033_3_main_starts_without_dictionary_ui_on_broken_registry(tmp_path, monkeypatch):
    from unittest.mock import Mock

    monkeypatch.chdir(tmp_path)
    (tmp_path / "words.json").write_text("{broken")
    monkeypatch.setattr(sys, "argv", ["main.py"])
    monkeypatch.setattr(main.tk, "Tk", Mock())
    monkeypatch.setattr(main.audio2wav, "initialize_recorder", Mock())
    monkeypatch.setattr(main.threading, "Thread", Mock())
    opened = {}
    monkeypatch.setattr(main, "start_pip_window", lambda *a, **kw: opened.update(registry=a[3]))
    main.main()
    assert opened == {"registry": None}


def test_TC_033_4_unreadable_registry_does_not_stop_captions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "words.json").mkdir()
    _fake_cohere(monkeypatch, reply={"text": "こんにちは", "language": "ja"})
    audio_q, result_q = queue.Queue(), queue.Queue()
    audio_q.put((1, np.full(16000, 0.1, dtype=np.float32)))
    audio_q.put(None)
    main.transcribe_audio_thread(audio_q, result_q, "ja", False, "cohere", "m", None, None, None, None)
    assert result_q.get_nowait() == ("text", 1, "こんにちは")


def test_TC_033_4_non_string_reading_is_ignored(tmp_path):
    from asr.biasing.readings import ReadingReplacer

    path = tmp_path / "words.json"
    path.write_text(json.dumps([
        {"word": "Claude", "boost": 2.0, "note": "", "reading": "クロード"},
        {"word": "X", "boost": 2.0, "note": "", "reading": 5},
    ]))
    assert ReadingReplacer(str(path)).apply("クロードです") == "Claudeです"


def test_TC_033_5_non_string_word_is_ignored(tmp_path):
    from asr.biasing.readings import ReadingReplacer

    path = tmp_path / "words.json"
    path.write_text(json.dumps([
        {"word": 5, "boost": 2.0, "note": "", "reading": "ご"},
        {"word": "Claude", "boost": 2.0, "note": "", "reading": "クロード"},
    ]))
    assert ReadingReplacer(str(path)).apply("ごクロード") == "ごClaude"
