# 開発と検証

Python 3.12以上と [uv](https://docs.astral.sh/uv/) を用意し、リポジトリのルートで実行する。[公開API仕様](public-api.md)と[モジュール構成](architecture.md)も参照。

## 通常の検査

```sh
uv sync --locked --python 3.12
uv run ruff format --check
uv run ruff check
uv run ty check src examples tests scripts
uv run pytest
```

通常のpytestは `tests/unit` と `tests/integration` を実行する。IOTAは不要。HTTP要求と応答を `httpx.MockTransport` で検査し、時計を制御して待機や取消を再現する。Windows向けの型検査は `uv run ty check --python-platform win32 src examples tests scripts` で個別に行える。実行時のQPC照合にはWindowsが必要。

入力ライフサイクルの検証は[改修後のSDKによる探索](phase-a-current.md)と[旧ケースの再生・遅延試験](lifecycle-verification.md)を参照。改修前の設計比較と調査資料は [history/](history/) にまとめている。

## 通信モデルの更新

```sh
# 公開されている最新の定義
uv run scripts/generate_models.py

# 起動IDの照合に対応した固定リビジョン
uv run scripts/generate_models.py --ref fd53a832ebe204074d1cfcad776ea1b8bed38e2a
git diff -- src/iota_macro/_iota/_generated.py
```

生成時だけ外部通信が必要。OpenAPI本体は一時ディレクトリに取得し、生成元とSHA-256を含むモデルをGit管理する。差分を確認して通常の検査を通す。新しいIOTA版を採用する場合はWindowsワークフローのリビジョンも確認する。通常CIとは別に、手動の `Check upstream models` で最新定義との差を確認できる。

生成器は独自の整数formatを整数として処理する。複合スキーマ由来の型の上書きもあるので、自動生成ファイルだけをRuffとtyの直接の検査から除外する。SDK側では `replace` と相対オフセットだけを組み立て、`at_us` と `offset_us` の混在を構造的に避ける。方向、軸、タッチの値域を生成モデルに渡す前に検証する。通信形式は `tests/unit/test_models.py` と結合テストで確認する。

## Windows E2E

Windows x64上でIOTA配布版を展開するか、上記リビジョンのProject_Iotaで `cargo build --locked --bin iota` を実行する。PowerShellで実行ファイルのパスを設定する。

```powershell
$env:IOTA_EXE = (Resolve-Path C:\iota\iota.exe).Path
uv run pytest tests/e2e -v --capture=tee-sys -o junit_logging=system-out --junitxml=windows-e2e.xml
```

テストが一時ディレクトリに設定を作り、空きポートを選んで独立したIOTAを起動する。入力・映像がmockであることを確認してから操作する。既存サーバーや実機に向けない。終了時は起動したプロセスを回収する。

- 標準出力にOS、Python、IOTA版と20組の時計サンプルを記録する。ローカル時計で挟んだ `/clock` の時刻が丸め誤差1µs込みで区間に入るかを調べる。
- 押下後の画像、入力の復元、絶対時刻予約、末尾の待機、開始前の個別取消、保持中の全停止を確認する。異なる起動IDでの停止が `409 instance_mismatch` で拒否され、現在の押下を解除しないことも検査する。
- GitHub Actionsの手動ワークフロー `Windows IOTA mock` は固定コミットのIOTAをビルドし、隔離環境のwheelに対して同じテストを実行する。実行ログとJUnitレポートで結果を確認する。Windows以外でのスキップは合格に含めない。

## 配布物の検査

```sh
uv build
uv run --isolated --no-project --python 3.12 --with dist/iota_macro-0.1.0-py3-none-any.whl python -I scripts/check_wheel.py
```

wheelと実行時依存だけをインストールし、公開名、型情報、生成モデル、操作列構築を確認する。ソースツリーのimportを避けるためPythonの隔離モードを使う。この手順は公開レジストリへの配布を行わない。
