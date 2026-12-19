# Implementation Summary — Phase UI-3C-VPS Step B（構築準備）

## Metadata

- Task ID: phase-ui3c-vps-step-b
- Task: 合成データのUIをVPSで公開するための設定案と手順書（VPSへは未適用）
- Implementer: Claude
- Reviewer: 未実施（本書は実装担当の自己検証）
- Target Commit: 本書を含むコミット（基準 `c2e3d3f`）
- Status: 準備完了。VPSへの配置・起動・Caddyの変更は、OWNERの承認後（Step C）

## Changes

- `deploy/ui-sample-vps/compose.yaml`: 専用プロジェクト `hererisk-ui-sample`。UIは `127.0.0.1:8020` だけ、Location API（合成データ）はポート非公開。メモリ上限は合計384MiB。VPSではビルドしない。
- `deploy/ui-sample-vps/Caddyfile.example`: `/api/v1/elevation*` は従来どおりfixture APIへ、それ以外はBasic認証付きでUIへ。HereRiskのホストのエラーログだけ、URLから `lat`・`lon` を除く（ほかのサイトのログは変えない）。
- `deploy/ui-sample-vps/check_caddy_logs.py`: ログ設定の変更がHereRiskのホストに限られることを、適用前に検査する。
- `docs/operations/ui-sample-vps-runbook-v0.1.md`: 配置、検証、切り戻し、中止条件（メモリ、swap入出力、既存サービスの応答）。
- `tests/contract/test_ui_sample_vps_deploy.py`: 上のCompose、Caddy設定案、検査スクリプトの静的テスト。
- `README.md`: 手順書への案内。
- UIサーバ、Location API、fixture API、ハザード判定は変更していない。

## Verification

| Check | Result |
|---|---|
| `docker compose config`（専用Compose） | PASS |
| 配置ファイルの静的テスト（追加6件と、既存のCompose・fixtureの関連テスト、計31件） | PASS |
| 手順書のシェル構文（`bash -n`） | PASS |
| Caddyのログ設定の根拠 | Caddy 2.6.2のソースを読んで確認（実行はしていない） |
| Caddy設定の構文（`caddy validate`・`caddy adapt`） | 最終版は NOT RUN（Step Cの適用前に実施） |
| Caddyの振り分け・Basic認証・エラーログからの座標除去の動作 | NOT RUN（Step Cで利用開始前に確認。手順書5章） |
| amd64イメージのビルドと、専用Composeでの起動 | NOT RUN（Step C） |
| 全体テスト | NOT RUN（構成変更に関係するテストに限定） |
| iPhone実機 | NOT RUN（Step C） |

## Remaining Risks

- エラーログの対象は、Caddyfile内の順番で決まるログ名（`log3`）で指定する。順番が変わると外れるため、Caddyfileの変更ごとに検査スクリプトを実行する。
- 大文字を含むHostヘッダーを直接送った場合や、Caddyの `debug` を有効にした場合は、座標がログに残りうる。
- 座標が残らないことの実動作は、Step Cで利用開始前に確認する。残った場合は切り戻す。
