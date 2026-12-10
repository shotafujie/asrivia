# asrivia

ローカルで動作する音声認識・翻訳アプリケーション。Cohere Transcribe 2（既定）や Whisper を使ったリアルタイム文字起こしと、日本語-英語間の翻訳機能を提供します。

## 主な機能

- **リアルタイム音声認識**: 既定は Cohere Transcribe 2 MLX 8bit（自声50文で CER 6.27%・約0.11秒/文。asrlance で測定）
- **PiPウィンドウ表示**: 常に最前面に表示され、他のアプリケーションの上に重ねて使用可能
- **日英翻訳**: Opus-MT（軽量・高速）またはTranslateGemma（高品質）を選択可能
- **非同期翻訳パイプライン**: 認識を待たせず翻訳を別スレッドで実行（バックプレッシャー制御つき）
- **複数ASRバックエンド対応**: Cohere Transcribe 2（MLX・既定） / MLX Whisper / PyTorch（openai） / stable-ts（VAD付き） / HuggingFace（バイアシング対応） / Qwen3-ASR（MLX）
- **コンテキストバイアシング**: 専門用語や固有名詞をブースト（`words.json`で管理。cohere はデコード時の加点、hf は logits 加点、qwen は context）
- **入力デバイス選択**: PiPウィンドウからマイク等の入力デバイスを切り替え可能
- **認識結果のインライン編集**: 確定字幕をダブルクリックしてその場で修正（Enterで確定、Esc/フォーカス喪失でキャンセル。画面表示のみに反映）
- **辞書登録UI**: 認識結果のOOV（未知語）候補からワンクリックで辞書追加
- **言語自動判定**: 日本語/英語を自動で判別
- **動的セグメンテーション**: 発話終了を自動検知して即座に認識処理を開始（低遅延モード）
- **二段デコード（ライブ仮字幕）**: 発話中に小型モデルの仮字幕をグレー表示し、発話確定後に大型モデルの結果で置き換え（two-pass構成）
- **koepus連携**: 認識1回ごとにwav+仮説テキストをkoepus音声コーパスのincoming/へ自動書き出し（`--koepus`）

## 前提条件

### ハードウェア要件

| バックエンド | 対応環境 | 推奨メモリ |
|-------------|---------|-----------|
| Cohere Transcribe 2（cohere・既定） | macOS（Apple Silicon）・Python 3.11以上 | 16GB以上（モデル約2.6GB） |
| MLX | macOS（Apple Silicon） | 16GB以上 |
| PyTorch（openai） | macOS / Linux / Windows | 16GB以上 |
| stable-ts | macOS / Linux / Windows | 16GB以上 |
| HuggingFace（hf） | macOS / Linux / Windows（GPUあれば高速） | 16GB以上 |
| Qwen3-ASR（qwen） | macOS（Apple Silicon） | 16GB以上 |

### ソフトウェア要件

- Python 3.9以上（macOS 27 では 3.11 以上が必須。`.python-version` で 3.11.15 に固定）
- ffmpeg（openaiバックエンド使用時）

## セットアップ

### uvを使用する場合（推奨）

```bash
# 依存関係のインストール
uv sync

# macOS 27 で pyaudio のビルドが `ld: tapi error: malformed file` で失敗する場合は
# Command Line Tools のリンカを使う
DEVELOPER_DIR=/Library/Developer/CommandLineTools uv sync

# 実行
uv run python main.py
```

### pipを使用する場合

#### mlxバックエンド用

```bash
pip install mlx-whisper pyaudio
```

#### openaiバックエンド用（ローカルPyTorch版Whisper）

```bash
# Whisperライブラリのインストール
pip install openai-whisper

# PyTorchのインストール
pip install torch

# ffmpegのインストール（macOS）
brew install ffmpeg

# ffmpegのインストール（Ubuntu/Debian）
# sudo apt update && sudo apt install ffmpeg

# ffmpegのインストール（Windows）
# choco install ffmpeg
```

#### stable-tsバックエンド用

```bash
pip install stable-ts pyaudio
```

#### hfバックエンド用（HuggingFace Whisper + バイアシング）

```bash
pip install transformers torch pyaudio
```

初回実行時に、Whisperモデルが自動的にダウンロードされます。

#### qwenバックエンド用（Qwen3-ASR / MLX）

```bash
pip install mlx-qwen3-asr pyaudio
```

Apple Silicon専用（MLX）。torch/transformersは不要です。初回実行時に `Qwen/Qwen3-ASR-1.7B` が自動ダウンロードされます。`uv sync` を使う場合は不要です（`pyproject.toml` に含まれています）。

### 翻訳機能を使用する場合

翻訳器は2種類から選べます。デフォルトは軽量CPU向けの **Opus-MT**、高品質を求めるなら **TranslateGemma**（GPU推奨）。

```bash
# Opus-MT / TranslateGemma 共通: transformers と torch
pip install transformers torch sentencepiece
```

`uv sync` を使う場合は不要です（`pyproject.toml` に含まれています）。

## 使い方

### 基本的な使い方

```bash
python main.py --language {ja|en|auto}
```

- `--language`: 認識言語モードを指定
  - `ja`: 日本語のみ（デフォルト）
  - `en`: 英語のみ
  - `auto`: 自動判定

### 翻訳機能

```bash
python main.py --language {ja|en|auto} --translate [--translator {opus|gemma}]
```

- `--translate`: 翻訳を有効化（日本語↔英語）
- `--translator`: 翻訳器を指定
  - `opus`: Opus-MT（デフォルト、軽量・高速、CPUでも実用）
  - `gemma`: TranslateGemma 4B（高品質、GPU推奨）

翻訳は別スレッドで非同期実行されます。認識テキストは即座にPiPに表示され、翻訳は完了次第追記されます。翻訳ジョブが詰まった場合は古いジョブを破棄し、最新の発話を優先します。

### ASRバックエンドの選択

```bash
python main.py --backend {cohere|mlx|openai|stable-ts|hf|qwen}
```

- `--backend`: ASRバックエンドを指定
  - `cohere`: Cohere Transcribe 2 MLX 8bit（デフォルト、Apple Silicon専用・Python 3.11以上）。mlx-audio で実行し、初回だけモデルを取得する
  - `mlx`: mlx-whisperを使用（Mac最適化）
  - `openai`: PyTorch版Whisperを使用（クロスプラットフォーム）
  - `stable-ts`: Whisper + Silero VAD（ハルシネーション抑制）
  - `hf`: HuggingFace Whisper + コンテキストバイアシング（専門用語をブースト）
  - `qwen`: Qwen3-ASR 1.7B（MLX実装）。日本語精度が高く、Python/GitHub等の英字をカタカナ化せず出力できる。Apple Silicon専用。`words.json` の登録語をプロンプト（context）として渡す

### コンテキストバイアシング（cohere / hf / qwen バックエンド）

頻出する専門用語・固有名詞をリポジトリ直下の `words.json` に登録すると、認識時にそれらの単語が出やすくなります。

```json
[
  {"word": "Agile", "boost": 2.0, "note": ""},
  {"word": "Kubernetes", "boost": 2.5, "note": "infra"},
  {"word": "Claude", "boost": 2.0, "note": "", "reading": "クロード"}
]
```

- `boost`: 大きいほど強く優先（目安: 1.5〜3.0）
- `reading`（任意）: 認識結果にこの読みが出たら `word` に置き換える（例: 「クロード」→ `Claude`）。`,` / `、` 区切りで複数指定でき、長い読みが優先される。cohere / hf / qwen バックエンドの確定字幕に適用され、翻訳・koepus にも置換後の文が渡る。英語の登録語がカタカナで出る場合に確実に効く
- ファイルは `mtime` を監視して自動リロードされます
- PiPウィンドウの `📚` ボタンから登録UIも開けます
- 効き方はバックエンドで異なります
  - `cohere`: デコード時に、登録語のトークン列へ前方一致で一律2.0を加点する（`boost` は使わない）。加点で出力が変わったのに登録語がまるごと出なかったとき（「クロード」→「Cloud」など）や、出力が長すぎる・繰り返しのときは、加点なしで認識し直す。読みを登録した語は、加点なしの出力を読み置換で直す
  - `hf`: デコード時に登録語のトークンへ加点する（`boost` が効く）
  - `qwen`: 登録語を並べて Qwen3-ASR のシステムプロンプト（context）に渡す。`boost` は使わない。モデルが単語リストをそのまま出力した場合（無音・雑音の短い区間で起こりやすい）は、その区間を捨てる。登録語が2語以下だとこの検出が働かないため、3語以上の登録を推奨。効果の測定は `benchmarks/qwen-context/` を参照

### 辞書登録UIのみ起動

ASRを動かさず、辞書管理だけしたい場合:

```bash
python main.py --dict
```

OOV候補リストや既存エントリの編集が可能です。

### モデルの指定

```bash
python main.py --model {モデル名}
```

- `--model`: 使用するモデルを指定
  - mlxバックエンド: Hugging Faceリポジトリパス
    - デフォルト: `mlx-community/whisper-large-v3-turbo`
    - 例: `mlx-community/whisper-large-v3`, `mlx-community/whisper-medium`
  - openaiバックエンド: Whisperモデル名
    - デフォルト: `large-v3-turbo`
    - 利用可能: `tiny`, `base`, `small`, `medium`, `large`, `large-v2`, `large-v3`, `large-v3-turbo`
  - stable-tsバックエンド: Whisperモデル名（openaiと同じ）
    - デフォルト: `large-v3-turbo`
  - hfバックエンド: HuggingFaceモデルID
    - デフォルト: `openai/whisper-large-v3-turbo`
  - qwenバックエンド: Qwen3-ASR モデルID
    - デフォルト: `Qwen/Qwen3-ASR-1.7B`
    - 例: `Qwen/Qwen3-ASR-0.6B`（軽量・省メモリ）

### 動的セグメンテーション（低遅延モード）

通常モードでは3秒ごとに音声を処理しますが、動的セグメンテーションを有効にすると、発話終了を自動検知して即座に認識処理を開始します。

```bash
python main.py --dynamic-vad
```

#### パラメータの調整

| オプション | 説明 | デフォルト |
|-----------|------|-----------|
| `--dynamic-vad` | 動的セグメンテーションを有効化 | 無効 |
| `--silence-threshold` | 無音判定閾値（小さいほど敏感） | 0.01 |
| `--silence-duration` | 発話終了と判定する無音継続時間（秒） | 0.5 |
| `--min-record` | 最小録音時間（秒） | 0.5 |
| `--max-record` | 最大録音時間（秒） | 5.0 |
| `--overlap` | 次のセグメントとのオーバーラップ時間（秒） | 0.0 |

```bash
# 動的VADを有効化（デフォルト設定）
python main.py --dynamic-vad

# 発話終了検知を早める（0.3秒の無音で終了判定）
python main.py --dynamic-vad --silence-duration 0.3

# オーバーラップを有効化して文脈の途切れを防ぐ
python main.py --dynamic-vad --overlap 0.5

# 全パラメータをカスタマイズ
python main.py --dynamic-vad --silence-threshold 0.02 --silence-duration 0.4 --min-record 0.3 --max-record 4.0 --overlap 0.3
```

### 二段デコード（ライブ仮字幕）

発話が終わるまで字幕が出ない待ち時間を埋めるため、録音中のバッファを小型モデル（first pass）で逐次認識してグレーの仮字幕を表示し、発話確定後に通常のモデル（second pass）の結果で置き換えます。確定パスの実行中は仮字幕の認識をスキップするため、確定字幕の速度には影響しません。

```bash
# 二段デコードを有効化（--dynamic-vad が必須。mlx / qwen バックエンドのみ対応）
python main.py --dynamic-vad --live-captions
```

| オプション | 説明 | デフォルト |
|-----------|------|-----------|
| `--live-captions` | ライブ仮字幕を有効化 | 無効 |
| `--first-model` | 仮字幕用の小型モデル（HFリポジトリパス） | mlx-community/whisper-small-mlx |
| `--live-interval` | 仮字幕の更新間隔（秒） | 1.0 |
| `--history-lines` | 字幕として残す確定発話の行数 | 3 |

確定字幕は直近の複数発話を履歴として残し、仮字幕はその下にグレーで表示されます。

### 無音幻聴フィルタ

Whisperは無音や短いノイズの区間で「ご視聴ありがとうございました」等の定型文を幻聴することがあります。VADの無音破棄に加えて、認識結果に対して以下の二段のフィルタを常時適用しています（確定・仮字幕の両パス）:

- 定型幻聴フレーズ（ブラックリスト）がテキストの大半を占める場合は破棄
- Whisper自身の無音判定（全セグメントで `no_speech_prob` が高く `avg_logprob` が低い）の場合は破棄

### koepus連携（音声コーパス自動収集）

認識1回ごとにwav（発話区間）とJSON（仮説テキスト・信頼度・メタ情報）のペアを [koepus](https://github.com/shotafujie/koepus) の `incoming/` ディレクトリへ書き出せます。書き出しに失敗しても認識自体は止まりません。

```bash
export KOEPUS_INCOMING_DIR=/path/to/koepus-data/incoming
python main.py --dynamic-vad --koepus
```

- `--koepus`: koepusへの書き出しを有効化
- `--koepus-dir`: incomingディレクトリを直接指定（省略時は環境変数 `KOEPUS_INCOMING_DIR` を使用）。どちらも未設定の場合は起動時に警告を出して書き出しを無効のまま続行します
- **`--dynamic-vad` の併用を推奨**: 固定3秒チャンクモードだと発話が途中で切れた状態でコーパスに入ってしまいます
- **入力デバイスに注意**: BlackHole等のループバックデバイスを入力にしていると相手の声が混ざります。自分のマイクを入力にしているときだけ有効化してください

### 使用例

```bash
# ローカルで日本語音声認識（デフォルト設定）
python main.py

# 動的VADで低遅延認識
python main.py --dynamic-vad

# 自動言語判定で翻訳付き（Opus-MT、軽量）
python main.py --language auto --translate

# TranslateGemmaで高品質翻訳（GPU推奨）
python main.py --language auto --translate --translator gemma

# 動的VAD + 翻訳
python main.py --dynamic-vad --language auto --translate

# PyTorch版Whisperを使用して英語音声認識
python main.py --backend openai --language en

# stable-tsでハルシネーション抑制
python main.py --backend stable-ts --dynamic-vad

# HFバックエンド + バイアシング（words.json必須）
python main.py --backend hf --dynamic-vad

# Qwen3-ASR（MLX）で高精度認識（Apple Silicon専用）
python main.py --backend qwen --dynamic-vad

# 特定のmlxモデルを使用
python main.py --backend mlx --model mlx-community/whisper-medium

# 辞書登録UIのみ起動
python main.py --dict

# 動的VAD + koepusコーパスへ自動書き出し
python main.py --dynamic-vad --koepus
```

<img width="495" height="140" alt="image" src="https://github.com/user-attachments/assets/443a3a83-f6b5-422d-80b5-80d786ffe380" />

<img width="501" height="152" alt="image" src="https://github.com/user-attachments/assets/fa9ef46b-4576-47a2-8189-14bbe9dd9c47" />

## PiPウィンドウの操作

- ウィンドウは常に最前面に表示されます
- `＋`/`－`ボタンでフォントサイズを調整可能（8〜96pt）
- 入力デバイスのプルダウンからマイク等を切り替え可能
- `📚` ボタンで辞書登録ウィンドウを開く（hf / qwen バックエンド時のみ表示）
- 確定字幕を右クリック（macOS は2本指クリック / Control+クリック）→「辞書に登録…」で、その行の文を単語欄に入れた状態で辞書登録ウィンドウを開く（全選択されているので、登録したい語だけに削って「+ 追加」。hf / qwen バックエンド時のみ）
- 辞書登録ウィンドウは1つだけ開き、開いている間はボタンや右クリックで前面に出る
- ウィンドウを閉じるとアプリケーションが終了します

## トラブルシューティング

### 音声が認識されない

1. マイクの権限を確認してください（システム環境設定 → プライバシーとセキュリティ → マイク）
2. 正しい入力デバイスが選択されているか確認してください

### モデルのダウンロードに失敗する

- インターネット接続を確認してください
- 初回起動時はモデルのダウンロードに時間がかかります

### PyTorch版で「ffmpeg not found」エラー

```bash
# macOS
brew install ffmpeg

# Ubuntu/Debian
sudo apt update && sudo apt install ffmpeg
```

### 翻訳が動作しない

- `transformers` と `torch` がインストールされているか確認してください
- TranslateGemma（`--translator gemma`）はGPU/MPSがないと処理時間が大きくなります。CPU運用なら `opus`（デフォルト）推奨
- 初回実行時はモデルのダウンロードに時間がかかります

### バイアシングが効かない（hf / qwen バックエンド）

- `words.json` がリポジトリ直下に存在し、有効なJSON配列になっているか確認
- （hf）`boost` 値が小さすぎる可能性があります（1.5以上を試してください）

## 制限事項

- mlxバックエンドはApple Silicon Mac専用です
- TranslateGemmaはローカルで動作するため、マシンスペックによって処理時間が変わります（M4 Max, 128GBで数秒のラグ）
- 通常モードでは3秒ごとに音声を認識するため、リアルタイム性には若干の遅延があります（`--dynamic-vad`で軽減可能）
- コンテキストバイアシングは hf / qwen バックエンドのみで有効です

---

## Support

このリポジトリが役に立った/気に入っていただけたら，以下のいずれかの形でサポートしていただけると嬉しいです🙌

- GitHubでのStar⭐
- SNS等でのシェア・紹介
- Buy Me a Coffeeからのご支援

If you find this project useful, you can support it in any of the following ways 🙌

- Give the repository a ⭐️ on GitHub
- Share it on social media or with your friends
- Support me on Buy Me a Coffee

<a href="https://buymeacoffee.com/fujiemon" target="_blank">
  <img src="https://cdn.buymeacoffee.com/buttons/default-orange.png" alt="Buy Me A Coffee">
</a>
