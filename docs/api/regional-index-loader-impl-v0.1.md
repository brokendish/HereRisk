# Regional Index Loader 実装仕様 v0.1（Phase 4-N.4）

- 状態: **実装済み・製品から未使用**。`hererisk.common.loader`（`layout`・`resources`・`control`・`loader`）、津波の新しい索引 `hererisk.tsunami.index_v2`（`hererisk-tsunami-index-v0.2`）。津波・洪水・住所Provider、Location Resolver、Source Resolver、Location API からは呼び出していない（テストで確認）。津波Providerの切替は Phase 4-N.5（OWNERの承認後）。
- 作成: 2026-11-27（Claude）。基準コミット `bfa6f4834782ca4afacd4d81debcf9f112e213c5`
- 契約: [Location Resolver / Source Resolver / Regional Index Loader 契約 v0.1](location-resolver-contract-v0.1.md) 第4章（IL-1〜IL-17）。設計: [全国対応の設計 v0.1](../architecture/nationwide-location-index-design-v0.1.md) 第6章 方式D・9.3〜9.5節・第14〜15章
- 改訂: 2026-11-27 Phase 4-N.4.1 — 既存の Provider の準備済みの形状の並列利用の不具合を修正、Loader の監査（`close` と利用中の Session、オープンの失敗の共有）を修正（第11章）。2026-11-28 追加補正 — 索引のオープン中の `close()` の競合を修正（11.4節）。2026-11-28 Phase 4-N.4.2 — Codex V-N2 独立監査の指摘の是正（第12章）。2026-11-28 Phase 4-N.4.3 — V-N2-R1 の残存 High の是正（第13章）。2026-11-28 Phase 4-N.4.4 — R1-H02 を union の複雑度の事前検査で是正（第14章）
- 計測の記録: [loader-4n4-summary.json](../research/nationwide-v0.1/loader-4n4-summary.json)、Phase 4-N.4.1 の再現と比較 [prepared-geometry-4n41-summary.json](../research/nationwide-v0.1/prepared-geometry-4n41-summary.json)（MiB は 2²⁰ バイト）
- 資源の設定: [`conf/common/location-resources.json`](../../conf/common/location-resources.json)（定義・型・範囲・既定値、**OWNER承認待ち**）、環境の値のサンプル [`env/samples/`](../../env/samples/)

## 1. 責務

| する | しない |
|---|---|
| Source Resolver が選んだソースの索引（ソース×世代）だけを開く、形式・世代・`status`・SHA-256 の照合、地点の候補の構成だけを R-tree から読む、必要な形状だけを WKB から展開、上限つきの形状キャッシュ、同時実行・接続・一時メモリの上限、属性の行の読出し | 内外の判定（Polygon Engine）、属性の解釈・提示（Provider）、ソースの選択（Source Resolver）、行政区域の関係（Location Resolver）、全件メモリロードへの退避 |

依存: `hererisk.common` だけ（`hererisk.common.polygon.relation.Candidate` を返す）。ハザードのパッケージをimportしない。Polygon Engine は Loader をimportしない（テストで確認）。

## 2. 索引の形式

### 2.1 共通のレイアウト `hererisk-source-index-layout-v0.1`（`hererisk.common.loader.layout`）

1ファイル＝**1ソース（データセット）×1世代**。都道府県で Polygon を切断・複製しない（県境をまたぐソースも1ファイル）。

| 表 | 内容 |
|---|---|
| `components` | 構成（component polygon）1件につき1行: `id`（R-tree の鍵）、`feature_ref`（ハザードの参照。一意）、`validity`・`detail`（共通 `validity` の分類）、**倍精度の正確な外接矩形**、`vertices`、**原典のGeometry（WKB、解析したまま）** |
| `component_rtree` | SQLite R-tree（`id`・外接矩形）。32ビット浮動小数で外側に丸められる |
| `attributes` | `id`（＝`components.id`）とハザード固有の列。Loader は解釈しない |
| `meta` | `layout`、`index_format`（ハザードの形式名）、`source_id`、`generation`、`generation_kind: local_build`、`publish_state: local_verification_only`、`built_at`、`components`、`max_wkb_bytes`、`max_vertices`、`wkb_bytes_total`、ハザード固有の出典・整合性情報、最後に `status: complete` |

構築（`create` → 行の書込み → `finish` → `publish_file`）:

- 一時ファイルに書き、`finish` で **R-tree・属性の行数と対応、全行で「R-tree の矩形が正確な矩形を含む」こと、`PRAGMA quick_check`** を確かめてから `status: complete` を書く。
- `publish_file` は既存のファイルを置き換えない（`os.link` で配置、同じ世代名があれば拒否）。構築に失敗しても、旧世代のファイルは変わらない（テストで確認）。
- `generation` はローカルの構築ID（構築時刻＋原典のSHA-256の要約）。**公開世代・承認状態ではない**（`publish_state: local_verification_only`）。Registry が未実装のため、公開済みの世代や承認を記録しない。

### 2.2 津波 `hererisk-tsunami-index-v0.2`（`hererisk.tsunami.index_v2`）

```sh
python -m hererisk.tsunami build-v2 --regions <regions.json> --output-dir <dir>
# -> <dir>/<source_id>/<generation>.sqlite（登録したソースごとに1ファイル）
```

- 行は v0.1 と**同じ導出**（`hererisk.tsunami.index.component_rows`: 登録したZIPの全Feature、共通 `validity` で分類、修復・簡略化・地域による選択なし、`A40_003` は原典のまま）。v0.1 の構築も同じ関数を使う（v0.1 の出力は変わらない）。
- `attributes`: `source_id`・`file_name`・`zip_sha256`・`member`・`feature_index`・`fid`・`polygon_index`・`kind`・都道府県名・都道府県コード・`depth_label`。`meta`: 登録の写し（`registration`）、ファイルごとの SHA-256・台帳との一致・製品仕様書の版、`validator`、`limitations`、集計。
- 無効な構成は `validity` のまま保存し、Engine で判定保留（`pending_geometry`）になる。
- **形式を混同しない**: v0.1 の読込み（`tsunami.index.read_meta`）は v0.2 を拒否し、v0.2 の読込み（`index_v2.read_meta`）は v0.1 を拒否する（テストで確認）。既存の v0.1 索引・津波Provider・Compose の構成は変えていない。

実データ（東京都 A40、1GBのコンテナではなく Mac で構築）: 33,124構成（有効33,048・無効76）、**全行が v0.1 と WKB・分類・`detail`・`kind`・外接矩形・属性・順序（`id` = v0.1 の `rowid`）まで一致**。構築 1.7秒、17.6MB（v0.1 15.7MB）、最大WKB 22,469バイト・最大1,403頂点。

### 2.3 既存の契約との関係

| 対象 | 関係 |
|---|---|
| v0.1 の津波索引・洪水の正式索引・洪水の診断索引 | 変更しない。Loader は読まない（レイアウトが違えば `index_not_usable`） |
| Dataset Registry・Data Publish | 未実装。`IndexRef`（`source_id`・`generation`・`path`・`sha256`・`index_format`）は呼び出し側が渡す。ローカル検証では `layout.describe(path)` で作る（**公開済みの世代にはならない**）。将来は Registry の公開済みエントリから同じ `IndexRef` を作る |
| Source Resolver | `SourceEntry.index` は `None` か、`IndexRef` と同じ5項目（`source_id`・`generation`・`path`・`sha256`・`index_format`、すべて文字列）の Mapping（`IndexRef` そのものではない。`location` は Loader を import しない）。`SourceRegistry` が項目・型・`source_id` の一致を検査し、読取専用の写し（`MappingProxyType`）をスナップショットに持つ。選択の結果は毎回新しい `dict`。`IndexRef(**index)`（`path` は `Path` に）への変換は Provider の責務（4-N.5）。現在は `None` のまま。4-N.4.2 で確定（12.3節） |

## 3. Python API

```python
from hererisk.common.loader import layout, resources
from hererisk.common.loader.loader import RegionalIndexLoader
from hererisk.common.polygon import relation

settings = resources.load(repo_root, env_file=None)        # conf/common + env/。予算の式を満たさなければ ResourceSettingsError
loader = RegionalIndexLoader(settings)
ref = layout.describe(path)                                 # ローカル検証用の IndexRef
with loader.session([ref, ...], deadline=time.monotonic() + 2.0) as s:
    cands = s.candidates(lon, lat)                          # -> list[relation.Candidate]
    found = relation.ComponentIndex(cands).search(lon, lat) # 正式な判定（Engine は変えない）
    attrs = s.attributes(ref.source_id, [f["feature_ref"] for f in found["features"]])
loader.handles()        # 開いている世代と参照数（旧世代のファイルを消してよいかの確認用）
loader.stats()          # 計数（開いた数、解析数、命中率、予約・接続の最大、待ちの超過 …）
loader.close()
```

| 例外（`LoaderError` の派生、`reason` は固定の語） | 意味 | Provider の扱い |
|---|---|---|
| `IndexUnavailable` | `index_missing`・`index_unreadable`・`index_not_usable`（レイアウト・`status`）・`index_sha256_mismatch`・`index_generation_mismatch`（ソース・世代・形式）・`index_exceeds_transient_budget` | そのセクションを `error`（起動時なら起動しない） |
| `LoaderBusy` | `search_busy`・`index_open_busy`・`open_index_limit`・`connection_busy`・`transient_budget_busy`・`geometry_load_busy`・`deadline` | `error`（O-11: `timeout` に寄せるか、新しい誤りコードにするかは未決定） |
| `LoaderLimit` | `too_many_candidates`・`candidate_bytes_exceeded`・`transient_budget_exceeded` | `error` |
| `LoaderError` | `read_failed`・`memory`・`attributes_incomplete`・`source_given_twice`・`source_not_in_session` | `error` |

どの失敗でも、候補の一部・属性の一部を返さない。`no_match` にしない（契約 3.4節 S-1）。

## 4. 地点の候補の取得

1. `Session` の開始: 検索の枠（`search.max_concurrent`）を取り、各ソースのハンドルの参照を取る。**同じソースを2回渡すと拒否**（1リクエストで1ソース1世代、IL-13）。
2. ソースごとに R-tree を引き、`length(wkb)`・倍精度の矩形・`validity` を**1行ずつ**読む（`fetchall` しない）。
3. **倍精度の矩形が地点を含む行だけ**を候補にする（辺・角を含む）。R-tree の32ビットの矩形は外側に丸められるので取りこぼさない（構築時に全行で検査）。R-tree の一致は判定に使わない。判定保留の矩形の判定も倍精度（IL-2）。
4. 候補の数が `search.max_candidates`、WKBの合計が `search.max_candidate_wkb_bytes` を超えたら、その時点で `LoaderLimit`（数え終わる前に読むのをやめる）。
5. キャッシュにある形状は固定（pin）する。ない形状について `k × WKB + 固定分` を、キャッシュにあるものについて固定分を、**WKB を読む前に** `R_transient` の枠から予約する。
6. ない形状を1件ずつ読み、展開する（single-flight）。キャッシュに入れば、その分の予約をキャッシュの計上へ移す。入らなければ（上限より大きい、固定中の要素ばかり）このリクエストだけで使う。
7. 候補を `relation.Candidate(source_id, feature_ref, 形状, validity, detail)` で、参照の順・`id` の順に返す。Provider が `ComponentIndex(cands).search` で判定する。判定保留の構成も原典の形状のまま渡す（Engine は `bounds` だけを使う。倍精度の矩形と同じ値）。

## 5. メモリ・同時アクセスの制御（`hererisk.common.loader.control`）

| 部品 | 規則 | 契約 |
|---|---|---|
| `Slots`（検索の枠・オープンの枠） | 上限つき。**到着順（FIFO）に与える**。待ちは `min(設定の待ち, リクエストの残り)`、超えたら `LoaderBusy` | IL-14 |
| `ByteBudget`（`R_transient`） | 読む前に予約、終了時に返す。到着順。枠全体より大きい要求は即 `LoaderLimit` | IL-15 |
| `ConnectionPool` | プロセス全体の接続数の上限。接続はハンドルごとに貸し出し、使う間だけ1スレッドが持つ。上限なら他のハンドルの空いた接続を閉じて作る。`PRAGMA cache_size` は設定値。リクエストの期限で SQLite の処理を中断する | IL-8、`S_sqlite` |
| `GeometryCache`（`C_hazard`） | 展開後の推定バイト数で上限。鍵は（ソース、世代、`feature_ref`）。LRU で**固定のない要素だけ**を追い出す。固定中の要素ばかりで空きが作れなければキャッシュに入れない。single-flight（同じ鍵の解析は1回、他は待って共有） | IL-4・IL-11・IL-12・IL-17 |
| ハンドルの表 | ソース×世代ごとに1つ。オープンは single-flight・同時数の上限つき。参照数0のものだけを閉じる（`idle_close_s`・`max_open_indexes`）。閉じるときにその世代のキャッシュも捨てる | IL-7・IL-10・IL-12 |

- 共有するのは不変のもの（解析済みの形状、ハンドル、読取専用の接続）だけ。候補の列・Engine の索引・結果はリクエストごと（IL-16）。
- 世代の切替: 新しい `IndexRef` を渡すだけで新しいハンドルが開く。旧世代は、それを参照するリクエストが終わるまで閉じない。`handles()` で確認できる（IL-7）。
- `MemoryError`: そのセクションを `error`（`memory`）にし、予約を返し、固定のないキャッシュを捨てる。強制終了（OOM kill）は `error` にできないので、予算の式で起きない側に置く（設計 9.4節）。

実装中に直した問題（実データの比較で発見）:

- `threading.Semaphore` は順序を保証しないため、16スレッドの飽和負荷で、待ちの上限1.9秒を超えて待たされるリクエストが出た（6万件中88件が `search_busy`）。枠と予約を到着順にして0件になった。
- キャッシュの追い出しが全要素を走査していた（キャッシュありの方が遅い）。固定中のバイト数を保持し、LRU の先頭から必要な分だけ追い出すようにした。

## 6. 資源の設定（`hererisk.common.loader.resources`）

### 6.1 配置と読込み

- 定義・型・範囲・既定値: `conf/common/location-resources.json`（Schema: `location-resources.schema.json`）。共通 Configuration Manager の `common` スコープで読む（今回追加。`conf/common/<kind>.json` だけを解決し、許可集合にない識別子は拒否）。
- 環境ごとの値: `env/` のファイル（Schema: `conf/common/location-resources-env.schema.json`）。定義で `env: true` の項目だけを変えられる（`search.coordinate_bytes` 等の計測値は環境で変えられない）。実環境のファイルは `env/<環境>/location-resources.local.json` に置き、Gitで追跡しない（既存の `.gitignore`）。サンプルは `env/samples/location-resources.local-verification.json`。
- 起動時に1回だけ解決して固定する（`ResourceSettings` は不変）。リクエストで上書きしない。
- 起動時の検査（`ResourceSettings.check`、MB-7）: `M_base + C_hazard + C_admin + S_sqlite + R_transient + F > B_process`、`B_process > L_container × r`、待ちの上限 ≥ リクエストの期限（2秒、Location API 第7章の契約値で設定にしない）、`search.coordinate_bytes < 16`（4-N.4.2 まで `k < 1`）のどれかなら `ResourceSettingsError`（起動しない）。撤回した当初案（同時16×64MiB、32×4×8MiB）は検査で拒否される（テスト）。
- 索引ごとの検査（オープン時）: その索引の構成の読込みのピーク（常駐＋生の WKB＋一時、12.2節）の最大 `> R_transient` なら開かない（4-N.4.2 まで `k × 最大のWKB + 固定分`）。

### 6.2 既定値（**案。OWNER承認待ち**、`status: proposed_pending_owner_approval`）

対象の構成: **1GBのコンテナ、住所＋洪水（4-N.6 までは全件メモリのまま）＋津波を Loader で（4-N.5 の構成）**。設計 9.5節の順に計測から導いた。

| 項目 | 値 | 根拠（第8章） |
|---|---|---|
| `memory.container_limit_bytes`（`L`） | 1GiB | Compose の `location-api` の `mem_limit` |
| `memory.headroom_ratio`（`r`） | 0.7 | 設計 9.5節の目安。**O-10 で OWNER が決める** |
| `memory.process_budget_bytes`（`B`） | 716MiB | `L × r` = 716.8MiB 以下 |
| `memory.base_bytes`（`M_base`） | 512MiB | MB-1: 4-N.5 の構成（住所＋洪水＋Location Resolver＋Loader で津波のハンドル）が 502.2MiB。16MiB 単位に切り上げ |
| `memory.fragmentation_bytes`（`F`） | 80MiB | MB-5（8.6節）: 32スレッドで約71MiB（スタックとスレッドごとのメモリ領域）、時間とともに増えない。切り上げ |
| `loader.geometry_cache_bytes`（`C_hazard`） | 16MiB | MB-9: 東京の津波の検査点の作業集合が 9.7MiB（16MiB で命中率が上限の85%に達する） |
| `resolver.reserved_bytes`（`C_admin`） | 16MiB | Location Resolver の予約の枠（4-N.4.2 から実際に適用。候補の形状・読込み・結合のピーク、12.2節）。東京＋神奈川の最大の地点の予約 14.7MB が入る |
| `loader.max_connections` × `loader.sqlite_cache_kib` | 24 × 512KiB | MB-4: 1接続のメモリ ≒ `cache_size` の全量＋最大233KiB。`S_sqlite` =（24＋Resolver 4）×（512＋256）KiB = 21MiB（4-N.4.2 から索引のオープンの検査・Resolver の接続を含む。12.2節）。小さいページキャッシュ（OS のページキャッシュが下支え）で接続を多くし、ソースが増えたときの接続の作り直しを減らす（8接続×2MiB との比較で、47ソース・32スレッドの中央値 33 → 22ms、L-12） |
| `loader.connection_fixed_bytes` | 256KiB | MB-4 の固定分の最大（233KiB）を切り上げ |
| `search.transient_budget_bytes`（`R_transient`） | 16MiB | MB-3: 津波の1地点の候補のWKBは最大52.5KB（展開 105KB）。同時8件でも 1MiB 未満。洪水の最大の構成（5.8MB）1件 ≒ 11.7MB も入る大きさ。**洪水（4-N.6）には不足**（8.3節） |
| `search.coordinate_bytes`・`search.part_bytes`・`search.expansion_fixed_bytes`・`search.read_transient_factor`・`search.read_transient_max_bytes` | 24・224・1,024バイト・2.0・1.5MiB | 4-N.4.2 で `k`=2.0 を置換（12.2節）。`k` は細かい環・部分の多い形状で実測 3.6〜4.3 倍を下回っていた |
| `search.max_concurrent` | 8 | スレッドを増やしても処理量は増えない（8.4節: 47倍の索引で逐次 5,570件/秒、8並列 2,099件/秒、32並列 1,831件/秒。全件メモリの方式も同じ傾向で GIL による）。CPU の並列はプロセス・インスタンスの数で増やす（設計 第16章）。メモリは予約で抑える |
| `search.acquire_wait_s`・`loader.open_wait_s` | 0.5秒・1.0秒 | リクエストの期限2秒の内側 |
| `search.max_candidates`・`search.max_candidate_wkb_bytes` | 2,000・32MiB | MB-3: 津波 最大7件・52.5KB、洪水 最大20件・23.2MB。正当な地点を上限で落とさない値 |
| `loader.max_open_indexes`・`loader.max_concurrent_opens`・`loader.idle_close_s` | 64・2・600秒 | MB-1: 開いたハンドル47個で常駐の増加なし |

合計: 512 + 16 + 16 + 21 + 16 + 80 = **661MiB ≤ B 716MiB**（残り55MiB。4-N.4.2 で `S_sqlite` を 18 → 21MiB。当初は 658MiB）。決めた値で MB-6（30分）を行い、最大 RSS 669.5MiB で `B` 以内（8.7節）。

ローカル検証用の暫定値と運用向けの既定値の区別: `conf/common` の値は上の**運用向けの案**（1GBのコンテナ、計測から導出、未承認）。ローカル検証用は `env/samples/` のサンプル（同じ項目を環境として上書きする形）。運用で使うのは OWNER の承認（`status: approved`）の後。

## 7. 検証

### 7.1 正式判定の一致（実データ: 東京都 A40、`python -m hererisk.research.loader_compare`、1GBのコンテナ）

比較の基準は、現行の全件メモリの方式（v0.1 索引の全構成を1つの `relation.ComponentIndex` に入れる＝現在の津波Providerと同じ）。Loader の候補を `ComponentIndex(cands).search` で判定した結果（区域・境界上・判定保留の各構成、順序、`complete`）が全件で一致すること。

| 試験 | 地点 | 結果 |
|---|---|---|
| Phase 4-M の独立検証（GMLを shapely なしで読む期待値）を、**Loader を通る Provider** で実行 | 9,366（比較 9,297） | 独立検証 `point_equals_independent` 9,297・失敗0。各地点の Loader と全件メモリの結果 9,297/9,297 一致 |
| 全構成の全頂点・外接矩形の4角と倍精度の内外1ステップ・R-tree（32ビット）の角・辺の中点と両側（キャッシュなし） | 813,222 | 差異0（`inside` 298,476・`on_boundary` 504,999・`pending_geometry` 74,331）、Loader の誤り0 |
| 同上（キャッシュあり、64MiB） | 813,222 | 差異0、命中率97.8% |
| 16スレッド同時、キャッシュ256KiB（追い出し106,548回）、接続4・検索の枠8 | 60,000 | 差異0、誤り0（FIFO化の後） |
| 2ソース（同じ形状を別の `source_id` で複製した計測用の索引）を1つの Session で | 40,000 | 差異0 |
| 巨大な構成（洪水の有効な最大の構成、22,715頂点・WKB 365KB）を1構成の索引に。キャッシュ1MiB（入らない） | 500 | 差異0、全件キャッシュに入れずに処理。予約の枠を必要量より1バイト小さくすると索引を開かない（`index_exceeds_transient_budget`） |

- R-tree の丸めの境界: 構築時に全行で「R-tree の矩形 ⊇ 倍精度の矩形」を検査（実データの33,124行すべて成立）。倍精度の矩形の外側1ステップの地点（132,496点）は、判定保留の構成でも候補にならない（全件メモリの `bounds` の判定と同じ）。
- 判定保留（無効76構成）: 原典の形状と分類のまま保存し、`pending_geometry` として全件メモリと同じ地点で返る。

### 7.2 合成データの契約テスト（`tests/contract/test_regional_index_loader.py`、35件。20回の繰返しで安定）

レイアウト（R-tree が正確な矩形を含む・丸めが実際に起きている、構築中・他の形式・同じ世代の再構築の拒否、旧世代の保持）、津波 v0.2 と v0.1 の行の一致・形式の相互拒否・構築失敗時の旧世代の保持、全件メモリとの一致（キャッシュなし／あり、頂点・辺・角・倍精度1ステップ・格子、2ソース、区域・境界上・判定保留のすべて）、判定保留の矩形を倍精度で判定、属性（欠けがあれば誤り）、同じソースの2世代を1リクエストに混ぜない、候補数・WKBの合計・予約の枠の上限、予約の枠より大きい構成の索引を開かない、キャッシュより大きい構成は一時だけ使う、開けない索引（なし・SHA-256・世代・形式・構築中）、読込み失敗・`MemoryError`、期限切れ・検索の枠の混雑、固定中の要素を追い出さない、枠と予約の到着順、固定中のバイト数の整合、同じ地点への32並列（オープン・SHA-256の計算がソースごとに1回、解析が構成ごとに1回）、地域を散らした12並列と極小のキャッシュ（全件一致、上限を超えない、終了時に固定0）、世代の切替（旧世代の参照中は閉じない、並行の切替で各応答が1世代だけ）、`prepare`、資源の設定（`conf/common` の読込み、撤回した当初案 16×64MiB・32×4×8MiB を含む不整合な設定で起動しない、環境で変えられない項目、範囲外、未知の項目、環境ファイルの厳格な検査）、依存の向き（Loader は `hererisk.common` だけをimport、Engine は Loader をimportしない、Provider・Location API は Loader・v0.2 を使わない）。

### 7.3 既存機能の回帰

全テスト: 1,425 passed・3 skipped（既存の全件と追加分35件）。津波Provider・洪水Provider・住所Provider・Location Resolver・Source Resolver・Polygon Engine・Location API の応答は変えていない。変えた既存のコードは3か所だけ:

- `tsunami.index`: 構成の行の導出を `component_rows` に切り出した（v0.1 の出力は同じ。v0.1 の既存テストがすべて通る）。`build-v2` サブコマンドを追加。
- `common.config`: Configuration Manager に `common` スコープ（`conf/common/<kind>.json`）を追加し、許可集合に `location-resources` を加えた（既存の `api` スコープの解決は同じ）。
- `tests/contract/test_polygon_validity_relation.py`: Polygon Engine の利用者の許可集合に、v0.2 の構築と Loader を加えた（洪水は引き続き使わないことを検査）。

## 8. 計測

条件: `docker run -m 1g --memory-swap 1g`（`hererisk-app:local`、Python 3.14.3・shapely 2.2.0・GEOS 3.14.1、aarch64 Linux on Mac、10 CPU）。1計測1プロセス。メモリは `VmRSS`／`VmHWM` と cgroup v2 の `memory.current`・`memory.peak`・`memory.stat`（`anon`・`file`）。ツール: `python -m hererisk.research.loader_measure`（`synth`・`points`・`run`・`mbase`・`kfactor`・`candsum`・`sqlite`・`soak`・`sweep`）。合成ソースは東京の津波の行を経度方向に1ソースあたり4度ずらした計測専用の複製（登録しない）。全数値は [loader-4n4-summary.json](../research/nationwide-v0.1/loader-4n4-summary.json)。

### 8.1 索引の構築・大きさ

| 索引 | 構築（コンテナ） | ファイル | 構成 | 最大WKB |
|---|---|---|---|---|
| 津波 v0.1（既存） | 2.3秒 | 15.7MB | 33,124 | 22,469バイト |
| 津波 v0.2（R-tree、ソース×世代） | 3.5秒（SHA-256・行の検査・`quick_check` を含む） | 17.6MB | 33,124 | 22,469バイト |
| 合成 47ソース | 35.8秒（Mac） | 計 573MB（12.2MB × 47） | 1,556,828 | — |

### 8.2 登録量の拡大（M-2・C-1）

各ソースの地点 2,000点（検査点から抽出、ソースごとにずらす）。`start` は Loader の作成または全件メモリの索引の作成。`warm` は2周目の逐次検索の後。HWM は32並列の後のピーク（測定用の地点の列を含む）。

| 登録 | 索引 | 方式 | 起動 | 起動後RSS | 逐次の後 | 32並列後 HWM | 逐次 中央値 / p95（温） | 
|---|---|---|---|---|---|---|---|
| 1倍 | 11.6MiB | Loader | 0.03秒 | 52.4MiB | 52.9MiB | 69.5MiB | 0.106 / 0.149ms |
| 1倍 | | 全件メモリ | 0.15秒 | 83.6MiB | 83.9MiB | 84.8MiB | 0.014 / 0.022ms |
| 5倍 | 58.2MiB | Loader | 0.08秒 | 52.5MiB | 72.6MiB | 109.4MiB | 0.094 / 0.131ms |
| 5倍 | | 全件メモリ | 0.69秒 | 227.4MiB | 227.7MiB | 232.0MiB | 0.013 / 0.021ms |
| 10倍 | 116.3MiB | Loader | 0.14秒 | 53.3MiB | 96.6MiB | 136.8MiB | 0.125 / 0.411ms |
| 10倍 | | 全件メモリ | 1.32秒 | 404.4MiB | 404.8MiB | 416.8MiB | 0.014 / 0.026ms |
| 47倍 | 546.8MiB | Loader | 0.61秒 | 61.3MiB | 138.3MiB | 244.7MiB | 0.180 / 0.370ms |
| 47倍 | | 全件メモリ | — | — | — | — | **1GBのコンテナで強制終了（exit 137）** |

- Loader の起動後の常駐は登録量によらず 52〜61MiB（47倍の差 8.9MiB は測定用の地点の列 94,000点）。逐次の後の増加は形状キャッシュ（上限 64MiB の設定で計測。47倍で上限に達し 64.0MiB）で、上限で止まる。全件メモリは登録量に比例し（1倍 84 → 10倍 404MiB）、47倍は起動できない。
- **同じ地点の集合**（ソース01の2,000点だけ）で登録量だけを変えると、Loader は 1倍 52.5 → 47倍 52.7MiB（逐次の後 53.6 → 53.7MiB、HWM 72.2 → 72.3MiB）。全件メモリは 10倍で 403.3MiB。
- 並列の HWM の増加の一部は glibc のスレッドごとのメモリ領域（arena）: 47倍・32並列で `MALLOC_ARENA_MAX=2` にすると HWM 244.7 → 180.4MiB（計測だけ。採用しない。8.6節）。
- 512MBのコンテナ（47倍・32並列）でも強制終了しない。cgroup の `file`（索引のページキャッシュ）は 450 → 123MiB に回収された（`anon` 383MiB は同程度）。待ちの超過が 32並列で 12件／94,000（0.013%）。
- 結果は全条件で逐次と全件一致（8・32並列とも、誤り0）。

### 8.3 MB-1〜MB-4

**MB-1 `M_base`（起動後・検索前、1構成1プロセス）**

| 構成 | RSS | HWM | cgroup anon |
|---|---|---|---|
| Python＋ライブラリ（import のみ） | 52.5MiB | 52.5 | 30.9 |
| 住所（Location API） | 172.4 | 186.9 | 149.0 |
| 住所＋洪水（全件メモリ） | 500.4 | 500.4 | 476.0 |
| 住所＋津波（現行の全件メモリ） | 259.0 | 294.1 | 234.5 |
| 住所＋洪水＋津波（現行の全構成） | 611.3 | 645.2 | 586.9 |
| Location Resolver（東京＋神奈川のN03索引）＋ Loader（ハンドル1） | 52.7 | 55.0 | 30.6 |
| Location Resolver ＋ Loader（ハンドル47） | 52.7 | 55.1 | 30.7 |
| **4-N.5 の構成**: 住所＋洪水＋Location Resolver＋Loader（津波 v0.2） | **502.2** | 502.2 | 477.8 |

- 津波を Loader に切り替えると、現行の全構成より約109MiB（HWM 143MiB）下がる見込み（津波Providerの全件メモリと N03 の結合の分）。残る 500MiB の大半は洪水（4-N.6 で Loader に移す）と住所。

**MB-2 展開の倍率 `k`（glibc `mallinfo2`、各形状を複数個同時に保持して計測。津波と洪水の索引から頂点数の区分ごとに抽出、有効・無効の両方）**

| 頂点数 | 件数 | WKB の最大 | 展開/WKB 中央値 | 最大 | `prepare` あり 最大 |
|---|---|---|---|---|---|
| 100未満 | 300 | 1,341バイト | 3.61 | 5.14（小さい形状は固定分が支配） | 5.61 |
| 100〜1,000 | 300 | 15.7KB | 1.59 | 1.90 | 1.97 |
| 1,000〜1万 | 152 | 155KB | 1.59 | 1.83 | 1.88 |
| 1万〜10万 | 105 | 1.55MB | 1.67 | 1.90 | 1.93 |
| 10万以上 | 8 | 5.85MB（洪水の最大、無効） | 1.71 | 1.73 | 1.74 |

- 包絡: **展開後 ≤ 1.903 × WKB ＋ 302バイト**（865構成すべて）。Engine の `ComponentIndex` は候補1件あたり約80バイト。採用: `k` = 2.0、固定分 1,024バイト。`prepare` は使わない（現在の Engine と同じ。使うと最大で約3%増）。
- WKB のバイト数と展開後のメモリは別の量として扱う（予約・キャッシュは展開後の推定で数える）。

**MB-3 地点ごとの候補のWKBの合計（倍精度の矩形が地点を含む構成）**

| 地点 | 件数 | 候補 中央値 / p95 / 最大 | WKB 中央値 / p95 / p99 / 最大 |
|---|---|---|---|
| 津波の検査点 | 9,366 | 1 / 4 / 7 | 282B / 8.9KB / 39.9KB / 52.5KB |
| 津波の構成の矩形内の一様乱数 | 5,000 | 1 / 3 / 6 | 189B / 8.7KB / 40.0KB / 52.4KB |
| 洪水の601地点（洪水の正式索引、読取専用） | 601 | 6 / 14 / 20 | 1.40MB / 17.6MB / 21.6MB / **23.2MB** |
| N03（4-N.2 の計測、東京＋神奈川） | 60,601 | 2 / 4 / 16 | 157KB / 735KB / — / 752KB |

**MB-4 SQLite のページキャッシュ（47ソース、接続ごとに自分のソースの全ページを読む）**

| 接続 × `cache_size` | 開いた直後の増加/接続 | 読込み後の増加/接続 | anon の増加 |
|---|---|---|---|
| 8 × 2MiB | 0KiB | 1,596KiB | 12.5MiB |
| 8 × 8MiB | 0KiB | 7,977KiB | 62.3MiB |
| 32 × 2MiB | 4KiB | 2,041KiB | 63.8MiB |
| 32 × 8MiB | 15KiB | 8,426KiB | **263.3MiB** |

- 1接続のメモリは `cache_size` の全量まで増える（＋最大233KiB）。だから `S_sqlite` は「プロセス全体の接続数 × 1接続のキャッシュ」で数える。撤回した当初案（32×4×8MiB）は 1GiB 相当になる。
- 索引のファイルのページキャッシュは cgroup の `file` に計上される（`memory.current` に含まれる）が、上限の下では回収され、強制終了の原因にならなかった（8.2節の512MBのコンテナ）。予算の式は回収されないメモリ（`anon`、RSS）を対象にし、ページキャッシュを含めない。

### 8.4 応答時間（キャッシュの有無・並列）

| 条件 | 中央値 | p95 | p99 | 最大 |
|---|---|---|---|---|
| 全件メモリ（1ソース、温） | 0.014ms | 0.022ms | — | 0.10ms |
| Loader キャッシュなし（1ソース、MB-9） | 0.153ms | 0.320ms | 0.495ms | 14.1ms |
| Loader キャッシュ 16MiB（1ソース、命中率85%） | 0.081ms | 0.181ms | 0.271ms | 17.9ms |
| Loader キャッシュ 16MiB（10ソース、命中率37%） | 0.183ms | 0.489ms | 0.629ms | 11.1ms |
| Loader 初回（冷えた状態、索引のオープンと SHA-256 を含む） | — | — | — | 14.9〜24.9ms |

- 省メモリ化に伴う速度の低下: 温まった状態で全件メモリの約6〜11倍（0.014 → 0.08〜0.15ms）。1ハザードの目標（p95 100ms、設計 9.1節の案）の内側で、Orchestrator の期限2秒に対して無視できる。**応答時間を理由に全件メモリロードに戻さない。**
- 最大値の10〜25ms は最初の1回（索引のオープン・SHA-256）。起動時に `prepare` すれば要求の経路から外れる。
- 並列の処理量（47倍、温）: 逐次 5,570件/秒、8並列 2,099件/秒、32並列 1,831件/秒（全件メモリも逐次 71,000件/秒 → 並列 約20,000件/秒）。PythonのGILのため、スレッドでは処理量が増えない。

### 8.5 MB-9 形状キャッシュの大きさ

| ソース | ストリーム | キャッシュ | 0 | 1MiB | 4MiB | 8MiB | 16MiB | 64MiB |
|---|---|---|---|---|---|---|---|---|
| 1 | 28,098（検査点を3周分の無作為の順） | 命中率 | 0% | 14% | 47% | 79% | **85%（上限）** | 85% |
| | | 中央値 | 0.153ms | 0.146 | 0.116 | 0.093 | 0.081 | 0.079 |
| 10 | 60,000 | 命中率 | 0% | — | 10% | — | 37% | 76%（上限、41.4MiB） |
| | | 中央値 | 0.256ms | — | 0.253 | — | 0.183 | 0.148 |

- キャッシュは補助で、命中率0%でも中央値 0.15〜0.26ms。結果はキャッシュの大きさによらず同じ（7.1節）。
- 登録したソースが増えたら、命中率と RSS を見て `loader.geometry_cache_bytes` を環境の値で増やす（コードは変えない）。

### 8.6 MB-5 断片化・返らないメモリ `F`

47ソース、32スレッド、形状キャッシュ 1MiB（追い出し 799,252回）、10分、接続24。生きているデータの見積り（キャッシュ 1.0MiB ＋ 予約の最大 231KiB）は一定。

| 時点 | RSS | 備考 |
|---|---|---|
| スレッド開始前（Loader・期待値の計算の後） | 105.0MiB | |
| 開始後の最初の採取（15秒） | 175MiB | |
| 10分後 | 176.3MiB（HWM 175.5、anon 153.1） | 659,507検索、差異0、誤り0 |

- **時間とともに増えない**（175 → 176MiB）。スレッド開始で増える約71MiB が、32スレッドのスタックと glibc のスレッドごとのメモリ領域（`MALLOC_ARENA_MAX=2` では約10MiB、8.2節）で、これを `F` とし、切り上げて **80MiB** とした（第6章）。
- 計測中に直した計測側の問題: 最初の MB-5 は 10分で 173 → 212MiB 増えたが、原因は**計測ツールが検索ごとに応答時間を1件ずつリストに保持していたこと**（増加量が検索数 × 約40バイトに一致）。保持する件数を固定（20,000件の無作為抽出）にした後は一定（上表）。Loader の漏れではない。
- 47ソースを地域を散らして検索した10分（C-2、キャッシュ 16MiB）も 177 → 179MiB で一定、685,046検索、差異0、誤り0。

### 8.7 MB-6 決めた既定値での負荷試験（30分）・C の試験

**MB-6**: 第6章の既定値、1GBのコンテナ。**4-N.5 の構成のプロセス**（Location API の住所＋洪水を全件メモリで保持し、要求の20%で呼ぶ）で、全要求が実データの津波 v0.2 を Loader で検索。32スレッド、30%を50の地点に集中、30分。

| 項目 | 結果 |
|---|---|
| Loader の検索 | 2,888,360件、**逐次の結果と全件一致**、誤り0（待ちの超過・予約の超過 0） |
| Location API の要求 | 579,592件、すべて HTTP 200 |
| RSS | 開始前 563.5MiB → 最大 **669.5MiB**（30分間 664 → 669MiB で一定）。**`B_process` 716MiB 以内** |
| cgroup | `anon` 最大 644.6MiB。`memory.current`・`memory.peak` は 1,024MiB に達したが、差は索引・原典のページキャッシュ（`file` 369MiB、回収される）で、強制終了なし |
| Loader | 開いた索引1、接続8（作り直しなし）、キャッシュ 9.9MiB・命中率 99.86%、予約の最大 105.8KiB |
| 応答時間（飽和の負荷） | 中央値 18.7ms、p95 31.0ms、p99 44.0ms、最大 409ms（32スレッドが休まず要求する GIL の競合。8.4節） |

- 予算の式の合計 658MiB に対し、実測の最大 669.5MiB（計測ツールの地点の列・期待値の表 約20〜30MiB を含む）。
- 9.1節の既存の不具合を避けるため、ツールの側で並列の前に1回だけ要求した。

**C の試験（1GBのコンテナ、すべて結果は逐次と全件一致、差異0）**。C-5・C-6・接続の混雑は計測ツールの修正（8.6節）の前の実行で、結果と誤りの件数は有効、RSS は参考にしない。

| No | 試験 | 条件 | 結果 |
|---|---|---|---|
| C-1 | 登録量の拡大 | 8.2節 | 起動後の常駐が登録量によらない |
| C-2 | 異なる地域への分散 | 47ソース・32スレッド・10分 | 685,046検索、RSS 一定（177〜179MiB）、誤り0 |
| C-3 | 同じ地点への集中 | 契約テスト（32並列）、MB-6（30%集中） | オープン・SHA-256 はソースごとに1回、解析は構成ごとに1回（single-flight） |
| C-4 | 小さいキャッシュ | 1MiB・47ソース・32スレッド・10分（MB-5） | 659,507検索、追い出し 799,252回、上限超過なし |
| C-5 | 索引の切替中 | 10ソース、ソース01の世代を2秒ごとに切替、32スレッド・3分 | 294,309検索、両世代で各約11,300件、各応答は1世代だけ、旧世代は参照中に閉じない |
| C-6 | 同時検索の枠を超える | 予約の枠 96KiB・同時16・待ち0.05秒、2分 | 120,282件成功・差異0。`transient_budget_exceeded` 102・`search_busy` 48・`connection_busy` 132 はすべて明示的な誤り。予約の最大は 96.0KiB ちょうど（超えない） |
| — | 接続プールの混雑 | 接続2・同時16、2分 | 80,000件成功・差異0、`connection_busy` 28、接続の最大2 |
| — | 読込み失敗 | 契約テスト（WKB の解析失敗・`MemoryError`・索引なし・壊れた索引） | `LoaderError`、部分的な結果なし、予約・固定が残らない |
| C-7 | 2インスタンス | 未実施（同じ索引を読む別プロセスは互いに独立。Redis 等なし） | 4-N.8 以降 |

## 9. 未解決事項・制約

| No | 事項 | 扱い |
|---|---|---|
| L-1 | 第6章の既定値・`r` = 0.7 は**案**（O-10）。承認まで `status: proposed_pending_owner_approval` | OWNER判断 |
| L-2 | **洪水（4-N.6）の `R_transient`**: 地点ごとの候補のWKBは最大23.2MB（展開 約47MB）、p95 17.6MB。同時8件を p95 で受けるには約280MiB。洪水を Loader に移すと `M_base` から洪水の全件メモリ（約330MiB）が外れるので、1GBで成立する見込みだが**未検証**。既定値の 16MiB では洪水の地点の多くが `transient_budget_exceeded` になる（洪水はまだ Loader を使わないので、現在の動作には影響しない） | 4-N.6 で MB-3・MB-6 を洪水で再計測し、値を決め直す |
| L-3 | 判定保留の巨大な構成（洪水の最大 WKB 5.8MB、無効）も展開している。Engine は判定保留に `bounds` しか使わないので、外接矩形だけを渡せば展開は不要 | Engine の契約に「矩形だけの判定保留の候補」を足すかを 4-N.6 で検討（今回は Engine を変えない） |
| L-4 | Python のスレッドでは処理量が増えない（8.4節）。CPU はプロセス・インスタンスで増やす設計（第16章）だが、複数プロセスでの計測は未実施 | 4-N.8 / スケールアウトの段階 |
| L-5 | glibc のスレッドごとのメモリ領域（arena）が並列時の RSS を増やす（32並列で約64MiB）。`MALLOC_ARENA_MAX` は計測だけで採用しない（設計 MB-5）。`F` に含めた | 採否は OWNER 判断（運用の環境変数） |
| L-6 | `LoaderBusy`・`LoaderLimit` を Location API の応答でどう表すか（`provider_failed` / `timeout` / 新しい誤りコード） | O-11、4-N.5 |
| L-7 | 世代: ローカルの構築IDだけ。公開世代・承認状態・旧世代の削除時期（O-12）、複数インスタンスの切替（O-13）は Data Publish / Registry の未決定事項のまま。`layout.describe` はローカル検証用で、公開済みの参照を作らない | Data Publish の詳細設計 |
| L-8 | 索引のオープン時の SHA-256 は、ファイルの大きさに比例する（12MB で約15ms、洪水の 200MB 級で約0.4秒の見込み）。同じファイルの再オープンは計算しない | 起動時に `prepare`（4-N.5）。O-7 |
| L-9 | 住所Providerは全件メモリのまま（172MiB）。`C_admin` は 4-N.2 の計測からの見積り（Resolver を負荷の下で再計測していない） | 4-N.7 で解消（住所の市区町村判定を Location Resolver へ。常駐 174MB → 57MB） |
| L-10 | cgroup の `memory.current`・`memory.peak` は索引のページキャッシュ（`file`）を含む。監視は `anon`・RSS で見る | 運用の監視項目 |
| L-11 | VPS（x86_64・低速ディスク）、実際の全国データ（47都道府県の実データ）での計測は未実施。合成ソースは同じ形状の複製 | 実データの登録時 |
| L-12 | 多数のソースに地点が散らばると、接続の作り直しが多い（47ソース・接続24で、10分に約44万回）。結果・メモリには影響しない（8.6節で RSS は一定）が、飽和時の応答時間を延ばす。現在の登録（津波1ソース）では起きない | ソースが増えたら `loader.max_connections` を環境の値で増やす（接続あたり約0.75MiB）。必要なら接続をソース間で使い回す方式を検討 |
| L-13 | 既存の Provider の準備済みの形状の同時の初回利用によるヒープ破損・ハング（9.1節） | **Phase 4-N.4.1 で修正**（11.1節） |

### 9.1 既存の不具合の発見（サービスに影響。**Phase 4-N.4.1 で修正済み、11.1節**）

MB-6 の準備中に、Location API（住所＋洪水）と Loader を同じプロセスで並列に動かすと、プロセスが glibc のヒープ破損の検査で異常終了した（`tcache_thread_shutdown(): unaligned tcache chunk detected`、`corrupted size vs. prev_size`、Segmentation fault）。

- 切り分け: Location API だけ 3/3 正常（計126万要求）、Location API＋Loader 5/6 異常終了（キャッシュなしでも発生）、Loader だけは一度も異常終了しない（計約300万検索）。異常終了の瞬間に落ちたスレッドは、**既存の `flood_provider._Region.relation` の `shapely.dwithin`** で、Loader のスレッドは索引の SHA-256（`hashlib`）を計算していただけだった（`-X faulthandler`）。発生は起動直後、複数のスレッドが**初めて同時に**地域の形状を使う時点。
- 原因: 既存の3か所 — `flood_provider._Region`・`tsunami_provider._Region`（対象地域の結合）、`n03_municipality.N03Municipalities`（住所Providerの市区町村）— が形状を `shapely.prepare` し、Orchestrator のスレッドから共有する。GEOS は準備済みの形状の内部の索引を**最初の利用時に作る**ため、最初の利用が同時になるとヒープが壊れる。Loader・SQLite なしの最小の再現（`python -X faulthandler -m hererisk.research.prepared_race --n03 <N03> --pref 13 --mode prepared`）で異常終了（または全スレッドが `dwithin` の中で停止するハング）し、準備の直後に1回だけ単独で使う（`--mode warmed`）と40回とも正常。Location API＋Loader の試験でも、異常終了のほかに1件がハングした（全スレッドが洪水の `_Region` と住所の `N03Municipalities.locate` の `dwithin` の中）。
- 影響: 現在の Location API で、起動直後に同時に来た要求（`ThreadingHTTPServer` と Orchestrator のスレッド）でプロセス全体が落ちうる。Location API だけの試験で起きなかったのは、発生が最初の同時利用のタイミングに依存するため（確率的）。
- **本工程の指示で洪水・津波・住所Providerは変更しないため、修正していない**。修正案（OWNER判断）: 3か所とも `prepare` の直後に1回だけ `dwithin`・`contains` を呼んで内部の索引を作っておく（2行）、または `prepare` をやめる。Loader は形状を `prepare` しない（テストで確認）。Location Resolver も `prepare` を使わない。
- MB-6 の計測では、ツールの側で起動後に1回だけ要求してから並列を始めた（修正案と同じ回避。製品のコードは変えていない）。

## 10. 次工程（4-N.5 津波Providerの切替）への引継ぎ

0. 9.1節の不具合は Phase 4-N.4.1 で修正した（11.1節）。4-N.5 以降も、共有する形状に `shapely.prepare` を使う場合は同じ鍵で守る（テスト `test_prepared_geometry_lock.py` が検査する）。
1. **OWNER の承認が先**: `conf/common/location-resources.json` の既定値（第6章、`status: proposed_pending_owner_approval`）、余裕の比率 `r`（O-10）、待ちの超過の応答の表し方（O-11）。
2. 津波Providerの起動時: v0.2 索引を `tsunami build-v2` で作り、登録（`tsunami_sources`）と v0.2 の `meta.registration`・原典ZIPの SHA-256 を照合（現在の v0.1 と同じ照合を v0.2 の meta で行う）、`layout.describe` ではなく**照合済みの `IndexRef`** を Source Resolver の `SourceEntry.index` に入れ、`loader.prepare(refs)` で開いて検査する。照合に失敗したら起動しない。
3. リクエスト時: Orchestrator の期限（2秒）の残りを `deadline` に渡す。`Location Resolver → Source Resolver → loader.session(選んだソースの IndexRef) → candidates → ComponentIndex → attributes`。属性は `attributes` の `depth_label`・`kind`（現在の `self._attrs` の代わり）。`LoaderError` は、そのセクションの `error`（`provider_failed` か新しい理由かは O-11）。`no_match` にしない。
4. 回帰の基準: Phase 4-M の独立検証（9,297地点）、`tests/contract/test_tsunami_provider.py` の全件、接続あり／なしの一致、本書 7.1節の全件比較（Provider の応答のJSONが v0.1 の Provider と全地点で同じ）。対象地域の関係は Source Resolver 経由になり、原典のN03の微小な隙間の周りだけ `inside` → `boundary` が起こりうる（ADR-003、4-N.3 で85点を確認済み）。
5. コンテナ: 現在のイメージ（`deploy/app/Dockerfile`）は `conf/common/` を含まない（Loader を使う Provider がまだないため変えていない）。4-N.5 で `conf/common` をイメージに入れ、`env/` の環境の値をマウントする。
6. 計測: M-1・M-3（本書第8章の方法、`loader_measure run` / `mbase`）。4-N.5 の構成の `M_base` は、洪水がまだ全件メモリのため大きい（第8章）。
7. 4-N.6（洪水）に向けて: 洪水の地点ごとの候補のWKBは最大23.2MB（第8章 MB-3）で、`R_transient` と1GBのコンテナの成立性を左右する。判定保留の巨大な構成（WKB 5.8MB）も展開している（Engine が `bounds` しか使わないため、外接矩形だけを渡す方法は Engine の契約の追加として 4-N.6 で検討）。

## 11. Phase 4-N.4.1 安定化・監査（2026-11-27、基準 `83586f8`）

### 11.1 準備済みの形状の並列利用（9.1節の修正）

**原因**: GEOS は準備済み（`shapely.prepare`）の形状の内部の索引（点の所在の索引・辺の距離の索引など）を、**演算の種類と経路ごとに、最初に使われたときに作る**。共有した形状を複数のスレッドが同時に初めて使うと、同じ索引を同時に作り、ヒープが壊れる・ハングする・メモリを使い果たす。shapely のドキュメントはスレッド安全性を記載していない。

**対象**（製品のコードで、共有する形状を `prepare` する所はこの3か所だけ。テストで検査）: `flood_provider._Region.relation`、`tsunami_provider._Region.relation`、`n03_municipality.N03Municipalities.locate`（住所）。`flood.verify` の `prepare` は1スレッドのオフラインの検査で対象外。

**修正前の再現**（1GB / 2GB のコンテナ、`-X faulthandler`）:

| 試験 | 修正前 |
|---|---|
| 最小の再現 `research.prepared_race --mode prepared`（N03 の結合、16スレッド） | ハング（25分、13スレッドが `dwithin`・`contains` の中で停止）・異常終了 |
| 製品のクラスを反復ごとに作り直し16スレッドで初回利用（洪水・津波の `_Region`、`N03Municipalities`）、30反復 × 6回 | **6/6 失敗**（Segmentation fault 5、ハング 1） |
| Location API（住所＋洪水＋津波、現行の構成）を起動し、直後に32スレッドで計1,280要求、12回 | **12/12 強制終了**（`OOMKilled=true`。起動だけなら最大 RSS 644MiB で正常） |

**対策の比較**（最小の再現、各4回、16スレッド × 40反復、1回の呼出しの中央値 / p95）:

| 方式 | 結果 | 時間 | 評価 |
|---|---|---|---|
| 単純な事前利用（内側の1点だけ） | 4/4 生存 | 0.02 / **80ms** | p95 が高いのは、他の経路の索引がまだ並列の初回利用で作られているため。**不完全（偶然の生存）** |
| 全経路の点で事前利用（内側・中央・境界の外・外接矩形の外） | 4/4 | 0.02〜0.07 / 1.5〜2.2ms | 選んだ点の経路だけを保証。GEOS の内部の経路に依存し、壊れやすい |
| `prepare` をやめる | 2/2 | 2.7 / 20ms | 安全だが約100倍遅い（N03 の結合は約48万頂点） |
| **鍵で1スレッドずつ使う（採用）** | 4/4 | 1.8 / 150ms（16スレッドの同時の集中時） | GEOS が何をいつ作るかによらず安全。判定の述語は同じで結果は変わらない |

**修正**: 3つのクラスに `threading.Lock` を1つずつ持たせ、準備済みの形状を使う処理（`relation` の本体、`locate` の R-tree の検索と判定）を鍵の中で行う（計3ファイル、各数行）。判定の規則・形状・`prepare` 自体は変えていない。

**修正後の検証**:

| 試験 | 修正後 |
|---|---|
| 製品のクラス、30反復 × 12回（2系統の並列） | **12/12 正常**、各地点の答えは全スレッド・全反復で1つ |
| Location API の起動直後の32スレッド、12回 | **12/12 正常**、計15,360要求すべて HTTP 200。最大 RSS 817〜842MiB（準備済みの索引が1回だけ作られる） |
| 既存の回帰テスト（洪水・津波・住所・Location API を含む全件） | 1,433 passed・3 skipped |
| 追加のテスト `test_prepared_geometry_lock.py`（5件） | 3つのクラスで、準備済みの形状の全利用が鍵の中であること（記録する鍵と AST の検査）、答えが同じこと、他の製品のモジュールが共有する形状を `prepare` しないこと |

- 鍵による直列化の費用: 鍵の中の処理は温まった後で1回 約0.02ms。起動直後の最初の利用だけ、1つのスレッドが索引を作る間（最大で約0.1〜0.2秒）、他は待つ。
- 注意（予算）: 準備済みの索引は**最初の要求で作られる**ため、起動直後の `M_base`（MB-1）には入らない。MB-6（8.7節、最大 669.5MiB）は最初の要求の後から計測しているので含む。現行の全構成（住所＋洪水＋津波）では最大 RSS が約840MiB になる。

### 11.2 Regional Index Loader の監査

| No | 観点 | 監査の結果 | 対応 |
|---|---|---|---|
| A-1 | 利用中の Session と `loader.close()` の競合 | **問題あり**: `close()` が参照中のハンドルも閉じ、閉じた後も新しい Session が索引を開き直せた | 修正: `close()` 後の新しい Session・ハンドルは `LoaderError("loader_closed")`。参照のないハンドルはすぐ閉じ、参照中のものは最後の Session の終了時に閉じる（その間の候補の取得は有効）。テスト `test_close_refuses_new_sessions_and_keeps_active_ones_valid` |
| A-2 | single-flight の例外時の解放 | 形状の読込み: 失敗で鍵を解放し、待つ側すべてが誤りを受け取り、再度読める（テストを追加して確認、修正不要）。索引のオープン: 解放は正しいが、**同じ例外オブジェクトを複数のスレッドで送出**していた（traceback が混ざる） | 修正: 待つ側ごとに新しい例外を作る。テスト2件 |
| A-3 | キャッシュに入らない形状のメモリ | その Session の予約に計上され、Session の終了で返す。**呼出し側が Session の後も候補を保持すると、生きているメモリが計上から外れる**（契約に未記載だった） | `Session.candidates` の契約に「候補とそこから作ったもの（Engine の索引など）は Session の中だけで使う」と明記。4-N.5 の Provider はこれを守る（属性の読込みも Session の中） |
| A-4 | 一時メモリ予約の過不足 | 予約は読む前に、ない形状は `k × WKB + 固定分`、ある形状は固定分。キャッシュに入った分だけ予約を戻す。待つ側が共有の結果を受けた場合も自分の予約で数える（二重に戻さない）。全試験で終了時 `used = 0`、MB-6・C-6 で枠を超えない。過大: 固定分 1,024B は実測（約400B）より大きい（安全側） | 変更なし |
| A-5 | 索引世代の切替中の整合性 | 1 Session で同じソースの世代は1つ（2つ渡すと拒否）、キャッシュの鍵に世代、旧世代は参照中に閉じない。並行の切替の試験（契約テスト・C-5）で混在0 | 変更なし |
| A-6 | 多数同時アクセス時の待機・タイムアウト | 待ちはすべて `min(設定の待ち, 要求の残り時間)` で上限つき（検索の枠・オープン・予約・接続・形状の読込みの single-flight・ハンドル数の上限）。枠と予約は到着順。期限切れは開始前に `LoaderBusy`。SQLite の処理は期限で中断 | 変更なし |
| A-7 | 資源の上限を超えたときの不完全な成功の禁止 | `candidates` は全ソースを読み終えてから返し、途中の上限・失敗は例外。`attributes` は1件でも欠ければ例外。Session の終了で固定・予約・参照を必ず返す（例外時も） | 変更なし |

| A-1b | 索引のオープン中の `close()`（追加補正、11.4節） | **問題あり**: `acquire_handle` が `_closed` を確かめた後に `close()` されると、`_insert` が閉じた Loader にハンドルを登録し、その Session が検索できた。`_insert` でハンドル数の上限を待つ間の `close()` は待ちを終わらせなかった | 修正（11.4節） |

その他の確認: Session は1リクエスト1スレッド（スレッド間で共有しない、契約どおり）。`stats()` は鍵なしで読む参考値。`_verified`（SHA-256 の計算済みの記録）はファイルの数で上限がある。

### 11.3 未解決事項（Phase 4-N.4.1 の時点）

- 資源の設定 `conf/common/location-resources.json` は**OWNER 承認待ちの案のまま**（`status: proposed_pending_owner_approval`。本工程で変更していない）。
- 9章の L-1〜L-12 は未解決のまま。L-13 は修正済み。
- 鍵による直列化は、1つの地域（洪水・津波のソースごと、住所の N03 全体）の判定を1スレッドずつにする。現在の負荷では無視できるが、住所の N03 の判定は全要求で共有の鍵を通る。処理量の評価は 4-N.7（住所を Location Resolver へ移す）で行う。
- GEOS の準備済みの形状が、索引の作成後の読取りだけなら並列でも安全かは確かめていない（鍵で並列にしないので結果に影響しない）。
- Codex の独立監査（V-N2）に渡す対象: 本書第2〜5章・11章、`tests/contract/test_regional_index_loader.py`（40件）・`test_prepared_geometry_lock.py`（5件）、再現の道具 `research.prepared_race`（5方式）・`research.loader_compare`・`research.loader_measure`。

### 11.4 追加補正: 索引のオープン中の `close()`（2026-11-28、基準 `d515876`）

- 競合: `acquire_handle` は鍵の中で `_closed` を確かめてから、鍵の外で索引を開く（SHA-256・meta の検査）。その間に `close()` されても、`_insert` は `_closed` を確かめずにハンドルを登録していた。さらに `_insert` がハンドル数の上限（`max_open_indexes`）で待つ間は、`close()` の通知で起きても待ちを続け、期限まで待って `open_index_limit` で失敗した。
- 再現（修正前、先に追加したテストで失敗）:
  - `test_close_during_an_open_registers_no_handle_and_ends_every_waiter`: オープンの途中で `close()` → 所有者の Session が閉じた Loader で検索した（5件中1件 `searched`）。single-flight で待つ4件は再試行で `loader_closed`。
  - `test_close_while_waiting_for_a_free_index_slot_ends_the_wait`: 上限で待つ Session が `close()` 後も約1秒待って `open_index_limit`。
  - 無作為な時点の `close()`（12スレッド×6 Session、300反復）: `close()` の後に始まった検索の成功 185件、期限までの待ち（`open_index_limit` 767件・`index_open_busy` 784件）。
- 修正（`loader.py` の `_insert` のみ、2か所）: 登録の前（鍵の中）と上限の待ちから起きるたびに `_closed` を確かめ、閉じていれば `LoaderError("loader_closed")`。登録しないハンドルは接続を持たない（オープンの検査用の接続は `_open_handle` の中で閉じている）。既存の失敗の経路で `_opening` から外し、`op.error` に `loader_closed` を入れて待つ側を起こすので、single-flight で待つ側もそれぞれ新しい `LoaderError("loader_closed")` を受け取る。`close()` はすでに `notify_all` するので、上限で待つ側はすぐ終わる。
- 修正後: 2件のテストが PASS（Loader と鍵のテスト45件を20回繰り返し、すべて PASS）。無作為な時点の `close()` 300反復: `close()` の後の検索の成功0、誤りは `loader_closed` だけ、ハング0。各反復の終了時にハンドル・オープン中の記録・接続・一時メモリ予約・形状キャッシュ・検索の枠・オープンの枠はすべて0。
- 全テスト: 1,435 passed・3 skipped。1回目の全件実行で、無関係の `test_audit_regressions_r2.py::test_normal_and_rejected_operations_release_fds`（プロセス全体の fd 数を比べる。Loader のテストより前に実行される）が1回失敗。単独で3回・再度の全件実行で PASS（既存の不安定さ、本補正と無関係）。
- 判定・Polygon Engine・Provider・資源の設定（OWNER 承認待ちのまま）は変更していない。

## 12. Phase 4-N.4.2 V-N2 独立監査の指摘の是正（2026-11-28、基準 `b80c65b`）

監査報告: `workspace/reports/V-N2-audit-20261128.md`（Git 管理外。監査証拠は変更していない）。段階ごとに独立した変更・テスト。

### 12.1 第1段階: V-N2-01・V-N2-02（High）

**V-N2-01 アイドル回収でのハンドルの誤登録**
- 原因: `_insert(self, h, ...)` のアイドル回収の内包・ループが変数 `h` を上書きし、新しいハンドルではなく最後に閉じた旧ハンドルを `refs=1` で登録し、旧鍵の `_opening` の削除で `KeyError`。
- 修正: 回収の変数を `idle`・`victim` に分けた。登録の順序を「`_opening` から外す → `refs=1` → `_handles` に入れる（最後）」にし、登録の後に失敗する処理を置かない。失敗の経路の `_opening` の削除は `pop(key, None)`。
- テスト（修正前に失敗）: 回収0・1・3件で新しいソース、旧世代の回収と新しい世代の登録（閉じた世代は復活せず開き直す）、ハンドル数の上限3と9並列のオープン、回収と `close()` の競合。各テストで終了時に `_opening`・枠・予約・pin・参照・閉じたハンドルの残留なし。

**V-N2-02 キャッシュ登録の失敗での single-flight の残留**
- 原因: flight の後片付けの try が `loader()`（解析）だけを囲み、後の `_admit` の失敗で `_flights[key]` と未通知の `done` が残った。さらに、キャッシュが pin した後に Session の pin の記録（`list.append`）が失敗すると、pin が誰にも外されずに残る経路があった。
- 修正（`control.GeometryCache`）: flight の所有者は解析から登録・pin・flight の削除までを1つの try で持つ。失敗時は、部分的に登録した要素を外し、`used`・`pinned` を要素から数え直し、flight を失敗にして外し、待つ側全員を起こす（待つ側はそれぞれ新しい `LoaderError`。理由は MemoryError なら `memory`、LoaderError ならその理由、他は `read_failed`）。pin と呼出し側の pin の一覧への記録を同じ鍵の中で行い、記録に失敗したら pin を戻す（`pin(key, pins)`・`load(..., pins)`）。
- テスト（修正前に失敗）: MemoryError を `_admit`・`_Entry` の作成・pin・登録後の pin の後に注入、待つ側4件が有限時間（1秒未満）で `memory` を受け取る、Session の pin の記録の失敗（読込み時・キャッシュ命中時）。各テストで flight 0、`used`・`pinned` が要素の合計と一致、予約0、注入を外すと同じ形状を再び読めて結果が同じ。
- 監査の再現スクリプト `independent.py`（読取りのみで実行）: `idle_eviction` は `success`（登録は B のみ、閉じたハンドルなし）、`admission_memory_error` は1回目 `memory`・再試行 `success`・flight 0・pin 0。

### 12.2 第2段階: V-N2-03・04・05（メモリ制御）

計測: `python -m hererisk.research.load_peak`（`phases` / `loader` / `resolver`）。1GBのコンテナ（Python 3.14.3、GEOS 3.14.1、glibc）。各段階の前に `gc.collect()`・`malloc_trim(0)`、`/proc/self/clear_refs` で VmHWM を戻し、**ピーク＝段階中の VmHWM − 直前の VmRSS**（その段階の中だけで生きたものも含む）、**生存＝glibc の使用中バイトの差**。大きいブロックを再利用で隠さないよう `MALLOC_MMAP_THRESHOLD_=65536`。実測値: `docs/research/nationwide-v0.1/memory-4n42-summary.json`。

**V-N2-03 メモリの所有者・寿命・ピーク（1構成の読込み、`Session._load`）**

| 段階 | 所有者 | 寿命 | 実測（WKB の長さ W に対して） |
|---|---|---|---|
| 取得 `fetchone()` | SQLite が組み立てた BLOB（オーバーフローページ。ページキャッシュは `S_sqlite`）＋ Python の `bytes`（生の WKB） | SQLite の分は取得の間だけ、`bytes` は解析が戻るまで | ピーク ≈ 1.9〜2.2 W（両者が一瞬共存）、生存 1.0 W |
| 解析 `from_wkb` | GEOS の形状（＋解析の一時）、生の WKB はまだ生存 | 形状はキャッシュかその Session の終わりまで | 生の WKB の上に 1.3〜2.65 W |
| 解放 | 生の WKB とカーソル | 読込み関数から戻ったとき | −1.0 W |
| 読込み全体 | — | — | ピーク 2.3〜2.8 W（大きい形状）、中くらいの形状は割当ての一時で最大 4.6 W（≤ 1.22MiB の超過） |

常駐（展開後の形状）は WKB の長さより座標数・環の数で決まる（生存の実測）: 1座標 24.0 バイト（GEOS 3.14）＋環・部分1つ最大 216 バイト。単純な多角形 1.5 W、穴 900 個 1.69 W、24角形 4,900 個の MultiPolygon 2.0 W、**小さな三角形の穴 5,000 個 3.55 W、三角形 5,000 個の MultiPolygon 4.26 W**（4-N.4 の `k`=2.0 を超える）。

予約方式（`hererisk.common.memory.GeometryCost`。既定値は `conf/common` と同じ、テストで一致を検査）:

- 常駐 `resident(W, N) = 24 × N + 224 × P + 1,024`。`N` は行の `vertices`、`P = max(1, ⌈(W − 9 − 16N) / 4⌉)` は環・部分の数の上限（WKB は環ごとに4バイト、部分ごとに9バイト増える）。解析後に座標数が `vertices` と違えば `read_failed`（予約の前提を守る）。キャッシュの費用も同じ値。
- 読込みのピーク `read(W) = W + 64 + min(2.0 × W, 1.5MiB)`（生の WKB と一時）。Session の読込みは1件ずつなので、候補の中の最大の1つ分。
- 1回の `candidates`: キャッシュにある候補は固定分、ない候補は常駐の合計、＋読込みのピークの最大を、**WKB を読む前に**予約する。読込みが終わったら読込みのピークを返す。キャッシュに入った形状は常駐の分を予約からキャッシュへ移す（従来どおり）。失敗したら、その呼出しで予約した分をすぐ返す（返す候補がないため）。
- 属性: 返す行数 × 行の固定分（dict の大きさ＋値ごと 80 バイト）＋文字数 × 4 バイトを、値を読む前に予約し、Session の終わりまで保持する。
- 索引のオープン時: 構成の読込みのピーク（常駐＋読込み）の最大が `R_transient` を超える索引は開かない（SQL で全構成を走査）。

修正後の Loader（1GBのコンテナ、ピーク／計上（予約のピーク＋キャッシュの増加））: 巨大な多角形（30万頂点）0.86・0.56（キャッシュなし・あり）、重複した候補40件 0.97・0.53、3ソース 0.87・0.70、MultiPolygon 4,900部分 0.65・0.40、4スレッド×3ソース 0.33・0.29。**すべて 1 以下**。キャッシュなしの場合は、同じ検索を1回先に行い SQLite のページキャッシュ（`S_sqlite`）を満たしてから計測した（満たさないと 1.06 になり、超過分はページキャッシュの充填だった）。予約が枠を超える地点（20,000頂点×40件）は `transient_budget_exceeded`（部分的な結果なし）。修正前の監査の再現（30万頂点）: 予約 9,601,082 に対し生存 12,008,128 → 修正後の予約 13,574,229（読込みの間）、実際のピーク 11.6〜12.0MB。

**V-N2-04 Location Resolver のメモリの所有権と寿命**

- 候補の行を WKB なしで流し読みし、`resolver.max_candidates`（64）・`resolver.max_candidate_wkb_bytes`（4MiB）を超えたら `failed`（`too_many_candidates` / `candidate_bytes_exceeded`）。`fetchall()` で WKB を読まない。
- 形状を読む前に、`need = Σ常駐 + 最大の読込みのピーク + union_factor × Σ常駐 + union_fixed` を `resolver.reserved_bytes`（`C_admin`、16MiB）の枠（FIFO の `ByteBudget`）から予約する。待ちの上限は `acquire_wait_s`、超えたら `busy`。枠全体を超える地点は `failed`（`memory_limit`）。`MemoryError` は `failed`（`memory`）。1区域だけで枠・WKB の上限を超える索引では起動しない。
- 結合のピークの実測（東京＋神奈川の N03、区域の境界上の点、101点）: Σ常駐あたり最大 8.5 倍（WKB 合計 753KB の地点で 9.67MB）、小さい地点は固定分が主（最大 0.65MB）→ `union_factor` 9.0・`union_fixed_bytes` 1MiB。
- `ResolvedLocation` は候補の区域の id・WKB の長さ・頂点数・県コードだけを持ち、形状を持たない。形状は判定の関数の中だけで生き、関数から戻った後に予約を返す。`region_relation` は同じ索引から読み直す（同じ規則で予約）。Source Resolver への受渡しは id だけ。
- 修正後（実 N03、境界上と内側の 480点、各点で `resolve` と候補の県の集合ごとの `region_relation`）: 予約を超えた点 0、ピーク／予約の最大 0.951（候補3件、13.9MB／14.66MB）。全点が完了（`near_boundary` 434、`inside` 46）。最大の予約は 14.7MB で、16MiB の枠ではこのような地点は同時に1件（他は待つ・`busy`）。
- 監査の再現（接続1で結果20件を保持）: 修正前は別々の形状20個が生存 → 修正後は保持中の形状 0、予約 0（`independent.py` の該当行を形状の属性の数え方に合わせた写しで実行。監査証拠は変更していない）。

**V-N2-05 SQLite 接続の予算**

- 索引のオープンの検査の接続を Loader の接続プールから借りる（`ConnectionPool.acquire_unbound`。上限 `loader.max_connections` の中で数え、空きがなければ他のハンドルの空いた接続を閉じる、待ちは `open_wait_s`）。`PRAGMA cache_size` は他の接続と同じ設定値。検査の後・失敗時に閉じて数を戻す。
- 「接続の上限」の定義: **`loader.max_connections` = Loader のすべての SQLite 接続（検索・属性・索引のオープンの検査）**。Location Resolver の接続は `resolver.connections`（既定4、`PRAGMA cache_size` を設定）。`S_sqlite = (loader.max_connections + resolver.connections) × (sqlite_cache_kib + connection_fixed_bytes)` = 21MiB。既存 Provider（洪水の `_Index`、住所の `N03Municipalities`）の接続は `M_base`（計測値）に含まれ、この上限の外。SHA-256 の計算の読込みの区切り（1MiB × 同時のオープン数 2）は `M_base`・`F` の余裕の中（固定）。
- 同時に開く索引の検査は最大 `loader.max_concurrent_opens`（2）、その接続も上限の中。テスト: 上限1で検索の接続を使用中にすると検査は `connection_busy` で待つ（2本目を開かない）、空くと他のハンドルの空き接続を閉じて開く、ピーク1、キャッシュ −512、検査の失敗で接続が残らない。

### 12.3 第3段階: V-N2-06（契約の整合）

| 事項 | 確定した内容 | 反映 |
|---|---|---|
| `SourceEntry.index` の型 | `None` か、`IndexRef` の5項目（`source_id`＝エントリの値・`generation`・`path`・`sha256`・`index_format`、空でない文字列、他の項目なし）の Mapping | `source_resolver.INDEX_FIELDS`・`SourceRegistry` の検査（テスト: 項目の不足・余分・他のソース・型・空・Mapping でない） |
| `IndexRef` への変換の責務 | Provider（4-N.5）が `layout.IndexRef(**index)`（`path` を `Path` に）で作る。`location` のモジュールは Loader を import しない（既存の検査を維持） | 2.3節・Source Resolver 実装仕様 2節 |
| 登録スナップショットの不変性 | `SourceRegistry` が読取専用の写し（`MappingProxyType`、値は文字列）を持つ。登録後に呼出し側の dict を変えても変わらない。選択の結果は毎回新しい `dict` | テスト `test_index_reference_is_checked_frozen_and_copied` |
| `entries_from_registrations` | `indexes`（`source_id` → 参照）でソースごと。1つの参照を全ソースに付ける旧引数 `index` は廃止（呼出し側は研究用の道具とテストだけで、どれも渡していなかった） | テスト |
| `prepare` | `shapely.prepare`: Loader は共有する形状に使わない（IL-11 を改訂。採用するなら所有者ごとの鍵とテスト）。`loader.prepare(refs)`: 起動時に索引を開いて照合するだけ（4-N.5 で採用） | 契約 IL-11 |
| Session 内の寿命 | 候補・形状・`ComponentIndex`・`attributes` の結果は Session の中だけ。予約・pin・参照は Session の終わりに返す。実装は強制しない（Provider の責務、4-N.5 の監査項目） | 契約 IL-16、`Session.candidates` の docstring |

Source Resolver から正式な Provider への接続は行っていない（`index` は現在も `None`）。

### 12.4 回帰・再計測（修正後、1GBのコンテナ）

- 津波の実データ: 独立検証 9,297点（GML の独立判定と一致 9,297、Loader と全件メモリで 9,297 一致）、全頂点等 813,222点 × キャッシュなし／あり、16並列 60,000点、2ソース 40,000点: **差異0、Loader の誤り0**。
- 全国相当の合成（1ソース100地点、8/32並列）: 起動後 RSS 52.1・52.6・52.1MiB（1・10・47ソース）、32並列の後 56.6・77.0・113.9MiB、並列の比較は全件一致・誤り0。
- 代表負荷（住所＋洪水の Location API、津波は Loader、32スレッド、API 20%）: 60秒 74,312検索 差異0・誤り0・最大 RSS 643.3MiB。単独で実行した10分 686,608検索 差異0・**誤り0**・API 137,696件すべて正常・最大 RSS 648.3MiB・最大の待ち 97ms。30分（他の計測のコンテナと 4-N.4.1 の残ったコンテナ2つが同じホストで動作中）3,427,509検索 差異0・最大 RSS 658.0MiB（30分間でほぼ一定 653〜658）、明示的な誤り 183件（`search_busy` 178・`deadline` 5、最大の待ち 2.46秒。単独の10分では0のためホストの競合と判断。誤った結果は0）。
- cgroup の current は file を含み 1,019〜1,021MiB（anon 618〜632MiB、file 380〜398MiB）。OOM なし。anon と全体を分けて監視する必要がある。
- 全テスト: 1,473 passed・3 skipped。
- 実測値: `docs/research/nationwide-v0.1/memory-4n42-summary.json`。

## 13. Phase 4-N.4.3 V-N2-R1 残存 High の是正（2026-11-28、基準 `e9cae58`）

監査報告: `workspace/reports/V-N2-R1-audit-20261128.md`（Git 管理外。監査証拠は変更していない）。

### 13.1 第1段階: R1-H01 属性のメモリ予約

- 原因: 属性の予約を SQLite の `length()` で数えていた。TEXT の `length()` は最初の NUL までの文字数で、Python へ返す文字列は NUL の後も持つ。監査の再現（`"x\0" + "a" × 2,097,152`、枠 1MiB）は予約 352 バイトで成功し、2,097,195 バイトの文字列を返した。
- 修正: `octet_length()`（保存されたすべてのバイト。NUL を含む。値を読み込まずに求まる。実測: 8MiB × 20 行で追加のメモリ 0、6ms。`length(CAST(v AS BLOB))` は値を読み込み 8MB のピーク）で数える。SQLite 3.43 以上が必要（Loader の作成時に検査、`sqlite_too_old`。コンテナ 3.46.1、ホスト 3.51.3）。
- 型の定義: 共通 Loader が受け付ける属性は SQLite の NULL・INTEGER・REAL・TEXT（任意の UTF-8、NUL を含む）・BLOB。現在の正式索引（津波 v0.2）は TEXT と INTEGER だけ。属性は不透明なまま（NUL を拒否・切詰めしない）。
- 予約（値を読む前、500 → 100 件ごと）: 保持する分 = 行数 × 行の固定（dict の大きさ＋値ごと 80 バイト）＋ 4 × 保存バイト数（Python の文字列は1文字最大4バイト、UTF-8 は1文字1バイト以上）。読込みの間だけ = 最大の行の保存バイト数 × 1（SQLite が組み立てる写し）＋ 64KiB、行を読み終えたら返す。予約できなければ値を読む前に `LoaderLimit`（`transient_budget_exceeded`）/ `LoaderBusy`。読込み中の `MemoryError` は `LoaderError("memory")`（従来は素の MemoryError）。
- 実測（`load_peak attributes`、1GBのコンテナ、2MiB 級の値）: Python の生存 / 保存バイト ASCII 1.00・NUL 入り 1.00・日本語 0.67・Latin-1 0.50・UCS-4（絵文字1つ）4.00・BLOB 1.00。読込みのピーク / 保存バイト 1.40〜4.81（生存＋最大 0.94）。Loader 経由のピーク / 予約: ASCII・NUL・BLOB 0.38、日本語 0.33、Latin-1 0.29、UCS-4 **0.973**。
- 準備済みの文の寿命（同時に発見）: Python の `sqlite3` は接続ごとに準備済みの文を最大128個保持し、長さの違う IN の列ごとに別の文になる（実測: 300通りで 1接続 8.4MB、24接続なら 200MB 級が予算外）。属性の IN の列を 1・10・100 個に揃え（同じ参照で埋める）、Loader の接続の `cached_statements` を 16 にした。実測: 津波 v0.2 で 1,500 Session（ランダムな地点・1〜259件の属性）の後、1接続のメモリ 732KB ≤ 予算 768KiB（キャッシュ 512KiB ＋ 固定 256KiB）。
- テスト（修正前に NUL の場合が失敗）: NUL 入り・NUL なしの長い TEXT は値を読む前に拒否、8つの型で予約 ≥ Python の大きさ、読込み分を読込み後に返す、読込み失敗（SQLite・MemoryError）の後に Session が使え、閉じた後に何も残らない。監査の `regression.py`（読取りのみで実行）: `attribute_nul` は `transient_budget_exceeded`・予約0（修正前は 352 バイトで成功）。

### 13.2 第2段階: R1-H02 Location Resolver の union（設計の比較。**主要な是正は OWNER 判断待ち**）

**問題**: 予約 `Σ常駐 + 最大の読込み + 9 × Σ常駐 + 1MiB` は入力の大きさに比例するが、union の出力は Feature どうしの交差で増える。監査の再現（縦帯200本・横帯200本の2 Feature、各1,000座標、どちらも valid）は予約 4,516,947 バイトに対し、union の後の生存 13.8MB（市区町村と県の2回の union が同時に生存して 27.5MB）、出力 200,402座標・穴 39,601。同じ union の RSS のピークは 166MB。

**事前の計測**（`docs/research/nationwide-v0.1/r1-4n43-summary.json`）:

- union のピーク ÷（入力の頂点 N ＋ 2 × Feature 間で交わる線分の組 K）: 帯 20/60/200本で 452・561・520 バイト、実 N03 の最大の地点（N 47,056）で 350 バイト。小さい地点は固定分が主（最大 7.9KB/要素）。N と K で線形に抑えられる見込みは実測で支持される。
- 「内部が重ならない」ことの事前検査（`relate_pattern(a, b, "2********")`）は、帯 200本で検査自体のピークが 50MB（上限にならない）。実 N03（東京＋神奈川）の隣接 13,530 組のうち 21 組は数値上の微小な重なり（面積 0〜3.5e-15 度²）があり、「重なれば拒否」は実在の地点を失敗にする。
- 分離プロセス＋`RLIMIT_AS`（Linux）: 上限を超えると GEOSException で安全に失敗するが、上限は仮想アドレス空間で、RSS のピーク 166MB の帯 200本の union は 1GiB でようやく成功（128〜512MiB では失敗）。物理メモリの上限と対応しない。macOS では設定できない（`ValueError`）。ワーカー1つの基本 34MB はコンテナの予算に加わる。

| 観点 | A 局所演算（地点の周りで切って結合） | B union なし（原典の包含・辺の関係から判定） | C 演算前の複雑さの検査 | D 分離プロセスで演算 |
|---|---|---|---|---|
| 判定契約との一致 | **不一致を実測済み**（4-N.2: 20,601点で62点・35点が既存と違う。共有辺の作り直しで継ぎ目） | union と同じ答えの保証がない（数値的に一致しない共有辺・微小な重なり・隙間の扱いを再実装） | 受け入れた入力は今と同じ union を実行（一致） | 同じ union（一致） |
| 原典の不変 | 切取りは演算の中だけ（原典は不変）だが答えが変わる | 不変 | 不変 | 不変 |
| 内部境界・O-14 | 継ぎ目が残り内部境界が外縁になる | 微小な隙間・重なりの扱いを新たに決める必要 | 現行どおり（隙間は `boundary`） | 現行どおり |
| 穴・島・Multi・重複 | 切取りで変わる | 重複 Feature・重なりの規則が必要 | 現行どおり。重なりは K に数える | 現行どおり |
| メモリの上限保証 | 局所なら小さい | 線分の数に比例（保証しやすい） | **N と K の上限を、上限つきのメモリで演算前に数えられれば、線形の係数（実測 ≤ 561 B/要素）で予約・拒否できる**。係数は GEOS の実装に依存（実測で検証） | Linux で仮想メモリの上限は効くが物理メモリと対応しない。macOS・Windows は効かない |
| CPU・I/O | 小 | 中（線分の走査） | 検査の分だけ増える（線分の格子での数え上げ） | プロセス間の受渡し・再起動 |
| 同時アクセス | 変化なし | 変化なし | 変化なし（予約は今と同じ枠） | ワーカー数で制限、予算にワーカーの常駐を加算 |
| OS 依存 | なし | なし | なし | 大（Linux 前提） |
| 責務・規模 | 小、ただし契約違反 | 大（判定の再設計、契約の改訂） | 中（検査の関数と係数、テスト） | 大（ワーカー管理・失敗時の再起動・設定） |

**結論**: 契約と演算前の安全な拒否を両立できるのは **C**（Feature の線分を numpy の格子で数え、交わりうる線分の組 K の上限を上限つきのメモリで求め、`予約 = a × (N + 2K) + b` が枠を超えれば union の前に `failed`（`memory_limit`）、超えなければ現行と同じ union）。A は契約違反を実測済み、B は契約の改訂を伴う大きな再設計、D は物理メモリの上限にならず OS に依存するため不採用。

**実装しなかった理由（OWNER 判断が必要）**: C の係数を実測から a ≈ 640 バイト/要素（帯の最大 561 に余裕）とすると、実 N03 の最大の地点（N ≈ 47,000、東京の大きい区域の境界）は union だけで約 30MB の予約になり、現在の `C_admin` 16MiB を超えて `memory_limit` の失敗になる（現行は成功）。現行の判定を保つには `C_admin` を約 40MiB にする必要がある（予算 512＋16＋40＋21＋16＋80 = 685 ≤ 716MiB）。これは承認待ちの資源設定の変更で、OWNER が決める事項。指示（両立する方式が決まらない場合は推測で実装しない）に従い、C の本体は実装していない。

**実装した最小の変更（判定は不変）**: 監査の推奨「不要になった市区町村の union の寿命を短くする」。union は同時に1つだけ生存し、同じ区域の集合（例: 1つの市区町村だけの県）は1回の union の答えを再利用する。監査の再現: 2回の union（生存 27.5MB）→ 1回（13.8MB）。**予約 4.5MB を超えることは変わらず、R1-H02 は未解決**。実 N03 480点のピーク／予約の最大は 0.951 → 0.808。

**回帰**: 実 N03 57,000点の `resolver_compare`: 既存の `locate()` と全点一致、洪水・津波の `_Region` と 171,000 比較で全一致、県の集合の関係の差異は既知の分類（`reference_union_depends_on_set` 27、`source_micro_gap` 7＋7）のみ、未分類 0、失敗 0。Location Resolver・Source Resolver のテスト PASS。

## 14. Phase 4-N.4.4 R1-H02 の是正: Location Resolver の union の複雑度の事前検査（2026-11-28、基準 `a6333d3`）

> 注（Phase 4-N.4.5 で追記）: 本章の K の計数には int64 のキー衝突による過少計上があった（V-N2-R2 R2-H01）。また 14.1 節の作業メモリの「× 線分数」は「× 入力の座標数」、14.3 節の「40MiB 失敗 0」は Claude の計測で、Codex の同条件の計測では `complexity_timeout` 2件があった。是正と再計測は 15章。本章の記載は当時の記録として残す。

方式 C（13.2節の比較の結論）を OWNER が採用。`C_admin = 40MiB` は OWNER がローカル検証用に許可した**暫定値**で、運用設定の承認ではない（`conf/common/location-resources.json` の既定値は 16MiB のまま、状態は承認待ち。検証では環境のサンプル `env/samples/location-resources.local-verification.json` とテストの設定で与える）。実測: `docs/research/nationwide-v0.1/union-complexity-4n44-summary.json`（今回の計測のみ）。

### 14.1 交差候補の上限の計数（`hererisk.location.union_complexity`、独立したモジュール）

- union の節点数の上限 `nodes = N + 2K + 2R`: `N` 入力の座標数、`K` 接触・交差・重なりうる線分の組（**異なる Feature の組**、および **GEOS で valid でない Feature の自身の連続しない組**）の上限、`R` 環の数（valid な Polygon でも環どうしが1点で接しうる: 環ごとに最大1節点、安全側に2倍）。valid な Polygon の連続しない線分は交わらない（OGC）。連続する線分は既存の頂点を共有し節点を増やさない。
- 計数（格子）: 線分を外接矩形が触れる格子のすべてのセルに登録し、**組をその基準セル（2つの線分のセル番号の下限の大きい方、各軸）で1回だけ**数える（セルごとに `C(n,2) − C(n_L,2) − C(n_B,2) + C(n_LB,2)`、L・B はセルより左・下から始まる線分）。同じ Feature の組を同じ方法で数えて引く。組の一覧・N×N の行列は作らない。
- **過少計上がない根拠**: 接触・交差・重なり・頂点の共有のある2線分の閉じた外接矩形は交わる。各軸で `m = max(min_1, min_2)`（保存された浮動小数）は `min_i ≤ m ≤ max_i`。セル番号 `floor((v − origin) / h)` は1回の丸めた減算と正の定数による1回の丸めた除算で、IEEE では単調（非減少）なので、`m` のセル番号は両方の線分の番号の範囲に入る → 2線分の番号の範囲は重なり、組は（1回）数えられる。許容誤差を使わない。外接矩形が交わらなくても範囲が重なる組は数える（安全側）。
- 作業量・メモリ: 登録数 `A` を先に `O(S)` で数え、`A ≤ 係数 × S`（係数 4・8・16）になる最も細かいセルの大きさを選ぶ。作業メモリ = `(160 + 96 × 係数) × 線分数 + 256KiB`（実測: 線分あたり 235〜277 バイト（登録 2.5〜3.1/線分、実 N03 8〜16万線分・合成 20万線分）、小さい入力は固定分で最大 500 バイト/線分 → 係数 4 で 1.4〜1.7 倍の余裕）。計算量 `O(S + A log A)`。線分数の上限超過（`too_many_segments`）・上限超過の確定（`complexity_limit`、早期終了）・時間上限（`complexity_timeout`、既定 0.5 秒、予約の待ちを含めない）・非有限の座標（`not_finite`）は例外。プロセスの最初の numpy の利用だけ内部の領域 約3MB を確保する（`M_base`）。
- 検証（`tests/contract/test_union_complexity.py`）: 交差・頂点での接触・辺上の頂点・接線・共線の重なり・共通境界・同一・重複座標・極端に短い線分・細長い Polygon・穴・穴と外周の接触・MultiPolygon と島・丸め（0.1+0.2、大きい座標）・3 Feature・帯 10/20・無作為 150 組（丸めて座標を共有させた組を含む）で、`K ≥ 真の組の数`、かつ **union の出力の座標数 ≤ nodes**。valid でない自己交差の Feature、上限・時間・非有限の失敗。

### 14.2 予約と拒否（Location Resolver）

- 1判定の予約（`_Hold`。FIFO の枠からの追加取得は待ちに上限、枠を超える追加は待たずに `memory_limit`、失敗時もすべて返す）:
  1. 基本（WKB を読む前）: 固定 512KiB（Python のオブジェクト等、実測の超過最大 214KB）＋ 候補の常駐 ＋ 1件の読込みのピーク
  2. 解析後: 読込み分を返す
  3. 2件以上を結合する集合があれば: 結合する区域の頂点数から検査の作業メモリを予約 → 検査 → 返す。union の予約 `640 × nodes + 1MiB` が枠に入らなければ、係数 8・16（より細かい格子＝より狭い上限、作業メモリは増える）で再検査（作業メモリが枠に入る間だけ）。どれも入らなければ **union を実行せずに `memory_limit`**
  4. union の予約（結合なしなら最大の区域の境界と述語の一時 `1.5 × 常駐 + 256KiB`）→ 既存と同じ union と判定（union は同時に1つ）→ 終了で全部返す
- union の係数 640 バイト/節点は検証開始値（実測の最大 561、上限に対するピーク ≤ 0.518）。**証明済みの上限ではない**（GEOS の実装・allocator に依存。計測した範囲での成立）。幾何学的に保証するのは節点数の上限（`nodes`）まで。
- 失敗の表し方: `memory_limit`・`complexity_timeout`・`too_many_segments`・`not_finite`・`memory`（`MemoryError`）・`busy`。区域外・該当なし・安全にしない。Source Resolver は `complete: false`（`location_<reason>`）。
- 設定: `resolver.union_factor` を `resolver.union_node_bytes`（640、環境で変えられない）に置換。`decision_fixed_bytes`・`check_timeout_s` は設定にしない定数。

### 14.3 結果（1GBのコンテナ）

| 帯 n×n | N | K（上限 / 真） | 検査 CPU | 検査のピーク / 予約 | union のピーク / 予約 | 16MiB | 40MiB |
|---|---|---|---|---|---|---|---|
| 10 | 100 | 625 / 421 | 12ms（初回の numpy を含む） | 3.1MB（初回）/ 0.32MB | 0.50 / 1.94MB（0.26） | 成功 | 成功 |
| 20 | 200 | 2,521 / 1,641 | 7ms | 8KB / 0.37MB | 1.44 / 4.45MB（0.32） | 成功 | 成功 |
| 60 | 600 | 22,561 / 14,521 | 7ms | 0.15 / 0.59MB | 13.9 / 30.5MB（0.46） | `memory_limit` | 成功（ピーク／予約 0.45） |
| 100 | 1,000 | 62,601 / 40,201 | 7ms | 0.32 / 0.81MB | 39.3 / 82.1MB（0.48） | `memory_limit` | `memory_limit` |
| 200（監査の再現） | 2,000 | 250,201 / 160,401 | 8ms | 0.70 / 1.35MB | 167 / 323MB（0.52） | `memory_limit` | `memory_limit`（union を実行しない） |
| 400 | 4,000 | 1,000,401 / — | 10ms | 1.55 / 2.44MB | — | `memory_limit` | `memory_limit` |
| 800 | 8,000 | 4,000,801 / — | 14ms | 2.88 / 4.61MB | — | `memory_limit` | `memory_limit` |

- 実 N03（東京＋神奈川）`resolver_compare` 57,000点:
  - **40MiB**: `locate()` 全点一致、洪水・津波の `_Region` 171,000 比較で全一致、県集合の差異は既知の分類のみ（`reference_union_depends_on_set` 27、`source_micro_gap` 7＋7）、**未分類 0、失敗 0**、8並列の結果は逐次と一致。
  - **16MiB**: `resolve` の `memory_limit` 1,305点（大きい区域の外縁・境界の付近）、`region_relation({13,14})` の `memory_limit` 5,937件。残りは一致。現行の判定を保つには 16MiB では不足。
  - 40MiB の途中の版（係数 4 だけ、重複を数える格子）では `region_relation({13,14})` が10件 `memory_limit` だった（K の上限 25,000〜27,000、真 10,600〜12,500）。基準セルで1回だけ数える方式と細かい格子への段階的な再検査で 0 件になった。
- 実 N03 480点のピーク／予約（ウォームアップの後）: 40MiB 最大 0.58、16MiB 最大 0.66、超過 0点（途中の版で、結合のない小さい判定が最大 1.45 倍を超過 → 結合なしの予約を `1.5 × 常駐 + 256KiB`、判定の固定 512KiB を追加）。
- 同時アクセス（32スレッド・60秒、最大の区域の地点に偏った実 N03 ＋ 帯 120 本）: 枠のピーク 41,942,722 ≤ 41,943,040、終了後の予約 0、cgroup の `memory.events` の oom・oom_kill 0、RSS のピーク 303MiB。実 N03 の判定の45%が `busy`（大きい判定 約30MiB が 40MiB の枠で1件ずつになるため。明示的な失敗）。帯は全件 `memory_limit`。
- 監査の `union_probe.py` 相当（帯 200、16・40MiB）: union を実行せずに `memory_limit`、予約の残留 0（テスト `test_the_audit_strips_are_refused_before_the_union`）。

## 15. Phase 4-N.4.5 V-N2-R2 監査指摘の是正（2026-11-28、基準 `4de46a6`）

方式 C は維持。`C_admin = 40MiB` はローカル検証用の暫定値のまま（運用の既定値 16MiB・承認待ちの状態、`M_base`・`C_hazard`・`S_sqlite`・`R_transient`・`F`・`B_process`・コンテナ上限は変更なし）。実測: `docs/research/nationwide-v0.1/union-complexity-4n45-summary.json`、検査の作業メモリの追補 `union-complexity-4n45-addendum.json`（4-N.4.4 の記録は上書きしない）。

### 15.1 R2-H01: K・nodes の過少計上（int64 のキー衝突）

- 原因: セルの2次元キーを `cy × 幅 + cx` の int64 の積で作り、さらに `× Feature 数 + Feature 番号` を掛けていた。疎に離れたセル（幅 2^30、y セル 2^33）では 2^63 を超えて剰余で衝突し、本来別のセル・別の Feature が同じキーになる。「同じ Feature・同じセル」の組として誤って引かれ、K が過少（真 6 → 0）、負の K・負の nodes になり、Resolver はその値で予約して union を実行していた。有限入力 `box(-1e308, …, 1e308)` では extent が inf になり `cell_size = inf` で成功していた。
- 採用したキー表現（比較: 複数列のキー／範囲を証明した整数の符号化／NumPy の lexsort）:
  - セルの X・Y は**別々の列**のまま持つ。`W × H ≤ 2^62` を Python の整数で確認できたときだけ `cy × W + cx` に符号化して並べる（`cx < W`・`cy < H` なので異なるセルは異なるキー、積はあふれない）。確認できないときは符号化せずに `lexsort((cx, cy))` で2列のまま並べ、隣どうしの比較（`!=`、算術なし）でセルの境界を求める。
  - Feature の組の集計は、並べたセルの**密な番号**（`< A ≤ 2^31`）を使い `番号 × F + Feature` とする。`A × F ≤ 2^62` を Python の整数で確認し、確認できなければ `not_representable`。
  - 符号化経路と lexsort 経路は同じ K を返す（テストで強制的に切り替えて比較）。
- 整数演算の範囲検査:

| # | 演算 | 検査・表現 |
|---|---|---|
| 1 | 浮動小数→セル番号 | `(v − 最小値) / h` を計算し、有限かつ 0 以上 `2^52` 以下を**変換の前に**確認。満たさなければ格子を粗くする（`h × 2`）。`h` が非有限になれば `not_representable` |
| 2 | 幅・差分 | 番号は `[0, 2^52]` なので `hi − lo + 1 ≤ 2^52 + 1`（int64 に十分な余裕） |
| 3 | セルの登録数 | 幅のどちらかが上限 `cap` を超えればそれだけで超過。そうでなければ積 `≤ cap² ≤ 2^62`、`cap + 1` で切ってから合計（`≤ S (cap + 1) ≤ 2^62`）。`cap = 係数 × S ≤ 2^31` を確認（超えれば `too_many_segments`） |
| 4 | 累積和 | 登録数の合計 `≤ cap ≤ 2^31` の格子でだけ実行 |
| 5 | セルのキー | 上記（2列のまま、または `W × H ≤ 2^62` の確認後の符号化） |
| 6 | Feature のキー | 密な番号 × F、`A × F ≤ 2^62` の確認後 |
| 7 | `n(n−1)/2` | `n ≤ 2^31` → `n(n−1) < 2^62`、合計 `≤ C(2^31, 2) < 2^61` |
| 8 | 組の加減算 | Python の整数。セルごとの包含排除が負、同じ Feature の組が全体より多い、は `arithmetic` で失敗 |
| 9 | `nodes = N + 2K + 2R` | Python の整数（あふれない）。`K ≥ 0`・`nodes ≥ N` でなければ `arithmetic` |
| 10 | 予約への換算 | `640 × nodes + 1MiB` は Python の整数。Resolver は `K < 0` または `nodes < N` の上限を使わずに `complexity_invalid` |

- 非有限の中間演算: extent・線分の長さの中央値・`h` の計算のあふれを検出（`not_representable`）。正しい上限が得られないまま小さい値を返すことはない。
- 失敗の理由（追加）: `not_representable`・`arithmetic`（`union_complexity`）、`complexity_invalid`（Resolver の防御）。Source Resolver は従来どおり `location_<reason>` の `complete: false`。
- 検証（`tests/contract/test_union_complexity.py`・`test_location_resolver.py`）: Codex の反例（真 6 → K 0、K −16・−40・−592、nodes −10・−470、縮小版・大座標版、公開 `build_index` → `resolve` の E2E）、セル番号 2^52・2^63 付近、極小・極大の格子、負の座標、極端に離れた Feature、同じセルの大量の線分、多数の Feature、登録数の積・総和の境界、Feature キーの境界、無作為の遠近混在 60組、invalid。参照は (1) 製品の線分抽出を使わない**厳密な有理数**の交差判定（`K ≥ 真`）、(2) Python の整数による組ごとの**索引範囲の総当たり**（`K = 参照`、NumPy の整数演算が正確であること）。修正前のコードでは Codex の反例と非有限・上限のテストが失敗（上限のテストは巨大な配列で強制終了）、修正後は全件成立。

### 15.2 R2-M01: 比較ハーネス（`research.resolver_compare`）

- `resolve` と `region_relation` の失敗を段階別・理由別（`failure_reasons`）・県集合別（`failure_reasons_by_set`）に集計。全件（段階・理由・座標・県集合・参照の答え）を `failures.jsonl` に件数の上限なしで保存し、予期しない失敗は要約にも全件載せる。
- 既定は**失敗 0 を要求**（1件でも非0終了）。`--allow-resource-refusals` は `memory_limit`・`too_many_candidates`・`candidate_bytes_exceeded` だけを許容し、他の理由（`busy`・`complexity_timeout`・`memory`・`read_failed` 等）は常に非0。未分類の差異も非0。並列の再実行では、逐次と異なる理由の失敗（`busy` 以外）を非0。

### 15.3 R2-L01: 作業メモリの式と記録

- `work_bytes(n, f) = (160 + 96 × f) × n + 256KiB`、`n` = 結合する区域の**入力の座標数**（`≥ 線分数`）、`f` = その試行の係数（4・8・16）。座標あたり 544・928・1,696 バイト。コメントを最終の式に合わせた。
- 最終コードの検査のピーク／予約（温まったプロセス、係数 4・8・16、実 N03・合成・多島・多穴・Codex の疎な形状）: 最大 0.62。初回の numpy の 2.9MB はプロセスに1回（`M_base`）。

### 15.4 回帰（1GB のコンテナ、各計測を単独で順に実行）

- 実 N03（東京＋神奈川）57,000点:
  - **40MiB**: `locate()` 全点一致、洪水・津波の `_Region` 171,000 比較で一致、差異は既知の分類のみ（27・7・7）、**予期しない失敗 0（resolve 0・region 0）、未分類 0、終了コード 0**。8並列は busy 12 のほか逐次と一致。
  - **16MiB**（リソース拒否を許容）: `resolve` の `memory_limit` 1,305、`region_relation({13,14})` の `memory_limit` 5,937（全件 `failures.jsonl`）。予期しない失敗 0。
- V-N2-R2 の `complexity_timeout` 2地点（40MiB、各40回）: 単独で検査の実時間 最大 33ms・3.5ms、全回が参照どおり。CPU を占有するプロセスを並べると、4・8・16・32個で最大 55・64・163・369ms（全回成功）、**64個で 572ms、`complexity_timeout` を再現**（そのときの検査の CPU 時間は最大 122ms）。原因は計算量ではなく CPU の割当ての待ち（10 CPU に対して 6.4倍の過剰な負荷）。待ち時間の上限は延長しない（明示的な失敗のまま）。監査時の2件は削除・再解釈しない。
- 津波（Loader 経由）: 独立検査 9,297点一致、全数 813,222点（キャッシュ有・無）・並列 60,000・2 Source 40,000 で差異 0。
- 帯 n×n: 10・20 は 16/40MiB で成功、60 は 16MiB `memory_limit`・40MiB 成功、100〜800 は両方 `memory_limit`（union を実行しない）。union のピーク／予約 ≤ 0.516、検査 CPU 7〜17ms。
- 実 N03 480点のピーク／予約: 40MiB 最大 0.742、16MiB 最大 0.698、超過 0点。
- 同時アクセス（32スレッド・60秒）: 枠のピーク 41,941,802 ≤ 41,943,040、終了後の予約 0、oom・oom_kill 0、RSS のピーク 321MiB。実 N03 の判定の 53% が `busy`（大きい判定の直列化）。

