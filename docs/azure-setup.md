# Azure 環境構築 手順書（Azure ポータル版）

研修課題の本実装に入る前に、ローカル PC から Azure の 3 サービスに接続できる状態を作る。

| サービス | 用途 | この手順書での作業 |
| --- | --- | --- |
| Azure OpenAI | 要約 | リソース作成 → モデルのデプロイ → キー取得 |
| Azure SQL Database | 保存 | 論理サーバー + DB 作成 → ファイアウォール → 初期テーブル |
| Azure Speech Service | 文字起こし（応用） | リソース作成 → キーとリージョン取得 |

**ゴール**: 最後に `python scripts/check_all.py` を実行して 3 つとも ✅ になること。

所要時間の目安は 30〜60 分。コマンドで同じことをやりたい場合は [azure-setup-cli.md](azure-setup-cli.md) を参照（内容は同じ。GUI で一度作って理解してから CLI 版を読むのがおすすめ）。

---

## 0. 全体像と命名規約

```mermaid
flowchart LR
    subgraph local["ローカル PC (macOS)"]
        py["Python スクリプト<br/>.env からキーを読む"]
    end
    subgraph rg["リソースグループ rg-training-xxxx (Japan East)"]
        aoai["Azure OpenAI<br/>aoai-training-xxxx<br/>デプロイ: chat-summary"]
        sqlsrv["SQL Server（論理サーバー）<br/>sql-training-xxxx"]
        sqldb["SQL Database<br/>sqldb-training"]
        speech["Speech Service<br/>speech-training-xxxx"]
    end
    py -->|"キー + エンドポイント"| aoai
    py -->|"SQL 認証 + ファイアウォール許可"| sqlsrv
    sqlsrv --- sqldb
    py -->|"キー + リージョン"| speech
```

### 命名規約

先に決めておくと迷わない。`xxxx` は自分の識別子（例: `kmatsui`）に置き換える。

| リソース | 名前 | 備考 |
| --- | --- | --- |
| リソースグループ | `rg-training-xxxx` | 後片付けはこれを消すだけで済む |
| Azure OpenAI | `aoai-training-xxxx` | **グローバル一意**。エンドポイントのサブドメインになる |
| モデルのデプロイ | `chat-summary` | 自分で決める名前。コードから呼ぶときはこれを使う |
| SQL 論理サーバー | `sql-training-xxxx` | **グローバル一意・小文字と数字とハイフンのみ** |
| SQL データベース | `sqldb-training` | サーバー内で一意ならよい |
| Speech Service | `speech-training-xxxx` | リソースグループ内で一意ならよい |

### リージョン

**すべて Japan East に統一する。** Speech Service はリージョン固定でキーとリージョンをセットで使うため、混在させると事故りやすい。

---

## 1. 事前確認

- [ ] [Azure ポータル](https://portal.azure.com) にサインインでき、研修用のサブスクリプションが選べる
      （右上のアカウント → 「ディレクトリの切り替え」でテナントを確認）
- [ ] そのサブスクリプションでリソースを作成できる権限がある（**共同作成者** 以上）

> 会社のテナントでは Azure Policy によってリージョン・SKU・リソース種別が制限されていることがある。
> 作成時に `RequestDisallowedByPolicy` で弾かれたら、自分の設定ミスではないので管理者に確認する。

### ローカルの準備

```bash
cd /Users/estyle-208/azure_tutorial

# 仮想環境（3.14 でも動くが、後で足すライブラリの対応を考えて 3.13 を既定にする）
python3.13 -m venv .venv
./.venv/bin/pip install --upgrade pip
./.venv/bin/pip install -r requirements.txt

# Azure SQL に pyodbc で繋ぐための ODBC ドライバ
brew tap microsoft/mssql-release https://github.com/Microsoft/homebrew-mssql-release
brew update
brew trust --formula microsoft/mssql-release/msodbcsql18   # ← Homebrew 6 系で必要
HOMEBREW_ACCEPT_EULA=Y brew install msodbcsql18
```

> `brew trust` が必要なのは、Homebrew 6 系ではサードパーティ tap の formula が
> **明示的に信頼するまで読み込まれない**ため（`Refusing to load formula ... from untrusted tap`）。
> これは Microsoft 公式の配布元（`github.com/Microsoft/homebrew-mssql-release`）なので信頼してよい。
> URL が Microsoft のものであることだけ確認すること。

動作確認:

```bash
./.venv/bin/python -c "import pyodbc; print(pyodbc.drivers())"
#=> ['ODBC Driver 18 for SQL Server']
```

> ⚠ `msodbcsql18` を入れる前は、この `import pyodbc` 自体が
> `Library not loaded: .../libodbc.2.dylib` で失敗する（pyodbc が unixODBC に依存しているため）。
> `msodbcsql18` を入れれば unixODBC も依存として一緒に入るので解決する。
>
> ⚠ **`DYLD_LIBRARY_PATH` を `~/.zshrc` に追記する必要はない。** 古い資料には
> `export DYLD_LIBRARY_PATH=/opt/homebrew/lib:...` を追記する手順があるが、これは
> `msodbcsql17` 時代の回避策。現在の formula はインストール時に `odbcinst -i -d` で
> ドライバを自動登録するため、環境変数なしで認識される（実機で確認済み）。
> `DYLD_LIBRARY_PATH` はそのシェルから起動する**すべてのプロセス**の
> ライブラリ探索順を書き換えるため、無関係なツールが壊れる原因になる。
>
> **ここで詰まっても先に進んでよい。** `./.venv/bin/pip install pymssql` して
> `.env` に `SQL_DRIVER_LIB=pymssql` を設定すれば、ODBC なしで接続できる
> （[troubleshooting.md](troubleshooting.md#cant-open-lib-odbc-driver-18-for-sql-server) 参照）。
> 研修の範囲では機能差はない。

```bash
# .env のひな形を用意しておく（値はこの後の手順で埋めていく）
cp .env.example .env
```

---

## 2. リソースグループを作成する

1. ポータル上部の検索ボックスに **「リソース グループ」** と入力して開く
2. **「+ 作成」**
3. 入力する
   - サブスクリプション: 研修用のもの
   - リソース グループ: `rg-training-xxxx`
   - リージョン: **(Asia Pacific) Japan East**
4. 「確認および作成」→「作成」

> 3 つのサービスをこのグループにまとめておくと、研修が終わったときに
> **グループを削除するだけで全部消せる**（課金の止め忘れを防げる）。

---

## 3. Azure OpenAI の環境構築

### 3-1. リソースを作成する

1. 検索ボックスに **「Azure OpenAI」** と入力 → **「+ 作成」**
2. 「基本」タブ
   - リソース グループ: `rg-training-xxxx`
   - リージョン: **Japan East**
   - 名前: `aoai-training-xxxx`
   - 価格レベル: **Standard S0**
3. 「ネットワーク」タブ
   - **「インターネットを含むすべてのネットワークがこのリソースにアクセスできます」** を選択
   - （本番環境なら「選択されたネットワーク」やプライベートエンドポイントを使うが、研修では不要）
4. 「確認および送信」→ 責任ある AI の利用条件に同意 → **「作成」**
5. 完了したら **「リソースに移動」**

### 3-2. モデルをデプロイする ★ここが要点

**Azure OpenAI はリソースを作っただけでは使えない。モデルをデプロイして初めて呼べるようになる。**

> ⚠ **「デプロイ」という言葉が 2 つの意味で使われている。**
> リソース作成時に出る「デプロイが完了しました」は **ARM のデプロイ**（リソースを作る操作）で、
> ここで言うモデルのデプロイとは別物。リソースグループの左メニュー「デプロイ」に出るのは前者。
> SQL や Speech には ①しかないが、**Azure OpenAI だけは ② が追加で必要**。

Foundry ポータル（`ai.azure.com`）には**新旧 2 つの UI** がある。右上の「新しい Foundry」
トグルで切り替わる。手順が違うので、どちらを使っているか先に確認すること。

#### クラシック UI の場合（手順が少ないのでおすすめ）

新 UI が開いた場合は、リソースの詳細パネルにある **「Foundry クラシックで開く」** を押すか、
右上の「新しい Foundry」トグルをオフにする。

1. リソースの概要画面から **「Microsoft Foundry ポータルを開く」**
2. 左メニューの **「デプロイ」**（または「モデル + エンドポイント」）
3. **「+ モデルのデプロイ」→「基本モデルをデプロイする」**
4. 一覧から**要約に使う小型のチャットモデル**を選ぶ
   - 使えるモデルはリージョンと時期で変わるため、ここでは特定のモデル名を指定しない。
     一覧に出ているもののうち、安価な小型モデル（`mini` / `nano` が付くもの）を選べばよい
   - 目的のモデルが出てこない場合は、**デプロイの種類を「Global Standard」** にすると選択肢が増える
5. デプロイ名を **`chat-summary`** にする
   - ⚠ **この名前がコードから呼ぶときの識別子になる。** モデル名とは別物
   - 別の名前にした場合は `.env` の `AZURE_OPENAI_DEPLOYMENT` もそれに合わせる
6. 「デプロイ」→ プロビジョニング状態が **成功** になるまで待つ

途中で「Foundry リソースにアップグレードしますか」と聞かれたら **「キャンセル」** でよい。
アップグレードしなくても今回の課題には十分で、余計な変更を避けられる。

#### 新しい Foundry UI の場合

1. 右上ナビゲーションの **「検出」** → 左ペインの **「モデル」**
2. モデルを選択 → **「展開」→「Custom 設定」**
3. デプロイ名を **`chat-summary`** にして **「デプロイ」**
4. デプロイ済みモデルの管理は 右上 **「ビルド」** → 左ペイン **「モデル」**

新 UI は **Foundry プロジェクトが前提**になっているため、「プロジェクトが必要」と表示されたら
先に右上の「プロジェクトの作成」が必要になる。手数が増えるのでクラシック UI のほうが素直。

なお、今回作ったのは Azure OpenAI（クラシック）タイプのリソースなので、
新 UI のモデルカタログには **Azure OpenAI のモデルだけ**が表示される。
要約用のチャットモデルしか使わないのでこれで問題ない。

### 3-3. キーとエンドポイントを取得する

1. Azure ポータルに戻り、Azure OpenAI リソースの **「リソース管理」→「キーとエンドポイント」**
2. **KEY 1** と **エンドポイント** をコピーして `.env` に貼る

```dotenv
AZURE_OPENAI_ENDPOINT=https://aoai-training-xxxx.openai.azure.com
AZURE_OPENAI_API_KEY=（KEY 1 の値）
AZURE_OPENAI_DEPLOYMENT=chat-summary
```

### 3-4. 動作確認

```bash
./.venv/bin/python scripts/check_openai.py
```

要約結果とトークン数が表示されれば成功。

```
② Azure OpenAI への要約リクエスト
   base_url   : https://aoai-training-xxxx.openai.azure.com/openai/v1/
   デプロイ名 : chat-summary

   --- 要約結果 ---
   - 在庫反映の遅延はバッチのスケジュール設定ミスが原因で、木曜に修正済み。
   - 繁忙期に向けたサーバー増強はコスト再算出のうえ来週判断する。
   - 問い合わせの一次受けは来月から輪番制。担当表は佐藤が金曜までに共有。

   トークン: 入力 412 / 出力 98 / 合計 510
Azure OpenAI への要約リクエストに成功しました。
```

### 理解ポイント: OpenAI API との違い

違いは 2 点だけ。

|  | 本家 OpenAI | Azure OpenAI |
| --- | --- | --- |
| エンドポイント | `https://api.openai.com/v1/` | `https://<リソース名>.openai.azure.com/openai/v1/` |
| `model` に渡す値 | モデル名（`gpt-4o-mini` など） | **デプロイ名**（`chat-summary`） |

```python
from openai import OpenAI

client = OpenAI(
    base_url="https://aoai-training-xxxx.openai.azure.com/openai/v1/",
    api_key=os.environ["AZURE_OPENAI_API_KEY"],
)
resp = client.chat.completions.create(
    model="chat-summary",          # ← デプロイ名。モデル名を書くと 404 になる
    messages=[{"role": "user", "content": "..."}],
)
```

> **補足: 日付付き `api-version` を使う旧形式**
>
> ネット上の記事や社内の他資料では、こちらの書き方をよく見かける。
>
> ```python
> from openai import AzureOpenAI
> client = AzureOpenAI(
>     azure_endpoint="https://aoai-training-xxxx.openai.azure.com",  # /openai/v1/ は付けない
>     api_key=...,
>     api_version="2024-10-21",   # GA の最新はこれ
> )
> ```
>
> どちらでも動く。v1 API（上の形式）は `api-version` の指定が不要で陳腐化しないため、
> このリポジトリのスクリプトは v1 を採用している。

---

## 4. Azure SQL Database の環境構築

### 理解ポイント: 「SQL Server」と「SQL Database」は別物

- **SQL Server（論理サーバー）** … 接続先。ホスト名 `xxx.database.windows.net`、認証、ファイアウォールを持つ
- **SQL Database** … 実体のデータベース。サーバーの中に複数作れる。課金はこちらに紐づく

`.env` の `AZURE_SQL_SERVER` にはサーバーの FQDN、`AZURE_SQL_DATABASE` にはデータベース名を入れる。ここを取り違えると `Cannot open database` になる。

### 4-1. データベースと論理サーバーを作成する

1. 検索ボックスに **「SQL データベース」** → **「+ 作成」**
2. 「基本」タブ
   - リソース グループ: `rg-training-xxxx`
   - データベース名: `sqldb-training`
   - サーバー: **「新規作成」** をクリック
     - サーバー名: `sql-training-xxxx`（小文字・グローバル一意）
     - 場所: **Japan East**
     - 認証方法: **「SQL 認証を使用する」** を選ぶ
       - ⚠ 「Microsoft Entra-only 認証」を選ぶと SQL 認証が使えなくなり、この手順書どおりに進めなくなる
     - サーバー管理者ログイン: `sqladmin`
     - パスワード: 8 文字以上で英大文字・小文字・数字・記号のうち 3 種類以上。**控えておく**
     - 「OK」
   - SQL エラスティック プールを使用しますか?: **いいえ**
   - ワークロード環境: **開発**
3. **コンピューティングとストレージ** の「データベースの構成」
   - サービス レベル: **General Purpose**
   - コンピューティング レベル: **サーバーレス**
   - 最小 vCore: **0.5**
   - 自動一時停止: **有効（1 時間）**
   - **「Azure SQL Database の無償オファーを適用する」があればオンにする**
     （毎月 100,000 vCore 秒 + 32GB まで無料。表示されない場合はサブスクリプション種別の都合なのでオフのまま進めてよい）
   - 「適用」
4. 「バックアップ ストレージの冗長性」: **ローカル冗長バックアップ ストレージ**（研修では最安でよい）
5. 「確認および作成」→「作成」。完了まで数分かかる

> **なぜサーバーレスか**: 使っていない間は自動的に一時停止し、その間コンピューティング課金が止まる。
> 研修のように「ときどき触る」用途ではコストが劇的に下がる。
> 代わりに、停止状態からの初回接続に数十秒かかる（後述）。

### 4-2. ファイアウォールを設定する ★2 つ必要

外部からの接続はすべて既定で拒否される。**2 種類の穴を開ける。**

1. 作成した **SQL Server**（データベースではなくサーバーの方）を開く
2. 「セキュリティ」→ **「ネットワーク」**
3. 「パブリック ネットワーク アクセス」: **選択されたネットワーク**
4. 以下 2 つを設定して **「保存」**
   - **「Azure サービスおよびリソースにこのサーバーへのアクセスを許可する」** を **オン**
     → これがないと**ポータルのクエリエディターが接続できない**
   - **「クライアント IPv4 アドレスを追加」** をクリック
     → これがないと**ローカル PC の Python が接続できない**

> ⚠ オフィス移動・テザリング・VPN の切り替えでグローバル IP は変わる。
> 突然 `Client with IP address ... is not allowed` が出たら、ここに IP を追加し直す。

### 4-3. 初期テーブルを作成する

1. **SQL データベース**（`sqldb-training`）を開く
2. 左メニューの **「クエリ エディター (プレビュー)」**
3. SQL 認証でログイン（`sqladmin` と設定したパスワード）
   - ⚠ サーバーレスが一時停止中だと最初の接続が失敗することがある。**1 分ほど待ってもう一度ログインする**
4. リポジトリの [`sql/001_init.sql`](../sql/001_init.sql) の中身をコピーしてエディターに貼り、**「実行」**
5. 下部に列の一覧（`id` / `title` / `source_file` / `raw_text` / `summary` / `created_at`）が表示されれば成功

> **理解ポイント: なぜ NVARCHAR か**
> Azure SQL Database の既定の照合順序は `SQL_Latin1_General_CP1_CI_AS`。
> `VARCHAR` に日本語を入れると `???` に化ける。日本語を扱う列は `NVARCHAR`、
> 文字列リテラルも `N'議事録'` のように `N` を付ける。

### 4-4. ローカルから接続する

`.env` を埋める。サーバー名とデータベース名は SQL データベースの「概要」画面で確認できる。

```dotenv
AZURE_SQL_SERVER=sql-training-xxxx.database.windows.net
AZURE_SQL_DATABASE=sqldb-training
AZURE_SQL_USER=sqladmin
AZURE_SQL_PASSWORD=（設定したパスワード）
SQL_DRIVER_LIB=pyodbc
```

```bash
./.venv/bin/python scripts/check_sql.py
```

テスト行を 1 件 INSERT → SELECT で読み戻し → DELETE する。日本語が化けないことも確認している。

```
③ Azure SQL Database への接続と SQL 実行
   サーバー   : sql-training-xxxx.database.windows.net
   データベース: sqldb-training
   ドライバ   : pyodbc

   接続成功
   テーブル dbo.transcripts を確認
   INSERT 成功 (id=1)
   SELECT 成功 (created_at=2026-08-17 04:12:33 UTC)
   日本語の往復も一致
   DELETE 成功（テスト行は残していません）

ローカルから Azure SQL Database に接続し、SQL を実行できました。
```

> 初回は「サーバーレスの復帰待ち… 20秒後に再試行」と出ることがある。これは正常。
> スクリプト側で最大 3 回まで自動的に再試行する。

---

## 5. Azure Speech Service の環境構築（応用）

### 5-1. リソースを作成する

1. 検索ボックスに **「Speech Services」** と入力
2. 検索結果から **「Speech Services」** をクリック
3. **「+ 作成」**
4. 入力する
   - リソース グループ: `rg-training-xxxx`
   - リージョン: **Japan East**
   - 名前: `speech-training-xxxx`
   - 価格レベル: **Standard S0**
5. 責任ある AI の利用条件に同意 → 「確認および作成」→「作成」

### 5-2. キーとリージョンを取得する

1. リソースの **「リソース管理」→「キーとエンドポイント」**
2. **KEY 1** と **場所/リージョン** を確認して `.env` に貼る

```dotenv
AZURE_SPEECH_KEY=（KEY 1 の値）
AZURE_SPEECH_REGION=japaneast
```

> **理解ポイント: リージョン固定**
> Speech SDK は「キー + リージョン」の組で認証する。**エンドポイント URL は `.env` に入れない。**
> ポータルの表記は `Japan East` だが、SDK に渡すのは空白なし小文字の `japaneast`。
> ここがずれていると 401 になる。

### 5-3. 動作確認

```bash
# 接続確認だけ（マイク不要・数秒）
./.venv/bin/python scripts/check_speech.py
```

キーとリージョンでアクセストークンを発行し、SDK が読み込めることまで確認する。

```bash
# 実際に文字起こしする
./.venv/bin/python scripts/check_speech.py --mic
./.venv/bin/python scripts/check_speech.py --file samples/hello.wav
```

> **macOS の落とし穴: マイク権限**
> `--mic` を使うと、ターミナルアプリ（Terminal / iTerm2 / VS Code など）に
> マイクへのアクセス権限が必要になる。無音のまま終わる場合は
> **システム設定 →「プライバシーとセキュリティ」→「マイク」** で、実行しているアプリをオンにする。
>
> ファイルを使う場合は **16kHz / モノラル / 16bit PCM の WAV** にする。
> `ffmpeg -i input.m4a -ar 16000 -ac 1 -c:a pcm_s16le output.wav`

---

## 6. 環境変数・シークレット管理

### やること

- [ ] API キーをコードに直書きしない。すべて `.env` から読む
- [ ] `.env` が Git の管理対象外になっていることを**コマンドで確認する**

```bash
# .gitignore に効いていれば、無視しているルールが表示される
git check-ignore -v .env
#=> .gitignore:2:.env    .env

# .env が追跡候補に出てこないことを確認
git status --porcelain
```

`git check-ignore` が何も出力しない場合は無視されていないので、コミットする前に `.gitignore` を直すこと。

### 理解ポイント

- セキュリティ事故の多くは「キーの直書き」と「うっかりコミット」で起きる
- **万一キーをコミット・共有してしまったら**、ポータルのリソース →「キーとエンドポイント」→
  **「キーの再生成」** を実行する。古いキーは即座に無効になる。
  履歴からファイルを消すよりも先にこれをやる
- Azure Key Vault を使えばキー自体をリポジトリ外で管理できるが、
  今回は学習コスト削減のため使わない

---

## 7. 疎通確認（仕上げ）

```bash
./.venv/bin/python scripts/check_all.py
```

```
────────────────────────────────────────────────────────────────────
 Azure 環境構築 — 疎通確認
────────────────────────────────────────────────────────────────────
...
 結果
  ✅  .env の設定
  ✅  Azure OpenAI
  ✅  Azure SQL Database
  ✅  Azure Speech Service

 すべて完了。本実装に進める状態です。
```

これで研修課題の成果物 3 件を満たしている。

| 成果物 | 対応するスクリプト |
| --- | --- |
| Python から要約リクエストが送れる状態 | `check_openai.py` |
| ローカル PC から DB に接続でき、SQL 実行が可能 | `check_sql.py` |
| Python から Speech API に接続できる状態 | `check_speech.py` |

うまくいかない場合は [troubleshooting.md](troubleshooting.md) をエラーメッセージで検索する。

---

## 8. コスト管理と後片付け

### 課金の効き方

| サービス | 課金の単位 | 抑え方 |
| --- | --- | --- |
| Azure OpenAI | 入出力トークン数 | 小型モデルを使う。無駄なリクエストを投げない |
| Azure SQL Database | サーバーレスが**起動していた秒数** + ストレージ | 自動一時停止 1 時間。無償オファーがあれば適用 |
| Speech Service | 音声の処理時間 | S0 には無料枠がある。長時間の音声を繰り返し流さない |

### 予算アラートを設定しておく

1. ポータルで **「サブスクリプション」** → 対象のサブスクリプション
2. 「コスト管理」→ **「予算」** → **「+ 追加」**
3. 金額（例: 3,000 円）と通知先メールを設定

> 会社のサブスクリプションで予算を作る権限がない場合は、
> 代わりに「コスト分析」を週 1 回見る運用でもよい。

### 研修が終わったら

**リソースグループごと削除する。** 個別に消すと消し忘れが出る。

1. 「リソース グループ」→ `rg-training-xxxx`
2. **「リソース グループの削除」** → グループ名を入力して確定

---

## 次のステップ

- コマンドで同じ環境を作り直す・後片付けする → [azure-setup-cli.md](azure-setup-cli.md)
- エラーが出た → [troubleshooting.md](troubleshooting.md)
