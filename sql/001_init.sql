-- ---------------------------------------------------------------------------
-- Azure 研修課題 — 初期テーブル
--
-- 実行方法は2通り（どちらでもよい）:
--   A. Azure Portal → SQL データベース → 「クエリ エディター (プレビュー)」に貼って実行
--   B. ローカルから  sqlcmd -S <server>.database.windows.net -d <db> -U <user> -P '<pass>' -C -i sql/001_init.sql
--
-- 何度実行しても壊れないように書いてある（存在チェック付き）。
-- バッチ区切りの GO は使っていない。ポータルのクエリエディターが GO を解釈できず
-- 「Incorrect syntax near 'GO'」になるため、sqlcmd と共用できる書き方にしている。
--
-- 本実装ではこのスキーマを拡張していく前提。ここは「疎通確認できる最小形」。
-- ---------------------------------------------------------------------------

-- 文字起こしと、その要約を保存するテーブル。
--
-- ★NVARCHAR を使う理由:
--   Azure SQL Database の既定の照合順序は SQL_Latin1_General_CP1_CI_AS。
--   VARCHAR（非 Unicode）だと日本語が「???」に化ける。
--   Unicode 文字列リテラルも N'...' と書くこと（例: N'議事録'）。
IF OBJECT_ID('dbo.transcripts', 'U') IS NULL
CREATE TABLE dbo.transcripts (
    id          INT IDENTITY(1,1) NOT NULL,
    title       NVARCHAR(200)     NOT NULL,               -- 表示用のタイトル
    source_file NVARCHAR(400)     NULL,                   -- 元の音声ファイル名（任意）
    raw_text    NVARCHAR(MAX)     NOT NULL,               -- Speech to Text の文字起こし全文
    summary     NVARCHAR(MAX)     NULL,                   -- Azure OpenAI が生成した要約
    created_at  DATETIME2(0)      NOT NULL
        CONSTRAINT DF_transcripts_created_at DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_transcripts PRIMARY KEY (id)
);

-- 新しい順に一覧表示することが多いので、作成日時に索引を張っておく。
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = 'IX_transcripts_created_at' AND object_id = OBJECT_ID('dbo.transcripts')
)
CREATE INDEX IX_transcripts_created_at ON dbo.transcripts (created_at DESC);

-- 確認: 作成されたテーブルの列定義を表示する。
-- max_length_bytes が NVARCHAR では「文字数 x 2」、MAX 指定では -1 になる。
SELECT
    c.name        AS column_name,
    t.name        AS data_type,
    c.max_length  AS max_length_bytes,
    c.is_nullable
FROM sys.columns c
JOIN sys.types   t ON t.user_type_id = c.user_type_id
WHERE c.object_id = OBJECT_ID('dbo.transcripts')
ORDER BY c.column_id;
