-- ---------------------------------------------------------------------------
-- Azure 研修課題 — アプリ本体のテーブル
--
-- 実行方法（001_init.sql と同じ）:
--   A. Azure Portal → SQL データベース → 「クエリ エディター (プレビュー)」に貼って実行
--   B. sqlcmd -S <server>.database.windows.net -d <db> -U <user> -P '<pass>' -C -i sql/002_summaries.sql
--
-- 何度実行しても壊れない（存在チェック付き）。GO は使っていない。
--
-- テーブルの役割:
--   dbo.transcripts     … 001_init.sql。環境構築の疎通確認専用（scripts/check_sql.py が使う）
--   dbo.text_documents  … アップロードされたテキストの保管（課題で指定されたスキーマ）
--   dbo.summaries       … 要約結果の保存 + 再要約を防ぐキャッシュ
-- ---------------------------------------------------------------------------

-- 課題で指定されたスキーマをそのまま使う。
--
-- 補足（動作は変えないが、把握しておくとよい点）:
--   * updated_at は DEFAULT なので INSERT 時にしか値が入らない。UPDATE で自動更新されるわけ
--     ではないため、更新するときは SET updated_at = SYSUTCDATETIME() を明示的に書く。
--   * GETUTCDATE() は datetime 型（約 3.33ms 精度）を返してから DATETIME2 に変換される。
--     DATETIME2 本来の精度が欲しい場合は SYSUTCDATETIME() を使う。
IF OBJECT_ID('dbo.text_documents', 'U') IS NULL
CREATE TABLE dbo.text_documents (
    doc_id     INT PRIMARY KEY IDENTITY(1,1),
    filename   NVARCHAR(255) NOT NULL,
    content    NVARCHAR(MAX) NOT NULL,
    created_at DATETIME2 DEFAULT GETUTCDATE(),
    updated_at DATETIME2 DEFAULT GETUTCDATE()
);

-- 要約結果の保存 + キャッシュ。
--
-- ★キャッシュのキーは (content_hash, style, deployment) の3つ。
--   同じ本文でも「3行の箇条書き」と「決定事項の抽出」では別の要約になるし、
--   モデルを変えれば結果も変わるため、本文だけをキーにすると誤ったキャッシュヒットが起きる。
--
--   content_hash は「実際に API へ送った本文」の SHA-256（16進64文字）。
--   切り詰め上限を変えたときに古い要約が返らないよう、送信した本文をハッシュする。
--
--   UNIQUE 制約がキャッシュの一意性を DB 側でも保証する（アプリ側の検索と二重の防御）。
--   CHAR(64) は非 Unicode。16進文字列なので NCHAR にする必要はない（索引も半分のサイズで済む）。
IF OBJECT_ID('dbo.summaries', 'U') IS NULL
CREATE TABLE dbo.summaries (
    summary_id        INT IDENTITY(1,1) NOT NULL,
    content_hash      CHAR(64)          NOT NULL,   -- 本文の SHA-256（16進）
    style             NVARCHAR(50)      NOT NULL,   -- 要約の形式（bullets/paragraph/actions...）
    deployment        NVARCHAR(100)     NOT NULL,   -- モデルのデプロイ名
    summary           NVARCHAR(MAX)     NOT NULL,   -- 要約本文
    prompt_tokens     INT               NOT NULL,   -- 入力トークン
    completion_tokens INT               NOT NULL,   -- 出力トークン
    total_tokens      INT               NOT NULL,   -- 合計
    doc_id            INT               NULL,       -- 由来の text_documents（任意）
    created_at        DATETIME2         NOT NULL
        CONSTRAINT DF_summaries_created_at DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_summaries PRIMARY KEY (summary_id),
    CONSTRAINT UQ_summaries_cache UNIQUE (content_hash, style, deployment),
    CONSTRAINT FK_summaries_doc FOREIGN KEY (doc_id) REFERENCES dbo.text_documents (doc_id)
);

-- 確認: 2つのテーブルの行数を表示する
SELECT 'text_documents' AS table_name, COUNT(*) AS rows FROM dbo.text_documents
UNION ALL
SELECT 'summaries', COUNT(*) FROM dbo.summaries;
