# Verification Summary

## Metadata

- Task ID: phase-ui3c-impl
- Task: Phase UI-3C 地図と画面構成（ローカル検証のみ）
- Implementer: Claude
- Reviewer: 未実施（本書は実装担当の自己検証であり、独立検証ではない）
- Target Commit: 本書を含むコミット（基準 `486eeb2`）
- Status: 実装・自己検証済み。OWNERがローカルの画面を確認済み（2026-12-19、合成データ）。スマートフォン実機と独立検証は未実施
- OWNER Approval: 画面確認のうえ、commit・pushを許可（2026-12-19）

## Changes

- 画面の並びを、地点を選ぶ → 帯 → 周辺のハザードマップ → 地点カード → 状態付きボタン → 詳細カードに変えた。960px以上は2列。
- 周辺のハザードマップを追加した。初期は折りたたみで、開くまで Leaflet も地図タイルも取得しない。
- 合成データの応答のときだけ、合成データの区域を表示する。実データでは「準備中」と表示し、区域を描かない。
- 状態付きボタンは、詳細カードのチップと同じ規則で作る。
- 「再取得」「この地点を登録」を地点カードへ、名前の変更・削除を「…」のメニューへ移した。保存形式は変えていない。
- UIサーバ（配信ファイル・CSP・中継）と Location API は変更していない。
- 仕様と、参照デザインとの違い: `docs/ui/result-screen-v0.3.md`

## Verification

| Check | Result |
|---|---|
| 表示の規則（`node --test`、33件。うち追加4件） | PASS |
| ブラウザ（ヘッドレス Chrome、390px・1280px、268項目。うちUI-3Cの部分78項目。タイルはブラウザ内で差し替え） | PASS |
| 全テスト（pytest） | 1599件中 1594 PASS・4 skip・1 FAIL。FAIL は `test_source_resolver.py::test_parallel_selections_do_not_mix`（今回の変更対象外）で、5分割とブラウザ確認を同時に走らせた負荷により `location_busy` が返ったもの。同じ分割を単独で再実行して全件 PASS（307 PASS・1 skip） |
| 実際の地理院タイルでの表示（実装担当の確認） | NOT RUN（UI-3Bと同じ URL・設定。自動テストは提供元へ送らない） |
| スマートフォン実機（1本指・2本指の操作） | NOT RUN（OWNERの受入項目） |
| 実データの Location API での表示 | NOT RUN（固定応答の模擬APIで確認） |
| 独立検証 | NOT RUN |
