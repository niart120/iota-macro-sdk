# Python Macro SDK 公開API仕様 v0.1

パッケージ名 `iota_macro` ｜ 対象 [IOTA HTTP API v1](https://niart120.github.io/Project_Iota/openapi.json) ｜ 実装対象 v0.1.0

同一PCで起動しているIOTAに対し、Pythonからコントローラー入力と静止画の取得を行う。マクロは通常のPython関数で書ける。エントリーポイント、継承、デコレーターの指定は不要。

**動作前提**　入力には [Project_Iota #13](https://github.com/niart120/Project_Iota/issues/13) の起動IDによる条件付き実行と受付IDの返却が必要。SDKはこの契約を前提とし、バージョン判定や旧仕様への切り替えは行わない。入力ライフサイクルの改修はSDKに反映済み。Windowsでの動作確認は未実施。

**読み方**　**暫定** はv0.1.0で採用した変更の可能性がある挙動を示す。検証状況は[実装計画](implementation-plan.md)を参照。

## 1. 最初のマクロ

`Game` に対して書くとその場で実行され、`Timeline` に対して書くと同じ操作が記録される。共通の処理は `Controller` を引数に取る関数にできる。

```python
from iota_macro import Controller, Game, Timeline, ms, now, s


def combo(pad: Controller) -> None:
    with pad.hold("R"):
        pad.press("A", duration=ms(80))
        pad.wait(ms(40))
        pad.press("X", duration=ms(80))


seq = Timeline()
combo(seq)
seq.wait(ms(300))  # 末尾の待機を含めて500ms

with Game() as game:
    combo(game)  # 即時実行
    with game.hold("B"):
        game.act(seq)  # Bを保持して同期実行

    op = game.dispatch(seq, at=now() + ms(100))
    frame = game.observe(after=op.start_at, timeout=s(1))
    result = op.wait()
    print(frame.captured_at, result.status)
```

この例は入力・映像ともに接続済みの環境を想定する。入力だけ、観測だけでも利用できる。

| 目的 | 呼び出し | 戻るタイミング |
|---|---|---|
| 今すぐ押す | `game.press("A")` | 一時入力を終了して元の保持状態に復元した後 |
| 操作列を構築 | `seq.press("A")` | 追加直後。実機への送信なし |
| まとめて同期実行 | `game.act(seq)` | 末尾の待機を含む操作列の終了時 |
| まとめて非同期実行 | `game.dispatch(seq)` | 予約受理時。`Operation` を返す |
| 映像を1枚取得 | `game.observe()` | 最新画像を取得した時点 |
| 指定した予約を取り消す | `op.cancel()` | 取消結果の確認時。送信済みの押下は残り得る |
| 全入力を停止 | `game.stop()` | IOTAの停止処理後。**他クライアントの予約や押下にも作用する** |

## 2. 時間と時計

時間の長さは `Duration`、同一PCのモノトニック時計上の一点は `Timestamp`。いずれも整数マイクロ秒を保持する不変の値型。APIの時間引数には必ず型付きの値を渡す。`game.wait(1)` や `game.press("A", at=123)` は `TypeError`。

```python
def s(value: int | float) -> Duration: ...
def ms(value: int | float) -> Duration: ...
def us(value: int) -> Duration: ...
def now() -> Timestamp: ...
```

| 型 | 公開メンバー |
|---|---|
| `Duration` | `.s: float`、`.ms: float`、`.us: int` |
| `Timestamp` | `.us: int`、`Timestamp.from_us(value: int) -> Timestamp` |

- `s(1) == ms(1000) == us(1_000_000)`。`bool`、NaN、無限大は拒否する。時間差は負でもよい。
- `Duration ± Duration`、数値との乗算、数値による除算は `Duration`。時間の長さ同士の除算は `float`。
- `Timestamp ± Duration` は `Timestamp`。`Timestamp - Timestamp` は `Duration`。同じ型同士の比較を許可し、時刻同士の加算、裸の数値と時刻の加減算、異種の大小比較は拒否する。
- **暫定**　マイクロ秒未満の端数は最も近い整数に丸め、ちょうど中間なら偶数側に寄せる。丸め後に各APIの範囲を検査する。
- `now()` はIOTAへの接続不要。WindowsのQPCと同じ時間軸を利用し、プロセス間で `.us` を受け渡せるようにする。日時・UNIX時刻には使えない。実装は `time.perf_counter_ns() // 1_000`。対応するWindows／CPythonでIOTAの `/clock` と照合する必要がある。

```python
a = game.press("A", duration=ms(80))
target = a.pressed_at + ms(500)
b = game.press("B", at=target)
print((b.pressed_at - target).ms)  # 予定に対する送信開始のずれ
```

`at` は開始予定時刻。過去の予定はIOTAが速やかに送信する。SDKは期限超過時に自動で省略・再送しない。マイクロ秒は表現の単位であり、送信精度やゲームのフレーム同期を保証しない。

## 3. Gameの初期化と機器状態

```python
class Game:
    def __init__(self, *, port: int = 10740) -> None: ...
    def __enter__(self) -> Self: ...
    def __exit__(self, exc_type, exc_value, traceback) -> None: ...
    def status(self) -> GameStatus: ...
    def close(self) -> None: ...
    @property
    def closed(self) -> bool: ...
```

- `Game()` の生成時に `http://127.0.0.1:{port}/api/v1/status` へ `POST {}` を送って初期化する。疎通できれば機器がすべて未接続でも生成できる。
- 機器の列挙・設定・接続・再接続・切断とサーバーの起動終了はIOTA側で行う。初期化時に押下や予約を変更しない。
- `status()` は呼び出しごとに最新のスナップショットを取得し、上限や機器能力のキャッシュを更新する。常時ポーリングや各入力前の状態照会は行わない。最終的な受理可否はIOTAが判定する。
- 同じGameとそこから取得したハンドルは順次操作する。終了処理と例外は第8節を参照。

```python
with Game(port=10740) as game:
    status = game.status()
    if status.video.connected:
        frame = game.observe()
    caps = status.input.capabilities
    if caps is not None and "A" in caps.buttons:
        game.press("A")
```

### IOTAが再起動したとき

`GameStatus.instance_id` はIOTAの起動ごとに変わる。SDKは入力・復元・予約・照会・取消・停止の対象を起動IDで指定する。保持や予約の後始末には、開始時のIDを使い続ける。

- 起動が異なると、IOTAはその要求を実行せずに拒否する（HTTP 409、`code="instance_mismatch"`）。拒否が確定するのは今回の要求だけ。SDKは新しい起動に入力を再送しない。
- 起動の変更を検出すると、旧Heldの変更・復元と旧予約への通信を止める。取得済みの結果とローカルでの待機は維持する（第6節）。
- 旧入力の解除や予約の終了に未確認の点がなければ、旧保持スコープを抜けて `game.status()` で新しい起動を確認した後、同じGameで入力を再開できる。未完了の待機など通常の競合規則は引き続き適用する。
- 旧入力が未解決のまま起動が変わった場合、そのGameでは状態取得や映像観測はできるが、新規入力は `InputReleaseError` になる。終了時にも未解決を報告する。新しい起動で操作するには別のGameを使う。

### 状態オブジェクト

接続状態は取得後にも変化し得る。正常に操作できることや排他利用を保証する情報ではない。`?` は `None` を許容する。

| 型 | 主な読み取り専用メンバー |
|---|---|
| `GameStatus` | `version: str`、`instance_id: str`、`input: InputStatus`、`video: VideoStatus`、`limits: Limits` |
| `InputStatus` | `status: str`、`connected: bool`、`capabilities: InputCapabilities?`、`state: InputState?`、`target: InputTarget?`、`pending_commands: int`、`error: str?` |
| `InputCapabilities` | `buttons: frozenset[str]`、`dpad: bool`、`sticks: tuple[str, ...]`、`touch: TouchSize?` |
| `TouchSize` | `width: int`、`height: int` |
| `VideoStatus` | `status: str`、`connected: bool`、`device: str?`、`format: VideoFormat?`、`error: str?` |
| `VideoFormat` | `width: int`、`height: int`、`fps: float`、`pixel_format: str`、`generation: str` |
| `Limits` | `max_commands: int`、`max_pending_commands: int`、`max_wait: Duration`、`history: int` |

`connected` は `status == "connected"` のときだけ真。入力はほかに `disconnected`、`failed`、映像はさらに `connecting`、`releasing` を取る。十字キーの有無は `caps.dpad` で調べる。押下状態や未送信命令数は全クライアントで共有される。

**暫定**　`InputState` はIOTAの `buttons, dpad, left, right, touch`、`InputTarget` は実機の `protocol, port, baud_rate` または模擬機器の `device` を読み取り用に公開する。

## 4. 即時入力と保持

```python
class Game:
    def press(
        self,
        *buttons: Button,
        duration: Duration = ms(100),
        at: Timestamp | None = None,
        left_stick: Pair | None = None,
        right_stick: Pair | None = None,
        touch: Pair | None = None,
    ) -> PressResult: ...

    def hold(
        self,
        *buttons: Button,
        left_stick: Pair | None = None,
        right_stick: Pair | None = None,
        touch: Pair | None = None,
    ) -> ContextManager[Held]: ...

    def wait(self, duration: Duration) -> None: ...
    def wait_until(self, at: Timestamp) -> None: ...
    def stop(self) -> None: ...


class Held:
    def set(
        self,
        *buttons: Button,
        left_stick: Pair | None = None,
        right_stick: Pair | None = None,
        touch: Pair | None = None,
    ) -> InputResult | None: ...
```

### 入力値

- `Button` は文字列の `Literal`。候補は `A B X Y L R ZL ZR PLUS MINUS LS RS HOME CAPTURE START SELECT UP RIGHT DOWN LEFT`。利用可能なものは機器に従う。
- `Pair = tuple[int, int]`。スティックは各軸 −100〜100、右と下が正、中心は `(0, 0)`。タッチは機器座標で指定する。3DSではXが0〜319、Yが0〜239。映像の縮小とは独立。
- 座標に小数や `bool` は不可。`None` は指定なし。複数のボタンは同時押し。`"UP", "RIGHT"` は斜め入力になる。

### 状態の合成

`press()` は1つ以上の入力を正の時間だけ追加し、元の保持状態に戻してから返る。通常は押下と復元を1要求にまとめる。押下後の暗黙の待機はない。`wait()` は入力を維持して待つ。負の時間は不可、ゼロは即時復帰。`wait_until()` は既に経過した時刻ならすぐに戻る。

`hold()` は空でもよく、入れ子にできる。`held.set()` はそのスコープだけを一括置換し、引数なしなら空にする。変更途中に全解除を挟まない。正常終了でも例外でも内側から順に、残る保持状態への復元を試みる。停止・起動変更で失効した保持は復元しない。復元を確認できなければ第8節の規則に従う。スコープ終了後や失効後のハンドルは使えない。

```python
with game.hold("B"):
    with game.hold("RIGHT") as direction:
        game.press("A")  # B + RIGHT + A → B + RIGHT
        direction.set("UP")  # B + UP
        game.wait(ms(200))
        direction.set()  # B
```

| 条件 | 処理 |
|---|---|
| 同一呼び出し内のボタン重複 | 拒否 |
| 別スコープで同じボタンを保持 | 和集合。最後の保持解除まで押下を続ける |
| 上下・左右の対向入力 | 拒否 |
| 同じスティックまたはタッチを複数スコープから指定 | 拒否。左右別のスティックなら併用可 |
| 値や合成の検証に失敗 | 送信せず、変更前の状態を維持 |

**暫定**　実機の `held.set()` は送信した場合のみ `InputResult` を返す。状態変化がなく送信しない場合と、操作列構築中は `None` を返す。

## 5. TimelineとController

```python
class Timeline:
    def __init__(self) -> None: ...
    @property
    def duration(self) -> Duration: ...

    def press(
        self,
        *buttons: Button,
        duration: Duration = ms(100),
        left_stick: Pair | None = None,
        right_stick: Pair | None = None,
        touch: Pair | None = None,
    ) -> None: ...

    def hold(
        self,
        *buttons: Button,
        left_stick: Pair | None = None,
        right_stick: Pair | None = None,
        touch: Pair | None = None,
    ) -> ContextManager[Held]: ...

    def wait(self, duration: Duration) -> None: ...
    def wait_until(self, at: Duration) -> None: ...
    def extend(self, timeline: Timeline) -> None: ...
```

`Timeline()` はIOTA未接続でも構築できる。初期位置は `us(0)`。入力の検証と合成は第4節と同じ。実機固有の検証は実行時に行う。

- `press()` は押下・復元を追加して押下時間だけ位置を進める。戻り値は `None`。個別の `at` は取らない。
- `hold()` と `Held.set()` は現在位置で状態を変更する。保持しているだけでは時間は進まない。
- `wait()` は入力命令を足さずに位置を進める。`duration` は末尾の待機も含む。
- `wait_until()` は**先頭からの相対位置**を取る。**暫定**　負の位置は拒否し、既に通過した位置は何もしない。
- `extend()` は呼び出した時点での追加元の内容を現在位置から展開する。末尾の待機も含め、現在の保持入力を合成する。追加元は変更せず、以後の編集も取り込まない。競合時は一切追加しない。
- 同じ相対時刻の入力は記述順を維持する。連続する同じボタンの解除と再押下を省略しない。ゲーム側で区別するには必要な間隔を `wait()` で指定する。
- **暫定**　自己への `extend()` は拒否する。保持スコープを閉じていない操作列は実行・追加元に使えない。追加先の保持スコープは利用可。

```python
tap = Timeline()
tap.press("A", duration=ms(80))
tap.wait(ms(120))

seq = Timeline()
with seq.hold("B"):
    seq.extend(tap)
    seq.wait_until(ms(500))
    seq.extend(tap)

assert seq.duration == ms(700)
```

`Controller` は構造的部分型を表す `typing.Protocol`。共通の `press()`、`hold()`、`wait()` を宣言する。引数は上記の `Timeline` と同じ。`press()` の戻り値は `PressResult | None`。絶対時刻と相対位置で意味が異なる `wait_until()`、映像観測、操作列の実行は含めない。

## 6. 操作列の実行と結果

```python
class Game:
    def act(self, timeline: Timeline, *, at: Timestamp | None = None) -> SequenceResult: ...
    def dispatch(self, timeline: Timeline, *, at: Timestamp | None = None) -> Operation: ...


class Operation:
    request_id: str | None
    start_at: Timestamp
    ends_at: Timestamp
    duration: Duration

    def poll(self) -> OperationProgress: ...
    def done(self) -> bool: ...
    def wait(self, timeout: Duration | None = None) -> SequenceResult: ...
    def cancel(self) -> SequenceResult: ...
```

### 実行規則

実行ごとに内容を確定し、既知の競合を列全体について検査する。元の操作列は変更しない。実行中に元の列を編集しても予約内容は変わらない。原則1要求で送信する。**暫定**　上限超過時は自動分割せず拒否する。

| 操作 | 通常時 | Gameのhold中 | 同じGameのdispatch未完了時 |
|---|:---:|:---:|:---:|
| `press / hold / act` | 可 | 可 | 不可 |
| `dispatch` | 可 | 不可 | 不可 |
| `wait / wait_until / observe / status / stop` | 可 | 可 | 可 |
| 独立したTimelineの構築 | 可 | 可 | 可 |

`act()` は外側の保持を全体に合成する。例えばBを保持してAを押す列では、B → B+A → Bとなる。`dispatch()` で保持したい場合は `Timeline.hold()` 内で `extend()` する。制約は同じGame内だけに適用され、他のプロセスとの排他は保証しない。

この表は起動が変わらず、入力の受付・解除に未確認の点がない場合に適用する。未完了の予約と競合する入力は `InputBusyError` になる。未通知の失敗がある場合は次の入力を送る前に報告する。

### 末尾の待機と非同期完了

`ends_at = start_at + duration`。正常完了には **全入力の正常完了** と **終了予定時刻への到達** の両方を要求する。遅れて送信された場合は、終了予定時刻を過ぎても送信結果を確認する。

| 例　Aを100ms押し、900ms待つ | SDKの状態 |
|---|---|
| 予約受理後、開始前 | `pending` |
| 開始から100msまで | `running` |
| 復元命令の送信成功後、1000ms未満 | `running`。入力結果を保持し、追加の命令は送らない |
| 1000ms以降かつ全送信成功 | `completed` |

- `poll()` は完了を待たずに進捗を確認する。`done()` は `completed / cancelled / failed` で真。失敗・取消は末尾の待機を打ち切る。
- `wait(timeout=...)` は照会の通信時間と末尾の待機を含む。期限を過ぎて完了応答を受け取った場合も、その呼び出しは `TimeoutError` になる。予約は取り消さず、取得できた結果は次の `wait()` で利用できる。例外が `with Game()` の外へ伝播した場合は第8節も適用する。
- `wait(timeout=us(0))` は通信せず、手元の結果と時刻で完了を判定する。IOTAに最新の進捗を問い合わせるには `poll()` を使う。OSや通信処理の都合で例外の送出時刻が期限を過ぎる場合がある。
- `cancel()` は自分の要求の未送信命令だけを取り消す。自動解除命令も取り消されるため、**押下が残ることがある**。末尾の待機中ならSDK側の待機だけを取り消す。確定済みなら確定結果を返す。
- 待機しかない列はSDK内で処理する。`request_id=None`、送信数と総数は0。**暫定**　長さゼロの空列も同様で、開始時刻に完了する。SDK内だけの列の開始は `at` 省略時に `now()` とする。

### 確定結果の再読と失敗の通知

確定結果は、停止の失敗、IOTAの再起動、Gameの終了後も同じOperationから通信なしで読み返せる。全送信の成功を確認済みなら、再起動しても末尾の待機は続く。待機だけの列も同様。確定結果を得る前に照会できなくなった場合は `RuntimeError` となる。予定時刻の経過だけでは送信成功とみなさない。

予約の実行失敗をSDKが確認した場合、次の規則で利用者に通知する。

| 呼び出し | 失敗の扱い |
|---|---|
| `op.wait()` | `InputExecutionError` を送出すると通知済み。明示的に再度待てば同じ失敗を再現する |
| `op.poll()`、`op.cancel()` | 返り値の `status` が `"failed"` なら通知済み |
| `op.done()`、タイムアウトした `op.wait()`、SDK内部の照会 | 失敗を取得しても未通知。真偽値や待機切れだけでは失敗を伝えていない |

**未通知の失敗は、次の新規入力または通常終了のうち先に来た時点で一度だけ `InputExecutionError` として報告する。** 新規入力（`press`、保持開始・変更、`act`、`dispatch`）で報告した場合、その入力は送信しない。`game.stop()` の後に判明した失敗も対象となる。それまでに利用者が上表の方法で失敗を確認すれば、SDKから重ねて報告しない。失敗の確認後も押下が残り得る場合は、解除未確認を別に扱う。

```python
with Game() as game:
    op = game.dispatch(seq)
    game.stop()  # 停止成功と、予約が失敗していたかどうかは別
    result = op.wait()  # 実行失敗ならここで例外。省略すると未通知の失敗は終了時に報告
```

### 結果の読み方

すべての実測入力時刻は **PC側で送信を開始した時刻**。ゲーム機で認識した時刻や画面に反映された時刻とは異なる。結果オブジェクトは読み取り専用。

| 型 | メンバー |
|---|---|
| `PressResult` | `request_id: str`、`scheduled_at: Timestamp`、`pressed_at: Timestamp`、`released_at: Timestamp`、`elapsed: Duration` |
| `InputResult` | `request_id: str`、`scheduled_at: Timestamp`、`sent_at: Timestamp` |
| `OperationProgress` | `status: str`、`sent: int`、`total: int` |
| `SequenceResult` | `request_id: str \| None`、`start_at: Timestamp`、`ends_at: Timestamp`、`sent_at: tuple[Timestamp, ...]`、`status: str`、`sent: int`、`total: int`、`reason: str \| None` |

`released_at` は元の保持状態を復元する命令の送信開始時刻。`elapsed = released_at - pressed_at`。同じボタンを外側で保持していれば、そのボタンは押されたままになる。`SequenceResult.sent_at` は送信成功した基本命令ごとの時刻を送信順に持つ。1回の `press()` が2件に対応し得る。`ends_at` は予定であり、実測の最終送信時刻ではない。

## 7. 映像の観測

```python
class Game:
    def observe(
        self,
        *,
        after: Timestamp | None = None,
        timeout: Duration | None = None,
        max_width: int | None = None,
        max_height: int | None = None,
    ) -> Frame: ...


class Frame:
    bgr: NDArray[np.uint8]
    width: int
    height: int
    captured_at: Timestamp
    generation: str
```

`observe()` は静止画を1枚返す。**暫定**　待機引数の組み合わせはIOTAの `/video/observe` に合わせる。

| 呼び出し | 取得条件 |
|---|---|
| `game.observe()` | 最新のキャッシュ画像。前回と同じ画像も返る |
| `game.observe(timeout=s(1))` | 要求時点より後の画像を最大1秒待つ |
| `game.observe(after=t)` | `captured_at > t` の画像をIOTAの待機上限まで待つ |
| `game.observe(after=t, timeout=ms(200))` | 同条件で最大200ms待つ |
| `game.observe(after=t, timeout=us(0))` | 条件を満たす画像が既にあるか即時判定する |

`timeout` は非負かつ `limits.max_wait` 以下。待機切れは `TimeoutError`。入力は再送しない。指定寸法は正の整数で、縦横比を維持して縮小する。指定しなければ原寸。拡大は行わない。

```python
pressed = game.press("A")
frame = game.observe(after=pressed.released_at, timeout=s(1))
region = frame.bgr[100:200, 300:500]
next_frame = game.observe(after=frame.captured_at, timeout=s(1))
```

- `bgr` は形状 `(height, width, 3)`、BGR順、行末の余白なし、読み取り専用のNumPy配列。次の観測後も既存の配列とビューは有効。加工には `.copy()` を使う。
- `captured_at` は映像取得時刻。`generation` は接続世代を識別する不透明な文字列。
- `after` は取得時刻だけを比較する。ゲームへの反映や途中の全フレームの取得は保証しない。
- 観測の失敗だけで入力を止めない。`hold()` 内で観測例外を捕捉すれば保持は続く。

## 8. 停止・終了・例外

**全停止は同じ起動の全クライアントに作用する。** `game.stop()` は全予約を取り消し、接続中の機器に全解除を送る。機器の接続は維持する。例外終了時にはSDKも全停止を行う場合がある。共有する場合は他の利用者への影響を考慮すること。HTTP接続を閉じるだけでは押下や予約は消えない。

### 明示的な停止

- 停止要求を送る前に、このGameの保持ハンドルをすべて無効化する。応答消失や割り込みが起きても、スコープ終了時に以前の入力を復活させない。
- 停止成功後は未確定の予約だけを照会し、実際の結果と送信時刻を保持する。残っている末尾の待機は取り消す。履歴消失などで結果を取得できない場合、そのOperationの照会・待機・取消は `RuntimeError` になる。停止が成功しても未通知の失敗は残る（第6節）。
- 停止を確認できなければ自動で繰り返さず、新規入力を `InputReleaseError` で拒否する。同じ起動であれば、影響範囲を確認して明示的に `game.stop()` を成功させることで停止の未確認を解消できる。別の要求の受付が不明な場合や起動が変わった場合には、以下の制約も適用する。

### 通信に失敗したとき

| 分かっていること | SDKの扱い |
|---|---|
| 入力・予約要求の未送信が確定（接続確立前の失敗など）、またはIOTAが受付前に拒否 | その試行だけを理由に全停止や再入力の禁止を行わない。以前の保持や予約は別に扱う。例えば解除要求が届かなければ元の押下が残り得る |
| 入力・予約の送信途中で切断、受付応答を消失、割り込みなどで受付の有無が不明 | 自動再送しない。同じGameからの新規入力を拒否し、終了時に未確認を報告する。停止より後に元の要求が届く可能性があるため、停止成功だけでは再開できない |
| 成功応答の起動IDが欠落、または指定と不一致 | 応答を信用せず、実行状況を未確認とする。対象の起動を確かめられないまま自動復元・取消・停止を続けない |

未送信が確定した通信エラーも `TransportError` として呼び出し元に伝える。エラーを捕捉しても、以前から残っていた未確認の状態は消えない。新しいGameを開いても、遅れて届く要求を遮断する効果はない。

### Gameの終了

- 通常の `with` 終了と明示的な `close()` では、未完了の予約を末尾の待機まで待ち、残る保持を解除する。明示的な `op.cancel()` 後に押下が残り得る場合など、解除未確認のままなら自動全停止せず `InputReleaseError` を送出する。
- 本体から例外が伝播した場合や、完了待ち中に新たな失敗・割り込みが起きた場合は、以下の例外終了処理を行う。例外時の処理もSDKに任せるには `with Game() as game:` を使う。
- 最後にHTTPクライアントを閉じる。閉じたGameは再利用できず、再度の `close()` は何もしない。

### 例外終了時の入力の扱い

起動の不一致や応答の起動IDの異常を検出した場合、または停止自体が未確認の場合は、以下の自動回収を打ち切る。

1. 自分の未確定の予約に要求IDがあれば、待たずに進捗を照会する。入力が中立で未送信命令があれば、その予約だけを取り消し、**取消結果で押下の有無を判定し直す**。
2. 押下が残っていれば、解除予約を先に個別取消せず全停止を一度試みる。復元失敗、受付不明、照会・取消の失敗などで自分の入力が残り得る場合も対象とする。
3. 観測や待機だけの場合、復元済みで末尾の待機だけが残る場合は全停止しない。残る待機はローカルで打ち切る。

スティックの中心は中立、タッチの `(0, 0)` は接触として扱う。IOTA全体の押下状態や予約数だけで停止を判断しない。照会と停止の間にも入力は進むため、同じ起動で他者の予約を巻き込む可能性は残る。

元の例外を優先し、未通知の実行失敗、解除未確認、終了処理中の二次例外は元の例外に注記する。停止成功はIOTAが停止処理を完了したことを示す。未接続でも成功し得るため、実機での解除までは保証できない。

### 例外の一覧

| 状況 | APIの扱い |
|---|---|
| 型の不一致、値域違反・入力競合 | それぞれ `TypeError`、`ValueError` |
| 閉じたGame、無効なHeld、未確定のまま照会不能になったOperation | `RuntimeError` またはその派生型 |
| 観測・操作の待機切れ | `TimeoutError` |
| SDK側の実行エラー | `IotaError` を共通基底とし、通信、機器未接続、ほかの操作の実行中、送信失敗、解除未確認、観測失敗を区別する |
| 同期の押下・状態変更が未完了 | 実際の送信時刻を確定できない場合は例外を送出し、取得できた部分結果を例外に付ける |
| 操作列の終了結果 | 正常完了・取消は `SequenceResult` で区別。失敗は `poll()` で確認でき、`act()` と `wait()` は実行例外を送出する |

SDKの例外は `IotaError` を基底とする。HTTPの問題応答には `.code` と `.status`、入力の実行失敗には `InputExecutionError.result` がある。通信異常や成功応答の起動IDの欠落・不一致は `TransportError`、未接続入力は `InputUnavailableError`、同一Gameの入力競合中は `InputBusyError`、解除未確認は `InputReleaseError`、画像の取得・形式異常は `ObservationError` で区別できる。機器を外部で変更したら `game.status()` でキャッシュを更新する。

## 9. 初期版の対象外と参照先

機器の接続管理、`game.require()`、音声取得、映像・音声ストリーム、画像認識、フレーム単位の時間指定、期限超過ポリシー、マクロ実行ホストは初期の公開APIに含めない。GIGASは入力記法の参考元で、実行時の依存や連携は不要。

- [IOTA クライアント開発ガイド](https://github.com/niart120/Project_Iota/blob/HEAD/docs/client.md)
- [IOTA 入力APIと送信規則](https://github.com/niart120/Project_Iota/blob/HEAD/docs/input.md)
- [IOTA 映像・音声仕様](https://github.com/niart120/Project_Iota/blob/HEAD/docs/media.md)
- [GIGAS Pythonマクロ記法](https://github.com/niart120/Project_Gigas/blob/HEAD/src/gigas/prompts/gigas-macro/references/api.md)
