# iota-macro-sdk の Windows E2E 検証手順

Windows 11 x64 の同じ PowerShell ウィンドウで順に実行します。作業途中でウィンドウを閉じたら、SDK ディレクトリに移動して `$env:IOTA_EXE` を設定し直してください。

**合格の目安は通常テスト 119 passed、E2E 5 passed、スキップ 0 件です。** E2E は実際の IOTA プロセスを起動し、入力と映像には IOTA の模擬機器を使います。実機、キャプチャ機器、手動のサーバー起動、設定ファイルの用意は不要です。

| 対象 | 今回の検証対象 |
|---|---|
| SDK | `main` の `0a280cb4a90cf29d703442b80f66be93008742b1` |
| IOTA | [Project_Iota の fd53a83](https://github.com/niart120/Project_Iota/commit/fd53a832ebe204074d1cfcad776ea1b8bed38e2a)（#13 対応） |
| Python | CPython 3.12 x64 |
| 名前 | リポジトリとフォルダは `iota-macro-sdk`、配布名は `iota-macro`、import 名は `iota_macro` |

## 1. ツールを用意する

Git for Windows と uv を使います。未導入なら次のうち必要なものだけ実行し、PowerShell を開き直してください。初回の依存関係取得にはネットワーク接続が必要です。

```powershell
winget install --id Git.Git --exact
winget install --id astral-sh.uv --exact
```

```powershell
git --version
uv --version
uv python install 3.12
```

## 2. bundle をクローンする

ZIP を展開し、`iota-macro-sdk.bundle` とこの手順書があるフォルダで PowerShell を開きます。下のコマンドはその配下に新しい作業ディレクトリを作ります。前回の `iota-macro-main-0a280cb.bundle` も同じ内容なので、そちらを使う場合は先頭行のファイル名だけ変更します。

```powershell
$bundle = (Resolve-Path .\iota-macro-sdk.bundle -ErrorAction Stop).Path
$expected = '18079f1a985bf438587a690a46c773843821cab055d0c3625dc4da4652772b4d'
if ((Get-FileHash -Algorithm SHA256 $bundle).Hash -ne $expected) { throw 'Bundle SHA-256 mismatch' }
git clone --branch main "$bundle" iota-macro-sdk
if ($LASTEXITCODE -ne 0) { throw 'Clone failed' }
Set-Location .\iota-macro-sdk
git bundle verify "$bundle"
if ($LASTEXITCODE -ne 0) { throw 'Bundle verification failed' }
if ((git rev-parse HEAD) -ne '0a280cb4a90cf29d703442b80f66be93008742b1') { throw 'Unexpected SDK commit' }
git status -sb
```

`main` が表示されます。bundle からの clone では `origin` がローカルの bundle ファイルを指します。動作確認にはそのまま使えます。後で GitHub に登録する場合は、送信前に `git remote -v` で接続先を確認してください。

## 3. SDK 単体で確認する

以降は SDK 直下で実行します。仮想環境の手動有効化は不要です。

```powershell
uv sync --locked --python 3.12
if ($LASTEXITCODE -ne 0) { throw 'SDK setup failed' }
uv run --locked python -m pytest -q
if ($LASTEXITCODE -ne 0) { throw 'SDK tests failed' }
```

通常テストは `tests/unit` と `tests/integration` が対象です。119 件通過したら次に進みます。E2E は別に実行します。

## 4. IOTA を準備する

### A. 対応済みの実行ファイルがある場合

[Project_Iota #13](https://github.com/niart120/Project_Iota/issues/13) の起動 ID 照合と受付 ID 返却に対応したビルドを使います。配布 ZIP の場合は一式を展開し、下の例を実際のパスに置き換えてください。設定後は手順 5 に進みます。

```powershell
$env:IOTA_EXE = (Resolve-Path 'C:\iota\iota.exe' -ErrorAction Stop).Path
```

### B. CI と同じリビジョンをビルドする場合

[上流のビルド手順](https://github.com/niart120/Project_Iota/blob/fd53a832ebe204074d1cfcad776ea1b8bed38e2a/README.md)に従い、Rustup、Rust stable、MSVC リンカー、Windows SDK を用意します。Visual Studio Build Tools では「C++ によるデスクトップ開発」を選びます。SDK と同じ親ディレクトリに検証用の別クローンを作るので、既存の IOTA 作業ツリーは切り替わりません。

```powershell
rustup toolchain install stable-x86_64-pc-windows-msvc
if ($LASTEXITCODE -ne 0) { throw 'Rust toolchain setup failed' }
$iotaRef = 'fd53a832ebe204074d1cfcad776ea1b8bed38e2a'
git clone https://github.com/niart120/Project_Iota.git ..\Project_Iota-e2e
if ($LASTEXITCODE -ne 0) { throw 'IOTA clone failed' }
Push-Location ..\Project_Iota-e2e
try {
    git switch --detach $iotaRef
    if ($LASTEXITCODE -ne 0) { throw 'IOTA checkout failed' }
    cargo +stable-x86_64-pc-windows-msvc build --locked --bin iota --target x86_64-pc-windows-msvc --target-dir target
    if ($LASTEXITCODE -ne 0) { throw 'IOTA build failed' }
    $env:IOTA_EXE = (Resolve-Path .\target\x86_64-pc-windows-msvc\debug\iota.exe -ErrorAction Stop).Path
} finally {
    Pop-Location
}
```

## 5. 配布用 wheel を隔離して E2E を実行する

`IOTA_EXE` には `iota.exe` 自体の絶対パスを指定します。最初にパスとバージョンを確認します。ビルドした wheel と pytest を一時環境へ導入し、GitHub Actions と同じ 5 件を実行します。

```powershell
$env:IOTA_EXE
if (-not (Test-Path -LiteralPath $env:IOTA_EXE -PathType Leaf)) { throw 'Set IOTA_EXE first' }
& $env:IOTA_EXE --version
if ($LASTEXITCODE -ne 0) { throw 'IOTA version check failed' }
uv build --wheel
if ($LASTEXITCODE -ne 0) { throw 'Wheel build failed' }
$wheel = (Resolve-Path .\dist\iota_macro-0.1.0-py3-none-any.whl -ErrorAction Stop).Path
uv run --isolated --no-project --python 3.12 --with "$wheel" --with pytest python -I -m pytest tests/e2e -v --capture=tee-sys -o junit_logging=system-out --junitxml=dist/windows-e2e.xml
if ($LASTEXITCODE -ne 0) { throw 'E2E failed. Check dist/windows-e2e.xml and the console output.' }
```

テストは空きポートを選び、一時ディレクトリに `mock.toml` を作り、IOTA を起動します。入力と映像が両方とも mock で接続済みになるまで最大 20 秒待機し、終了時に起動したプロセスを停止します。既定ポート 10740 の既存サーバーには接続しません。

## 6. 合否と記録

最後が **5 passed** で、失敗・エラー・スキップがいずれも 0 件であることを確認します。JUnit XML は `dist\windows-e2e.xml` に残ります。再実行すると同じファイルを上書きするため、比較したい場合は先にコピーしてください。

| テスト | 確認内容 |
|---|---|
| `test_clock` | API の時計がローカルの要求前後の時刻内に収まることを 20 回照合。丸め誤差は前後 1 µs |
| `test_press_and_observe` | A を 80 ms 押して解除し、その後の 320×240 BGR 画像を取得 |
| `test_reservations` | 予約時刻、末尾待機、開始前の取消、保持中の全停止 |
| `test_stop_reconciles_unpolled_requests` | 停止後に完了済みの結果を保持し、未開始の予約は送信 0 件で取消 |
| `test_stale_stop_does_not_release_current_hold` | 不一致の起動 ID 付き停止が 409 で拒否され、現在の押下を維持 |

### 失敗したとき

- `IOTA_EXE` のエラーは同じ PowerShell で手順 4 のパスを設定し直します。
- `link.exe` が見つからない場合は MSVC と Windows SDK の導入を確認します。
- 起動失敗やタイムアウトでは IOTA の標準出力・標準エラーを確認します。起動 ID のエラーや予期しない 409 では実行ファイルのビルド元を確認し、必要なら手順 4B を使います。
- 時計のテストが落ちた場合は、OS、Python、IOTA のバージョン、QPC の 20 サンプル、失敗箇所を残します。共有するときは XML とコンソールのエラー部分を添えてください。
- 失敗したテストだけを再実行する場合は手順 5 のコマンドの `tests/e2e` を、例えば `tests/e2e/test_windows.py::test_clock` に置き換えます。最後は全 5 件を通してください。

この検証の対象は Windows 上のプロセス間通信、時刻、入力、映像の mock 動作です。実機切断後の物理的な押下解除やフレーム単位の入力精度は対象外です。
