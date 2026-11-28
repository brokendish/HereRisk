# Location API v0.1（Phase 3-A サービス骨格）

- 作成: 2026-10-25（Claude。Phase 3-A）
- 改訂: 2026-10-25 Phase 3-B — `elevation` を既存の標高APIに接続するProviderを追加（第8.1節）。`mode: "local"` を追加
- 改訂: 2026-10-25 Phase 3-C — `address` を国土交通省「大字・町丁目レベル位置参照情報」に接続するProviderを追加（第8.2節）
- 改訂: 2026-10-25 Phase 3-D — N03 行政区域Polygonで市区町村を判定してから代表点を検索する方式を追加（第8.3節）
- 改訂: 2026-10-25 Phase 3-E — 複数の都道府県の登録（地域ファイル `--address-regions`）を追加（第8.4節）。東京都・神奈川県で確認
- 改訂: 2026-11-02 Phase 4-A — `hazards.flood` を国土数値情報 A31a（想定最大規模）に接続するFloodProviderを追加（第8.5節）。東京都で確認（ローカル検証のみ）
- 状態: **契約案（OWNERレビュー待ち）**。実装はローカルのサービス骨格のみ。公式データの製品利用・一般公開の承認ではない
- 上位: [Design Principles](../architecture/design-principles-v1.0.md)、[共通API契約 v0.1](common-contract-v0.1.md)
- 実装: `src/hererisk/location/`、テスト: `tests/contract/test_location_api.py`

緯度・経度の1地点について、住所・標高・洪水・津波・高潮・土砂災害を1つのJSONで返す。各情報はProviderが独立して取得し、APIはそれを並べるだけである。ハザードの分類を解釈・比較・集約しない。安全・危険を判定しない。

## 1. エンドポイント

`GET /api/v1/location?lat={緯度}&lon={経度}`

## 2. 入力

| パラメータ | 必須 | 規則 |
|---|---|---|
| `lat` | ○ | 緯度。十進数（例 `35.681236`）。−90〜90 |
| `lon` | ○ | 経度。十進数。−180〜180 |

- 軸は名前で指定する（`lat` が緯度、`lon` が経度）。値を入れ替えない・丸めない・範囲に収めない。
- 拒否するもの: パラメータの欠落・重複・未知のパラメータ、空文字、`nan`・`inf`、指数表記、`+` 付き、16進、範囲外、256文字を超える問合せ。
- 小数は15桁まで。
- 入力エラーは **HTTP 422**（`invalid_input`）。
- 他のパスは404、GET以外のメソッドは405（`Allow: GET`）。

## 3. レスポンスの構成（HTTP 200）

```json
{
  "schema_version": "location-v0.1",
  "mode": "mock",
  "location": {"lat": 35.681236, "lon": 139.767125},
  "address":   {"status": "...", "provider": "...", "synthetic": false, "notice": "..."},
  "elevation": {"status": "...", "provider": "...", "synthetic": false, "notice": "..."},
  "hazards": {
    "flood": {...}, "tsunami": {...}, "storm_surge": {...}, "landslide": {...}
  },
  "notice": "公式情報の提示です。HereRiskは安全・危険を判定しません。",
  "evaluated_at": "2026-10-25T10:16:38Z"
}
```

- `mode` は次のいずれか。
  - `mock`: 既定。全Providerが未接続
  - `sample`: 開発用の合成データ
  - `local`: 一部のProviderをローカルのAPIに接続した検証用の構成（Phase 3-B: 標高）
  - `live`: 将来、実データのProviderを接続したとき
- 一部のProviderが失敗しても、レスポンスはHTTP 200のままである。失敗はそのセクションの `error` で表す。

## 4. 状態（各セクションの `status`）

| 状態 | 意味 | ハザードの `results` |
|---|---|---|
| `available` | 使用資格のあるデータから情報を得た | 1件以上の配列 |
| `no_match` | 対象のデータを検索でき、該当する地物がない | `[]`。検索したデータを `searched_sources` に必ず入れる |
| `unknown` | 判定に必要な情報が不足し、結果を確定できない | `null` |
| `not_available` | データ・Providerが未接続、または利用できない | `null`（または省略） |
| `error` | 呼出し・処理に失敗した | `null`（または省略）。`error.code` を持つ |

- **`no_match` は安全を意味しない。** 各セクションの `notice` にその旨を必ず入れる。
- `unknown` と `not_available` を、空の配列だけで表さない。
- Orchestratorは、Providerの応答が上の形でなければ、`error`（`invalid_provider_result`）に置き換える。例えば次の場合である。
  - `available` なのに中身が空
  - `no_match` なのに検索したデータが書かれていない
  - 定義にない状態（`safe` 等）

**共通API契約 §3.1（暫定）との対応**: 本APIは、指示書の5状態を採用した。共通API契約の暫定の状態との対応は次のとおり。

| 本API | 共通API契約 |
|---|---|
| `available` | `success`（該当あり） |
| `no_match` | `success` で非該当 |
| `unknown` | `indeterminate` |
| `not_available` | `no_data`（データ未整備。未接続を含む） |
| `error` | `retrieval_failed` |

共通API契約の状態名は暫定（PROVISIONAL）であるため、統一するかどうかはOWNER判断とする（第9章）。

## 5. セクションごとの内容

**住所（`address`）**

`result` は、`available` のときだけオブジェクト、それ以外は `null`。

| 項目 | 内容 |
|---|---|
| `display_name` | 表示用の住所 |
| `precision` | 精度。`chome`（町丁目）・`block`（街区）・`estimated`（推定）等 |
| `method` | 推定の方式。例 `nearest_representative_point`（最寄りの代表点） |
| `is_confirmed_address` | 正式な住所の確定かどうか。最寄りの代表点による住所は `false` |

ほかに、出典 `source` を持つ。

**標高（`elevation`）**

- `result`: `{"elevation_m": <数値>, "unit": "m"}`。
- 0mや負の値は有効な値である。
- 未取得は `result: null`（または `elevation_m: null`）であり、**0mにしない**。
- `available` で数値がない応答は `error` に置き換える。
- ほかに、出典 `source` を持つ。

**ハザード（`hazards.flood` / `tsunami` / `storm_surge` / `landslide`）**

`results[]` の各要素は、公式の結果1件である。

| 項目 | 内容 |
|---|---|
| `source` | 出典（`source_id`・`organization`・`title`・`data_version`） |
| `feature_ref` | 地物の識別情報 |
| `original_class` | 原典の分類（`code`・`label`） |

- 複数の公式の結果は、すべて別々の要素として返す。共通の危険度への変換、代表値・最大値・最小値の選択はしない。
- 各ハザードの詳細（例: 洪水の区域・unknown・境界接触）は、各ハザードの個別契約に従う（洪水は [Flood API MVP契約](flood-api-mvp-contract-v0.1.md)）。本APIは、その結果を `results` 等に入れて並べるだけである。

## 6. 合成データ（`--sample-data`）

- 画面の確認のためだけに、各状態の例を1つずつ返す。地点に関係なく同じ内容である。
- 有効になるのは、起動時に明示的に `--sample-data` を指定した場合だけである。ループバックでのみ起動できる。
- 合成データには、次の印を付ける。
  - `mode: "sample"`
  - 各セクションの `synthetic: true`
  - `sample_note`
  - `notice` の先頭の「【合成データ】」
  - 名称の「（架空）」「（合成データ）」
- 既定のモードでProviderが `synthetic: true` を返した場合は、`error`（`synthetic_not_allowed`）に置き換える。

## 7. エラー・タイムアウト・プライバシー

- Providerの例外・タイムアウト（全体で2秒）は、そのセクションの `error`（`provider_failed` / `timeout`）になる。ほかのセクションは残る。
- 例外の文字列・ファイルパス・認証情報・スタックトレースは返さない。メッセージは公開用の固定文である。
- 位置を含むリクエストはログに残さない（アクセスログは無効）。
- サーバーはループバックのアドレスでのみ起動できる。
  - 例外（Phase 3-G）: コンテナ内では `--container` を指定した場合だけ、ループバック以外で待ち受ける。ホストへの公開はComposeのポート設定（`127.0.0.1:8001`）で決まる。

## 8. 実データへの接続点

Providerは、`id`（文字列）と `lookup(lat, lon) -> dict`（第4・5章の形の1セクション）を持つオブジェクトである（`hererisk.location.providers.Provider`）。

実データを接続するときは、次のようにする。

1. 対象のProviderを `lookup` を持つクラスとして実装し、第4・5章の形で返す。
2. `default_providers()` の該当する項目（`NotConnected`）を、そのProviderに差し替える。
3. 実データを使う構成では `mode` を `live` にする。

各Providerの将来の接続先:

| Provider | 将来の接続先 | 注意 |
|---|---|---|
| `address` | 国土交通省「位置参照情報」 | 最寄りの代表点は `is_confirmed_address: false`、`precision`・`method` を必ず入れる |
| `elevation` | 公開済みの標高API（Phase 1。`hererisk.elevation`）または同等の公開データの読取り | 公開済みのRegistryだけを読む（共通API契約 §5） |
| `flood` | Flood API MVP契約の検索 | 区域・unknown・境界接触の扱いは個別契約に従う |
| `tsunami` | [Tsunami API MVP契約 v0.1（案）](tsunami-api-mvp-contract-v0.1.md)（Phase 4-M、Phase 4-N.5 から共通基盤経由。`--tsunami-index-refs`・`--admin-index` を明示したときだけ。ローカル検証のみ） | 利用条件は `review_required`。一般公開・本番接続は未承認 |
| `storm_surge` / `landslide` | 各ハザードの個別契約（未作成） | 個別契約・利用条件・認可が先に必要 |

Phase 2-Cで残ったBlocking（利用条件、認可、派生形状、精度プロファイル等）は、実データProviderの接続の前提として維持する。

全国対応（Phase 4-N.1、設計のみ）: 現在地の行政区域の判定・検索ソースの選択・地域別の索引の読込みを、Providerから分ける設計案がある（[設計](../architecture/nationwide-location-index-design-v0.1.md)、[内部契約案](location-resolver-contract-v0.1.md)）。本書の応答の形は変えない。

### 8.1 ElevationProvider（Phase 3-B）

`hererisk.location.elevation_provider.ElevationProvider` は、既存の標高APIの `POST /api/v1/elevation`（[標高API契約](elevation-contract-v0.1.md)）を呼び出す。

**接続の条件**

- 有効になるのは、起動時に `--elevation-api http://127.0.0.1:<port>` を指定した場合だけである。既定は未接続のまま。
- 接続先は `127.0.0.1` だけに限る。`localhost`・他のアドレス・https・パス付きのURLは拒否する。
  - 例外（Phase 3-G）: `--container` を指定した場合だけ、Composeのサービス名 `http://elevation-api:<port>` も許可する。
- Bearer Tokenは、リポジトリの外にある0600のファイル（`--elevation-token-file`）から、起動時に1回だけ読む。
  - Tokenはログ・エラー・応答に出さない。
  - 権限が緩いファイルは拒否する。
- タイムアウトは1.5秒。応答は64KiBまで読む。

**状態の変換**

| 標高APIの `status` | Location APIの `status` | 補足 |
|---|---|---|
| `success` | `available` | `result.elevation_m` をそのまま返す。0m・負の値も有効な値 |
| `no_data` | `not_available` | `reason` に標高APIのエラーコードを入れる（`no_coverage`: 対象のデータの範囲外、`elevation_nodata`: NoData画素）。`no_match` にはしない |
| `indeterminate` | `unknown` | `reason` に標高APIのエラーコードを入れる（例 `dataset_integrity_error`） |
| `retrieval_failed` | `error` | `upstream_retrieval_failed` |
| `invalid_request`（認証の不一致等） | `error` | `upstream_rejected` |
| 接続できない / タイムアウト | `error` | `upstream_unreachable` / `timeout` |

次の応答は `error`（`invalid_provider_result`）にする。標高の値は作らない。

- 未知のstatus
- 壊れたJSON
- 数値でない、または欠けている標高の値
- 要求した地点と異なる `location`
- 出典の情報が不足している
- `no_data` なのに値が入っている

**出典（`source`）への写像**

標高APIが公開する `dataset` の項目だけを写す。標高APIにない項目（`title` 等）は作らない。

| `source` の項目 | 標高APIの `dataset` |
|---|---|
| `source_id` | `id` |
| `organization` | `source.provider` |
| `data_version` | `publication_version` |
| `published_at` | `published_at` |
| `attribution.text` / `license` / `url` | `attribution.text` / `license` / `url` |
| `page_url` | `source.page_url`（値がある場合のみ） |
| `data_reference_date` | `data_reference_date`（値がある場合のみ） |

**Fixtureのデータ**

- Fixtureの値は実際の標高ではない。
- 起動時に `--elevation-fixture` を指定した場合だけ、`synthetic: true`（`notice` の先頭に「【合成データ】」）として返す。
- 指定しないままFixtureのデータ（`source_id` が `fixture` で始まる）が返った場合は、`error`（`synthetic_not_allowed`）にする。

### 8.2 MlitAddressProvider（Phase 3-C）

`hererisk.location.address_provider.MlitAddressProvider` は、国土交通省「大字・町丁目レベル位置参照情報」の都道府県単位のファイルを使う。

**データと読込み**

- 入力は、公式のZIP、またはその中のCSVである（Shift-JIS、10列）。起動時に `--address-isj <パス>` で指定し、起動時に1回だけ読む。実行ごとにダウンロードしない。
- データはGitの管理外に置く。
- 次の場合は起動しない（終了コード3）。エラーを架空の住所に変えない。
  - ファイルがない
  - 文字コードがShift-JISでない
  - 見出しが違う
  - 列数・緯度経度・名称・区分コードが不正な行が1行でもある
- 読込みは約0.3秒、検索は1回あたり約0.06ミリ秒（東京都5,390点、Mac）。単純な走査で足りるため、検索索引は導入していない（緯度の順に並べ、外側へ走査して打ち切るだけ）。

**検索と結果**

- 入力地点から最も近い代表点を、Haversineの距離（地球半径6,371,008.8m）で探す。
- 結果の項目は次のとおり。

| 項目 | 内容 |
|---|---|
| `display_name` | 「都道府県名＋市区町村名＋大字町丁目名＋付近」 |
| `prefecture`・`municipality`・`area`・`area_code` | 住所の各要素とコード |
| `precision` | CSVの「大字・字・丁目区分コード」による。`3` → `chome`、`1` → `oaza`、`2` → `aza`、`0` → `oaza_or_common_name` |
| `method` | `nearest_representative_point` |
| `is_confirmed_address` | 常に `false` |
| `distance_m` | 代表点までの距離 |
| `max_distance_m` | その代表点に適用した許容距離 |

- `notice` は「最寄りの代表点による推定です。正式な住所の確定ではありません。」である。
- **代表点の検索は、その町丁目・都道府県の区域への所属の判定ではない。**

**許容距離（MVPの値）**

- 代表点ごとに `max(500m, その代表点から最も近い別の代表点までの距離)` を許容距離とする。上限は10kmとする。
- 許容距離を超えたら、`status: "not_available"`、`reason: "out_of_coverage"` を返し、住所を返さない。
- 東京都のデータでの根拠
  - 代表点の間隔は、中央値332m、95パーセンタイル598m、99パーセンタイル1,766mである。山間部・島しょ部の大字は数kmの間隔になる。
  - 固定の距離では、都市部で隣県の地点を受け入れるか、山間部の地点を落とすかのどちらかになる。
  - 2025年版のデータで、東京都の周辺の無作為な4,000地点を評価した（行政区域のポリゴンは評価だけに使用。製品では使っていない）。

| 規則 | 都内の地点で住所を返さない割合 | 都外の地点に都内の住所を返す割合 |
|---|---:|---:|
| 固定1,000m | 19.1% | 3.9% |
| 固定2,000m | 7.4% | 9.5% |
| **代表点の間隔×1.0（最小500m、最大10km）** | **7.9%** | **3.1%** |
| 代表点の間隔×1.5（最小500m、最大10km） | 2.7% | 7.9% |

- 誤った他県の住所よりも「住所なし」の方が安全なため、都外への誤りが最も少ない規則を採った。
- 実測の例は次のとおり。
  - 川崎駅・和光市駅・松戸駅・東京湾の中央・大阪・ソウル: 住所を返さない
  - 東京駅: 丸の内一丁目（37m）
  - 奥多摩駅: 白丸（1,634m）
  - 八丈島空港: 三根（1,656m）
- **距離の制限は、行政区域の厳密な判定の代わりではない。** 都県境のすぐ外側（例: 多摩川の対岸の数百m）では、都内の住所を返すことがある。
- 境界の付近では、東京都のデータだけを接続していても、他県の地点に東京都の住所を返さないことを保証できない。

**出典（`source`）と利用条件**

- `organization`: 国土交通省
- `title`: 大字・町丁目レベル位置参照情報
- `data_version`: 年（例 `2025`）
- `edition`: 版数（例 `19.0b`）
- `page_url`: ダウンロードサービスのURL
- `attribution.text`: 「位置参照情報 国土交通省（2025年、13_2025.csv）」

出典の表記は、利用約款の要求に合わせて「位置参照情報 国土交通省」とし、整備年とファイル名を併記した。

利用約款（ダウンロード時に表示・同意。2026-10-25に確認）の要点:

- 無償で利用できる。
- 転載・引用の際は「位置参照情報 国土交通省」のように出典を明記し、整備年・ファイル名・加工者をできる限り併記する。
- 公共測量等の高度な精度が要求される測量・各種証明には使えない。
- 地名は国内の標準的な地名を指定するものではない。
- 利用による損害について国は責任を負わない。

一般公開の可否は、別途OWNERが判断する。

### 8.3 N03行政区域Polygonによる市区町村判定（Phase 3-D）

起動時に `--address-isj` と一緒に `--address-n03 <N03のZIP>` を指定すると、住所の推定は次の順になる。

1. 国土数値情報 N03（行政区域データ）のPolygonで、地点が属する市区町村を判定する（shapely／GEOSを利用。`pip install -e '.[address]'`）。
2. 位置参照情報の代表点を、その市区町村のコードに限定して、最寄りを探す。

**データ**

- N03 2026年版（令和8年1月1日時点）東京都、`N03-20260101_13_GML.zip`（Phase 2-C.3で取得済み、SHA-256 `94f10b26…`）のGeoJSON。座標系はJGD2011（EPSG:6668）の経度・緯度である。
- 6,904地物、63の行政区域コード。すべてMultiPolygonで、穴のある部分は3つ。
- 市区町村の結合は、行政区域コードで行う。名称の一致には頼らない。
  - N03の `N03_007` と、位置参照情報の「市区町村コード」は、同じ5桁の全国地方公共団体コードである。
  - 位置参照情報の62コードは、すべてN03にあった。名称も「`N03_003`＋`N03_004`」と一致した（例 `13308` 西多摩郡奥多摩町）。
- N03にだけある `13000`（所属未定地）は、都道府県までの結果にする。
- 同じ市区町村の地物（島・飛び地）は、起動時に1つにまとめる。地物どうしの継ぎ目は境界として扱わない。
- 読込みは約1秒、検索は1回あたり約0.02ミリ秒（Mac）。

**判定と応答**

境界の許容幅は10m（MVPの値）である。この値は、データ上の境界の位置の精度を考えたものである。

| 判定 | 条件 | 応答 |
|---|---|---|
| 市区町村が確定 | 1つの市区町村の内側で、その境界から10mより離れている | 下の2行のどちらか |
| ― 町丁目も推定 | その市区町村の代表点が許容距離（第8.2節）以内にある | `available`、`precision` は区分コードによる（`chome` 等）、`method: "municipality_polygon_and_nearest_point"` |
| ― 市区町村まで | その市区町村の代表点が許容距離以内にない | `available`、`precision: "municipality"`、`area: null`、`area_reason: "no_representative_point_within_limit"`、`method: "municipality_polygon"`、`display_name` は「東京都狛江市」の形 |
| 所属未定地 | `13000` の内側 | `available`、`precision: "prefecture"`、`municipality: null` |
| 境界の付近 | どれかの市区町村の境界から10m以内（内側・外側とも） | `unknown`、`reason: "municipality_boundary_ambiguous"`、`candidates` に候補の市区町村（コード・名称）を列挙し、1つに決めない |
| 区域外 | 読み込んだPolygonから10mより遠い | `not_available`、`reason: "out_of_coverage"` |

- **都県境**: 隣の県のPolygonは読み込んでいない。そのため、都県境の内側10m以内も「境界の付近」とする。
- **フォールバックしない**: 区域外・境界の付近で、距離だけの検索（第8.2節）に切り替えて住所を返すことはしない。
- 穴の内側は、その市区町村の区域外として扱う。
- 出典の `boundary_source` に、N03の出典を「「国土数値情報（行政区域データ）」（国土交通省）（ファイル名）を加工して作成」の形で入れる（国土数値情報の利用規約は、出典と加工の旨の記載を求める）。
- **N03による判定は行政区域のデータ上の判定であり、法的な境界の確定ではない。**

**改善の確認（2025年版の位置参照情報・N03 2026、東京都の周辺の無作為な4,000地点）**

| 項目 | 距離だけ（第8.2節） | Polygonで判定（本節） |
|---|---:|---:|
| 都外の地点に都内の住所を返した | 84 | **0** |
| 都内の地点で、別の市区町村の住所を返した | 35 | **0** |
| 都内の地点で、何も返さなかった | 97 | 0（市区町村までの結果を返す） |
| 境界の付近（`unknown`） | ― | 12 |

**N03の利用条件**

- 国土数値情報の利用規約では、複製・加工・商用利用ができ、出典と加工の旨の記載が必要である。
- ただし、ZIPの中のメタデータに「測量法に基づく国土地理院長承認（複製）」「本製品を複製する場合には、国土地理院の長の承認を得なければならない」との記載がある。
- この扱いは未確認である（取得元台帳 `ksj-n03-2026-13` は `review_required`）。
- そのため、本機能はローカルでの検証に限る。一般公開の前にOWNERの判断が必要である（既存のBlockingを継続する）。

### 8.4 複数都道府県の登録（Phase 3-E）

**地域ファイル**

都道府県ごとのデータを、リポジトリの外に置くJSONファイルに登録し、`--address-regions <ファイル>` で指定する。

```json
{"regions": [
  {"prefecture_code": "13", "address_isj": "isj/13000-19.0b.zip", "address_n03": "n03/N03-20260101_13_GML.zip"},
  {"prefecture_code": "14", "address_isj": "isj/14000-19.0b.zip", "address_n03": "n03/N03-20260101_14_GML.zip"}
]}
```

- 各地域は、`prefecture_code`（JISの2桁、01〜47）、`address_isj`（位置参照情報）、`address_n03`（N03）の3つのキーだけを持つ。
- 相対パスは、地域ファイルの場所を基準にする。`~` は展開する。
- 既存の Configuration Manager は、リポジトリで管理する定義（許可リストとSchema）を読む仕組みである。利用者ごとのローカルのパスを書くファイルには使わない。重複キーを拒否する厳密なJSONの読込み（`parse_strict_json`）だけを再利用した。
- 起動時に次を確認し、1つでも不一致があれば起動しない（終了コード3）。架空の住所は返さない。
  - 同じ都道府県コードの重複
  - 位置参照情報のファイル名（`<コード>_<年>.csv`）と全行の都道府県コード・市区町村コードの先頭2桁が、登録したコードと一致すること
  - N03のファイル名（`N03-<日付>_<コード>.geojson`）と全地物の `N03_007` の先頭2桁が、登録したコードと一致すること
  - 位置参照情報とN03で、登録した都道府県の集合が同じであること
- 処理のコードに、都道府県コードや地域の数は固定していない。**3県目以降は、データを取得して地域ファイルに1件追加するだけで動く。**

**判定**

- 登録した全都道府県のN03のPolygonを、1つの検索対象としてまとめる。地点が属する都道府県・市区町村は、Polygonで決める。距離で先に推測しない。
- 市区町村は行政区域コードごとにまとめる。異なるコードのPolygonは結合しない。
- 境界の10mの規則（第8.3節）は、都県境にもそのまま適用する。両側のPolygonがあるため、候補には両方の都道府県の市区町村が並ぶ。
- 代表点は、決まった市区町村のコードの点だけから探す。そのため、別の都道府県・市区町村の代表点は採用しない。
- 登録していない都道府県の地点は、`not_available`（`out_of_coverage`）になる。
- 結果は、登録の順序によらない（テストで確認）。

**出典**

- 結果が1つの都道府県に基づくときは、その都道府県のファイルの出典を `source`・`boundary_source` に入れる。
- 境界の付近で複数の都道府県にまたがるとき、または区域外のときは、関係する全部の出典を `sources`・`boundary_sources`（配列）に入れる。
- URLとトップレベルのJSONの構造は変えていない。

**政令指定都市の区**

- N03の市区町村名は「`N03_003`（郡・政令市名）＋`N03_004`（市区町村名）＋`N03_005`（政令市の区名）」で組み立てる（例 `14131` 川崎市川崎区、`14103` 横浜市西区）。
- 神奈川県の58コードは、位置参照情報の市区町村コード・名称とすべて一致した。

**神奈川県のデータ（2026-10-25に取得。Gitの管理外）**

| データ | ファイル | SHA-256 | 版 |
|---|---|---|---|
| 大字・町丁目レベル位置参照情報 | `14000-19.0b.zip`（`14_2025.csv`、4,927行） | `d4678c555db60696a26c0d92e8382640d6a45361201c2ce6c6fdf8ddf472fe7f` | 2025年（令和7年）、19.0b |
| 国土数値情報 N03（行政区域） | `N03-20260101_14_GML.zip`（GeoJSON 1,247地物、58コード） | `27ab5aa2982fc6fe81e9c0b08ca75d18177e8228527b2e602ce803e681e7e561` | 2026年1月1日時点、製品仕様書4.1版 |

- 利用条件は東京都と同じである（位置参照情報: 第8.2節、N03: 第8.3節）。
- 神奈川県のN03のメタデータにも、同じ「測量法に基づく国土地理院長承認（複製）R 7JHf 351」の記載がある。そのため、ローカルでの検証に限る。

### 8.4.1 住所の市区町村の判定の共通化（Phase 4-N.7）

`--address-regions` では、市区町村の判定を共通の Location Resolver（N03 の管理索引、洪水・津波と共有）で行う（`hererisk.location.address_n03.ResolverMunicipalities`）。起動に `--admin-index`（同じ地域ファイルから `python -m hererisk.location.admin_index build`）が要る。規則（10m・`ambiguous`・所属未定地）と住所セクションの形は変わらない（実データ 65,905地点で旧方式と完全一致）。N03 の多角形をメモリに載せないため、住所 Provider の常駐は約174MB → 57MB。Location Resolver が判定できない地点（`busy`・資源の上限）は、推定の住所を返さず住所セクションを `error`（`provider_failed`）にする（8並列の計測で 8,000件中28件。旧方式は全要求を1つの鍵で直列化し、失敗しなかった）。単一ファイルの `--address-isj` / `--address-n03`（Phase 3-D）は従来どおり N03 の多角形を使う。

### 8.5 FloodProvider（Phase 4-A）

`hererisk.location.flood_provider.FloodProvider` は、地域ファイルの `flood_sources` に登録した公式の洪水浸水想定区域を、ソースごとに独立して検索する。意味の正本は [Flood提示契約（案）](../architecture/flood-official-data-presentation-contract-v0.1.md) 第6〜8章、形は [Flood API MVP契約（案）](flood-api-mvp-contract-v0.1.md) 第5章に従う。**どちらも未承認の契約案であり、本節はそれを正式採用したものではない。**

**データと前処理**

- 原典ZIPを `python -m hererisk.flood build` で読み、検索用の索引（SQLite、Gitの外）を作る。起動時に、索引の作成元の登録・ZIP・N03のSHA-256が現在のものと一致しなければ起動しない（終了コード3）。
- A31aの形式の確認は `hererisk.flood.a31a` だけが行う。想定はZIP内のフォルダで選ぶ（ZIP名の `_10`／`_20` は河川の種別）。メンバー名のカテゴリ・配布単位・年、`FeatureCollection` の名前・座標系（EPSG:6668）、属性が `A31a_201`〜`A31a_205` の5つだけであること、浸水ランクコードが製品仕様書（メタデータに記載の第4.3版）の表にあること、`A31a_203` が登録の河川管理者と一致することを確認し、1つでも外れたら索引を作らない。
- 浸水ランクの型（整数・文字列）は原典のまま `source_value_type` に残す。2025年版の想定最大規模では、東京都の2つのZIPの全地物と、関東地方整備局のZIPの索引に保持した全地物（126,442）が整数だった（調査記録の「東京都は文字列」とは異なる。関東地方整備局の保持しなかった地物の型は記録していない）。
- 構成Polygonごとに、GEOSで有効なもの（Feature全体の無効原因に関与しないもの）を判定に使う。無効なもの（`invalid_geometry`）、有効でもFeature全体の無効原因に関与するもの（`feature_invalid_component`。構成どうしの内部の重なり・辺の共有）は判定保留とする。関与の特定ができないFeatureがあれば索引を作らない。修復・派生形状は使わない。
- 対象地域（`service_region` の都道府県のN03）から約45m以内の構成を持つFeatureを、全構成のまま保持する。判定保留の構成は外接矩形で選ぶ。

**検索と状態**

| 状況 | `status` | 補足 |
|---|---|---|
| 地点がどのソースの対象地域からも10mより遠い | `not_available` | `reason: "outside_service_region"` |
| どれかのソースに該当区域がある | `available` | `results` に全ソースの全区域（同じソースの複数区域も別々）。各ソースの `unknowns`・`boundary_contacts` も `sources[]` に残す |
| 区域なし。判定保留の範囲（L1）・区域の境界上・対象地域の境界から10m以内のいずれか | `unknown` | `reasons` に `pending_geometry_zone`・`zone_boundary_contact`・`service_region_boundary` |
| 対象地域の内部で、全ソースに区域・判定保留・境界接触がない | `no_match` | `searched_sources` に全ソース。`scope_notice` で「浸水しないことを意味しない」と示す |
| 該当件数の合計が500を超える | `error` | `flood_response_limit_exceeded`。部分結果を返さない |

- 穴の内側は区域外、穴の縁は境界上（`boundary_contacts`）である。
- 各ソースは `source_id`（登録の値）・提供組織・想定・版・出典（「国土数値情報（洪水浸水想定区域データ）」（国土交通省）を加工して作成）・`data_use`（台帳の利用条件と公開承認）を持つ。
- 区域の `zone_ref`・`product_ref` は、Catalog / Identity契約の案と同じ作り方のハッシュだが、別の接頭辞（`loc-zn-`・`loc-prd-`）とし、`identifiers: "provisional_local"` と明示する。案の正式採用ではない。原典への追跡は `python -m hererisk.flood trace`（内部用）で行い、応答にはファイル名・メンバー名を出さない。
- 応答の `limitations` に、契約との差を出す: `single_geometry_validator`（妥当性の検査がGEOSの1つだけ）、`coordinates_as_float`（座標を整数に変換していない）、`no_integrated_validate_record`（統合の検証記録がない）。そのため `candidate_completeness` は常に `not_guaranteed`。

**東京都での確認（2026-11-02、2025年版、Mac）**

| ソース | 成果品 | 地物（全体） | 保持 | 判定保留の構成（保持分） |
|---|---:|---:|---:|---:|
| 東京都（13_10・13_20） | 15 | 261,312 | 261,312 | 1,943 |
| 関東地方整備局（83_10） | 48 | 2,438,935 | 126,442 | 3,127 |

- 索引の作成は約2分、Location APIの起動は数秒、検索は1回あたり中央値0.01ms・最大約40ms。メモリは約550MB。
- 東京駅: 東京都の隅田川の成果品のランク1が `zones`。関東地方整備局の荒川の4つの構成（GEOS: Ring Self-intersection）が `unknowns`。
- 関東地方整備局の荒川などに、外接矩形が数十kmの無効形状がある。そのため、東京都東部の多くの地点が `unknown` になる。東京都の無作為な3,000地点の内訳は、`available` 468、`unknown` 1,016、`no_match` 1,516だった。派生形状による解消は、契約上BLOCKED（Normalize契約 ON-15・ON-16）である。
- A31aの利用条件は取得元台帳で `review_required`（承認記録なし）である。ローカルでの検証に限り、一般公開の承認として扱わない。

**Phase 4-N.6（共通基盤への移行）**: 起動は `--flood-index-refs <refs.json> --admin-index <admin.sqlite>`（`python -m hererisk.flood build-v2 --refs-out`）。応答の形と意味は変わらない。v0.1 索引（`--flood-index`）は診断（Shadow・診断 API）の派生元の照合にだけ使う。洪水の常駐メモリは約442MB → 47MB（Provider 単体の起動後）。資源の暫定値と検証は [Flood API MVP 契約 14章](flood-api-mvp-contract-v0.1.md)。

### 8.6 洪水診断のShadow統合（Phase 4-E、診断専用）

`--flood-settings`（`diagnosis.shadow_enabled: true`）と `--flood-diag-index` を指定すると、`hererisk.location.flood_shadow.ShadowFloodProvider` がFloodProviderを包む。診断索引は `python -m hererisk.flood diag build` で作る。

**正式な応答は変えない**

- FloodProviderの洪水セクションを、同じオブジェクトのまま返す。`status`・`results`・`sources`・`zones`・`unknowns`・`boundary_contacts`・`summary`・`reasons`・`limitations` は変えない。診断の結果で `unknown` を `available` や `no_match` に変えることもない。
- Shadowが無効なときは、処理も応答も従来と同じで、診断用のパスも従来どおり404になる。

**診断の対象と実行**

- 診断の対象は、FloodProviderが返したソースごとの `unknowns` だけ。診断索引から構成を追加で拾わない。
- 受け渡しは、上限64件のキューで診断用スレッド1本へ渡す。キューが満杯のときは診断を省略して数え、応答は待たせない。
- 診断1件の上限は1秒（SQLiteの進行ハンドラで中断し、`timeout` として数える）。

**分類**（`hererisk.flood.adoption`、`flood-diagnosis-adoption-v1`）

構成ごとに、`candidate`・`undetermined`・`rejected` のいずれかと理由コードを付ける。`candidate` は「定義した条件を満たす診断上の候補」であり、正式な区域への昇格でも浸水深でもない。

| 分類 | 理由コード |
|---|---|
| `rejected` | `diag_index_not_complete`・`diag_index_identity_mismatch`・`zone_ref_not_in_provider_unknowns`・`zone_ref_not_in_diag_index`・`outside_service_region` |
| `undetermined` | `service_region_boundary`・`feature_level_invalidity_not_analyzed`・`on_boundary`・`defect_within_decision_radius`・`no_local_boundary`・`ambiguous_nearest`・`orientation_unknown`・`defect_location_unknown`・`local_far_disagree`・`even_odd_winding_disagree`・`defect_within_max_radius` |
| `candidate` | `all_conditions_met`: 局所の読み（最寄りの輪郭のどちら側か）、穴を含む全輪郭の回転数、偶奇規則が一致し、地点が輪郭上でなく、最大半径内に問題箇所がない |

- `make_valid` との一致は、オフラインの検証（`shadow-verify`）でだけ評価する。
- `exterior_only` は穴を無視するので、正解の参照に使わない。
- 方式の一致は候補の必要条件であって、正式採用の十分条件ではない。
- `on_boundary` は形状上の境界接触であり、GPSの測位誤差とは別の概念である。測位誤差による補正はしない。

**記録とプライバシー**

- 位置は保持も記録もしない。保持するのは、分類・理由・判定に到達した半径・所要時間・エラーの件数だけ。
- 件数は `GET /api/v1/diagnostics/flood-shadow`（クエリなし。Shadowが有効なときだけ存在する）で返す。`state` は `active`、または実行時の失敗があれば `error`。
- 地点ごとの記録は、自動生成した検証用の地点についてだけ `python -m hererisk.flood shadow-verify` が保存する。

**異常時**

- 起動時に次のいずれかなら、起動しない（終了コード3）。
  - 診断索引がない・読めない
  - `status` が `complete` でない
  - 形式または方式の版が違う
  - 別のflood索引から作られている
- Shadowが有効なのに診断索引の指定がない場合、および診断索引の指定があるのにShadowが無効の場合は、終了コード2。
- 実行中の失敗は、件数と例外の種類だけを記録して `state: "error"` にする。正式な応答には影響しない。

将来、診断結果を正式な応答で利用者に提示する場合の契約案は [洪水診断の提示契約（Stage 3案）](flood-diagnosis-stage3-draft.md) にある。本APIには追加していない（参考情報を別のエンドポイントで取得する方法は8.7節）。理由コードの日本語の説明は [Polygon判定理由カタログ v0.2](polygon-reason-catalog-v0.2.md)（Phase 4-F）で一元管理し、応答の `reasons`・`reason`・`unknowns[].reason` のコードもそこで説明する。応答そのものには文言を追加していない。

### 8.7 洪水の参考解析API（Phase 4-G、初期値は無効）

`diagnosis.api_enabled: true` と `--flood-diag-index` を指定したときだけ、`GET /api/v1/diagnostics/flood?lat=&lon=` が使える。1地点について、正式な洪水判定（`official_assessment`、本APIの `hazards.flood` と同じセクション）と、HereRiskの参考解析（`diagnostic`）を並べて返す。契約は [洪水の参考解析API v0.1](flood-diagnostic-api-v0.1.md)。

- `GET /api/v1/location` の応答は、有効・無効で変わらない（同じFlood Providerの答えをそのまま使う）。
- Shadow（8.6節）とは別のスイッチ。Shadowの件数に本APIのリクエストは含まれない。
- 入力の規則は第2章と同じ。無効のときは404。

## 9. 未決定事項（OWNER判断）

1. 状態名を、共通API契約の暫定の名前（第4章の対応表）に統一するか、本APIの5状態を共通契約へ反映するか。
2. 入力エラーのHTTPステータス（本APIは422。標高APIは400）の統一。
3. 認証（標高APIのBearer Token方式）を本APIにも適用する時期。
