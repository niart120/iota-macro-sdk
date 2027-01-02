# iota-macro

同一 PC 上で動作する [IOTA](https://github.com/niart120/Project_Iota) に対し、Python からコントローラー入力と画面取得を行うための SDK です。

マクロは通常の Python 関数として記述でき、その場で実行することも、操作列としてまとめて実行・予約することもできます。取得した画面は NumPy の BGR 配列として扱えます。

## 動作要件

- Python 3.12 以上
- 同一 PC 上で起動している [IOTA](https://github.com/niart120/Project_Iota) 1.3.0 以上
  - IOTA の起動とコントローラー・キャプチャ機器の接続は、事前に IOTA 側で行います。
  - 入力機器のみ、または映像機器のみが接続された状態でも、対応する機能を利用できます。

## インストール

GitHub リポジトリからインストールします（パッケージ名は `iota-macro`、import 名は `iota_macro` です）。

`uv` を使用する場合:

```bash
uv add git+https://github.com/niart120/iota-macro-sdk.git
```

`pip` を使用する場合:

```bash
python -m pip install git+https://github.com/niart120/iota-macro-sdk.git
```

## クイックスタート

IOTA を起動した状態で以下を実行すると、A ボタンを 80ms 押し、解除後の画面を 1 枚取得します。

```python
from iota_macro import Game, ms, s

with Game() as game:
    result = game.press("A", duration=ms(80))
    frame = game.observe(after=result.released_at, timeout=s(1))
    print(result.elapsed.ms, frame.bgr.shape, frame.captured_at)
```

`Game(port=10740)` はローカルの IOTA（既定ポート `10740`）に接続し、機器の接続状態を取得します。IOTA 側で機器構成を変更した場合は、`game.status()` で最新の状態を再取得できます。

## 機能の概要

- 入力
  - 即時入力・保持: `press()`・`hold()`・`Held.set()`・`wait()` で操作を記述します。`hold()` はネストでき、スコープ終了時に元の保持状態へ復元されます（[examples/hold.py](examples/hold.py)）。
  - 操作列の構築と実行: `Controller` を引数に取る関数を定義すると、`Game` に渡してその場で実行することも、`Timeline` に渡して操作列として記録することもできます。操作列は `game.act()` で同期実行、`game.dispatch()` で IOTA に予約して非同期実行できます（[examples/timeline.py](examples/timeline.py)、[examples/dispatch.py](examples/dispatch.py)）。
  - 時間・時刻の指定: 待機時間や押下時間には `s()`・`ms()`・`us()`、時刻の指定には `now()` を使用します（`int` や `float` を直接渡すと `TypeError` になります）。
- 画面取得・状態確認
  - `game.observe()`: 静止画を `Frame` として取得します。`frame.bgr` は `(height, width, 3)` の読み取り専用 NumPy 配列（BGR 順）です。画像を加工する場合は `.copy()` を呼び出してください。`after`・`timeout`・`max_width`・`max_height` を指定できます（[examples/basic.py](examples/basic.py)）。
  - `game.status()`: IOTA のバージョン、入力・映像機器の接続状態、利用可能なボタンや各種上限を取得します（[examples/status.py](examples/status.py)）。

## 利用上の注意

- `Game` は `with Game() as game:` で使用してください。
  - 正常終了時: 未完了の予約が完了するまで待機してから保持を解除します。
  - 例外終了時: 状況に応じて予約の取消や入力の停止を試みます。
- IOTA の入力状態と予約は全クライアントで共有されます。
  - 他のクライアントの入力を上書きする場合があるため、入力を行うマクロは専用の IOTA で実行することを推奨します。
  - `op.cancel()` は指定した予約の未送信命令のみを取り消します（すでに送信された押下は解除されません）。
  - `game.stop()` は他のクライアントの分も含め、すべての予約と入力を解除します。
- 通信断やプロセスの強制終了時に入力が解除されることは保証されません。
  - 入力要求の受付が確認できない場合、SDK は自動再送せず、その `Game` からの新規入力を拒否します。

停止・終了・例外（`IotaError` 系）の詳細は [公開 API 仕様](docs/public-api.md#8-停止終了例外) を参照してください。

## ドキュメント

- 利用者向け
  - [公開 API 仕様](docs/public-api.md): 全クラス・メソッドの仕様、入力値・状態合成、映像取得、停止・例外の詳細
  - [サンプル一覧](examples/): 実行可能な最小コード例
- 開発者向け
  - [開発と検証](docs/development.md): 静的検査・テスト・通信モデル更新・Windows E2E・モック機器での実行・配布物検査
  - [アーキテクチャ](docs/architecture.md): パッケージ構成と内部設計
