# Verification Summary

## Metadata

- Task ID: phase-ui3a-saved-places
- Task: Phase UI-3A よく確認する場所（地点の登録・呼び出し・再取得。ローカル検証のみ）
- Implementer: Claude
- Reviewer: 未実施（本書は実装担当の自己検証であり、独立検証ではない）
- Target Commit: 本書を含むコミット（基準 `5d63c6c`）
- Status: 実装・限定テスト済み。OWNERのデザイン受入は別途
- OWNER Approval: 指示書によりCommit / Pushまで実施。デザイン受入は未実施

## Changes

- `src/hererisk/ui/static/` だけを変更した（`view.js`・`app.js`・`index.html`・`app.css`）。Location API、UIサーバ、判定と契約は変更していない。新しいAPIは作っていない。
- 地点操作カードに次を追加した。
  - 「この地点を登録」
  - 「よく確認する場所」の一覧（選択・名前を変更・削除。削除は確認つき）
  - 空の状態の表示
  - 保存先の説明
- 保存先はブラウザの `localStorage` だけ。保存するのは id・名前・緯度・経度の4項目で、形式にはバージョンを付けた。ハザードの結果は保存しない。
- 登録地点を選ぶと、保存した座標で既存のLocation APIに新しく問い合わせ、UI-2の結果画面をそのまま使って表示する。見出しは登録名。位置情報の取得・追跡は始めない。
- 文書を追加した：`docs/ui/saved-places-v0.1.md`

## Verification

| Check | Result |
|---|---|
| 保存の規則（`node --test tests/ui/view.test.js`、28件。うち地点5件） | PASS |
| UIサーバ（`tests/contract/test_ui_server.py`、10件、ブラウザ確認を含む） | PASS |
| ブラウザ（ヘッドレス Chrome、390px・1280px、115項目。うち地点の確認は37項目） | PASS |
| 登録・一覧・名前変更・削除（確認あり）・再読み込み後の復元 | PASS |
| 壊れた保存データ・保存の失敗 | PASS |
| 登録地点の選択で、保存した座標をLocation APIへ送る | PASS |
| 素早い切り替えで、古い応答が新しい応答を上書きしない | PASS |
| 既存の結果画面の表示を維持 | PASS |
| XSS対策 | PASS |
| ログ出力・別の保存先・API以外の通信がない（静的検査） | PASS |
| 全テスト（pytest） | PASS（1,594 passed、4 skipped：公式データ・ブラウザの任意設定） |
| 実データでの確認 | NOT RUN（指示書の限定検証の対象外。API側は変更していない） |
| OWNERのデザイン受入・独立検証 | NOT RUN |
