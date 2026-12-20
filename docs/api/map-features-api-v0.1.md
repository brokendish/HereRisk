# 区域表示API v0.1（Phase MAP-1B）

- 状態: **`features` はローカル検証用に実装済み（OWNER判定: 条件付きPASS、2026-12-20）。`datasets` は未実装。** 外部公開・実データの提供は承認されていない。フィールド名はPROVISIONAL
- 実装: `src/hererisk/map/`、テスト: `tests/contract/test_map_features.py`
- 作成: 2026-12-20（Claude）。設計と根拠: [共通Polygon区域表示 基本設計](../architecture/map-polygon-display-design-v0.1.md)
- 地図に公式の区域を描くためのAPI。**地点の判定ではない。** 判定は [Location API](location-api-v0.1.md) だけが行う

## 1. エンドポイント

| | 用途 | 段階 |
|---|---|---|
| `GET /api/v1/map/features` | 1つのデータセットの、表示範囲内の区域 | MAP-1B（実装済み） |
| `GET /api/v1/map/datasets` | 表示範囲に関係するデータセットの一覧と、未整備の地域 | MAP-1D（未実装） |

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

## 3. `GET /api/v1/map/datasets`（未実装・案）

```
/api/v1/map/datasets?hazard=flood&bbox=139.7616,35.6784,139.7724,35.6836
```

```json
{
  "schema_version": "map-datasets-v0.1",
  "hazard": "flood",
  "status": "partial",
  "datasets": [
    {"dataset_id": "local-a31a-2025-13", "organization": "東京都", "title": "洪水浸水想定区域（想定最大規模）東京都管理河川", "prefectures": ["13"], "available": true},
    {"dataset_id": "local-a31a-2025-83", "organization": "国土交通省 関東地方整備局", "title": "洪水浸水想定区域（想定最大規模）関東地方整備局管理河川", "prefectures": ["13"], "available": true}
  ],
  "not_prepared": [{"prefecture_code": "14", "reason": "no_source_registered"}]
}
```

| `status` | 意味 |
|---|---|
| `full` | 範囲にかかる都道府県すべてに、登録データがある |
| `partial` | 一部の都道府県が未整備 |
| `not_prepared` | 範囲内に登録データがない。「区域なし」ではない |

- 同じ地域に複数の原典があれば、すべて返す。優先順位・統合・代表の選択をしない。
- 都道府県との対応は、行政区域の形状との交差で決める。行政区域の登録が全国そろうまでは、未登録の県と海を区別できない。その場合は `location_coverage: "partial"` を付ける。
- 都道府県を決められないときは503とし、推測で選ばない。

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
  --flood-index-refs <洪水v0.2のrefs> --resources-env env/samples/map-resources.local-verification.json
```

- 既定は `127.0.0.1:8030`。コンテナ内では `--container --host 0.0.0.0` とし、ホスト側は `127.0.0.1` だけに公開する。
- `compose.yaml` には追加していない。実測は [設計の第12章](../architecture/map-polygon-display-design-v0.1.md)。
