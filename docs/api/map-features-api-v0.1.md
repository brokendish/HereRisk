# 区域表示API v0.1（Phase MAP-1B）

- 状態: **`features` はローカル検証用に実装済み（OWNER判定: 条件付きPASS、2026-12-20）。`datasets` もローカル検証用に実装済み（OWNER判定: PASS、2026-12-20）。** 外部公開・実データの提供は承認されていない。フィールド名はPROVISIONAL
- 実装: `src/hererisk/map/`、テスト: `tests/contract/test_map_features.py`
- 作成: 2026-12-20（Claude）。設計と根拠: [共通Polygon区域表示 基本設計](../architecture/map-polygon-display-design-v0.1.md)
- 地図に公式の区域を描くためのAPI。**地点の判定ではない。** 判定は [Location API](location-api-v0.1.md) だけが行う

## 1. エンドポイント

| | 用途 | 段階 |
|---|---|---|
| `GET /api/v1/map/features` | 1つのデータセットの、表示範囲内の区域 | MAP-1B（実装済み） |
| `GET /api/v1/map/datasets` | 表示範囲に関係するデータセットの一覧と利用状態、登録のない地域 | MAP-1D（実装済み） |

## 2. `GET /api/v1/map/features`

```
/api/v1/map/features?dataset=local-a31a-2025-13&bbox=139.7616,35.6784,139.7724,35.6836&zoom=16
```

| 引数 | 規則 |
|---|---|
| `dataset` | 必須・1つ。登録済みの識別子。現在は登録の `source_id` と同じ値 |
| `bbox` | 必須。`西,南,東,北`（経度・緯度の順、GeoJSONと同じ）。十進数、西＜東、南＜北。小数は15桁まで |
| `zoom` | 必須。整数14〜18。Leafletのズーム。サーバが簡略化の許容誤差（0.5画素）を決める |

- 3つの引数を1回ずつ。不足・重複・未知の引数は拒否する。値の丸め・入れ替え・補正をしない。
- 範囲は、そのズームで縦横それぞれ2,048画素相当まで。日付変更線をまたぐ範囲は受け付けない。
- ハザード名は受け付けない。ハザードからデータセットを選ぶのは `datasets` の責務。
- 座標系は原典のJGD2011（EPSG:6668）のまま。背景の地理院タイルと重ねる用途では変換しない。応答の `dataset.source_crs` に書き、GeoJSONの `crs` メンバーは使わない。

### 2.1 正常応答（200）

```json
{
  "type": "FeatureCollection",
  "schema_version": "map-features-v0.1",
  "status": "available",
  "dataset": {
    "dataset_id": "local-a31a-2025-13",
    "source_id": "local-a31a-2025-13",
    "hazard": "flood",
    "category": "flood_inundation",
    "category_label": "洪水浸水想定区域",
    "organization": "東京都",
    "title": "洪水浸水想定区域（想定最大規模）東京都管理河川",
    "scenario": "maximum",
    "scenario_label": "想定最大規模",
    "data_version": "2025",
    "source_format": "ksj-a31a-geojson",
    "source_crs": "EPSG:6668",
    "attribution": {"text": "「国土数値情報（洪水浸水想定区域データ）」（国土交通省）を加工して作成"},
    "publish_state": "local_verification_only",
    "generation": "20261220T020004Z-3ee88915",
    "classification": {
      "attribute": "A31a_205",
      "scheme_id": "ksj-a31a-water-depth-rank",
      "scheme_version": "KS-PS-A31a-4.3",
      "bounds_inclusion": "unspecified",
      "classes": [{"code": "1", "label": "0～0.5m未満", "lower_m": 0.0, "upper_m": 0.5}]
    }
  },
  "view": {"bbox": [139.7616, 35.6784, 139.7724, 35.6836], "zoom": 16},
  "coverage": {"view": "inside", "service_prefectures": ["13"], "other_prefectures_in_view": [], "index_scope": "service_region", "assessed_extent": "unknown"},
  "notice": "地図表示用に切り取り・簡略化した区域です。地点の判定には使えません。区域が表示されないことは、安全を意味しません。",
  "data_use_notice": "公式データの利用条件は確認中です。ローカルでの検証に限ります（一般公開の承認はありません）。",
  "counts": {"features": 132, "areas": 127, "pending": 5, "pending_without_outline": 0},
  "geometry_processing": {"purpose": "display_only", "clipped_to_view": true, "simplify_tolerance_px": 0.5, "coordinate_decimals": 6, "vertices_in_view": 6788, "vertices_returned": 2295, "areas_below_one_pixel": 0, "areas_kept_unsimplified": 0, "area_change_ratio": 9e-06},
  "features": [
    {
      "type": "Feature",
      "id": "loc-zn-8e034bbf418c62eee02d",
      "geometry": {"type": "Polygon", "coordinates": [[[139.763754, 35.6784], [139.763879, 35.6784], [139.763879, 35.6785], [139.763754, 35.6785], [139.763754, 35.6784]]]},
      "properties": {
        "feature_id": "loc-zn-8e034bbf418c62eee02d",
        "dataset_id": "local-a31a-2025-13",
        "source_id": "local-a31a-2025-13",
        "geometry_state": "valid",
        "display": "area",
        "source_attributes": {"A31a_201": "8303040011", "A31a_202": "隅田川", "A31a_203": "13", "A31a_204": "東京都", "A31a_205": 1}
      }
    }
  ]
}
```

ローカル検証の実際の応答から、`classes` は6件中1件、`features` は132件中1件だけを抜き出した。`Content-Type` は `application/geo+json`。

| 項目 | 規則 |
|---|---|
| `id` / `feature_id` | 索引の `feature_ref`。世代が同じなら不変。原典の構成ポリゴン1つに対応する。切り取りでMultiPolygonになっても1つ |
| `source_attributes` | 原典のキー名と、原典の値・型。形式ごとの許可リストにある項目だけ。ファイル名・パス・SHA-256・ZIP内の名前は出さない |
| `classification` | 原典の区分表。区分のない、または文字列だけの原典（津波など）では `classes` を作らない。ハザード間で共通化しない |
| `geometry_state` | `valid`、または `invalid_geometry` / `feature_invalid_component`（判定保留） |
| `display` | `area`: 区域の面。`outline`: 判定保留の境界線だけ（LineString / MultiLineString）で、塗らない。`hidden`: 判定保留で画面内に線がないもの。`geometry` は `null`。画面全体を囲んでいる可能性があるので、件数から除かない |
| `counts` | `features` = `areas` + `pending`。`pending_without_outline` は `pending` のうち `hidden` の件数 |
| `geometry_processing` | 表示用の加工で何が変わったか（区域の面だけを数える）。頂点数の前後、1画素未満の区域数、簡略化を取りやめた区域数、合計面積の変化の割合 |
| `coverage` | `view`: 表示範囲が対象の都道府県（`service_prefectures`）の中に収まるか（`inside` / `partial` / `outside`）。**その外側で区域がなくても、区域なしとは言えない**。`other_prefectures_in_view` は、行政区域索引に登録した県だけを数える（未登録の県と海は区別できない） |
| 並び順 | `feature_id` 順。危険度の順ではない |

原典属性を `properties` の直下に混ぜず `source_attributes` に入れるのは、APIの項目名との衝突を避け、原典の値だと分かるようにするため。UIは文字列をHTMLとして挿入しない。

### 2.2 状態

| `status` | HTTP | 意味 | `features` |
|---|---|---|---|
| `available` | 200 | 有効な区域が1つ以上ある | あり |
| `empty` | 200 | 範囲全体が対象の都道府県内にあり、区域も判定保留もない。安全の意味ではない | `[]` |
| `unknown` | 200 | 有効な区域はないが、ないとも言い切れない。`reasons` に理由を入れる | 判定保留があれば、その輪郭線（`hidden` は `geometry: null`）。なければ `[]` |
| `not_prepared` | 200 | 範囲全体が対象の都道府県の外にあり、地物もない。**「区域なし」ではない** | `null` |

`reasons` の値:

- `pending_geometry`: 判定保留の形状が範囲にかかる。
- `view_extends_beyond_service_region`: 範囲の一部または全部が、対象の都道府県の外にある。

`not_prepared` はFeatureCollectionではない（`type`・`counts`・`geometry_processing` がない）。空の地図と取り違えないため。

### 2.3 エラー

エラーの本文はFeatureCollectionにしない。空の地図と取り違えないため。

```json
{"schema_version": "map-features-v0.1", "error": {"code": "limit_exceeded", "message": "区域が多すぎるため表示できません。地図を拡大してください。", "hint": "zoom_in"}}
```

| `code` | HTTP | 場合 |
|---|---|---|
| `invalid_input` | 422 | 引数の不足・形式・範囲の誤り |
| `view_too_large` | 422 | ズームの下限未満、または範囲が大きすぎる（`hint: zoom_in`） |
| `limit_exceeded` | 422 | 地物数・応答サイズの上限超過（`hint: zoom_in`）。**途中までの結果は返さない** |
| `dataset_not_found` | 404 | 登録されていないデータセット |
| `dataset_unavailable` | 503 | 登録はあるが、索引がない・照合に失敗・利用停止 |
| `busy` | 503 | 受付件数の上限、予約待ち、期限切れ（`Retry-After: 2`） |
| `read_failed` | 500 | 読み込み・形状の処理に失敗 |
| `not_found` / `method_not_allowed` | 404 / 405 | Location APIと同じ |

内部のパス・例外・座標は、応答にもログにも出さない。

## 3. `GET /api/v1/map/datasets`（Phase MAP-1D）

表示範囲に対して、登録されているデータセットと、その利用状態を返す。**区域の形状・地点の判定・優先順位は返さない。** 設計と根拠: [地図のデータセット一覧 基本設計](../architecture/map-dataset-discovery-design-v0.1.md)

```
/api/v1/map/datasets?hazard=flood&bbox=139.64,35.58,139.70,35.62
```

| 引数 | 規則 |
|---|---|
| `hazard` | 必須・1つ。`flood` / `tsunami` / `storm_surge` / `landslide`（暫定）。それ以外は拒否する。複数の指定・省略はできない |
| `bbox` | 必須。形式は2と同じ。範囲は、ズーム14で縦横それぞれ2,048画素相当まで。`/features` が受け付ける範囲は、必ずここでも受け付ける |

2つの引数を1回ずつ。不足・重複・未知の引数（`zoom` を含む）は拒否し、値を補正しない。都道府県境をまたぐ範囲は受け付ける。

### 3.1 正常応答（200）

説明用に組み立てた例（東京都と神奈川県にまたがる範囲）。2件目は利用不可の場合を示す。`classes` は6件中1件だけを書いた。

```json
{
  "schema_version": "map-datasets-v0.1",
  "hazard": "flood",
  "view": {"bbox": [139.64, 35.58, 139.7, 35.62]},
  "region": {
    "admin_coverage": "partial",
    "unidentified_area": false,
    "prefectures": [
      {"prefecture_code": "13", "prefecture_name": "東京都", "registration": "registered"},
      {"prefecture_code": "14", "prefecture_name": "神奈川県", "registration": "none_registered"}
    ]
  },
  "datasets": [
    {
      "dataset": {
        "dataset_id": "local-a31a-2025-13",
        "source_id": "local-a31a-2025-13",
        "hazard": "flood",
        "category": "flood_inundation",
        "category_label": "洪水浸水想定区域",
        "organization": "東京都",
        "title": "洪水浸水想定区域（想定最大規模）東京都管理河川",
        "scenario": "maximum",
        "scenario_label": "想定最大規模",
        "data_version": "2025",
        "source_format": "ksj-a31a-geojson",
        "source_crs": "EPSG:6668",
        "attribution": {"text": "「国土数値情報（洪水浸水想定区域データ）」（国土交通省）を加工して作成"},
        "publish_state": "local_verification_only",
        "generation": "20261220T020004Z-3ee88915",
        "classification": {
          "attribute": "A31a_205",
          "scheme_id": "ksj-a31a-water-depth-rank",
          "scheme_version": "KS-PS-A31a-4.3",
          "bounds_inclusion": "unspecified",
          "classes": [{"code": "1", "label": "0～0.5m未満", "lower_m": 0.0, "upper_m": 0.5}]
        }
      },
      "usability": {"state": "usable"},
      "coverage": {"view": "partial", "service_prefectures": ["13"], "index_scope": "service_region", "assessed_extent": "unknown"}
    },
    {
      "dataset": {
        "dataset_id": "local-a31a-2025-83",
        "source_id": "local-a31a-2025-83",
        "hazard": "flood",
        "category": "flood_inundation",
        "category_label": "洪水浸水想定区域",
        "organization": "国土交通省 関東地方整備局",
        "title": "洪水浸水想定区域（想定最大規模）関東地方整備局管理河川",
        "scenario": "maximum",
        "scenario_label": "想定最大規模",
        "data_version": "2025",
        "source_format": "ksj-a31a-geojson",
        "source_crs": "EPSG:6668",
        "attribution": {"text": "「国土数値情報（洪水浸水想定区域データ）」（国土交通省）を加工して作成"},
        "publish_state": "local_verification_only"
      },
      "usability": {"state": "unavailable", "reason": "index_check_failed"},
      "coverage": {"view": "partial", "service_prefectures": ["13"], "index_scope": null, "assessed_extent": "unknown"}
    }
  ],
  "notice": "登録されているデータの一覧です。公式情報がすべてそろっていることや、区域の有無・安全を示すものではありません。",
  "data_use_notice": "公式データの利用条件は確認中です。ローカルでの検証に限ります（一般公開の承認はありません）。"
}
```

| 項目 | 規則 |
|---|---|
| `region.prefectures` | 範囲にかかると**特定できた**都道府県。コード順 |
| `registration` | そのハザードのデータが1件以上登録されているか（`registered` / `none_registered`）。利用不可のものも登録に数える。**`registered` は網羅の意味ではない** |
| `unidentified_area` | 範囲に、都道府県を特定できない部分があるか。`admin_coverage` が `partial` の間は、海と行政区域索引にない県を区別できない。県名を推測しない |
| `admin_coverage` | 行政区域索引が全国（`national`）か一部（`partial`）か。**ハザードデータの網羅ではない** |
| `datasets` | 対象の都道府県が範囲に重なるものを**すべて**。利用不可のものも含める。登録順で、順位の意味はない。統合・代表の選択・打ち切りをしない |
| `dataset` | `/features` の `dataset` と**同じ内容**。利用不可のときは `generation` と `classification` がない |
| `usability` | `usable`: サーバ起動時の照合に合格した。区域の取得の成功は約束しない。`unavailable` のときだけ `reason` を持つ |
| `coverage` | `/features` の同名の項目と同じ意味。`view` は `inside` / `partial`（`outside` のものは載せない）。範囲内の他県は `region` を見る |

`usability.reason` の値:

- `index_not_registered`: データセットの登録はあるが、索引の指定がない。
- `index_check_failed`: 索引または元データが照合に合格しない、または読めない。

これ以上の詳細は応答に出さず、サーバのログにだけ残す。

### 3.2 状態の読み方

全体を1つにまとめた `status` は作らない。旧案の `full` / `partial` / `not_prepared` と `available` は、登録・利用可否・網羅を混同させるため使わない。

| 状況 | 応答 |
|---|---|
| 登録があり、使える | 該当の `datasets` が `usable` |
| 登録はあるが、使えない | 該当の `datasets` が `unavailable` |
| 県は特定できたが、登録がない | その県が `none_registered` |
| 県を1つも特定できない（海、または索引にない県） | `prefectures: []`、`unidentified_area: true`、`datasets: []` |
| 地域の判定に失敗した | 503 `region_undetermined`。`datasets` を返さない |
| 区域があるかどうか | **この応答では分からない**。`/features` を見る |

`datasets: []` は「区域なし」でも「安全」でもない。登録したデータセットがすべて利用不可でも200で、全件を `unavailable` と理由付きで返す。受け付けるハザードに登録が1件もない場合も200で、特定できた県はすべて `none_registered` になる。

### 3.3 エラー

形は2.3と同じで、`schema_version` は `map-datasets-v0.1`。

```json
{"schema_version": "map-datasets-v0.1", "error": {"code": "region_undetermined", "message": "この範囲の地域を判定できませんでした。"}}
```

| `code` | HTTP | 場合 |
|---|---|---|
| `invalid_input` | 422 | 引数の不足・重複・形式の誤り、未知の引数・ハザード |
| `view_too_large` | 422 | 範囲が大きすぎる（`hint: zoom_in`） |
| `region_undetermined` | 503 | 行政区域の読み込みの失敗、候補の上限超過。推測で選ばない |
| `busy` | 503 | 受付件数の上限、予約待ち、期限切れ（`Retry-After: 2`） |
| `read_failed` | 500 | 上記以外の内部の失敗 |
| `method_not_allowed` | 405 | GET以外 |

### 3.4 制限・セキュリティ

- 受付枠（4件）と期限（3秒）は `/features` と共通。ハザードの区域索引は読まない。
- `no-store`。クエリと範囲をログに出さず、パス・例外・ファイル名・SHA-256を応答に出さない（第5章と同じ）。
- このAPIは公開を許可するものではない。`publish_state` は事実の表示で、現在は `local_verification_only` だけ。
- UIサーバは、このパスだけを既存の固定の接続先へ中継する。

### 3.5 UIとの連携

- 一覧を受けてから、使えて表示ONのデータセットを `/features` で1件ずつ取得する。一覧の要求も含めて同時に2件まで。不要になった待機中の要求は送らずに取り消す。
- 一覧と `/features` が食い違うときは、後から得た `/features` の事実を表示し、一覧を1回だけ取り直す。
- 一覧の失敗時に、固定の一覧へ戻さない。失敗と再試行を示す。
- ON/OFFはUIだけが持つ。詳細は[設計の第8章](../architecture/map-dataset-discovery-design-v0.1.md)。

### 3.6 互換性

- 新しいパスの追加だけで、`/features` の引数・応答・エラーは変えない。一覧を使わず `/features` だけを呼ぶ使い方も残る。
- 旧案（`status`、`not_prepared`、`available`）は実装されていないので、移行は要らない。
- 利用側は、未知の項目を無視し、未知の `usability.state` は使えないもの、未知の `reason` は理由不明の利用不可として扱う。`publish_state` の値は将来増える。

## 3A. 津波（A40）のデータセット（Phase MAP-1E-B、OWNER判定: PASS、2026-12-20。Macローカル検証のみ）

津波も同じ2つのエンドポイントで返す。引数・状態・エラー・上限は洪水と同じ。設計と根拠: [津波浸水想定の地図表示 基本設計](../architecture/map-tsunami-display-design-v0.1.md)

### 3A.1 追加の項目

すべて `dataset` の中の任意の項目で、**洪水の応答には付かない**。一覧と `/features` で同じ内容になる。

| 項目 | 意味 | 由来 | 付く条件 |
|---|---|---|---|
| `source_caution` | 原典の配布ページの注意書き | 原典 | 津波では必ず |
| `empty_notice` | 区域がないときに必ず示す説明 | HereRiskの説明 | 津波では必ず |
| `holdings_note` | 登録データの収録状況。`basis`・`checked_on`・`text` | **HereRiskが登録データを調べた結果。** 原典が定めた評価範囲ではない | 調べた原典ファイルとSHA-256が一致し、利用可能なときだけ。ほかのA40には付かない |
| `classification.labels` | 索引にある区分の一覧。`label` は原典の文字列のまま | `label` は原典、`display_order` はHereRisk | 利用可能なとき |

- `display_order` は凡例と色のための順（1から）で、危険度の順位ではない。人が確かめた区分の組（`conf/map/a40-presentation.json`）に、データセットの全区分が1つの組だけに含まれるときに付ける。それ以外は全区分が `null`。文字列から数値を読み取らない。
- `classification.classes` と `bounds_inclusion` は作らない（2.1の規則のまま）。
- `scenario`・`scenario_label` は付けない。登録にも原典の属性にも、想定条件がないため。**利用側は、この2項目がない場合を扱うこと。**
- `source_attributes` は `FID`（整数）・`A40_001`・`A40_002`・`A40_003`（文字列）。
- `coverage.index_scope` は `all`（原典ファイルの全地物が索引にある）。`assessed_extent` は `unknown`。

### 3A.2 応答例

父島の一部（ズーム16）の実際の応答から、`labels` は8件中2件、`features` は40件中1件、座標は一部だけを抜き出した。

```json
{
  "type": "FeatureCollection",
  "schema_version": "map-features-v0.1",
  "status": "available",
  "dataset": {
    "dataset_id": "local-a40-2023-13",
    "source_id": "local-a40-2023-13",
    "hazard": "tsunami",
    "category": "tsunami_inundation",
    "category_label": "津波浸水想定",
    "organization": "東京都",
    "title": "津波浸水想定（東京都）",
    "data_version": "2023",
    "source_format": "ksj-a40-geojson",
    "source_crs": "EPSG:6668",
    "attribution": {"text": "「国土数値情報（津波浸水想定データ）」（国土交通省）を加工して作成"},
    "publish_state": "local_verification_only",
    "source_caution": "実際の津波はこの津波浸水想定よりも大きい場合があります。",
    "empty_notice": "登録されている津波浸水想定の区域は、この範囲にありません。原典は想定を行った範囲を示していないため、津波の影響がないことを意味しません。",
    "holdings_note": {"basis": "hererisk_check_of_registered_data", "checked_on": "2026-12-20", "text": "現在HereRiskに登録しているこのデータの区域は、伊豆諸島・小笠原諸島の9町村の周辺にあります。これはHereRiskが登録データを調べた結果で、原典が定めた評価の範囲ではありません。ほかの地域に津波の影響がないことを意味しません。"},
    "generation": "20261220T051737Z-f417c8fa",
    "classification": {
      "attribute": "A40_003",
      "scheme_id": "ksj-a40-source-wording",
      "scheme_version": "KS-PS-A40-2.2",
      "labels": [
        {"label": "～0.3m未満", "display_order": 1},
        {"label": "0.3m以上 ～ 0.5m未満", "display_order": 2}
      ]
    }
  },
  "view": {"bbox": [142.189957, 27.086561, 142.200043, 27.093439], "zoom": 16},
  "coverage": {"view": "partial", "service_prefectures": ["13"], "other_prefectures_in_view": [], "index_scope": "all", "assessed_extent": "unknown"},
  "notice": "地図表示用に切り取り・簡略化した区域です。地点の判定には使えません。区域が表示されないことは、安全を意味しません。",
  "data_use_notice": "公式データの利用条件は確認中です。ローカルでの検証に限ります（一般公開の承認はありません）。",
  "counts": {"features": 40, "areas": 39, "pending": 1, "pending_without_outline": 0},
  "geometry_processing": {"purpose": "display_only", "clipped_to_view": true, "simplify_tolerance_px": 0.5, "coordinate_decimals": 6, "vertices_in_view": 568, "vertices_returned": 393, "areas_below_one_pixel": 0, "areas_kept_unsimplified": 0, "area_change_ratio": -0.000117},
  "features": [
    {
      "type": "Feature",
      "id": "loc-tz-117a910793c4903c329d",
      "geometry": {"type": "Polygon", "coordinates": [[[142.190392, 27.092344], [142.190291, 27.092344], [142.190291, 27.092254], [142.190392, 27.092344]]]},
      "properties": {
        "feature_id": "loc-tz-117a910793c4903c329d",
        "dataset_id": "local-a40-2023-13",
        "source_id": "local-a40-2023-13",
        "geometry_state": "valid",
        "display": "area",
        "source_attributes": {"FID": 5772, "A40_001": "東京都", "A40_002": "13", "A40_003": "0.5m以上 ～ 1m未満"}
      }
    }
  ]
}
```

### 3A.3 区域がないとき

`status: "empty"` は「登録データに、この範囲の区域がない」だけを示す。想定の対象外なのか、浸水しない想定なのかは原典から区別できない。利用側は `empty_notice` を必ず表示し、`holdings_note` があれば、HereRiskの確認結果として分けて表示する。

### 3A.4 互換性

- 項目の追加だけで、洪水の応答は変わらない（変更前とバイト単位で同じことを実データの18応答で確認）。
- サーバに `--tsunami-index-refs` を指定しないとき、登録された津波は `index_not_registered` の利用不可として一覧に出る。津波の登録がなければ、従来と同じ。

## 4. 出力制限

| 項目 | 値 |
|---|---|
| ズーム | 14〜18 |
| 範囲 | 縦横それぞれ2,048画素相当 |
| 地物数 | 4,000 |
| 応答 | 4MiB（gzip前） |
| 同時に受け付ける要求 | 4件。空きを1秒待ち、なければ `busy` |
| 形状の読み込みの同時実行 | 2（資源設定の `search.max_concurrent`） |
| 期限 | 3秒 |

要求ごとに変えられない。契約値として `MapLimits`（`src/hererisk/map/api.py`）と `src/hererisk/map/server.py` に置き、メモリの枠だけを資源設定ファイルで管理する。超過はすべて2.3のエラーで返す。頂点数は単独では制限せず、応答サイズで抑える。

## 5. キャッシュとプライバシー

- v0.1は `Cache-Control: no-store`（既存のAPIと同じ）。表示範囲は利用者の位置に近い情報なので、中継や共有のキャッシュに残さない。
- 表示範囲・クエリをログに出さない。手前のCaddyにも同じ設定が要る。
- UIは、直前の応答を画面のメモリにだけ持つ。画面の範囲が取得済みの範囲に収まり、ズームが同じなら、再取得しない。
- gzipは未対応。測定では約10分の1になる（2.1の例は110KBが12KB）。入れる場合はUIサーバの中継も対応が要る。

## 6. UIの使い方（MAP-1C）

Macローカル限定で実装済み。実際の動作は [公式データの区域の地図表示 v0.1](../ui/map-zones-v0.1.md) が正しい。

| きっかけ | 動作 |
|---|---|
| 地図を開くまで・折りたたみ中 | **通信しない**（`aroundShown()` が偽の間は要求を作らない）。取得中に折りたたんだら中止する |
| 地図を開いた・全画面を切り替えた・新しい地点の結果が出た | 現在の範囲を取得する |
| 移動・ズームの終了（`moveend`） | 約300ms待って取得する。前の要求は中止する。古い応答は捨てる |
| レイヤーを消している | そのハザードは取得しない。付けたときに取得する |
| `mode: sample` | 取得しない。合成データの区域を使い、実データと混ぜない |

- 要求する範囲は、画面より各辺10%広くする。切り口の線を画面の外に出すため。
- データセットごとに別レイヤーにし、状態も別に示す。取得失敗や `limit_exceeded` のときは、前の範囲の区域を残さず消し、理由を出す。
- `empty` では「この範囲に、この公式データの区域はありません（安全の意味ではありません）」と出す。
- 応答の失敗は、地点の判定結果の表示に影響させない。

## 7. ローカルでの起動

```bash
python -m hererisk.map.server --regions <地域ファイル> --admin-index <行政区域索引> \
  --flood-index-refs <洪水v0.2のrefs> [--tsunami-index-refs <津波v0.2のrefs>] --resources-env env/samples/map-resources.local-verification.json
```

- 既定は `127.0.0.1:8030`。コンテナ内では `--container --host 0.0.0.0` とし、ホスト側は `127.0.0.1` だけに公開する。
- `compose.yaml` には追加していない。実測は [設計の第12章](../architecture/map-polygon-display-design-v0.1.md)。
