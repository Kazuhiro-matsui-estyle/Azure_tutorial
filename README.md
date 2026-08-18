# Azure テキスト要約・検索アプリ

アップロードしたテキストを Azure OpenAI で要約し、Azure SQL Database に保存して
全文検索できる Streamlit アプリ。エスタイル社内研修課題の成果物。

```
テキストファイル ──▶ 要約（Azure OpenAI）──▶ 保存（Azure SQL）──▶ 全文検索
                        ▲                                          │
                        └── キャッシュ（同じ本文は再要約しない）────┘
```

| 課題 | 内容 | 成果物 |
| --- | --- | --- |
| ① 環境構築 | 3 サービスのリソース作成とローカルからの接続 | `scripts/check_all.py` が ✅✅✅ |
| ② Streamlit アプリ | ファイルアップロード → 要約、chatbot | `streamlit run app.py` |
| ③ 要約と保存 | 要約結果の DB 保存、再要約を防ぐキャッシング | `dbo.summaries` |
| ④ 全文検索 | キーワード / 日付範囲 / ページネーション / 関連度スコア | `search.search()` |

---

## 目次

1. [できること](#できること)
2. [構成](#構成)
3. [前提](#前提)
4. [セットアップ](#セットアップ)
5. [使い方（画面）](#使い方画面)
6. [使い方（コマンド）](#使い方コマンド)
7. [運用](#運用)
8. [トラブルシューティング](#トラブルシューティング)
9. [ファイル構成](#ファイル構成)
10. [データベース](#データベース)
11. [終了と後片付け](#終了と後片付け)

---

## できること

| 機能 | 説明 |
| --- | --- |
| **要約** | `.txt` / `.md` をアップロードし、3 種類の形式で要約。トークン使用量と概算費用を表示 |
| **キャッシュ** | 同じ本文・同じ形式・同じモデルなら API を呼ばず保存済みの要約を返す |
| **全文検索** | 複数キーワード（AND / OR）、日付範囲、ページネーション、関連度スコア |
| **LIKE 検索** | 全文検索と切り替えて比較できる。日本語の語中一致を拾える代わりに遅い |
| **チャット** | Azure OpenAI との対話（ストリーミング表示） |
| **使用量** | セッションと DB 全体のトークン累計、キャッシュで節約した分 |

---

## 構成

```
　ローカル PC (macOS)                    Azure (Japan East)
┌────────────────────┐          ┌──────────────────────────┐
│  app.py            │          │  Azure OpenAI            │
│   Streamlit UI     │─────────▶│   デプロイ: chat-summary  │
│                    │  要約/対話 └──────────────────────────┘
│  aoai.py           │
│  db.py             │          ┌──────────────────────────┐
│  search.py         │─────────▶│  Azure SQL Database      │
│                    │ 保存/検索 │   サーバーレス           │
│  .env（キー）      │          │   全文索引 (LCID 1041)    │
└────────────────────┘          └──────────────────────────┘
                                ┌──────────────────────────┐
                                │  Speech Service（未使用）│
                                └──────────────────────────┘
```

`aoai.py` / `db.py` / `search.py` は Streamlit に依存していないので、CLI からも同じ関数を呼べる。

> Speech Service は環境構築だけ済ませてある。文字起こしを実装したら
> `text_documents.content` に書き込めばよく、要約・検索側の変更は不要。

---

## 前提

| | 必要なもの |
| --- | --- |
| Azure | サブスクリプションと、リソースを作成できる権限（**共同作成者**以上） |
| OS | macOS（Apple Silicon で確認済み）。Windows / Linux でも動くが手順書は macOS 前提 |
| Python | 3.13 推奨（3.14 でも依存は揃う） |
| その他 | Homebrew（ODBC ドライバの導入に使う） |

---

## セットアップ

初回は **1 → 5 を順に**。2 回目以降は 2 と 5 だけでよい。

### 1. Azure リソースを作る

[docs/azure-setup.md](docs/azure-setup.md) に沿って以下を作成する（30〜60 分）。

- リソースグループ
- Azure OpenAI + **モデルのデプロイ**（リソースを作っただけでは使えない）
- Azure SQL Database（論理サーバー + DB、サーバーレス）
- Azure Speech Service
- **ファイアウォール 2 つ**（Azure サービス許可 + 自分の IP）

コマンドで作りたい場合は [docs/azure-setup-cli.md](docs/azure-setup-cli.md)。

### 2. ローカル環境

```bash
python3.13 -m venv .venv
./.venv/bin/pip install --upgrade pip
./.venv/bin/pip install -r requirements.txt
```

Azure SQL に `pyodbc` で繋ぐための ODBC ドライバ:

```bash
brew tap microsoft/mssql-release https://github.com/Microsoft/homebrew-mssql-release
brew update
brew trust --formula microsoft/mssql-release/msodbcsql18   # Homebrew 6 系で必要
HOMEBREW_ACCEPT_EULA=Y brew install msodbcsql18

./.venv/bin/python -c "import pyodbc; print(pyodbc.drivers())"
#=> ['ODBC Driver 18 for SQL Server']
```

> ここで詰まったら `./.venv/bin/pip install pymssql` して `.env` に
> `SQL_DRIVER_LIB=pymssql` を設定すれば、ODBC なしで接続できる。
> `DYLD_LIBRARY_PATH` の設定は**不要**（詳細は [docs/troubleshooting.md](docs/troubleshooting.md)）。

### 3. 接続情報を設定する

```bash
cp .env.example .env
```

`.env` を開いて値を埋める。取得場所は [docs/azure-setup.md](docs/azure-setup.md) を参照。

| キー | 取得場所 |
| --- | --- |
| `AZURE_OPENAI_ENDPOINT` / `AZURE_OPENAI_API_KEY` | Azure OpenAI → 「キーとエンドポイント」 |
| `AZURE_OPENAI_DEPLOYMENT` | **モデル名ではなくデプロイ名**（Foundry ポータルで付けた名前） |
| `AZURE_SQL_SERVER` / `AZURE_SQL_DATABASE` | SQL データベース → 「概要」 |
| `AZURE_SQL_USER` / `AZURE_SQL_PASSWORD` | SQL 認証の管理者ログイン |
| `SQL_DRIVER_LIB` | `pyodbc`（既定）または `pymssql` |
| `AZURE_SPEECH_KEY` / `AZURE_SPEECH_REGION` | Speech Services → 「キーとエンドポイント」。リージョンは `japaneast` |

`.env` は Git 管理外。念のため確認する。

```bash
git check-ignore -v .env     # ルールが表示されれば無視されている
```

### 4. データベースを準備する

```bash
./.venv/bin/python scripts/apply_sql.py sql/001_init.sql        # 疎通確認用テーブル
./.venv/bin/python scripts/apply_sql.py sql/002_summaries.sql   # 本体テーブル
./.venv/bin/python scripts/apply_sql.py sql/003_fulltext.sql    # 全文索引
```

何度実行しても壊れない（存在チェック付き）。ポータルのクエリエディターに貼っても実行できる。

> サーバーレスが一時停止中だと 1 回目が失敗することがある。
> `apply_sql.py` は復帰を待って自動でリトライする。

### 5. 動作確認

```bash
./.venv/bin/python scripts/check_all.py
```

```
 結果
  ✅  .env の設定
  ✅  Azure OpenAI
  ✅  Azure SQL Database
  ✅  Azure Speech Service
```

4 つとも ✅ になればセットアップ完了。

---

## 使い方（画面）

```bash
./.venv/bin/streamlit run app.py
```

ブラウザで http://localhost:8501 が開く。停止は `Ctrl+C`。

### サイドバー

| 項目 | 用途 |
| --- | --- |
| 接続設定 | `.env` から読んだエンドポイント・デプロイ名・キー（マスク表示） |
| **接続テスト** | 短いプロンプトを 1 往復させて疎通を確認する |
| タイムアウト（秒） | API の制限時間。**1 秒にするとタイムアウトを再現できる** |
| リトライ回数 | 既定 0。SDK の既定は 2 だが、待ち時間が伸びて挙動が分かりにくいため |
| 入力の最大文字数 | 超えた分は切り捨てて送信する（画面に警告が出る） |
| 単価 | 費用見積もり用。Azure の料金ページで確認して入力する |

### 4 つのタブ

| タブ | 内容 |
| --- | --- |
| **要約** | ファイルをアップロード → 形式を選ぶ → 要約 → DB に保存。キャッシュヒット時は API を呼ばない |
| **検索** | キーワード（スペース区切り）、AND / OR、全文検索 / LIKE / 両方、日付範囲、ページ送り |
| **チャット** | Azure OpenAI との対話。ストリーミング表示 |
| **使用量** | セッションと DB 全体のトークン累計、キャッシュで節約した分、履歴一覧 |

詳しくは [docs/streamlit-app.md](docs/streamlit-app.md)（要約・キャッシュ）と
[docs/search.md](docs/search.md)（検索）。

---

## 使い方（コマンド）

### スクリプト

| コマンド | 用途 |
| --- | --- |
| `python scripts/check_all.py` | 環境全体の疎通確認 |
| `python scripts/check_env.py` | `.env` の設定確認（Azure に接続しない） |
| `python scripts/check_openai.py` | Azure OpenAI に要約リクエスト |
| `python scripts/check_sql.py` | SQL 接続と INSERT / SELECT / DELETE |
| `python scripts/check_speech.py` | Speech Service への接続確認 |
| `python scripts/check_speech.py --mic` | マイクから文字起こし |
| `python scripts/apply_sql.py <file.sql>` | SQL ファイルを DB に適用（`GO` 対応） |
| `python scripts/bench_search.py` | 全文検索と LIKE を実測比較 |
| `./scripts/provision.sh` | Azure CLI で環境構築（既定は dry-run） |

### モジュールとして使う

```python
import aoai, db, search

# 要約
cfg = aoai.load_config()
client = aoai.create_client(cfg, timeout=60.0)
summary, usage = aoai.summarize(client, cfg.deployment, "要約したい文章", "bullets")

# 検索
scfg = db.load_config()
result = search.search(
    scfg,
    keywords=["議事録", "サーバー"],
    mode="fulltext",          # "fulltext" | "like"
    match="and",              # "and" | "or"
    targets=("document", "summary"),
    date_from=None, date_to=None,
    page=1, page_size=20,
)
for hit in result.hits:
    print(f"{hit.score:6.1f} [{hit.source}] {hit.title}: {hit.snippet}")
print(f"{result.total} 件 / {result.elapsed_ms:.0f}ms")
```

要約の形式は `aoai.SUMMARY_STYLES` に定義（`bullets` / `paragraph` / `actions`）。

---

## 運用

### 起動と停止

```bash
./.venv/bin/streamlit run app.py                        # 起動
./.venv/bin/streamlit run app.py --server.headless true # ブラウザを自動で開かない
```

停止は `Ctrl+C`。バックグラウンドで起動した場合は次で止める。

```bash
pkill -f "streamlit run app.py"
```

### IP アドレスが変わったとき ★頻出

オフィス移動・テザリング・VPN の切り替えでグローバル IP は変わる。
昨日まで動いていたのに急に次のエラーが出たら、まずこれを疑う。

```
Client with IP address 'x.x.x.x' is not allowed to access the server.
```

ポータル → **SQL Server**（データベースではない）→「ネットワーク」→
**「クライアント IPv4 アドレスを追加」**→ 保存。

CLI なら次のとおり。

```bash
MYIP=$(curl -fsS https://api.ipify.org)
az sql server firewall-rule update -g <RG> -s <サーバー名> -n MyLocalIP \
  --start-ip-address $MYIP --end-ip-address $MYIP
```

### サーバーレスの一時停止

Azure SQL は 60 分アクセスがないと自動的に一時停止し、コンピューティング課金が止まる。
停止状態からの初回接続は**復帰に数十秒かかり、1 回目が失敗することがある**。異常ではない。

- `check_sql.py` と `apply_sql.py` は自動でリトライする
- アプリで失敗した場合はもう一度実行する
- 待ちたくない場合は自動一時停止を無効にできる（課金は増える）

```bash
az sql db update -g <RG> -s <サーバー名> -n <DB名> --auto-pause-delay -1
```

### 全文索引の状態確認

索引への反映は**非同期**。INSERT 直後は検索に出ないことがある。

```python
import db, search
cfg = db.load_config()
for row in search.index_status(cfg):
    print(row)      # populate_status が 0 ならアイドル（構築完了）
```

日本語がどう分割されているかを実際に覗ける。

```python
for term, count in search.tokens(cfg)[:20]:
    print(term, count)
```

### コストの監視

| サービス | 課金の単位 | 抑え方 |
| --- | --- | --- |
| Azure OpenAI | 入出力トークン数 | キャッシュを効かせる。入力の最大文字数を下げる。小型モデルを使う |
| Azure SQL | サーバーレスが起動していた秒数 + ストレージ | 自動一時停止 60 分。無償オファーがあれば適用 |
| Speech | 音声の処理時間 | S0 の無料枠内に収める |

アプリの「使用量」タブで、DB に記録された累計トークンと概算費用を確認できる。
サブスクリプションに**予算アラート**（ポータル → サブスクリプション → コスト管理 → 予算）を
設定しておくと事故を防げる。

### キーのローテーション

キーを漏らした・コミットしてしまった場合は、**履歴を消すより先にキーを無効化する**。

```bash
az cognitiveservices account keys regenerate -n <リソース名> -g <RG> --key-name Key1
az sql server update -g <RG> -n <サーバー名> --admin-password '<新しいパスワード>'
```

ポータルなら「キーとエンドポイント」→「キーの再生成」。再生成後は `.env` を更新する。

### データのメンテナンス

ベンチマークで投入したダミーデータは `filename` が `bench_` で始まる行だけ。

```bash
./.venv/bin/python scripts/bench_search.py --seed 2000    # 投入
./.venv/bin/python scripts/bench_search.py --cleanup      # 削除
```

保存済みデータの確認:

```sql
SELECT TOP 10 doc_id, filename, LEN(content) AS chars, created_at
FROM dbo.text_documents ORDER BY doc_id DESC;

SELECT COUNT(*) AS 要約件数, SUM(total_tokens) AS 総トークン FROM dbo.summaries;
```

### バックアップ

Azure SQL Database は**自動でバックアップされる**（既定 7 日間の PITR）。
明示的な操作は不要。復元はポータルの「復元」から時点を指定する。

---

## トラブルシューティング

エラーメッセージで [docs/troubleshooting.md](docs/troubleshooting.md) を検索する。
よくあるものは次のとおり。

| 症状 | 原因 |
| --- | --- |
| `Client with IP address ... is not allowed` | ファイアウォールに自分の IP が未登録（[運用](#ip-アドレスが変わったとき-頻出)） |
| `Error 40613` / ログインタイムアウト | サーバーレスが復帰中。待って再実行 |
| `DeploymentNotFound` (404) | `model` にモデル名を渡している。デプロイ名を指定する |
| 401 Unauthorized | キーとエンドポイントが別リソースのもの |
| 429 | クォータ不足。Global Standard を確認 |
| `Can't open lib 'ODBC Driver 18...'` | ODBC 未導入 → `SQL_DRIVER_LIB=pymssql` に切替 |
| `Refusing to load formula ... untrusted tap` | `brew trust --formula microsoft/mssql-release/msodbcsql18` |
| 検索しても出てこない | 全文索引が非同期。`search.index_status()` で確認 |
| 日本語が語の途中で引っかからない | 全文検索の仕様。LIKE モードに切り替える（[docs/search.md](docs/search.md)） |

---

## ファイル構成

```
.
├── app.py                    ★Streamlit アプリ（4 タブ）
├── aoai.py                   Azure OpenAI: 設定・クライアント・プロンプト・エラーの日本語化
├── db.py                     Azure SQL: 接続・保存・キャッシュ検索
├── search.py                 全文検索 / LIKE 検索（複数条件・ページネーション・スコア）
├── .env.example              キー名のテンプレート（.env は Git 管理外）
├── requirements.txt
├── docs/
│   ├── azure-setup.md        環境構築手順（Azure ポータル版）★まずこれ
│   ├── azure-setup-cli.md    環境構築手順（Azure CLI 版）
│   ├── streamlit-app.md      アプリの使い方・キャッシュの仕組み・エラー確認手順
│   ├── search.md             全文検索。LIKE との使い分け・インデックス戦略・大規模データ対応
│   └── troubleshooting.md    エラーメッセージ別の対処
├── sql/
│   ├── 001_init.sql          dbo.transcripts（環境構築の疎通確認用）
│   ├── 002_summaries.sql     dbo.text_documents / dbo.summaries（アプリ本体）
│   └── 003_fulltext.sql      全文検索カタログ・索引・日付索引
├── samples/
│   └── sample_meeting.txt    動作確認用のダミー議事録
└── scripts/
    ├── provision.sh          Azure CLI で環境構築（既定は dry-run）
    ├── apply_sql.py          SQL ファイルを DB に適用（ポータル不要）
    ├── bench_search.py       全文検索と LIKE を実測比較
    ├── check_all.py          ①〜④をまとめて実行
    ├── check_env.py          ① .env の設定確認（Azure に接続しない）
    ├── check_openai.py       ② Azure OpenAI への要約リクエスト
    ├── check_sql.py          ③ SQL の接続と INSERT/SELECT/DELETE
    └── check_speech.py       ④ Speech Service への接続・文字起こし
```

---

## データベース

| テーブル | 役割 | 定義 |
| --- | --- | --- |
| `dbo.transcripts` | 環境構築の疎通確認専用（`check_sql.py` が使う） | `sql/001_init.sql` |
| `dbo.text_documents` | アップロードされたテキストの保管 | `sql/002_summaries.sql` |
| `dbo.summaries` | 要約結果の保存 + 再要約を防ぐキャッシュ | `sql/002_summaries.sql` |

### キャッシュの仕組み

`summaries` の `(content_hash, style, deployment)` に UNIQUE 制約を張り、これをキャッシュキーにする。

- `content_hash` は**実際に API へ送った本文**の SHA-256。切り詰め上限を変えたときに
  古い要約がヒットするのを防ぐ
- `style` と `deployment` を含めるのは、同じ本文でも形式やモデルが違えば結果が変わるため

### 全文索引

`sql/003_fulltext.sql` で `text_documents.content` と `summaries.summary` に張る
（日本語ワードブレーカー LCID 1041）。全文索引は **1 テーブルに 1 つだけ**作れる。

---

## 終了と後片付け

研修が終わったら**リソースグループごと削除**する。個別に消すと消し忘れが出る。

```bash
az group delete -n <RG> --yes --no-wait
```

ポータルなら「リソース グループ」→ 対象 →「リソース グループの削除」。
**復元できない**ので、必要なデータは先に取り出しておくこと。

---

## 開発上の約束

- **API キーをコードに直書きしない。** すべて `.env` から読む
- `.env` は `.gitignore` 済み。作業前に `git check-ignore -v .env` で確認する
- キーを漏らしてしまったら、履歴を消すより先に**ポータルでキーを再生成**して無効化する
- `aoai.py` / `db.py` / `search.py` は Streamlit に依存させない（CLI から使えなくなるため）
