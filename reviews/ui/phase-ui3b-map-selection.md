# Verification Summary

## Metadata

- Task ID: phase-ui3b-map-selection
- Task: Phase UI-3B 地図から地点を選択（ローカル検証のみ）
- Implementer: Claude
- Reviewer: 未実施（本書は実装担当の自己検証であり、独立検証ではない）
- Target Commit: 本書を含むコミット（基準 `0330fb9`）
- Status: 実装・限定テスト済み。OWNERがMacのブラウザで最終受入を判断する
- OWNER Approval: 指示書によりCommit / Pushまで実施。受入は未実施

## Changes

- 地図: Leaflet 1.9.4（BSD-2-Clause）を無改変で同梱し、UIサーバから配信する。CDNは使わない。npmの公開sha512と照合した。
- 背景地図: 地理院タイル 標準地図。出典を表示する。リアルタイム表示は申請不要。Refererを求めないため、ページの `Referrer-Policy: no-referrer` を維持できる。
  - OSM標準タイルはRefererを必須とし、`no-referrer` を禁じるため採用しなかった。
- UIサーバ: 配信ファイルに `map.js` とLeafletの3ファイルを追加した。CSPは `img-src` だけを `'self' data: https://cyberjapandata.gsi.go.jp` に広げた。script・style・connect は `'self'` のまま。
- 画面: 「地図から選ぶ」→ 地図のダイアログでタップして選択（マーカー・座標表示）→「この地点を調べる」で既存の `requestLocation` を呼ぶ。見出しは「選択した地点」。登録はUI-3Aの「この地点を登録」から行い、保存形式は変えていない。
- Location API・新しいAPI・ハザード判定は変更していない。
- 文書を追加した：`docs/ui/map-selection-v0.1.md`

## Verification

| Check | Result |
|---|---|
| 座標の規則（`node --test`、29件。うち地図1件） | PASS |
| UIサーバ（`test_ui_server.py`）・compose・ネットワークの許可リスト（42件、ブラウザ確認を含む） | PASS |
| ブラウザ（ヘッドレス Chrome、180項目。うち地図33項目。タイルはブラウザ内で差し替え） | PASS |
| 指示書12章の1〜15（表示と終了、タイル、ドラッグ・ピンチ・ズーム、タップ、マーカー、確定前にAPIを呼ばない、確定後に正しい座標で呼ぶ、結果画面、登録、キャンセル、GPSを要求しない、タイルの失敗、スマホ幅、キーボード・フォーカス、CSP・XSS） | PASS |
| 実際の地理院タイルでの確認（127.0.0.1:8020、合成データのAPI。タイル6枚、Refererなし、CSP違反なし、選択した座標をそのままAPIへ送信） | PASS |
| 全テスト | NOT RUN（指示書により変更対象に絞った） |
| OWNERの受入・独立検証 | NOT RUN |
