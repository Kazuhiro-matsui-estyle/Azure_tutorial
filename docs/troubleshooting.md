# トラブルシューティング

エラーメッセージで検索して使う（`Cmd + F`）。
手順そのものは [azure-setup.md](azure-setup.md)（ポータル版） / [azure-setup-cli.md](azure-setup-cli.md)（CLI 版）を参照。

- [Azure OpenAI](#azure-openai)
- [Azure SQL Database](#azure-sql-database)
- [Azure Speech Service](#azure-speech-service)
- [リソース作成・共通](#リソース作成共通)
- [ローカル環境](#ローカル環境)

---

## Azure OpenAI

### DeploymentNotFound (404)

```
Error code: 404 - The API deployment for this resource does not exist.
```

**原因のほとんどは「モデル名とデプロイ名の取り違え」。**

Azure OpenAI では `model` パラメータに**デプロイ名**を渡す。モデル名（`gpt-4o-mini` など）を渡すと、
同名のデプロイが存在しない限り 404 になる。

確認手順:

1. Foundry ポータル（`ai.azure.com`）→「デプロイ」でデプロイ名を確認する
2. `.env` の `AZURE_OPENAI_DEPLOYMENT` と一致しているか確認する（大文字小文字・ハイフンも含めて）

```bash
# CLI ならこれで一覧できる
az cognitiveservices account deployment list -n <リソース名> -g <RG> -o table
```

デプロイ自体を作っていない場合は、[azure-setup.md の 3-2](azure-setup.md#3-2-モデルをデプロイする-ここが要点) を実施する。
**Azure OpenAI はリソースを作っただけでは使えない。**

### 401 Unauthorized (Azure OpenAI)

```
Error code: 401 - Access denied due to invalid subscription key
```

- `AZURE_OPENAI_API_KEY` と `AZURE_OPENAI_ENDPOINT` が**別々のリソースのもの**になっていないか
  （複数のリソースを作って混ざるのがよくあるパターン）
- キーをコピーするときに前後の空白が混ざっていないか
- 「キーとエンドポイント」画面で KEY 1 を再確認する

### 429 Too Many Requests

```
Error code: 429 - Requests to the ChatCompletions Operation have exceeded token rate limit
```

- クォータ（TPM: 1 分あたりのトークン数）が不足している
- Foundry ポータル →「クォータ」で、そのリージョン・モデルの割り当てを確認する
- デプロイの種類を **Global Standard** にして作り直すと通ることが多い
- 数秒待って再実行するだけで通る場合もある（瞬間的なレート超過）

### エンドポイントに接続できない

```
APIConnectionError: Connection error.
```

- `AZURE_OPENAI_ENDPOINT` の綴りを確認する（`https://<リソース名>.openai.azure.com`）
- CLI で作った場合、**`--custom-domain` を付け忘れる**とこのエンドポイントが生成されない

```bash
az cognitiveservices account show -n <リソース名> -g <RG> --query properties.endpoint -o tsv
```

出力が空、または `*.cognitiveservices.azure.com` になっている場合は、リソースを作り直す。

### モデルの一覧に使いたいモデルが出てこない

- デプロイの種類を **Global Standard** に変えると選択肢が増える
- Japan East に来ていないモデルの可能性がある。CLI で確認できる:

```bash
az cognitiveservices model list -l japaneast -o table
```

---

## Azure SQL Database

### Client with IP address ... is not allowed

```
Cannot open server 'sql-training-xxxx' requested by the login.
Client with IP address '203.0.113.10' is not allowed to access the server.
```

ファイアウォールに自分のグローバル IP が登録されていない。

- ポータル: SQL **Server**（データベースではない）→「セキュリティ」→「ネットワーク」→
  **「クライアント IPv4 アドレスを追加」** → 保存
- CLI:

```bash
MYIP=$(curl -fsS https://api.ipify.org)
az sql server firewall-rule create -g <RG> -s <サーバー名> -n MyLocalIP \
  --start-ip-address $MYIP --end-ip-address $MYIP
```

⚠ **オフィス移動・テザリング・VPN 切り替えでグローバル IP は変わる。** 昨日まで動いていたのに
急にこのエラーが出たら、まずこれを疑う。

### クエリ エディターが接続できない

ポータルのクエリエディターは **Azure 側から接続してくる**ため、自分の IP を許可しただけでは足りない。

SQL Server →「ネットワーク」→ **「Azure サービスおよびリソースにこのサーバーへのアクセスを許可する」を オン** にして保存する。

CLI では次の規則がこれに相当する（`0.0.0.0-0.0.0.0` は IP 範囲ではなく特殊な意味を持つ）:

```bash
az sql server firewall-rule create -g <RG> -s <サーバー名> -n AllowAzureServices \
  --start-ip-address 0.0.0.0 --end-ip-address 0.0.0.0
```

### Error 40613 / ログインタイムアウト

```
Database 'sqldb-training' on server '...' is not currently available. (40613)
Login timeout expired
```

**サーバーレスが自動一時停止から復帰している最中。** 異常ではない。

- 30〜60 秒待ってもう一度実行する
- `scripts/check_sql.py` は最大 3 回まで自動で再試行する
- 接続文字列のタイムアウトを長め（60 秒）にしておくと成功しやすい

毎回待つのが煩わしければ、自動一時停止を無効にできる（ただし課金は増える）:

```bash
az sql db update -g <RG> -s <サーバー名> -n <DB名> --auto-pause-delay -1
```

### Login failed for user

```
Login failed for user 'sqladmin'. (18456)
```

- ユーザー名・パスワードの入力ミス
- **サーバー作成時に「Microsoft Entra-only 認証」を選んでいると SQL 認証は使えない**

現在の設定を確認する:

```bash
az sql server ad-only-auth get -g <RG> -n <サーバー名>
```

`azureAdOnlyAuthentication: true` なら SQL 認証は無効。無効化するか、サーバーを作り直す:

```bash
az sql server ad-only-auth disable -g <RG> -n <サーバー名>
```

パスワードを忘れた場合はリセットできる:

```bash
az sql server update -g <RG> -n <サーバー名> --admin-password "<新しいパスワード>"
```

### サーバーに到達できない

```
Adaptive Server is unavailable or does not exist (sql-training-xxxx.database.windows.net)
[Microsoft][ODBC Driver 18 for SQL Server]TCP Provider: ... server was not found
```

サーバー名そのものが間違っている（名前解決できていない）。

- `AZURE_SQL_SERVER` は **`<サーバー名>.database.windows.net`** の形式。`.database.windows.net` を付け忘れていないか
- サーバー名だけを確認する:

```bash
az sql server list -g <RG> --query "[].fullyQualifiedDomainName" -o tsv
```

### Cannot open database

```
Cannot open database "sql-training-xxxx" requested by the login. (4060)
```

`AZURE_SQL_DATABASE` に**サーバー名を入れてしまっている**ことが多い。

```dotenv
AZURE_SQL_SERVER=sql-training-xxxx.database.windows.net   # 接続先（論理サーバー）
AZURE_SQL_DATABASE=sqldb-training                         # 実体のデータベース
```

### テーブルが存在しない

`check_sql.py` が「テーブル dbo.transcripts がありません」と言う場合、初期テーブルをまだ作っていない。

- ポータル: SQL データベース →「クエリ エディター (プレビュー)」に [`sql/001_init.sql`](../sql/001_init.sql) を貼って実行
- CLI:

```bash
sqlcmd -S <サーバー名>.database.windows.net -d <DB名> -U <ユーザー> -P '<パスワード>' -C -i sql/001_init.sql
```

### Incorrect syntax near 'GO'

ポータルのクエリエディターは `GO`（バッチ区切り）を解釈できない。
`GO` を消して実行するか、`sqlcmd` を使う。`sql/001_init.sql` は `GO` を使わずに書いてあるのでそのまま貼れる。

### 日本語が ??? になる

列が `VARCHAR`（非 Unicode）になっている。Azure SQL Database の既定の照合順序では日本語を保持できない。

- 列は `NVARCHAR` にする
- 文字列リテラルも `N'議事録'` のように `N` を付ける

```sql
-- NG
INSERT INTO dbo.transcripts (title, raw_text) VALUES ('議事録', 'テスト');
-- OK
INSERT INTO dbo.transcripts (title, raw_text) VALUES (N'議事録', N'テスト');
```

Python から DB-API のパラメータで渡す場合は、ドライバが Unicode として送るのでこの問題は起きない。

### Refusing to load formula ... from untrusted tap

```
Error: Refusing to load formula microsoft/mssql-release/msodbcsql18 from untrusted tap
microsoft/mssql-release.
```

Homebrew 6 系では、サードパーティ tap の formula は**明示的に信頼するまで読み込まれない**
（サプライチェーン対策）。formula が壊れているわけではない。

```bash
brew trust --formula microsoft/mssql-release/msodbcsql18
HOMEBREW_ACCEPT_EULA=Y brew install msodbcsql18
```

tap 全体を信頼する場合は `brew trust microsoft/mssql-release`。
`github.com/Microsoft/homebrew-mssql-release` は Microsoft 公式の配布元なので信頼してよい。
tap の URL が Microsoft のものであることだけ確認すること。

### DYLD_LIBRARY_PATH を設定すべき？

**不要。** 古い資料には `~/.zshrc` に
`export DYLD_LIBRARY_PATH=/opt/homebrew/lib:$DYLD_LIBRARY_PATH` を追記する手順があるが、
これは `msodbcsql17` 時代の回避策。現在の formula はインストール時に
`odbcinst -i -d` でドライバを自動登録するため、環境変数なしで認識される。

```bash
odbcinst -q -d                                        # 登録済みドライバ
python -c "import pyodbc; print(pyodbc.drivers())"    # pyodbc から見えるか
```

ここに `ODBC Driver 18 for SQL Server` が出ていれば設定は不要。
`DYLD_LIBRARY_PATH` はそのシェルから起動するすべてのプロセスに影響するため、
必要がないなら設定しないほうが安全。

### ODBC Driver 17 と 18 の違い

資料によっては `msodbcsql17` を入れる手順になっている。18 が現行なので 18 でよいが、
**接続文字列のドライバ名が変わる**ことに注意する。

```python
DRIVER={ODBC Driver 17 for SQL Server}   # 資料のコード
DRIVER={ODBC Driver 18 for SQL Server}   # 18 を入れたならこちら
```

このリポジトリのコード（`scripts/check_sql.py` / `db.py`）は最初から 18 を指定している。

### Can't open lib 'ODBC Driver 18 for SQL Server'

```
('01000', "[01000] [unixODBC][Driver Manager]Can't open lib
'/opt/homebrew/lib/libmsodbcsql.18.dylib' : file not found")
```

ODBC ドライバが入っていないか、Apple Silicon でパスが噛み合っていない。

**方法 A: ドライバを入れる**

```bash
brew tap microsoft/mssql-release https://github.com/Microsoft/homebrew-mssql-release
brew update
HOMEBREW_ACCEPT_EULA=Y brew install msodbcsql18

# 認識されているか確認
odbcinst -q -d
python -c "import pyodbc; print(pyodbc.drivers())"
```

**方法 B: ODBC を使わないドライバに切り替える（手っ取り早い）**

```bash
./.venv/bin/pip install pymssql
```

```dotenv
# .env
SQL_DRIVER_LIB=pymssql
```

`pymssql` は wheel だけで完結するため ODBC ドライバが要らない。
研修の範囲（SQL 認証での接続と SQL 実行）では機能差は問題にならない。

---

## Azure Speech Service

### Speech で 401 / リージョン不一致

```
   認証に失敗しました (HTTP 401)
WebSocket upgrade failed: Authentication error (401)
```

Speech Service は **「キー + リージョン」の組**で認証する。片方だけ合っていても通らない。

- `.env` の `AZURE_SPEECH_REGION` は**空白なしの小文字**（ポータル表記 `Japan East` → `japaneast`）
- **エンドポイント URL を入れない**。リージョン識別子だけを入れる
- 複数の Speech リソースを作っている場合、キーとリージョンが別リソースのものになっていないか

```bash
# キーとリージョンの組が有効かだけを確認する（マイク不要）
./.venv/bin/python scripts/check_speech.py
```

### Speech で無音のまま終わる

`ResultReason.NoMatch` になる場合。

**マイクを使っているとき（`--mic`）**

macOS のマイク権限が必要。
**システム設定 →「プライバシーとセキュリティ」→「マイク」** で、実行しているターミナルアプリ
（Terminal / iTerm2 / VS Code など）をオンにする。設定後はアプリの再起動が必要なことがある。

**ファイルを使っているとき（`--file`）**

WAV の形式が合っていない。**16kHz / モノラル / 16bit PCM** に変換する。

```bash
ffmpeg -i input.m4a -ar 16000 -ac 1 -c:a pcm_s16le output.wav
```

**言語の指定**

既定は `ja-JP`。英語の音声なら `--language en-US` を付ける。
言語が合っていないと認識できず無音扱いになる。

### ModuleNotFoundError: azure.cognitiveservices.speech

```bash
./.venv/bin/pip install -r requirements.txt
```

このパッケージは native ライブラリを同梱した wheel で配布されており、
Python のバージョンには依存しない（3.13 / 3.14 のどちらでも入る）。

---

## リソース作成・共通

### リソース グループを作成するためのアクセス許可がありません

```
リソース グループをサブスクリプション <subscription-id> に作成するための
アクセス許可がありません。
```

RBAC の問題。アカウントに **共同作成者 (Contributor)** 以上のロールが付いていない。
リソース名やリージョンの指定は関係ない。

1. 自分のロールを確認する
   **サブスクリプション → 対象のサブスクリプション → 「アクセス制御 (IAM)」→
   「アクセスの確認」→「自分のアクセスを表示」**
2. 既に使えるリソースグループが無いか確認する
   **ホーム → 「リソース グループ」**。研修用に管理者が先に作っている場合がある
3. 無ければ管理者に依頼する。依頼時は次を伝えると一度で済む
   - サブスクリプション名と ID
   - 希望するリソースグループ名とリージョン（Japan East）
   - **共同作成者ロール**（サブスクリプション全体が難しければリソースグループ単位でよい）
   - **リソースプロバイダーの登録確認**: `Microsoft.CognitiveServices`（Azure OpenAI / Speech）と
     `Microsoft.Sql`（SQL Database）。未登録だとリソースグループの権限があっても作成に失敗し、
     **登録はサブスクリプションレベルの操作なので自分では実行できない**

### RequestDisallowedByPolicy

```
Resource 'xxx' was disallowed by policy.
```

会社のテナントで Azure Policy による制限がかかっている（リージョン・SKU・リソース種別など）。
**自分の設定ミスではない。** サブスクリプションの管理者に、
研修で必要なリソース種別とリージョンを伝えて許可を依頼する。

### 名前が既に使われている

`Azure OpenAI` のリソース名と `SQL Server` の論理サーバー名は**グローバルに一意**である必要がある
（世界中の Azure で重複できない）。`-kmatsui` のような個人識別子を付けて回避する。

SQL の論理サーバー名は**小文字・数字・ハイフンのみ**。大文字やアンダースコアは使えない。

### サブスクリプションが選べない / 作成ボタンが押せない

- 権限が「閲覧者」になっている可能性がある。**共同作成者**以上が必要
- ポータル右上のディレクトリ（テナント）が個人用に切り替わっていないか確認する

### 課金が心配

```bash
# リソースグループごと削除すれば課金は止まる（復元不可）
az group delete -n <RG> --yes --no-wait
```

サーバーレスの SQL は使っていない間は自動停止するので、消し忘れてもコンピューティング課金は増えにくい。
ただしストレージ課金は残るので、研修が終わったらグループごと削除する。

---

## ローカル環境

### .env が読まれない

```bash
# リポジトリのルートに .env があるか
ls -la .env

# 中身の確認（キーは伏せて）
./.venv/bin/python scripts/check_env.py
```

- `.env` はリポジトリのルート（`requirements.txt` と同じ階層）に置く
- 値を `"` で囲む必要はない。囲むと引用符ごと値として読まれる場合がある
- `=` の前後に空白を入れない

### .env をコミットしそうになった / してしまった

```bash
git check-ignore -v .env    # 無視されていればルールが表示される
```

何も出力されない場合は無視されていない。`.gitignore` を確認する。

**すでにコミット・push してしまった場合は、まずキーを無効化する。**
履歴からファイルを消すより先にこれをやる（漏れたキーは即座に失効させるのが最優先）。

```bash
az cognitiveservices account keys regenerate -n <リソース名> -g <RG> --key-name Key1
```

ポータルなら「キーとエンドポイント」→「キーの再生成」。
SQL のパスワードは `az sql server update --admin-password` で変更する。

### pip install が失敗する

```bash
# Python のバージョンを確認（3.13 推奨、3.14 でも可）
./.venv/bin/python -V

# pip を最新にしてから再試行
./.venv/bin/pip install --upgrade pip
./.venv/bin/pip install -r requirements.txt
```

### スクリプトが `ModuleNotFoundError: dotenv` で落ちる

システムの `python3` で実行している。仮想環境の Python を使う。

```bash
./.venv/bin/python scripts/check_all.py    # ← .venv/bin/python を明示する
```
