# IOTA HTTP API 変更仕様案　入力要求の起動世代チェック

> 改修前の検討記録です。[現行仕様](../public-api.md)と[改修後の探索結果](../phase-a-current.md)を参照してください。

対象は Project_Iota の HTTP `/api/v1`。基準は [OpenAPI 1.0.0](https://github.com/niart120/Project_Iota/blob/f82935d7a4888fcbf5cdc74349fbbcce7b2149ed/docs/openapi.json)。互換追加として `info.version: 1.1.0` を提案する。以下の名前と仕様は提案であり、現行版には未実装。

## 1. 目的と変更点

同じポートでIOTAが再起動した場合に、以前の起動を対象とした押下・復元・予約・取消・全停止を、新しい起動に適用しない。クライアントが受け取った入力結果と、その操作を受け付けた起動を対応付けられるようにする。

1. 対象6操作のJSON要求に任意の `instance_id` を追加する。不一致なら **HTTP 409 `instance_mismatch`** で入力への副作用なく拒否する。
2. 対象6操作のHTTP 200のJSON応答に必ず `instance_id` を追加する。値は既存の `POST /status` が返す起動識別子と同じ体系を使う。

要求・応答ともに項目名は `instance_id` とする。要求ではクライアントが指定する操作対象、応答ではIOTAが実際に受け付けた起動を表す。

SDKはこの改修を適用済みのIOTAを前提に設計・実装する。IOTA側には機能フラグや新しいエンドポイントを追加しない。

## 2. 対象操作

以下はすべて `POST /api/v1` 以下のパス。追加項目は要求・応答ともにJSONの最上位に置く。

| パス | 要求型 | 200応答型 | 応答の `instance_id` が指す起動 |
|---|---|---|---|
| `/input/act` | `Sequence` | `Result` | 同期操作列を受け付けた起動 |
| `/input/dispatch` | `Sequence` | `Receipt` | 予約を登録した起動 |
| `/input/poll` | `Poll` | `Result` | 照会対象の予約を登録した起動 |
| `/input/cancel` | `Cancel` | `Result` | 取消対象の予約を登録した起動 |
| `/input/cancel_all` | `InputGuard`（新規） | `Cancelled` | 一括取消を処理した起動 |
| `/input/stop` | `InputGuard`（新規） | `Cancelled` | 全停止を処理した起動 |

`poll` も対象に含め、旧起動への照会と同一起動での履歴消失を区別する。`cancel_all` はSDK未使用だが、全クライアントの予約に作用するため `stop` と同じ条件を適用する。

`/status` の要求・応答は変更しない。機器の接続管理、`/input/status`、映像、音声、MCPのツール契約は今回の対象外。HTTPとMCPで内部型を共有している場合も、MCPの公開スキーマや既存動作を意図せず変更しない。

## 3. 共通契約

### 3.1 起動識別子

- 既存の `Status.instance_id` を使う。IOTAの起動ごとに異なり、同一起動中は不変。機器の再接続では変化しない。
- 要求の `instance_id` は省略可能な空でない文字列（`type: string`、`minLength: 1`）。省略時は従来の無条件動作。明示的な `null`、空文字、文字列以外、重複キーは既存の不正引数処理に従い HTTP 400 `invalid_argument`。
- JSONデコード後の文字列を完全一致で比較する。大小文字変換、前後空白の除去、UUID形式への変換などは行わない。未知の空でない文字列は不一致として扱う。認証・認可や入力の所有権には使わない。
- 条件は要求全体に一度だけ指定する。各 `commands[]`、`patch`、`replace` の中には追加しない。

### 3.2 受付順序と不一致時の保証

1. HTTP共通検査と、機器・履歴に依存しない既存の事前検査を行う。構造や値域が不正なら既存エラーを優先する。
2. 条件指定時は、**その要求を処理するIOTA自身**が自身の起動IDと比較する。照合は要求の受付と同じ起動内で完結させる。
3. 不一致なら直ちに409を返す。機器接続状態、予約枠、対象IDの有無、完了履歴の照会、長時間待機に先立って拒否する。構文上正しい旧IDを渡した `poll` / `cancel` は404に先立って409になる。
4. 一致または省略の場合のみ従来の検査と処理を行う。既存の送信順、時刻、予約上限、取消・停止の効果を変えない。

不一致時はその要求に由来する操作IDの発行・予約登録・機器への送信・押下変更・取消・全解除・操作履歴の追加や更新を行わない。別要求の進行は止めない。通常のHTTPアクセスログや拒否の診断記録は許容する。

起動IDがプロセス内で不変なら、同じプロセスで入力処理に渡す前の照合で足りる。照合後の要求を別の起動へ引き継がない。クライアントが直前に `/status` を呼んだだけでは、両要求の間の再起動を防げない。

### 3.3 応答

- 対応サーバーは条件を省略した要求を含め、対象操作の**全HTTP 200応答**に空でない `instance_id` を返す。要求の指定値をエコーせず、サーバーが実際の値を設定する。
- `Result` の `pending`、`running`、`completed`、`cancelled`、`failed`、完了済み予約に対する再照会・取消でも返す。同じ予約について `dispatch`、`poll`、`cancel` の値は一致する。
- `stop` / `cancel_all` は `cancelled: 0` でも返す。未接続時の `stop` 成功も同様。これにより物理的な解除や個別要求の成功を証明することはできない。
- 不一致は `application/problem+json` の既存 `Problem` 形式を使う。入力を受け付けていないため `Result.status` や `reason` には追加しない。エラー本文への新しいIDの追加は不要。現在のIDは `/status` で改めて取得できる。

```json
{
  "type": "urn:iota:instance_mismatch",
  "title": "IOTAの起動識別子が一致しません",
  "status": 409,
  "code": "instance_mismatch",
  "detail": "指定された起動とは異なるため、要求を受け付けませんでした。",
  "pointer": "/instance_id"
}
```

409が確定するのは**今回の要求が拒否されたこと**だけ。以前の要求が未実行だったことや、以前の起動で押されたボタンが解除されたことは示さない。

## 4. 通信例

以下は説明用の短いIDとQPC時刻。各要求は `Content-Type: application/json` で送る。

### 起動確認

`POST /api/v1/status` の要求は従来どおり `{}`。200応答の関連項目を抜粋する。

```json
{
  "instance_id": "boot-A"
}
```

### 条件付き予約

`POST /api/v1/input/dispatch`。同じ要求形式を `act` でも使える。

```json
{
  "instance_id": "boot-A",
  "start_us": 5000000,
  "commands": [
    {"offset_us": 0, "replace": {"buttons": ["A"]}},
    {"offset_us": 100000, "replace": {}}
  ]
}
```

200応答（`Receipt`）

```json
{
  "instance_id": "boot-A",
  "request_id": "r17",
  "start_us": 5000000
}
```

### 同じ起動に対する照会

`POST /api/v1/input/poll`

```json
{
  "instance_id": "boot-A",
  "request_id": "r17",
  "wait_us": 0
}
```

200応答（`Result`）

```json
{
  "instance_id": "boot-A",
  "request_id": "r17",
  "start_us": 5000000,
  "status": "completed",
  "total": 2,
  "sent": 2,
  "sent_us": [5000010, 5100008],
  "reason": null
}
```

`POST /api/v1/input/cancel` では `wait_us` を送らない。完了済みで履歴内なら上と同じ結果が返る。

```json
{"instance_id": "boot-A", "request_id": "r17"}
```

### 条件付き全停止

`POST /api/v1/input/stop`。同じ本文は `cancel_all` にも使用できる。

```json
{"instance_id": "boot-A"}
```

起動がAなら従来どおり処理する。次は取消対象がなかった場合の200応答例。

```json
{"instance_id": "boot-A", "cancelled": 0}
```

同じポートがすでに起動Bへ切り替わっていれば、§3.3の409を返す。Bの予約と保持状態には触れず、全解除フレームも送らない。

## 5. 互換性とOpenAPIの差分

| 変更先 | 追加・変更内容 |
|---|---|
| `Sequence`、`Poll`、`Cancel` | `properties` に `instance_id` を追加し、`required` は変更しない |
| 新規 `InputGuard` | `type: object`、`additionalProperties: false`、任意の `instance_id` のみ。空オブジェクトも有効。`stop` と `cancel_all` の要求を `Empty` から差し替える |
| `Receipt`、`Result`、`Cancelled` | `properties` と `required` に `instance_id` を追加。HTTP 200応答では常に返す |
| 6操作の `responses["409"]` | `application/problem+json` の `Problem` と不一致例を追加。`act` / `dispatch` は既存の409例と併記し、他の4操作は409を新設 |
| ドキュメント・例 | 入力操作の200応答例を更新。不一致時の無副作用と自動再送禁止をクライアントガイドと入力仕様に追記 |

共有の `Empty` は変更しない。新しい要求型でもJSON本文自体は必須とする。`additionalProperties: false` の既存要求型に `allOf` で後から項目を足すと元の型で拒否されるため、対象オブジェクトの `properties` に直接定義する。入力機器の `capabilities` は機器の物理機能を表すので、このHTTP機能の判定には使わない。

- **旧クライアント → 新IOTA**　条件省略で従来どおり動作する。追加の応答項目はv1の互換性規則に従い読み飛ばす。
- **SDKの動作前提**　SDKは対象操作を呼び出す際に必ず `instance_id` を指定する。IOTA本体の対応バージョン範囲は定めず、初期化時や再起動時にバージョンや機能の対応可否を判定しない。
- **接続中の再起動**　保持開始・予約時の世代を保持し、その操作の復元・照会・取消・自動停止にも同じIDを渡す。最新の `status` のIDで旧操作の条件を書き換えない。409や未知項目エラー時は条件を外した再送、新IDでの自動再試行を行わない。
- **成功応答のID欠落・不一致**　API契約違反として扱う。拒否を推定せず、実行状況は未確認とする。応答を失った場合も同様に自動再送しない。

## 6. 受け入れテスト

入力はmock機器を使う。副作用の検査では、十分先の予約と既存の押下を用意し、検査中に自然な送信が起きないようにする。可能なら状態だけでなく送信フレーム数も比較する。

| ID | 条件・操作 | 期待結果 |
|---|---|---|
| T01 | 初期化、同一起動で再照会、再起動後に再照会 | `/status` の既存契約を維持。同一起動では同じID、再起動で異なるID |
| T02 | 6操作それぞれで条件省略・正しい条件を試す | 従来の効果を維持。すべての200に実際のIDが入る。`stop` と `cancel_all` の `{}` も有効 |
| T03 | 6操作それぞれで空文字・null・数値・重複キーを送る | 400。操作を実行しない。大小文字だけが異なる有効な文字列は409 |
| T04 | 異なるIDで `act` / `dispatch`。押下、`replace: {}`、将来予約を含める | 409。送信0件、新規予約0件。未接続・枠不足でも有効な形式なら世代不一致を優先 |
| T05 | 新起動の有効な予約IDに古い条件を付け `poll` / `cancel`。存在しないIDでも繰り返す | 409。待機せず、既存予約は維持。一致条件で未知IDなら従来の404 |
| T06 | 新起動でB保持と他者予約を作り、旧条件で `stop` / `cancel_all` | 409。B・予約・送信数は不変。予約0件でも旧条件の `stop` で解除を送らない |
| T07 | 同一予約を受付、進捗照会、個別取消、終了後に再照会 | 各応答のIDが一致。`sent_us`・終了理由は既存契約どおり。失敗結果でもIDを返す |
| T08 | 同一起動の未接続時・予約0件で `stop` | 従来の成功条件を維持し、`cancelled: 0` とIDを返す |
| T09 | Aの `status` 取得直後にBへ再起動し、Aを条件に入力・保持復元・自動停止を模した要求を送る | Bではすべて409。Aの状態をBに再現せず、Bの押下・予約も変更しない |
| T10 | 非対象の `/status`、`/input/disconnect` 等に条件を送る。既存のMCPスキーマも比較する | 非対象要求では従来どおり未知項目を拒否。MCP公開契約に意図しない差分がない |

## 7. 保証の境界

今回の対象は**指定した起動以外には入力操作を適用しないこと**と**受け取った結果の起動を識別できること**に限る。同一起動内の機器の切替、複数クライアントの入力所有権、条件を省略した操作への保護、通信断時の物理解除は扱わない。`stop` は一致した起動の全クライアントに作用し続ける。

受付応答消失時の要求特定、クライアント指定の要求キー、重複排除、履歴の永続化、新たな回復APIは追加しない。既存の `request_id` は引き続き不透明な値として扱う。

関連する上流仕様は[入力APIと送信規則](https://github.com/niart120/Project_Iota/blob/f82935d7a4888fcbf5cdc74349fbbcce7b2149ed/docs/input.md#L147-L182)と[クライアント開発ガイドの互換性規則](https://github.com/niart120/Project_Iota/blob/f82935d7a4888fcbf5cdc74349fbbcce7b2149ed/docs/client.md#L366-L389)。
