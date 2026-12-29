# iota-macro

同一PCの [IOTA](https://github.com/niart120/Project_Iota) にPythonから入力を送り、画面を取得するSDK。Python 3.12以上。入力には[起動IDの照合に対応したIOTA](https://github.com/niart120/Project_Iota/issues/13) が必要。IOTAの起動と機器の接続は事前に行う。

## 最初の実行

WindowsでIOTAの配布版を展開し、入力と映像を模擬機器にした `mock.toml` を作る。

```toml
input = "mock"
video = "mock"
```

`iota.exe --config mock.toml` を起動しておく。別のターミナルでこのリポジトリに移動し、`uv sync --locked`、`uv run examples/basic.py` の順で実行する。ビルド済みのwheelを別環境に入れる場合は `python -m pip install dist/iota_macro-0.1.0-py3-none-any.whl` を使う。

```python
from iota_macro import Game, ms, s

with Game() as game:
    result = game.press("A", duration=ms(80))
    frame = game.observe(after=result.released_at, timeout=s(1))
    print(result.elapsed.ms, frame.bgr.shape)
```

`Game(port=10740)` は接続状態を読み取る。入力機器だけなら入力機能、映像機器だけなら観測機能を使える。外部で機器を変更したら `game.status()` で再取得する。

## 操作列と停止

[保持](examples/hold.py)・[同じ関数の逐次実行と操作列構築](examples/timeline.py)・[予約中の観測](examples/dispatch.py)・[接続確認](examples/status.py)の例を参照。`game.act(seq)` は完了まで待つ。`game.dispatch(seq)` は予約後に戻り、通常のスコープ終了では未完了の予約を待つ。

**IOTAの入力は全クライアントで共有される。** 入力するマクロは専用のIOTAで実行することを推奨する。全状態の置換は別の入力を上書きし得る。`op.cancel()` は送信済みの押下を解除しない。`game.stop()` は他のクライアントも含めて全予約と全入力を解除する。例外終了時は予約を照会し、中立なら残りを個別に取り消す。押下が残る場合や予約の状態が不明な場合には、同じ起動を対象に全停止を試みる。通信断や強制終了時の解除は保証されない。

入力要求の受付を確認できなければ、自動再送せず同じGameの新規入力を拒否する。元の要求が停止後に届く可能性がある。再起動を検出した場合にも、旧入力の解除が未確認なら新しい起動に入力を引き継がない。[停止・終了・例外](docs/public-api.md#8-停止終了例外)を参照。

[公開API](docs/public-api.md) ・ [アーキテクチャ](docs/architecture.md) ・ [開発と検証](docs/development.md) ・ [入力ライフサイクルの検証結果](docs/phase-a-current.md) ・ [実装記録](docs/implementation-plan.md)
