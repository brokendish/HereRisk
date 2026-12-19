# Acceptance Record — Phase UI-3C-VPS（OWNER）

## Metadata

- Task: 合成データのUIをVPSで動かし、iPhoneからHTTPSで確認する検証環境の構築
- 対象コミット: `a4a2257d9f658065f0852f1f72a1909f1a2a7a19`
- 実施日: 2026-12-19（JST）
- 実施者: Step A〜C-2はClaude（OWNERの承認範囲内）。Basic認証のユーザーIDとパスワードの設定、Step Dの実機確認は**OWNER**
- 記録者: Claude。Step Dの結果は、OWNERの報告を記録したもので、Claudeが検証した結果ではない
- 独立検証: 実施していない（OWNERの指示により対象外）
- **判定: PASS / CLOSED（正式受入完了）**

## 構成

```text
iPhone Safari --HTTPS--> Caddy 2.6.2 (hererisk.brokendish.org)
                           |-- /api/v1/elevation*        --> 既存のfixture標高API（Bearer、変更なし）
                           `-- それ以外 --Basic認証--> UI (127.0.0.1:8020) --内部ネットワーク--> Location API（合成データ）
```

- 実行環境: KAGOYA VPS、Docker Compose（専用プロジェクト `hererisk-ui-sample`）
- データ: 合成データだけ。実際のハザード情報は使っていない
- 手順書: [ui-sample-vps-runbook-v0.1.md](../../docs/operations/ui-sample-vps-runbook-v0.1.md)
- 準備の記録: [phase-ui3c-vps-step-b.md](phase-ui3c-vps-step-b.md)

## 工程ごとの結果

| 工程 | 判定 | 主な確認 |
|---|---|---|
| Step A: VPS事前調査 | PASS | 読み取りだけ。空きメモリ、ポート、既存サービスを確認 |
| Step B: 構築設計・手順書 | PASS | 関連する静的テスト31件がPASS |
| Step C-1: Docker配置・起動 | PASS | イメージのSHA-256が一致。2コンテナがhealthy。公開ポートは `127.0.0.1:8020` だけ |
| Step C-2: HTTPS・Basic認証・ログ検証 | PASS | 下表 |
| Step D: iPhone Safari実機確認 | PASS | 下表（11件PASS / 0件FAIL） |

### Step C-2

| 項目 | 結果 |
|---|---|
| `caddy validate`・`check_caddy_logs.py` | PASS |
| 適用方法 | `reload`（Caddyの再起動なし） |
| fixture標高API（正しいトークン・なし・不正） | 200・401・401（適用前と同じ） |
| 認証なし・誤ったパスワードでのUIとLocation API | 401 |
| 正しいBasic認証 | UI 200、Location API `mode: sample` |
| 中継エラー（502）のログ | 記録あり。試験座標は0件（Caddy、journal全体、アクセスログ、コンテナのログ） |
| 外部からの8020・8001への直接接続 | 不可 |

### Step D（OWNERによるiPhone Safariでの確認）

| No. | 確認項目 | 結果 |
|---|---|---|
| 1 | HTTPSの証明書警告がなく、Basic認証でログインできる | PASS |
| 2 | 合成データであることが明示されている | PASS |
| 3 | 現在地取得でGPSの許可が求められ、結果が表示される | PASS |
| 4 | 周辺ハザードマップが初期状態で閉じている | PASS |
| 5 | 地図表示時、1本指でページをスクロールできる | PASS |
| 6 | 2本指で地図の移動・拡大縮小ができる | PASS |
| 7 | 全画面地図を開閉できる | PASS |
| 8 | 地図から地点を選択して判定できる | PASS |
| 9 | 地点を登録し、Safariを開き直しても保持される | PASS |
| 10 | 縦向き・横向きでレイアウトが崩れない | PASS |
| 11 | Wi-Fiとモバイル回線の両方でアクセスできる | PASS |

## 既存サービスへの影響

影響なし。**切り戻しも行っていない。**

- OnHighGround2の6コンテナとfixture標高APIは、Step C-1とC-2の間、停止も再起動もしていない。各サイトの応答コードも変わっていない。
- 既存3サイトのアクセスログは、記録が続き、項目も変わっていない。
- 空きメモリ（`MemAvailable`）は起動前900MB、起動後10分間の最小803MB、C-2適用後830〜843MB。swap入出力は最大3KiB/秒で、中止条件に該当しなかった。

## 実施していない確認

- 適用の24時間後と7日後の監視
- VPSやDockerを再起動したときの自動起動
- 切り戻し手順の実行
- 実データのLocation APIでの表示
- 全体テスト、独立検証

## 残存リスクと継続管理

受入は妨げないが、運用で引き続き管理する。

### Caddyのログ

- HereRiskのエラーログからの座標除去は、実測でPASS。
- 対象のログ名 `http.log.error.log3` は、Caddyfile内のサイトの順序で決まる。Caddyfileを変えるときは `check_caddy_logs.py` を再実行する。
- 大文字を含むHostヘッダーを直接送った場合や、Caddyの `debug` を有効にした場合は、位置情報が記録される可能性が残る。
- 限定的な検証環境としての対策であり、一般公開に向けたプライバシー対策は完了していない。

### データ

- Location APIは合成データ専用。
- 実データによるハザード区域の表示と、浸水深の区分ごとの地図の塗り分けは未実装。

### 運用

- VPSのメモリとswapの状況、OnHighGround2とfixture標高APIへの影響を、手順書に沿って継続確認する。
- 検証用のBasic認証を維持し、この環境を一般公開のサービスとして扱わない。
- パスワードは20文字以上とする。設定スクリプトは10文字以上で受け付けるため、長さはOWNERが管理する。
- Caddyfileの権限（`root:caddy`、`0640`）を維持する。

## OWNER Decision

Phase UI-3C-VPS を **PASS** とし、正式に受け入れる。本フェーズを **CLOSED** とする。
