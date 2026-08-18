-- ---------------------------------------------------------------------------
-- Azure 研修課題 — 全文検索（FULL TEXT SEARCH）のセットアップ
--
-- 実行方法:
--   A. ./.venv/bin/python scripts/apply_sql.py sql/003_fulltext.sql   （おすすめ）
--   B. Azure Portal → SQL データベース → 「クエリ エディター」に貼って実行
--
-- 何度実行しても壊れない（存在チェック付き）。
--
-- ★なぜ EXEC(N'...') で囲んでいるか
--   CREATE FULLTEXT CATALOG / CREATE FULLTEXT INDEX は「バッチ内で単独」でなければならず、
--   通常は GO で区切る。しかしポータルのクエリエディターは GO を解釈できない
--   （Incorrect syntax near 'GO' になる）。
--   EXEC で動的 SQL にすると独立したバッチとして実行されるため、GO なしの1ファイルで完結できる。
--
-- ★Azure SQL Database での可用性（公式の機能比較表より）
--   全文検索          … 利用可（Microsoft 製以外のフィルター/ワードブレーカーは非対応）
--   セマンティック検索 … 利用不可
-- ---------------------------------------------------------------------------

-- ===========================================================================
-- 1. フルテキストカタログ
--    全文索引の入れ物。データベースに1つ作れば足りる。
-- ===========================================================================
IF NOT EXISTS (SELECT 1 FROM sys.fulltext_catalogs WHERE name = 'ft_catalog')
    EXEC(N'CREATE FULLTEXT CATALOG ft_catalog AS DEFAULT');

-- ===========================================================================
-- 2. dbo.text_documents.content の全文索引
--
--    ★KEY INDEX には「一意・非NULL・単一列」の索引名が必要。
--      text_documents は `doc_id INT PRIMARY KEY IDENTITY(1,1)` と書かれており、
--      主キー制約名が PK__text_doc__8AD02924... のように自動生成されている。
--      名前を決め打ちできないので sys.indexes から引いて動的 SQL に埋め込む。
--
--    ★LANGUAGE 1041 = 日本語のワードブレーカー。
--      指定しないとデータベースの既定言語（多くは英語）で分割され、日本語がまともに切れない。
--
--    ★CHANGE_TRACKING = AUTO で INSERT/UPDATE に自動追随する。
--      ただし索引への反映は非同期。INSERT 直後は検索に出ないことがある。
-- ===========================================================================
IF NOT EXISTS (
    SELECT 1 FROM sys.fulltext_indexes WHERE object_id = OBJECT_ID('dbo.text_documents')
)
BEGIN
    DECLARE @pk_docs sysname = (
        SELECT i.name FROM sys.indexes i
        WHERE i.object_id = OBJECT_ID('dbo.text_documents') AND i.is_primary_key = 1
    );
    DECLARE @sql_docs nvarchar(max) = N'
        CREATE FULLTEXT INDEX ON dbo.text_documents (content LANGUAGE 1041)
        KEY INDEX ' + QUOTENAME(@pk_docs) + N'
        ON ft_catalog
        WITH (CHANGE_TRACKING = AUTO)';
    EXEC sp_executesql @sql_docs;
END

-- ===========================================================================
-- 3. dbo.summaries.summary の全文索引
--    全文索引は「1テーブルに1つ」しか作れない。本文と要約を別テーブルに持っている
--    今の設計なら、それぞれに1つずつ張れる。
-- ===========================================================================
IF NOT EXISTS (
    SELECT 1 FROM sys.fulltext_indexes WHERE object_id = OBJECT_ID('dbo.summaries')
)
BEGIN
    DECLARE @pk_sum sysname = (
        SELECT i.name FROM sys.indexes i
        WHERE i.object_id = OBJECT_ID('dbo.summaries') AND i.is_primary_key = 1
    );
    DECLARE @sql_sum nvarchar(max) = N'
        CREATE FULLTEXT INDEX ON dbo.summaries (summary LANGUAGE 1041)
        KEY INDEX ' + QUOTENAME(@pk_sum) + N'
        ON ft_catalog
        WITH (CHANGE_TRACKING = AUTO)';
    EXEC sp_executesql @sql_sum;
END

-- ===========================================================================
-- 4. 日付範囲の絞り込み用インデックス（インデックス戦略）
--
--    created_at で絞る検索が入るので、非クラスター化索引を張る。
--    INCLUDE に一覧表示で使う列を入れて「カバリング索引」にすると、
--    本表を読みに行かずに索引だけで結果を返せる（キールックアップが消える）。
--
--    なお LIKE '%キーワード%' は先行ワイルドカードのため、どんな索引を張っても使えない。
--    必ずテーブル/索引スキャンになる。ここが FTS との決定的な差。
-- ===========================================================================
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_text_documents_created_at')
    CREATE INDEX IX_text_documents_created_at
        ON dbo.text_documents (created_at DESC) INCLUDE (filename);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_summaries_created_at')
    CREATE INDEX IX_summaries_created_at
        ON dbo.summaries (created_at DESC) INCLUDE (style, deployment, total_tokens);

-- ===========================================================================
-- 5. 確認
-- ===========================================================================
SELECT
    OBJECT_NAME(fi.object_id)                     AS table_name,
    c.name                                        AS indexed_column,
    fi.is_enabled,
    l.name                                        AS language,
    CAST(OBJECTPROPERTYEX(fi.object_id, 'TableFullTextPopulateStatus') AS int) AS populate_status
FROM sys.fulltext_indexes fi
JOIN sys.fulltext_index_columns fic ON fic.object_id = fi.object_id
JOIN sys.columns c ON c.object_id = fic.object_id AND c.column_id = fic.column_id
LEFT JOIN sys.fulltext_languages l ON l.lcid = fic.language_id;
