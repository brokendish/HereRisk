# UI（合成データ）VPS構築 Runbook v0.1（Phase UI-3C-VPS）

- 状態: 2026-12-19にVPSへ適用し、OWNERが受け入れた（[受入記録](../../reviews/ui/phase-ui3c-vps-owner-acceptance.md)）。再適用や変更にはOWNERの承認が必要。
- 目的: HereRiskの画面を、iPhoneからHTTPSで確認できるようにする。表示するのは**合成データだけ**で、実際のハザード情報ではない。
- 使うファイル: `deploy/ui-sample-vps/compose.yaml`、`deploy/ui-sample-vps/Caddyfile.example`、`deploy/ui-sample-vps/check_caddy_logs.py`
- `sudo` が必要な操作（Caddy）は、OWNERが行うか、OWNERの承認を得て行う。
- 変更しないもの: fixture標高API（`hererisk-fixture`）、OnHighGround2、WordPress、ほかのCaddyサイト、DNS、ファイアウォール、Dockerの設定。Dockerの再起動もしない。

## 0. 構成

```text
iPhone --HTTPS--> Caddy :443  (hererisk.brokendish.org)
                    |-- /api/v1/elevation*  --> 127.0.0.1:18080  fixture標高API（Bearer、従来どおり）
                    `-- それ以外 --Basic認証--> 127.0.0.1:8020   UI
                                                   `-- 内部ネットワーク --> Location API（合成データ、ポート非公開）
```

| 項目 | UI | Location API（合成データ） |
|---|---|---|
| コンテナ名 | `hererisk-ui-sample-ui` | `hererisk-ui-sample-api` |
| ホストのポート | `127.0.0.1:8020` だけ | なし |
| ネットワーク | `hererisk-ui-sample-edge`・`-backend` | `hererisk-ui-sample-backend`（`internal`）だけ |
| メモリ上限（swapなし） | 128MiB | 256MiB |
| CPU上限 | 0.25 | 0.5 |
| ログ上限 | 5MB×2 | 5MB×2 |

- Macでの実測メモリは、UIが約28MiB、Location APIが約25MiB。
- ボリューム、秘密情報、公式データは使わない。
- ホストのメモリが不足したときは、この2つがほかのサービスより先に止まりやすい設定にしている（`oom_score_adj: 500`）。
- `restart: unless-stopped` なので、Dockerが再起動するとこの2つも起動する。起動時の負荷は上のCPU・メモリ上限で抑える。

### パスごとの変化

fixture標高APIの有効なルートは `POST /api/v1/elevation` だけ（`src/hererisk/elevation/api/handler.py`）。それ以外のパスは、トークンなしなら401、正しいトークン付きなら404を返す。

| リクエスト | 現在 | 構築後 |
|---|---|---|
| `POST /api/v1/elevation`（正しいBearer） | 200 | 200（変更なし） |
| `/api/v1/elevation`（トークンなし・不正） | 401 | 401（変更なし） |
| `/`・`/api/v1/location`・`/.env` など（認証なし） | fixture APIの401 | CaddyのBasic認証の401 |
| `/`（Basic認証あり） | 401 | 200（UI） |
| `/api/v1/location?lat=…&lon=…`（Basic認証あり） | 401 | 200（合成データ） |
| elevation以外のパス（正しいBearer） | fixture APIの404 | Basic認証の401 |

### イメージをどこでビルドするか

| | Macでビルドして転送（**採用案**） | VPSでビルド |
|---|---|---|
| VPSのメモリ | イメージの読み込みだけ | `pip install` でnumpy・shapelyを展開する分が増える。数百MBと見積もる（未計測） |
| 稼働中サービスへの影響 | 小さい | availableが最小901MB、swapも約6割使用中のため、swap入出力が増えるおそれがある |
| 手間 | amd64向けの指定と転送が必要 | コマンド1つ |

専用Composeには `build` を書かず、`pull_policy: never` にした。このため `up` でVPS上のビルドやダウンロードが始まることはない。

## 1. 中止条件

しきい値は**暫定値**。`MemAvailable` の700MBと500MBはOWNERが2026-12-19に採用した。swapの継続時間と応答時間の条件（1.1、1.2）は実装担当の案で、Step Cの承認時にOWNERが確認する。Step Aの実測は、availableが最小901MB（9日間、10分平均）。

| 時点 | 中止する条件 |
|---|---|
| 開始前 | `MemAvailable` が700MB未満、1.1のswap条件に該当、8020が使用中、OnHighGround2のコンテナが6つ揃って稼働していない、fixture APIが `healthy` でない |
| イメージの読み込み・起動の後 | `MemAvailable` が500MB未満、1.1のswap条件に該当、1.2の応答条件に該当、既存コンテナの再起動や停止 |
| Caddy適用の前 | `caddy validate` またはログ範囲の検査が失敗、差分に意図しない行がある |
| Caddy適用の後 | fixture APIの3項目（5.1）のどれかが期待と違う、1.2の応答条件に該当、ログに試験座標が残る |

開始前に該当したら、作業を始めない。開始後に該当したら、第7章の表に従って止める。

### 1.1 swap入出力

swapの使用量ではなく、**入出力の速さ**（`si`＋`so`）で判断する。一瞬の増加では中止しない。

| | 短時間の確認 | 継続の確認 |
|---|---|---|
| コマンド | `vmstat -n -S K 5 13` | `sar -W` |
| 見る値 | `si`＋`so` | `pswpin/s`＋`pswpout/s` |
| 単位 | KiB/秒 | ページ/秒（1ページ4KiB） |
| 観測間隔 | 5秒ごと。起動以来の平均である最初の1行を捨て、12回・60秒を見る | 10分平均（VPSのsysstatの記録） |
| 中止 | **1000KiB/秒以上が12回続く（60秒間）** | 250ページ/秒（約1000KiB/秒）以上が1回、または100ページ/秒（約400KiB/秒）以上が3回続く（30分間） |

継続側の100ページ/秒は、Step Aの9日間の最大（`pswpin/s` 7.86、`pswpout/s` 89.41）を少し上回る値として置いた。

短時間の確認は次で行う。60秒かかり、最後に判定が出る。

```sh
vmstat -n -S K 5 13 | awk 'NR>3 {t=$7+$8; print "si+so", t, "KiB/s"; n=(t>=1000)?n+1:0; if (n>m) m=n} END {print ((m>=12) ? "STOP" : "OK"), "- longest run", m*5, "s"}'
```

### 1.2 既存サービスの応答

3.1で控えた値と比べる。次のコマンドは、10秒おきに6回測る。

```sh
for i in 1 2 3 4 5 6; do date +%T; for u in <OnHighGround2のURL> <WordPressのURL>; do curl -s -m 15 -o /dev/null -w "$u %{http_code} %{time_total}s\n" "$u"; done; sleep 10; done
```

中止する条件は、応答コードが3.1と違う状態、または応答時間が「3.1の3倍以上、かつ2秒以上」の状態が、**3回続く**こと。

# A. 配置手順

## 2. Mac: イメージの作成

対象コミットをpushした後、作業ツリーに変更がない状態で行う。

```sh
cd ~/Documents/GitHub/HereRisk
git status --short            # 何も出ないこと
SHA=$(git rev-parse --short=12 HEAD); echo "$SHA"
docker build --platform linux/amd64 --provenance=false -f deploy/app/Dockerfile -t "hererisk-ui-sample:$SHA" .
docker image inspect "hererisk-ui-sample:$SHA" --format '{{.Os}}/{{.Architecture}}'   # linux/amd64
docker save "hererisk-ui-sample:$SHA" | gzip > "/tmp/hererisk-ui-sample-$SHA.tar.gz"
shasum -a 256 "/tmp/hererisk-ui-sample-$SHA.tar.gz"
scp "/tmp/hererisk-ui-sample-$SHA.tar.gz" <owner>@<vps>:            # VPSのホームディレクトリへ
```

VPSの `/tmp` はメモリ上の領域（tmpfs）で、イメージを置くとその分の空きメモリが減る。転送先には使わない。

## 3. VPS: 事前確認と起動

### 3.1 事前確認（変更前の状態を控える）

```sh
date
grep -E 'MemAvailable|SwapFree' /proc/meminfo
sar -W | tail -8
df -h /
ss -ltn | grep ':8020 ' || echo "8020 free"
docker ps --format '{{.Names}}\t{{.Status}}' | sort | tee ~/hererisk-ui-before.txt
docker stats --no-stream
docker inspect -f '{{.Name}} {{.RestartCount}}' $(docker ps -q)
```

1.1の短時間の確認と1.2も実行し、応答コードと応答時間を控える。第1章の「開始前」の条件を確認する。

### 3.2 リポジトリの更新

```sh
cd /home/debian/Development/GitHub/HereRisk
git status --short                            # 何も出ないこと
git fetch origin main
git diff --stat HEAD origin/main -- deploy/fixture-vps src/hererisk/elevation   # 何も出ないこと
git merge --ff-only origin/main
SHA=$(git rev-parse --short=12 HEAD); echo "$SHA"   # 第2章のSHAと同じ
```

fixture APIのコンテナは再作成しない（動いているイメージは変わらない）。

### 3.3 イメージの読み込みと起動

```sh
sha256sum "$HOME/hererisk-ui-sample-$SHA.tar.gz"     # 第2章の値と同じ
gunzip -c "$HOME/hererisk-ui-sample-$SHA.tar.gz" | docker load
docker tag "hererisk-ui-sample:$SHA" hererisk-ui-sample:current
grep MemAvailable /proc/meminfo
docker compose -f deploy/ui-sample-vps/compose.yaml up -d
docker compose -f deploy/ui-sample-vps/compose.yaml ps
```

2つとも `healthy` になり、公開ポートが `127.0.0.1:8020` だけであること。起動の直後、5分後、10分後に、`MemAvailable`、1.1の短時間の確認、1.2、`docker ps` を確認する。どれも中止条件に当たらなければ第4章へ進む。この時点では、まだインターネットからUIへは届かない。

```sh
curl -s -o /dev/null -w 'ui %{http_code}\n' http://127.0.0.1:8020/
curl -s 'http://127.0.0.1:8020/api/v1/location?lat=35.681236&lon=139.767125' | grep -o '"mode": *"sample"'
docker network inspect hererisk-ui-sample-backend --format '{{.Internal}}'     # true
```

## 4. VPS: Caddyへの反映（OWNERが実行）

### 4.1 バックアップと現状の控え

```sh
sudo cp -p /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before-ui
sudo install -o root -g caddy -m 0640 /etc/caddy/Caddyfile /etc/caddy/Caddyfile.ui-candidate
systemctl is-active caddy
```

`Caddyfile.before-ui` は、UIを追加する前の設定（ハッシュなし）の控え。既にある場合は上書きしない。

#### ファイルの権限

Basic認証のハッシュを含むファイルは、所有者 `root`、グループ `caddy`、モード `0640` にする。rootとCaddy以外からハッシュを読めなくするためで、この権限を維持する。

| ファイル（`/etc/caddy/`） | ハッシュ | 権限 |
|---|---|---|
| `Caddyfile`（稼働中） | あり | `root:caddy` `0640`（2026-12-19に `root:root` `0644` から変更） |
| `Caddyfile.ui-candidate` | あり | `root:caddy` `0640` |
| `Caddyfile.before-ui` | なし | `root:root` `0644`（元のまま） |
| UIの適用後に作るバックアップ | あり | `root:caddy` `0640` |

適用後のバックアップは次で作り、権限を確認する。

```sh
sudo install -o root -g caddy -m 0640 /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.bak-$(date +%Y%m%d-%H%M%S)"
sudo stat -c '%U:%G %a %n' /etc/caddy/Caddyfile*
```

### 4.2 パスワードのハッシュを作る

```sh
caddy hash-password
```

20文字以上の無作為なパスワードを使う（パスワード管理アプリで生成）。入力を求められるので、コマンドの引数には書かない。出力されたハッシュだけをCaddyfileに書く。パスワードとハッシュは、Git、チャット、報告書に書かない。

### 4.3 候補ファイルの編集

`deploy/ui-sample-vps/Caddyfile.example` を見ながら、`/etc/caddy/Caddyfile.ui-candidate` を編集する。

1. **既存の**グローバルブロックに `log hererisk_error { … }` を追加する。`email` の行は残す。
2. `hererisk.brokendish.org { … }` を置き換え、`<BCRYPT_HASH>` に4.2の出力を入れる。このブロックはファイルの最後に置く。
3. ほかのサイトは変更しない。

```sh
sudo diff /etc/caddy/Caddyfile.before-ui /etc/caddy/Caddyfile.ui-candidate
sudo -H -u caddy caddy validate --config /etc/caddy/Caddyfile.ui-candidate --adapter caddyfile
python3 /home/debian/Development/GitHub/HereRisk/deploy/ui-sample-vps/check_caddy_logs.py \
  <(sudo -H -u caddy caddy adapt --config /etc/caddy/Caddyfile.before-ui --adapter caddyfile) \
  <(sudo -H -u caddy caddy adapt --config /etc/caddy/Caddyfile.ui-candidate --adapter caddyfile)
```

差分が上の2か所だけで、`Valid configuration` と `OK: only the HereRisk host's logging changes` が出ること。`validate` はログファイルを開くため、rootではなく `caddy` ユーザーで実行する（rootで実行すると、root所有のログファイルができることがある）。

#### ログ対策の範囲と残るリスク

Caddy 2.6.2のソースを読んで決めた設定。2026-12-19に5.3の試験を行い、エラーログに試験座標が残らないことを確認した。

| ログ | この設定での扱い |
|---|---|
| HereRiskのアクセスログ | 出さない（現在と同じ）。`output discard` は、このホストに専用のログ名を付けるために置く |
| HereRiskのエラーログ（中継の失敗など） | 今までどおりjournaldに出し、URLの `lat`・`lon` だけを除く |
| OnHighGround2・WordPressなど、ほかのサイトのログ | 変わらない |
| fixture標高APIのエラーログ | 出力先とJSON形式は同じ。同じホスト名のため、ログ名だけが `http.log.error` から `http.log.error.log3` に変わる。座標はPOSTの本文にあり、Caddyは本文を記録しない |

- **番号のずれ:** `log3` は、`log` を持つサイトをファイルの先頭から0、1、2…と数えた番号。HereRiskより前で `log` を持つサイトを増減するとずれ、HereRiskのエラーログに座標が残りうる。Caddyfileを変えるたびに、適用の前に4.3の `check_caddy_logs.py` を実行する。比較元は `Caddyfile.before-ui` のままにする。ほかのサイトのログ設定を意図して変えたときは `the log settings of another site differ` と出るが、`hererisk_error` に関するNGが出たら適用しない。
- **ホスト名の大文字:** `HereRisk.…` のように大文字を含むHostヘッダーを直接送ると、専用のログ名が付かず、中継の失敗時に座標が既定ログへ残りうる。ブラウザは小文字にして送るため、通常の利用では起きない。
- **デバッグログ:** Caddyの `debug` オプションを有効にしている間は、ほかのログにURLが出うる。HereRiskの公開中は有効にしない。
- **`handle_errors` は使わない:** 2.6.2では、同じサーバーにあるほかのサイトのエラーログまで出なくなる。
- **代替案:** 5.3で座標が残った場合は第7章で戻し、座標をURLではなくPOSTの本文で送る方式（UIの変更が必要）を別に検討する。

### 4.4 適用

```sh
sudo install -o root -g caddy -m 0640 /etc/caddy/Caddyfile.ui-candidate /etc/caddy/Caddyfile
sudo systemctl reload caddy
systemctl is-active caddy
sudo journalctl -u caddy --since '2 min ago' --no-pager | tail -20
```

`restart` ではなく `reload` を使う。`reload` は設定に問題があれば失敗し、動いている設定が残る。

### 4.5 Basic認証のパスワードを設定・変更する（OWNER）

Macのターミナルで実行する。

```sh
ssh -t kagoya-brokendish ./hererisk-ui-set-password.sh
```

- ユーザーIDと新しいパスワードを入力する。ユーザーは1人だけで、新しいIDを設定すると前のIDでは入れなくなる。
- **パスワードは20文字以上**にする（パスワード管理アプリで生成した無作為なもの）。スクリプトは10文字以上なら受け付けるため、長さはOWNERが守る。
- パスワードもハッシュも、チャット、Git、ログ、報告書に記録しない。
- スクリプトは、構文の確認が通った場合だけ設定を置き換えて `reload` する。最後に `Done.` の行が出たときだけ、変更完了とする。それ以外で終わったら完了ではない。`reload` で失敗した場合は、ファイルだけが新しくなっていることがあるため、`systemctl status caddy` を確認する。
- 今のパスワードをすぐ無効にしたいときは、同じ場所の `hererisk-ui-reset-password.sh` を使う。

この2つのスクリプトは、**VPSのホームディレクトリだけにあり、Gitの管理対象外**。新しい環境や、スクリプトを失ったときは、次の手順で同じことができる（VPSで実行する）。

```sh
sudo install -o root -g caddy -m 0640 /etc/caddy/Caddyfile /etc/caddy/Caddyfile.ui-candidate
caddy hash-password                                  # 入力を求められる。引数にパスワードを書かない
sudoedit /etc/caddy/Caddyfile.ui-candidate           # basicauth の中の「ユーザーID ハッシュ」の行だけを変える
sudo -H -u caddy caddy validate --config /etc/caddy/Caddyfile.ui-candidate --adapter caddyfile
sudo install -o root -g caddy -m 0640 /etc/caddy/Caddyfile.ui-candidate /etc/caddy/Caddyfile
sudo systemctl reload caddy && echo reloaded
sudo stat -c '%U:%G %a' /etc/caddy/Caddyfile         # root:caddy 640
```

`Valid configuration` と出なければ、`install` 以降へ進まない。スクリプトを作り直すときも、この順序を守り、パスワードやハッシュをコマンドの引数に書かない（`sudo` の引数はログに残る）。作ったスクリプトの権限は `0700` にする。

# B. 検証手順

## 5. 適用直後の確認

### 5.1 fixture API（最初に確認する。1つでも違えば第7章で戻す）

VPSで実行する。期待は順に、200と `81.44`、401、401。

```sh
U=https://hererisk.brokendish.org/api/v1/elevation; D='{"lat": 35.701882, "lon": 139.713178}'
curl -sS -w '\nHTTP %{http_code}\n' -X POST -H @"$HOME/.hererisk-fixture-auth-header" -H 'Content-Type: application/json' -d "$D" "$U"
curl -sS -o /dev/null -w 'HTTP %{http_code}\n' -X POST -H 'Content-Type: application/json' -d "$D" "$U"
curl -sS -o /dev/null -w 'HTTP %{http_code}\n' -X POST -H 'Authorization: Bearer invalid' -H 'Content-Type: application/json' -d "$D" "$U"
```

### 5.2 UIの認証

Macで実行する。`tester` は設定したユーザーIDに読み替える。`-u` はパスワードの入力を求める。

```sh
B=https://hererisk.brokendish.org
curl -sS -o /dev/null -w '%{http_code}\n' "$B/"                                            # 401
curl -sS -o /dev/null -w '%{http_code}\n' "$B/api/v1/location?lat=35.681236&lon=139.767125" # 401
curl -sSI "$B/" | grep -i www-authenticate                                                 # Basic
curl -sS -o /dev/null -w '%{http_code}\n' -u tester "$B/"                                   # 200
curl -sS -u tester "$B/api/v1/location?lat=35.681236&lon=139.767125" | grep -o '"mode": *"sample"'
curl -sS -m 5 http://<VPSのIP>:8020/ ; curl -sS -m 5 http://<VPSのIP>:8001/                  # どちらも接続できない
```

### 5.3 ログに位置情報が残らないこと（利用を始める前に必ず行う）

2026-12-19の適用時にPASS。Caddyのログ設定を変えたときは、もう一度行う。実在の利用者と関係のない試験座標を使い、UIを一時的に止めて中継エラーを起こす。

```sh
cd /home/debian/Development/GitHub/HereRisk
docker compose -f deploy/ui-sample-vps/compose.yaml stop ui
curl -sS -o /dev/null -w '%{http_code}\n' -u tester 'https://hererisk.brokendish.org/api/v1/location?lat=35.123457&lon=135.765431'   # 502
docker compose -f deploy/ui-sample-vps/compose.yaml start ui
sudo journalctl -u caddy --since '5 min ago' --no-pager | grep -c '/api/v1/location'            # 1以上（記録自体はある）
sudo journalctl -u caddy --since '5 min ago' --no-pager | grep -c 'http.log.error.log3'            # 1以上（専用のログ名が付いている）
sudo journalctl -u caddy --since '5 min ago' --no-pager | grep -c -e '35.123457' -e '135.765431'  # 0
sudo grep -rlE '35\.123457|135\.765431' /var/log/caddy/ || echo none                            # none
docker compose -f deploy/ui-sample-vps/compose.yaml logs | grep -cE 'lat=|lon=|35\.123457'       # 0
```

最初の `journalctl` の結果が0のときは、エラーが記録されておらず確認になっていない。`/var/log/caddy/` は、各サイトのログの置き場所に合わせて読み替える。試験座標が残っていたら、UIを使い始めずに第7章で戻す。

### 5.4 既存サービス

```sh
docker ps --format '{{.Names}}\t{{.Status}}' | sort | diff ~/hererisk-ui-before.txt -
docker inspect -f '{{.Name}} {{.RestartCount}}' $(docker ps -q)
docker stats --no-stream
grep -E 'MemAvailable|SwapFree' /proc/meminfo
sar -W | tail -8
```

増えたコンテナが `hererisk-ui-sample-*` の2つだけで（稼働時間の表示の差は無視する）、既存コンテナの再起動回数、1.1と1.2の条件に該当しないこと。ほかのサイトのアクセスログ（`/var/log/caddy/` の各ファイル）が、適用後も増え続けていること。

## 6. iPhoneでの確認と、その後の監視

Safariで `https://hererisk.brokendish.org/` を開く。

- [ ] 証明書の警告が出ず、ユーザー名とパスワードを求められる
- [ ] 画面に合成データであることの表示が出る
- [ ] 「現在地」で位置情報の許可を求められ、許可すると結果が出る
- [ ] 許可しないときに、画面が止まらず案内が出る
- [ ] 地図を1本指で触ったときと2本指で動かしたときに、ページのスクロールと干渉しない
- [ ] 地図のタップで地点を選び、結果が出る
- [ ] 周辺のハザードマップを開け、合成データの注意書きが見える
- [ ] 地点を登録し、Safariを閉じて開き直しても残っている
- [ ] 縦向きと横向きで、文字やボタンがはみ出さない
- [ ] モバイル回線でも開ける

地図の画像は、iPhoneから国土地理院へ直接取りに行く。表示した範囲は国土地理院側に伝わる。

監視は、適用の30分後、1時間後、24時間後、7日後に5.4を行う（1.1の短時間の確認と1.2を含む）。あわせて次を見る。

```sh
sar -r -S -W | tail -20          # メモリ・swap使用量・swap入出力
ps -C caddy -o %cpu,rss,etime    # 誤ったパスワードの試行が続くと、ハッシュの照合でCPUを使う
```

`sar` は当日分を表示する。前日以前は `sar -W -f /var/log/sysstat/saDD`（DDは日）で見る。第1章の「起動の後」の条件に当たったら、第7章の「リソースの問題」の手順を行う。

# C. 切り戻し手順

## 7. 切り戻し

| 状況 | 行うこと |
|---|---|
| リソースの問題（メモリ・CPU・swap・既存サービスの応答） | 7.0 → 7.2（Caddy適用後の場合） → 7.1 |
| fixture API・ほかのサイト・認証・ログの問題 | 7.2 → 7.1 |
| すべて撤去 | 7.2 → 7.1 → 7.3 |

### 7.0 まず止める（リソースの問題）

```sh
cd /home/debian/Development/GitHub/HereRisk
docker compose -f deploy/ui-sample-vps/compose.yaml stop
docker ps --format '{{.Names}}\t{{.Status}}' | sort
grep -E 'MemAvailable|SwapFree' /proc/meminfo
```

`stop` したコンテナは、Dockerが再起動しても起動しない。5分後に、`MemAvailable`、1.1の短時間の確認、1.2をもう一度見る。

- 回復した: 7.2（Caddy適用後の場合）と7.1で切り戻し、原因を調べるまで再開しない。
- 回復しない: 同じく切り戻す。原因がHereRiskのUI以外にある可能性が高いため、ほかのサービスは操作せず、`docker stats --no-stream` と `sar` の結果を控えてOWNERが判断する。

イメージの読み込み（`docker load`）の途中なら、Ctrl-Cで止めて同じ確認をする。

### 7.1 コンテナを撤去する

```sh
cd /home/debian/Development/GitHub/HereRisk
docker compose -f deploy/ui-sample-vps/compose.yaml down
docker ps --format '{{.Names}}\t{{.Status}}' | sort
```

必ず `-f deploy/ui-sample-vps/compose.yaml` を付ける。`docker system prune` は使わない（ほかのサービスのイメージも消しうる）。Caddyが新しい設定のままなら、UIは502になるが、fixture APIは動き続ける。

### 7.2 Caddyを戻す（OWNER）

```sh
sudo cp -p /etc/caddy/Caddyfile.before-ui /etc/caddy/Caddyfile     # 権限も元の root:root 0644 に戻る
sudo -H -u caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
systemctl is-active caddy
```

5.1を実行し、fixture APIが200・401・401に戻ったことを確認する。適用後に別のサイトの設定も変えていた場合は、バックアップで上書きせず、UI用の2か所だけを元に戻す。

### 7.3 撤去

```sh
docker image ls hererisk-ui-sample
docker image rm hererisk-ui-sample:current "hererisk-ui-sample:<SHA>"
rm "$HOME/hererisk-ui-sample-<SHA>.tar.gz"
sudo rm /etc/caddy/Caddyfile.ui-candidate       # パスワードのハッシュを含む
```

### 7.4 UIを前の版へ戻す

```sh
docker tag "hererisk-ui-sample:<前のSHA>" hererisk-ui-sample:current
docker compose -f deploy/ui-sample-vps/compose.yaml up -d
```
