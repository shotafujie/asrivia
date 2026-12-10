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
