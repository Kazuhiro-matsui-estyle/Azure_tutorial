# Azure 環境構築 手順書（Azure CLI 版）

[azure-setup.md](azure-setup.md)（ポータル版）と**まったく同じリソース**を、コマンドだけで作る。

**使いどころ**

- 一度ポータルで作って理解したあと、**作り直し**を一発でやりたい
- 同僚に**再現可能な形**で共有したい
- 研修終了後に**確実に後片付け**したい

初めて触るときはポータル版を先にやったほうが、画面と概念が結びついて理解しやすい。

> 全ステップを 1 本にしたスクリプトが [`scripts/provision.sh`](../scripts/provision.sh) にある。
> 既定は dry-run（コマンドを表示するだけ）なので、まず中身を確認してから `--apply` を付ける。

---

## 0. 準備

```bash
brew install azure-cli sqlcmd
```

| ツール | 役割 |
| --- | --- |
| `azure-cli` (`az`) | リソースの作成 |
| `sqlcmd` | T-SQL の実行。**ポータルのクエリエディターの代わり** |

> `sqlcmd` は Go 実装で、**ODBC ドライバのインストールが不要**。
> Mac から Azure SQL に SQL を流すだけならこれが一番手軽。

```bash
az login                    # ブラウザが開く。会社テナントなら az login --tenant <tenant-id>
az account show -o table    # 対象のサブスクリプションになっているか確認
az account set --subscription "<サブスクリプション名>"
```

---

## 1. 変数を定義する

**書き換えるのはこのブロックだけ。** 以降のコマンドはすべてこの変数を参照する。

```bash
LOC=japaneast
SUFFIX=kmatsui                 # 自分の識別子

RG=rg-training-$SUFFIX
AOAI=aoai-training-$SUFFIX     # グローバル一意（エンドポイントのサブドメインになる）
DEPLOY=chat-summary            # デプロイ名 = コードから呼ぶ名前
SQLSRV=sql-training-$SUFFIX    # グローバル一意・小文字のみ
SQLDB=sqldb-training
SQLADMIN=sqladmin
SPEECH=speech-training-$SUFFIX

# パスワードはコマンド履歴に残さないよう対話入力する
read -rsp "SQL 管理者パスワード: " SQLPASS; echo
```

---

## 2. リソースグループ

> ポータル版の「2. リソースグループを作成する」に相当

```bash
az group create -n $RG -l $LOC
```

---

## 3. Azure OpenAI

> ポータル版の「3-1. リソースを作成する」に相当

```bash
az cognitiveservices account create \
  -n $AOAI -g $RG -l $LOC \
  --kind OpenAI --sku s0 --custom-domain $AOAI --yes
```

⚠ **`--custom-domain` を忘れないこと。** これを付けないと `https://<名前>.openai.azure.com` の
エンドポイントが生成されず、あとで SDK から呼べない。

### モデルをデプロイする

> ポータル版の「3-2. モデルをデプロイする」に相当

使えるモデルはリージョンと時期で変わるので、**まず一覧を見てから選ぶ**。

```bash
az cognitiveservices model list -l $LOC -o table
```

出力から要約に使う小型モデルの `Model Name` と `Version` を控えて、次のコマンドに渡す。

```bash
az cognitiveservices account deployment create \
  -n $AOAI -g $RG \
  --deployment-name $DEPLOY \
  --model-name <モデル名> --model-version <バージョン> --model-format OpenAI \
  --sku-name GlobalStandard --sku-capacity 10
```

- `--deployment-name` が **コードの `model` に渡す名前**になる（モデル名ではない）
- `--sku-name` は `Standard` / `GlobalStandard` / `GlobalBatch` / `ProvisionedManaged`
  - クォータ不足で失敗する場合は `GlobalStandard` を試す
  - それでも通らなければ `--sku-capacity` を下げる

### キーとエンドポイントを取得する

```bash
AOAI_ENDPOINT=$(az cognitiveservices account show -n $AOAI -g $RG --query properties.endpoint -o tsv)
AOAI_KEY=$(az cognitiveservices account keys list -n $AOAI -g $RG --query key1 -o tsv)
echo $AOAI_ENDPOINT
```

---

## 4. Azure SQL Database

> ポータル版の「4-1. データベースと論理サーバーを作成する」に相当

**サーバー（接続先）とデータベース（実体）は別のコマンドで作る。** ここが概念の違いをそのまま表している。

```bash
# 論理サーバー。--admin-user / --admin-password を指定すると SQL 認証が有効になる
az sql server create \
  -n $SQLSRV -g $RG -l $LOC \
  --admin-user $SQLADMIN --admin-password "$SQLPASS"

# データベース（General Purpose / サーバーレス）
az sql db create \
  -g $RG -s $SQLSRV -n $SQLDB \
  -e GeneralPurpose -f Gen5 -c 2 --compute-model Serverless \
  --min-capacity 0.5 --auto-pause-delay 60 \
  --backup-storage-redundancy Local \
  --use-free-limit --free-limit-exhaustion-behavior AutoPause
```

| オプション | 意味 |
| --- | --- |
| `--compute-model Serverless` | 使っていないときは自動停止して課金を止める |
| `--min-capacity 0.5` | 最小 vCore |
| `--auto-pause-delay 60` | 60 分アイドルで一時停止 |
| `--use-free-limit` | 無償オファーを適用（毎月 100,000 vCore 秒 + 32GB） |
| `--free-limit-exhaustion-behavior AutoPause` | 無料枠を使い切ったら課金せず停止する |

> `--use-free-limit` がサブスクリプションで使えない場合は、この 2 行を外して実行する。

### ファイアウォール

> ポータル版の「4-2. ファイアウォールを設定する」に相当

```bash
# 「Azure サービスおよびリソースにこのサーバーへのアクセスを許可する」と同じ
# 0.0.0.0-0.0.0.0 は IP 範囲ではなく、この設定を表す特殊な値
az sql server firewall-rule create \
  -g $RG -s $SQLSRV -n AllowAzureServices \
  --start-ip-address 0.0.0.0 --end-ip-address 0.0.0.0

# 自分のグローバル IP を許可（ローカルの Python から接続するのに必要）
MYIP=$(curl -fsS https://api.ipify.org)
az sql server firewall-rule create \
  -g $RG -s $SQLSRV -n MyLocalIP \
  --start-ip-address $MYIP --end-ip-address $MYIP
```

IP が変わったときは作り直す。

```bash
MYIP=$(curl -fsS https://api.ipify.org)
az sql server firewall-rule update -g $RG -s $SQLSRV -n MyLocalIP \
  --start-ip-address $MYIP --end-ip-address $MYIP
```

### 初期テーブル

> ポータル版の「4-3. 初期テーブルを作成する」に相当

```bash
sqlcmd -S $SQLSRV.database.windows.net -d $SQLDB \
  -U $SQLADMIN -P "$SQLPASS" -C -i sql/001_init.sql
```

- `-C` は「サーバー証明書を信頼する」。省略すると環境によっては TLS 検証で弾かれる
- サーバーレスが一時停止中だと**1 回目が失敗することがある**。1 分待ってもう一度実行する

確認:

```bash
sqlcmd -S $SQLSRV.database.windows.net -d $SQLDB -U $SQLADMIN -P "$SQLPASS" -C \
  -Q "SELECT name FROM sys.tables"
```

---

## 5. Speech Service

> ポータル版の「5. Azure Speech Service の環境構築」に相当

```bash
az cognitiveservices account create \
  -n $SPEECH -g $RG -l $LOC \
  --kind SpeechServices --sku S0 --yes

SPEECH_KEY=$(az cognitiveservices account keys list -n $SPEECH -g $RG --query key1 -o tsv)
```

`.env` に入れるのは**エンドポイント URL ではなくリージョン識別子**（`japaneast`）。
Speech SDK は「キー + リージョン」の組で認証する。

---

## 6. .env を生成する

**手で写経しない。** 転記ミスがいちばん多い事故なので、取得した値をそのまま書き出す。

```bash
cat > .env <<EOF
AZURE_OPENAI_ENDPOINT=${AOAI_ENDPOINT%/}
AZURE_OPENAI_API_KEY=$AOAI_KEY
AZURE_OPENAI_DEPLOYMENT=$DEPLOY
AZURE_OPENAI_API_VERSION=2024-10-21

AZURE_SQL_SERVER=$SQLSRV.database.windows.net
AZURE_SQL_DATABASE=$SQLDB
AZURE_SQL_USER=$SQLADMIN
AZURE_SQL_PASSWORD=$SQLPASS
SQL_DRIVER_LIB=pyodbc

AZURE_SPEECH_KEY=$SPEECH_KEY
AZURE_SPEECH_REGION=$LOC
EOF

chmod 600 .env
git check-ignore -v .env    # Git の管理対象外であることを確認
```

---

## 7. 疎通確認

```bash
./.venv/bin/python scripts/check_all.py
```

（仮想環境をまだ作っていない場合は [azure-setup.md](azure-setup.md) の「1. 事前確認」を参照）

---

## 8. 後片付け

```bash
# リソースグループごと削除する = 中のリソースが全部消える
az group delete -n $RG --yes --no-wait

# 削除されたか確認
az group list -o table
```

⚠ 復元できない。研修が終わってから実行すること。

---

## まとめて実行する

上の 2〜6 を 1 本にしたのが [`scripts/provision.sh`](../scripts/provision.sh)。

```bash
# 何が実行されるかを確認する（既定は dry-run。Azure には一切触らない）
./scripts/provision.sh

# 実際に作成する
MODEL_NAME=<モデル名> MODEL_VERSION=<バージョン> ./scripts/provision.sh --apply
```

- 既定は **dry-run**。`--apply` を付けたときだけ実行する
- パスワードは実行時に対話入力する（ソースにも履歴にも残さない）
- **冪等ではない**。同じ名前で 2 回実行するとエラーになる。作り直すときは先に `az group delete`
- `SUFFIX` などは環境変数で上書きできる: `SUFFIX=taro ./scripts/provision.sh`

---

## 参考: よく使う確認コマンド

```bash
# リソースグループの中身を一覧
az resource list -g $RG -o table

# Azure OpenAI のデプロイ一覧
az cognitiveservices account deployment list -n $AOAI -g $RG -o table

# SQL のファイアウォール規則一覧
az sql server firewall-rule list -g $RG -s $SQLSRV -o table

# SQL Database の課金設定（サーバーレスか、無償オファーが効いているか）
az sql db show -g $RG -s $SQLSRV -n $SQLDB \
  --query "{tier:sku.tier, computeModel:sku.name, minCapacity:minCapacity, autoPause:autoPauseDelay, freeLimit:useFreeLimit}"

# キーを再生成する（漏らしてしまったとき）
az cognitiveservices account keys regenerate -n $AOAI -g $RG --key-name Key1
```
