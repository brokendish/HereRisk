# Verification Summary

## Metadata

- Task ID: phase-ui2-result-screen
- Task: Phase UI-2 結果画面（OWNER確定デザインへの作り替え、ローカル検証のみ）
- Implementer: Claude
- Reviewer: 未実施（独立検証は別のAIが行う。本書は実装担当の自己検証であり、独立検証ではない）
- Target Commit: 未コミット（基準 `acc0a47`）
- Status: 実装・自己検証済み、OWNERの目視確認と独立検証待ち
- OWNER Approval: 未承認（commit・push・コンテナの再起動はOWNERの許可待ち）

## Changes

- `src/hererisk/ui/static/` の4ファイル（`view.js`・`app.js`・`index.html`・`app.css`）を UI-2 デザインに置き換えた。
- `docs/ui/ui2-reference/`（OWNERの参照資料 `hererisk.css`・`ui2-reference.html`）、`docs/ui/result-screen-v0.2.md` を追加した。
- UIのテストを更新した: `tests/ui/view.test.js`、`tests/ui/browser_check.mjs`、`tests/ui/fake_location_api.py`、`tests/contract/test_ui_server.py`。
- Location API・UIサーバ（`server.py`）・洪水と津波の判定と契約は変更していない。
- 状態の表示は6種類のチップ（区域内・境界付近・判定保留・区域外・利用できません・取得失敗）。ハザード単位とソース単位の2種類で、どちらもAPIの値だけから決める。件数はソースの数で、区域の数は足し合わせない。
- 原典の分類はソースごとに常時表示し、詳細と出典は2段の折りたたみにした。幅960px以上は2列、未満は1列。
- セキュリティ要件はUI-1のまま。CSP `default-src 'self'`、`textContent` と `createElement(NS)` による描画を維持し、inline style・外部読み込みは使っていない。

## Verification

| Check | Result |
|---|---|
| 表示規則（`node --test tests/ui/view.test.js`、23件） | PASS |
| UIサーバ（`tests/contract/test_ui_server.py`、10件、ブラウザ確認を含む） | PASS |
| ブラウザ（ヘッドレス Chrome、390px・1280px、合成データ・偽API・API停止） | PASS（78項目） |
| ブラウザ（実データ：東京駅、狛江市と川崎市の境界） | PASS（8項目。表示と横スクロールなしだけを確認） |
| 参照画面 A〜E の状態チップ・原典の分類・理由が、折りたたみを開かずに見える | PASS |
| キーボードでの開閉（詳細・出典、出典・データ情報） | PASS |
| 2列／1列、横スクロールなし | PASS |
| 位置情報の拒否で入力欄が開き、フォーカスが移る | PASS |
| CSP違反・コンソールのエラーなし | PASS |
| XSS、応答の逆転、API停止（UI-1の既存確認） | PASS |
| 全テスト（pytest） | PASS（1,594 passed、4 skipped：公式データ・ブラウザの任意設定） |
| OWNERの目視確認 | NOT RUN（OWNERが行う。スクリーンショットは用意した） |
| 独立検証 | NOT RUN（別のAIが行う） |

## Open Decisions for OWNER

- ソースの件数にAPIの状態が含まれないとき（対象地域の境界だけが理由の `unknown` で、各ソースは区域外に当たる場合）は、APIの状態のチップを件数なしで先頭に置いた。
- 「◯◯を再取得」「すべて再取得」は、地点全体を取り直す。APIにはハザード単位の取得がない。
- 結果が2件以上のときの補足文を、参照の文言から中立の文言に変えた。参照の「対象河川や作成主体が異なるため」はAPIにない理由なので使わなかった。
- `docs/ui/result-screen-v0.1.md` の扱い（履歴として残す、または置き換える）。
