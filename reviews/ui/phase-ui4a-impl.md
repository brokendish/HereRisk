# Verification Summary

## Metadata

- Task ID: phase-ui4a-impl
- Task: Phase UI-4A 地図と文字の両立（案B、ローカル検証のみ）
- Implementer: Claude
- Reviewer: 未実施（本書は実装担当の自己検証であり、独立検証ではない）
- Target Commit: 未commit（基準 `bc189d6`）
- Status: 実装・自己検証済み。OWNERの画面確認、iPhone実機、独立検証は未実施
- OWNER Approval: 未取得

## Changes

- 地図を結果画面の上に常に表示する。地点が決まるまでは日本全体を表示し、区域を要求しない。
- 位置情報が許可済みのときだけ、ページを開いた時点で現在地を1回取得する。
- 地図の高さを「小・標準・大」で切り替え、段階だけをブラウザに保存する。
- 地図の長押し（0.5秒）で地点を選ぶ。直前の現在地の結果には、問い合わせなしで戻れる。
- 状態タイルに、区域内の原典ごとの区分を原典の表記のまま出す。
- 出典別ON/OFFと凡例を「層」のパネルへ移した。
- UIサーバ、Location API、地図表示API、データ、`zones.js` は変更していない。
- 仕様と、デザインとの違い: `docs/ui/result-screen-v0.4.md`

## Verification

| Check | Result |
|---|---|
| 表示の規則（`node --test`、54件。うち追加7件） | PASS |
| ブラウザ（ヘッドレス Chrome、390px・1280px、523項目。うち新パート `ui4a` 119項目。タイルはブラウザ内で差し替え） | PASS |
| 実データの画面（父島・東京駅。ローカルの実データAPI） | PASS（`ui4a` の119項目に含む4項目） |
| 全テスト（pytest、1659件） | 1654 PASS・4 skip・1 FAIL。FAIL は `test_tsunami_provider.py::test_start_only_on_the_index_of_this_registration_and_file`（今回の変更対象外）。4分割の並行実行で1回失敗し、同じファイルの単独再実行では44件すべて PASS。失敗の原因は特定していない。OWNER確認後、Push前の再実行では4回とも 1655 PASS・4 skip・0 FAIL |
| 実際の地理院タイルでの表示 | NOT RUN（自動テストは提供元へ送らない） |
| iPhone実機（長押し、メニュー・文字選択、Safariでの見え方） | NOT RUN（OWNERの確認項目） |
| 独立検証 | NOT RUN |

注：`zones` の「待っている津波の取得を取り消す」検査は、幅1280pxの再実行で1回だけ失敗した（同じ幅のほかの再実行は4回とも成功）。偽サーバの0.7秒の遅延の間に状態を見る検査で、失敗時の値は見るのが遅れた場合と合うため、検査側のタイミングと推定している。`zones.js` は変更していない。

## テストの変更

- 地図を常に表示するようになったため、「折りたたみ」と「開くまで取得しない」を確かめる既存項目を、常時表示・パネルの開閉・レイヤーOFFの確認に置き換えた。
- `fake_location_api.py` は、長押しで選んだ小数の緯度を整数部のシナリオとして返すようにした。
