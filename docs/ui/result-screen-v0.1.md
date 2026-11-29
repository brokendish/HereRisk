# 結果画面 v0.1（Phase UI-1、ローカル検証のみ）

- 状態: 最小実装。**一般公開・本番接続の承認ではない。**
- 作成: 2026-11-29（Claude）。基準コミット `9d04046`
- 上位: [Location API v0.1](../api/location-api-v0.1.md)（`location-v0.1`）、[Design Principles](../architecture/design-principles-v1.0.md)
- 実装: `src/hererisk/ui/`（`server.py` 配信と中継、`static/view.js` 表示の規則、`static/app.js` 画面、`static/index.html`・`app.css`）

## 1. 構成

| 部品 | 責務 |
|---|---|
| UI サーバ（`python -m hererisk.ui.server`） | 静的ファイル4つの配信と、`GET`/`HEAD /api/v1/location` だけの中継。中継先は起動時に固定（`--location-api`、ループバックまたはコンテナ内の `http://location-api:<port>`）。汎用プロキシではない（他のパス・メソッド・ホスト・ヘッダは転送しない、リダイレクトをたどらない、環境のプロキシ設定を使わない）。Location API の状態コードと JSON をそのまま返す。中継先に届かない・時間切れ・JSON でない応答は、UI サーバ自身の 502 / 504（`ui_upstream_*`）。アクセスログ・座標を記録しない。ループバックだけで待ち受ける（`--container` を除く） |
| `view.js` | API の JSON → 画面の内容（純粋関数、Node でテスト）。API にない事実を補わない |
| `app.js` | 操作（手動取得のみ）、位置情報、描画（`textContent` だけ、HTML として挿入しない） |

ヘッダ: `Content-Security-Policy: default-src 'self'`（インラインのスクリプト・スタイルなし）、`nosniff`、`no-referrer`、`no-store`、`Permissions-Policy: geolocation=(self)`、`X-Frame-Options: DENY`。CORS ヘッダは付けない（同一オリジンのみ）。Location API は変更していない（ループバック制限も維持）。

## 2. 状態の表示

| API `status` | 表示 | 補足（API の値があるときだけ） |
|---|---|---|
| `available` | 区域内 | 結果ごとに原典の分類（`original_class.label`・コード）・河川・出典 |
| `no_match` | 区域外 | API の注記（「安全であることを意味しません」）と検索したデータ |
| `unknown` | 判定保留 | `reasons`: `zone_boundary_contact` 境界線上、`service_region_boundary` 対象地域の境界付近、`pending_geometry_zone` 形状を確認できない区域。その他の理由は言い換えない |
| `not_available` | 情報を利用できません | `reason: outside_service_region`（対象地域の外）、`out_of_coverage`（住所の範囲外）。理由がなければ補わない（「未整備」と断定しない） |
| `error` | 取得失敗 | API の公開メッセージ。区域外として表示しない |

- 状態と原典の分類は別に表示する。色は状態の区別だけで、安全・危険の評価ではない（文字と併用）。
- 複数の結果・ソースは、それぞれ独立に表示する（最大値・代表値への統合、件数の合算をしない）。ソースごとの件数は、そのソースの `zones`・`boundary_contacts`・`unknowns` の数。
- 住所: 推定は「推定（付近）」。`unknown`（市区町村の境界付近）は候補を並べる。取得できないことを位置取得の失敗と混同しない。
- 標高: 0 m・負の値は値として表示し、値がないときは「取得できませんでした」（0 m にしない）。
- 合成データ: `mode: sample` は画面上部の帯、各セクションの `synthetic: true` は「合成データ」の札。

## 3. 取得の流れ

- 手動のみ（「現在地を取得」・「この地点で調べる」・「再取得」）。自動更新はしない。
- 位置情報は押したときだけ要求する。許可しない・取得できない・時間切れは、それぞれの文言で示す（結果は表示しない）。
- 座標: ブラウザの値は JavaScript の表記のまま送る（丸めない）。API の規則（小数15桁まで）を超えるときだけ15桁にする。入力は API と同じ規則で検査し、書き換えない。
- 新しい要求を出すと、古い要求は中断し、その応答は表示しない（応答の前後の逆転に強い）。失敗時は前の結果を消し、最新の結果として残さない。
- HTTP 200 でも、セクションごとの `error` は各カードで示し、件数を帯で知らせる。

## 4. 起動（ローカル検証）

```sh
python -m hererisk.location.server --sample-data --port 8001        # 合成データで画面確認する場合
python -m hererisk.ui.server --port 8020 --location-api http://127.0.0.1:8001
# ブラウザで http://127.0.0.1:8020/
docker compose --profile ui up -d ui     # compose: location-api の前に置く（127.0.0.1:8020）
```

位置情報には安全なコンテキストが要る。`http://127.0.0.1` / `http://localhost` は該当するが、スマートフォンから LAN 越しの http では位置情報を取得できない（座標の入力は使える）。

## 5. テスト

- `tests/ui/view.test.js`（`node --test`）: 5状態、理由、複数ソース、住所・標高（0 m・負・欠損）、合成、HTTP 422/502、位置情報の失敗、座標の扱い。
- `tests/contract/test_ui_server.py`: 静的配信、中継が API と同じ応答（200・422）、固定のパスとクエリだけを中継、中継先の異常（停止・時間切れ・JSON 以外・リダイレクト）、ログなし、中継先の制限、Location API の非変更。
- `tests/ui/browser_check.mjs`（ヘッドレス Chrome、`HERERISK_UI_BROWSER=1` で pytest からも実行）: 入力・現在地（許可・拒否）・422・API 停止・応答の逆転・XSS・複数ソース・セクションの失敗・標高 0 m と負・デスクトップ幅。

## 6. 未実装

キキクル、雨雲、地図、ハザードの多角形、現在地の表示、自動更新、登録地点、履歴、通知、管理画面、認証、本番公開。
