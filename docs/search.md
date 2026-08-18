# 全文検索（FULL TEXT SEARCH）

保存済みのテキストと要約を、キーワード・日付範囲・ページネーションで検索する機構。
Azure SQL Database の全文検索と、比較用の LIKE 検索の両方を実装している。

## セットアップ

```bash
# 全文検索カタログと索引を作る（何度実行してもよい）
./.venv/bin/python scripts/apply_sql.py sql/003_fulltext.sql
```

出力に両方のテーブルが出れば成功。

```
table_name | indexed_column | is_enabled | language | populate_status
text_documents | content | True | Japanese | 0
summaries | summary | True | Japanese | 0
```

`populate_status` が `0` なら索引の構築完了（アイドル）。`1` は構築中。

> ポータルのクエリエディターに貼っても実行できる。`GO` を使わず `EXEC(N'...')` で
> 動的 SQL にしてあるため、クエリエディターの制約（`GO` 非対応）を回避している。

## 使い方

### 画面から

`streamlit run app.py` → **検索**タブ。

| 項目 | 説明 |
| --- | --- |
| キーワード | スペース区切りで複数指定 |
| 結合 | すべて含む (AND) / いずれか (OR) |
| 検索方法 | 全文検索 / LIKE / **両方を比較** |
| 検索対象 | 本文のみ / 要約のみ / 両方 |
| 期間 | 開始日と終了日（**UTC 基準**） |
| 1ページの件数 | ページネーションの単位 |

### コードから

```python
import db, search

cfg = db.load_config()
result = search.search(
    cfg,
    ["サーバー", "増強"],
    mode="fulltext",          # or "like"
    match="and",              # or "or"
    targets=("document", "summary"),
    date_from=date(2026, 8, 1),
    date_to=date(2026, 8, 31),
    page=1,
    page_size=20,
)
print(result.total, result.total_pages, result.elapsed_ms)
for hit in result.hits:
    print(hit.score, hit.source, hit.title, hit.snippet)
```

---

## 理解ポイント①：LIKE と FULL TEXT SEARCH の使い分け

### 日本語ワードブレーカーは形態素解析をする

Azure SQL Database には日本語のワードブレーカー（LCID 1041）が入っている。
単なる空白分割ではなく、形態素で切る。実際に索引が作ったトークンを覗くと分かる。

```bash
./.venv/bin/python scripts/bench_search.py --tokens
```

```
'オート'      ← 「オートスケール」が分割されている
'スケール'
'サーバー'    ← 長音の有無を正規化した両方が登録される
'サーバ'
'1.5倍'      ← 数字と単位はくっついたまま1トークン
'バッチ'
'処理'
```

複合語は隣接トークンの句として検索されるので、**「オートスケール」や「輪番制」は
全文検索でもちゃんとヒットする**。

### 取りこぼすのは「トークンの先頭以外に含まれる語」

問題が出るのはここ。本文に「1.5倍」「2倍」があるとき、トークンは `1.5倍` / `2倍` であり
`倍` というトークンは存在しない。全文検索には**後方一致モードが無い**ため、

| クエリ | 結果 |
| --- | --- |
| `CONTAINS(content, N'"倍"')` | **0 件** |
| `CONTAINS(content, N'"倍*"')` | 0 件（`*` は前方一致。語頭にしか効かない） |
| `content LIKE N'%倍%'` | **ヒットする** |

Microsoft のドキュメント（[KB 2252955](https://learn.microsoft.com/en-us/troubleshoot/sql/database-engine/search/full-text-search-engine-japanese-language)）も同じことを言っている。

> If a phrase consists of words without spaces, you cannot use the Full-Text functionality to
> search the phrase. Instead, you can use the LIKE keyword together with wildcard characters.
> However, the performance of the LIKE operation is lower than the performance of the
> Full-Text searching.

### 実測（このリポジトリの環境で計測）

```bash
./.venv/bin/python scripts/bench_search.py --seed 3000
```

**text_documents = 3,002 件**

| キーワード | FTS 件数 | FTS ms | LIKE 件数 | LIKE ms | 判定 |
| --- | --- | --- | --- | --- | --- |
| サーバー | 2,789 | 134 | 2,789 | 253 | FTS が 1.9 倍速い |
| 増強 | 2,237 | 137 | 2,237 | 253 | FTS が 1.8 倍速い |
| **倍** | **0** | 41 | **2,815** | 248 | **FTS が 2,815 件取りこぼし** |
| オートスケール | 2,264 | 134 | 2,264 | 227 | FTS が 1.7 倍速い |
| 輪番制 | 2,307 | 141 | 2,307 | 250 | FTS が 1.8 倍速い |

**text_documents = 2 件**（データが少ないとき）

| キーワード | FTS ms | LIKE ms |
| --- | --- | --- |
| サーバー | 25 | 23 |
| 増強 | 25 | 26 |

件数が少ないうちは**差が出ない**。ネットワークの往復時間（約 25ms）に埋もれるため。
全文検索の利点はデータ量が増えてから現れる。

### 結論：どちらを使うか

| | 全文検索 | LIKE |
| --- | --- | --- |
| 速度 | 速い（索引を使う） | 遅い（必ずスキャン） |
| 語中・語末の一致 | **取りこぼす** | 拾える |
| 索引の維持 | 必要（非同期で更新） | 不要 |
| データが少ないとき | 利点なし | 十分速い |

- **既定は全文検索**。データが増えても速度が落ちにくい
- **取りこぼしが許されない検索**（型番の部分一致、住所の一部など）は LIKE
- 実務では「全文検索で絞ってから LIKE で厳密化」の二段構えもよく使う

このアプリでは検索方法を画面で切り替えられるようにして、
**同じキーワードで件数と速度の差を目で確認できる**ようにしている。

---

## 理解ポイント②：インデックス戦略

### 全文索引

```sql
CREATE FULLTEXT INDEX ON dbo.text_documents (content LANGUAGE 1041)
KEY INDEX PK__text_doc__8AD02924...
ON ft_catalog
WITH (CHANGE_TRACKING = AUTO);
```

制約と注意点:

- **1 テーブルに 1 つだけ**。本文と要約を別テーブルに置いている今の設計なら、それぞれに張れる
- `KEY INDEX` に**一意・非 NULL・単一列**の索引名が必要（通常は主キー）
- `LANGUAGE 1041` を**必ず指定する**。省略するとデータベースの既定言語（多くは英語）で
  分割され、日本語がまともに切れない
- `CHANGE_TRACKING = AUTO` で INSERT/UPDATE に自動追随する

主キー制約に名前を付けていない場合（`doc_id INT PRIMARY KEY IDENTITY(1,1)` のような書き方）、
制約名は `PK__text_doc__8AD02924...` のように自動生成される。決め打ちできないので
`sql/003_fulltext.sql` では `sys.indexes` から引いて動的 SQL に埋め込んでいる。

### 日付範囲の索引

```sql
CREATE INDEX IX_text_documents_created_at
    ON dbo.text_documents (created_at DESC) INCLUDE (filename);
```

`INCLUDE` に一覧表示で使う列を入れると**カバリング索引**になり、本表を読みに行く
キールックアップが消える。

### LIKE には索引が効かない

```sql
content LIKE N'%キーワード%'
```

**先行ワイルドカード（`%` で始まる）があると、どんな索引も使えない。** 索引は
「先頭から順に並んでいる」ことを利用するので、先頭が不定だと絞り込めない。
必ずテーブルスキャンか索引スキャンになる。ここが全文検索との決定的な差。

`LIKE N'キーワード%'`（後方だけワイルドカード）なら索引が使える。

---

## 理解ポイント③：大規模データ対応

### OFFSET / FETCH の限界

このアプリのページネーションは `OFFSET ... FETCH NEXT ...` を使っている。

```sql
ORDER BY score DESC, created_at DESC, row_id DESC
OFFSET 100 ROWS FETCH NEXT 10 ROWS ONLY
```

実装は簡単だが、**深いページほど遅くなる**。OFFSET 100000 は「100,000 行読んで捨てる」
という意味で、捨てる行数に比例して時間がかかる。

数十万件を超えるなら**キーセットページネーション**にする。前ページの最後の値を条件に入れて、
読み捨てをなくす方法。

```sql
-- 「前ページの最後は score=520, row_id=1234 だった」場合
WHERE (score < 520) OR (score = 520 AND row_id < 1234)
ORDER BY score DESC, row_id DESC
FETCH NEXT 10 ROWS ONLY
```

代わりに「N ページ目に飛ぶ」ができなくなる（次へ／前へだけになる）。
Google の検索結果が「次へ」中心なのはこの理由。

### 全件数の取得

件数表示のために別途 `COUNT(*)` を投げると 2 回スキャンすることになる。
このアプリでは `COUNT(*) OVER ()` を使って**1 クエリで結果と全件数を同時に取っている**。

```sql
WITH raw AS ( ...UNION ALL... ),
     hits AS (SELECT *, COUNT(*) OVER () AS total FROM raw)
SELECT ... FROM hits ORDER BY ... OFFSET ... FETCH ...
```

`COUNT(*) OVER ()` は **UNION の後**に置くこと。各ブランチの中に書くと
そのブランチだけの件数になってしまう。

### 索引への反映は非同期

`CHANGE_TRACKING = AUTO` でも、索引への反映は**バックグラウンドで非同期**に行われる。
**INSERT した直後は検索結果に出ないことがある。**

```bash
# 3,000 件挿入 → 索引の構築完了まで 12 秒かかった
```

状態の確認:

```sql
SELECT OBJECT_NAME(object_id),
       CAST(OBJECTPROPERTYEX(object_id,'TableFullTextPopulateStatus') AS int)
FROM sys.fulltext_indexes;
```

`0` がアイドル（完了）。画面では「全文索引の状態」を開くと確認できる。
アプリで「保存したのに検索に出ない」ときは、まずここを見る。

> `OBJECTPROPERTYEX` や `SERVERPROPERTY` は `sql_variant` を返すため、
> pyodbc では `ODBC SQL type -16 is not yet supported` になる。`CAST(... AS int)` が必要。

### トークンの中身を見る

```sql
SELECT display_term, document_count
FROM sys.dm_fts_index_keywords(DB_ID(), OBJECT_ID('dbo.text_documents'));
```

「なぜこのキーワードでヒットしないのか」を調べる一番早い方法。
検索したい語がトークンとして存在しないなら、全文検索では絶対に一致しない。

---

## セキュリティ：検索キーワードの扱い

`CONTAINSTABLE` の検索条件は文字列だが、**パラメータとして渡せる**ので値の埋め込みはしない。

```python
CONTAINSTABLE(dbo.text_documents, content, ?, LANGUAGE 1041)
```

ただし AND / OR の構文はアプリ側で組む必要があるため、その中に入る文字だけは
自分でサニタイズしている（`search.build_contains_condition`）。

```python
# " は句の区切り、~ & | ( ) * は CONTAINS の演算子なので落とす
'a\' OR 1=1 --'  ->  '"a\'" AND "OR" AND "1=1" AND "--"'
```

キーワードは単なる文字列として扱われ、SQL としては解釈されない。

---

## 日時は UTC

`created_at` は `SYSUTCDATETIME()` / `GETUTCDATE()` で保存しているため **UTC** である。
画面の日付範囲も UTC 基準で比較する。**JST とは 9 時間ずれる**ので、
「今日アップロードしたのに範囲に入らない」ときはこれを疑う。

---

## 誤ってアップロードしたファイルを消す

クエリエディター（または `sqlcmd`）から実行する。

```sql
-- 1. 中身を確認
SELECT doc_id, filename, LEN(content) AS chars, created_at
FROM text_documents
ORDER BY doc_id DESC;

-- 2. 削除（ファイル名を指定）
DELETE FROM text_documents
WHERE filename = N'消したいファイル名.txt';
```

`doc_id` を指定して消すほうが安全（同名ファイルを複数回アップロードしている場合がある）。

```sql
DELETE FROM text_documents WHERE doc_id = 5;
```

要約も消す場合は `summaries` 側も削除する。`summaries.doc_id` に外部キーがあるため、
**参照している要約がある文書は先に要約を消さないと削除できない**。

```sql
DELETE FROM summaries WHERE doc_id = 5;
DELETE FROM text_documents WHERE doc_id = 5;
```

### ベンチマーク用のダミーデータ

`scripts/bench_search.py --seed N` で入れたデータは `filename` が `bench_` で始まる。
まとめて消せる。

```bash
./.venv/bin/python scripts/bench_search.py --cleanup
```
