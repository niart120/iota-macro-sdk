# 開発と検証

このリポジトリでの開発環境構築、静的検査、テスト、通信モデル更新、配布物検証の手順をまとめています。設計や API 契約については [公開 API 仕様](public-api.md) と [アーキテクチャ](architecture.md) を参照してください。

## 環境構築

- 動作要件
  - Python 3.12 以上
  - [uv](https://docs.astral.sh/uv/)
- リポジトリルートで依存関係を同期します。

```sh
uv sync --locked --python 3.12
```

## 静的検査とテスト

通常の検証では、フォーマット・Lint・型検査・単体および結合テストを実行します。

```sh
uv run ruff format --check
uv run ruff check
uv run ty check src examples tests scripts
uv run pytest
```

- テストの実行範囲
  - 既定の `pytest` は `tests/unit` と `tests/integration` を実行します（IOTA 本体は不要です）。
  - 通信は `httpx.MockTransport`、時間経過は仮想時計で制御し、待機・取消・障害時の挙動を検証します。
- Windows 向け型検査
  - 非 Windows 環境でも `uv run ty check --python-platform win32 src examples tests scripts` で Windows 向けの型検査を実行できます。

## モック機器でのサンプル実行

コントローラーやキャプチャ機器を接続せずに `examples/` の動作を手動確認する場合は、入力と映像をモック機器に設定した `mock.toml` を作成します。

```toml
input = "mock"
video = "mock"
```

`iota.exe --config mock.toml` を起動した状態で、別のターミナルからサンプルを実行します。

```sh
uv sync --locked
uv run examples/basic.py
```

## Windows E2E テスト

Windows x64 上で実際の `iota.exe`（1.3.0 以降のモック機器）を起動し、プロセス間通信・時計（QPC）・入力・画面取得を検証します。

- `iota` に `PATH` が通っている環境では、そのまま実行できます。

```powershell
uv run pytest tests/e2e -v
```

- 特定の `iota.exe` を指定したい場合は、環境変数 `IOTA_EXE` を設定します（未指定時は `PATH` 上の `iota` を自動検出します）。配布版を展開するか、[Project_Iota](https://github.com/niart120/Project_Iota) で `cargo build --locked --bin iota` を実行して用意してください。

```powershell
$env:IOTA_EXE = (Resolve-Path C:\iota\iota.exe).Path
$env:IOTA_EXPECTED_VERSION = "1.3.0"
uv run pytest tests/e2e -v --capture=tee-sys -o junit_logging=system-out --junitxml=windows-e2e.xml
```

- `IOTA_EXPECTED_VERSION` を指定すると、起動した IOTA が `status` で返すバージョンと一致することを検証します（未指定または空のときはバージョン照合を省略します）。
- 実行環境の分離
  - テストは一時ディレクトリにモック設定を作成し、空きポートで独立した IOTA プロセスを起動・終了します。
  - 既存の IOTA インスタンスや接続中の機器には影響しません。
- 主な検証内容
  - ローカル時計（QPC）と `/clock` の整合性（20 サンプル、丸め誤差 1µs 以内）
  - 1.3.0 以降の `status` が返す OS（`windows`）・CPU アーキテクチャ（`x86_64`）・連続配信の既定値（H.264、16 Mbps）と、公開 `VideoFormat`・RAW 静止画の寸法・接続世代
  - 押下後の画面取得、入力復元、予約実行、個別取消、全停止、起動 ID 不一致時の拒否
- CI での実行
  - GitHub Actions の手動ワークフロー `Windows IOTA mock`（`.github/workflows/windows-e2e.yml`）は IOTA 1.3.0 と SDK の wheel をビルドし、`IOTA_EXPECTED_VERSION=1.3.0` を指定して検証します。Windows 以外の環境ではスキップされるため、合格確認は Windows 上で行います。

## 配布物（wheel）の検証

ビルドした wheel が実行時依存のみで正しく動作することを、隔離環境で検証します。

```sh
uv build
uv run --isolated --no-project --python 3.12 --with dist/*.whl python -I scripts/check_wheel.py
```

- PowerShell では `dist/*.whl` が自動展開されないため、`--with (Get-ChildItem dist\*.whl).FullName` のようにファイルパスを指定してください。
- ソースツリーからの import を防ぐため `python -I`（隔離モード）を使用します。
- 公開シンボル、`py.typed`、生成済み通信モデルの同梱、および開発用依存が含まれないことを確認します（パッケージレジストリへの公開は行いません）。

## 通信モデルの更新

`src/iota_macro/_iota/_generated.py` は Project_Iota の OpenAPI 定義から自動生成します。手動では編集しないでください。

```sh
# 公開されている最新の OpenAPI 定義から生成
uv run scripts/generate_models.py

# 特定のタグまたはコミットを指定して生成
uv run scripts/generate_models.py --ref <tag-or-commit>

# 差分の確認
git diff -- src/iota_macro/_iota/_generated.py
```

- 生成と管理の方針
  - 外部通信が発生するのはモデル生成時のみです。OpenAPI 定義本体はリポジトリに保存せず、取得元 URL と SHA-256 を `_generated.py` の先頭コメントに記録します。
  - 生成ファイルは Ruff・ty の検査対象から除外しています。更新後は差分を確認し、通常の静的検査とテスト（`tests/unit/test_models.py` および結合テスト）を実行してください。
- 上流との同期確認
  - 対象とする IOTA のリビジョンを変更する場合は、`.github/workflows/windows-e2e.yml` の参照リビジョンも確認してください。
  - GitHub Actions の手動ワークフロー `Check upstream models`（`.github/workflows/upstream.yml`）で、上流の最新定義との差分を確認できます。

## 検証・設計のアーカイブ

過去の実装計画・探索・再検証記録および改修前の調査資料は [history/](history/) にまとめています。

- [実装計画と検証記録](history/implementation-plan.md)
- [改修後の SDK による探索結果](history/phase-a-current.md)
- [旧ケースの再生・遅延試験](history/lifecycle-verification.md)
- [Windows E2E 検証手順（アーカイブ）](history/Windows-E2E.md)
