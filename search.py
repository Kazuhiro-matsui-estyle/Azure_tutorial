"""全文検索（FULL TEXT SEARCH）と LIKE 検索。

    キーワード（複数・AND/OR） / 日付範囲 / ページネーション / 関連度スコア

接続は db.py のものを再利用する。

【理解ポイント】LIKE と FULL TEXT SEARCH の使い分け
  日本語のワードブレーカー（LCID 1041）は形態素解析をするので、
  「オートスケール」→「オート」+「スケール」のように分割される。
  隣接トークンの句として検索されるため、複合語の検索は FTS でも効く。

  取りこぼすのは「トークンの先頭以外に含まれる語」。
  例: 本文に「1.5倍」があるとき、トークンは '1.5倍' なので
        CONTAINS(content, N'"倍"')  → 一致しない
        content LIKE N'%倍%'        → 一致する
  FTS には後方一致モードが無い（'*倍*' と書いても前方一致にしかならない）。

  → 速度が要るなら FTS、取りこぼしを許せないなら LIKE。本モジュールは両方を持ち、
     mode で切り替えて比較できるようにしている。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date, datetime

import db

# 日本語のワードブレーカー
LANGUAGE_ID = 1041

# スニペットの前後に取る文字数
SNIPPET_BEFORE = 40
SNIPPET_LENGTH = 140

TARGET_DOCUMENT = "document"
TARGET_SUMMARY = "summary"
ALL_TARGETS = (TARGET_DOCUMENT, TARGET_SUMMARY)

MODE_FULLTEXT = "fulltext"
MODE_LIKE = "like"


@dataclass(frozen=True)
class SearchHit:
    source: str          # "document" | "summary"
    row_id: int
    title: str           # filename または style
    snippet: str         # 一致箇所の周辺
    score: float         # FTS は RANK(0-1000) / LIKE は出現回数
    created_at: datetime


@dataclass(frozen=True)
class SearchResult:
    hits: list[SearchHit]
    total: int           # 条件に一致した全件数（ページネーション用）
    page: int
    page_size: int
    elapsed_ms: float
    mode: str

    @property
    def total_pages(self) -> int:
        if self.page_size <= 0:
            return 1
        return max(1, -(-self.total // self.page_size))  # 切り上げ


class SearchError(Exception):
    pass


# ---------------------------------------------------------------------------
# キーワードの前処理
# ---------------------------------------------------------------------------
def parse_keywords(raw: str) -> list[str]:
    """入力欄の文字列をキーワードのリストにする（半角/全角スペース区切り）。"""
    return [kw for kw in raw.replace("　", " ").split() if kw]


def build_contains_condition(keywords: list[str], match: str) -> str:
    """CONTAINSTABLE に渡す検索条件を組み立てる。

    値そのものはパラメータで渡すが、AND/OR の構文はここで組む必要があるため、
    構文文字になり得る記号は落としておく。

        ['議事録', 'サーバー'], 'and'  ->  '"議事録" AND "サーバー"'
    """
    if not keywords:
        raise SearchError("キーワードが空です")

    cleaned: list[str] = []
    for kw in keywords:
        # " は句の区切り、その他は CONTAINS の演算子や特殊文字になりうる
        safe = kw.replace('"', " ")
        for ch in ("~", "&", "|", "(", ")", "*"):
            safe = safe.replace(ch, " ")
        safe = safe.strip()
        if safe:
            cleaned.append(f'"{safe}"')

    if not cleaned:
        raise SearchError("有効なキーワードがありません")

    joiner = " AND " if match == "and" else " OR "
    return joiner.join(cleaned)


# ---------------------------------------------------------------------------
# SQL の組み立て
# ---------------------------------------------------------------------------
_TABLES = {
    TARGET_DOCUMENT: {
        "table": "dbo.text_documents",
        "key": "doc_id",
        "body": "content",
        "title": "filename",
    },
    TARGET_SUMMARY: {
        "table": "dbo.summaries",
        "key": "summary_id",
        "body": "summary",
        "title": "style",
    },
}


def _snippet_expr(body: str, ph: str) -> str:
    """一致箇所の周辺を切り出す式。見つからなければ先頭から。"""
    return (
        f"CASE WHEN CHARINDEX({ph}, t.{body}) > {SNIPPET_BEFORE}"
        f" THEN SUBSTRING(t.{body}, CHARINDEX({ph}, t.{body}) - {SNIPPET_BEFORE}, {SNIPPET_LENGTH})"
        f" ELSE LEFT(t.{body}, {SNIPPET_LENGTH}) END"
    )


def _date_clause(ph: str, date_from, date_to) -> tuple[str, list]:
    """日付範囲の WHERE 句。指定が無い条件は句自体を作らない。

    パラメータが NULL のときの型推論トラブルを避けるため、
    `? IS NULL OR ...` ではなく句を出し分ける。
    """
    clauses: list[str] = []
    params: list = []
    if date_from is not None:
        clauses.append(f"t.created_at >= {ph}")
        params.append(_as_datetime(date_from, end=False))
    if date_to is not None:
        # 終了日を含めるため「翌日の 0 時より前」にする
        clauses.append(f"t.created_at < {ph}")
        params.append(_as_datetime(date_to, end=True))
    return (" AND ".join(clauses), params)


def _as_datetime(value, *, end: bool):
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        base = datetime(value.year, value.month, value.day)
        if end:
            # 終了日の 23:59:59 まで含めたいので翌日 0 時にする
            from datetime import timedelta

            return base + timedelta(days=1)
        return base
    raise SearchError(f"日付として扱えません: {value!r}")


def _fulltext_branch(target: str, ph: str, condition: str, first_kw: str,
                     date_from, date_to) -> tuple[str, list]:
    meta = _TABLES[target]
    snippet = _snippet_expr(meta["body"], ph)
    where, date_params = _date_clause(ph, date_from, date_to)

    sql = (
        f"SELECT '{target}' AS source, t.{meta['key']} AS row_id,"
        f" CAST(t.{meta['title']} AS nvarchar(255)) AS title,"
        f" {snippet} AS snippet,"
        f" CAST(ft.[RANK] AS float) AS score, t.created_at"
        f" FROM CONTAINSTABLE({meta['table']}, {meta['body']}, {ph},"
        f" LANGUAGE {LANGUAGE_ID}) AS ft"
        f" JOIN {meta['table']} AS t ON t.{meta['key']} = ft.[KEY]"
    )
    # パラメータの順番は SQL 上の出現順と一致させる。
    # スニペット式が使うプレースホルダ数は式を変えるとずれるので、数えて渡す。
    #   1. スニペット用のキーワード
    #   2. CONTAINSTABLE の検索条件
    #   3. 日付
    params: list = [first_kw] * snippet.count(ph) + [condition]
    if where:
        sql += f" WHERE {where}"
        params += date_params
    return sql, params


def _like_branch(target: str, ph: str, keywords: list[str], match: str,
                 date_from, date_to) -> tuple[str, list]:
    meta = _TABLES[target]
    body = meta["body"]
    snippet = _snippet_expr(body, ph)

    # 出現回数の合計をスコアにする。
    #   (元の長さ - キーワードを消した長さ) / キーワードの長さ = 出現回数
    score_terms = [
        f"(LEN(t.{body}) - LEN(REPLACE(t.{body}, {ph}, N''))) / NULLIF(LEN({ph}), 0)"
        for _ in keywords
    ]
    score_expr = " + ".join(score_terms)

    joiner = " AND " if match == "and" else " OR "
    like_expr = joiner.join([f"t.{body} LIKE {ph}" for _ in keywords])

    sql = (
        f"SELECT '{target}' AS source, t.{meta['key']} AS row_id,"
        f" CAST(t.{meta['title']} AS nvarchar(255)) AS title,"
        f" {snippet} AS snippet,"
        f" CAST({score_expr} AS float) AS score, t.created_at"
        f" FROM {meta['table']} AS t"
    )

    params: list = [keywords[0]] * snippet.count(ph)            # スニペット
    for kw in keywords:                                         # スコア（1語につき2箇所）
        params += [kw, kw]
    conditions = [like_expr]
    like_params = [f"%{kw}%" for kw in keywords]

    where, date_params = _date_clause(ph, date_from, date_to)
    if where:
        conditions.append(where)

    sql += " WHERE " + " AND ".join(f"({c})" for c in conditions)
    params += like_params + date_params
    return sql, params


# ---------------------------------------------------------------------------
# 本体
# ---------------------------------------------------------------------------
def search(
    cfg: db.SqlConfig,
    keywords: list[str],
    *,
    mode: str = MODE_FULLTEXT,
    match: str = "and",
    targets: tuple[str, ...] = ALL_TARGETS,
    date_from=None,
    date_to=None,
    page: int = 1,
    page_size: int = 20,
) -> SearchResult:
    """複数条件で検索する。

    mode      : "fulltext"（全文検索）か "like"
    match     : "and" か "or"（複数キーワードの結合）
    targets   : ("document",) / ("summary",) / 両方
    date_from : date か datetime。以上
    date_to   : date か datetime。その日を含む
    page      : 1 起算
    """
    if not keywords:
        raise SearchError("キーワードを1つ以上指定してください")
    if mode not in (MODE_FULLTEXT, MODE_LIKE):
        raise SearchError(f"未知の検索モード: {mode}")
    if match not in ("and", "or"):
        raise SearchError(f"未知の結合方法: {match}")
    targets = tuple(t for t in targets if t in _TABLES)
    if not targets:
        raise SearchError("検索対象を1つ以上指定してください")

    page = max(1, int(page))
    page_size = max(1, int(page_size))

    started = time.perf_counter()

    with db.connection(cfg) as (cur, ph):
        branches: list[str] = []
        params: list = []

        for target in targets:
            if mode == MODE_FULLTEXT:
                condition = build_contains_condition(keywords, match)
                sql, branch_params = _fulltext_branch(
                    target, ph, condition, keywords[0], date_from, date_to
                )
            else:
                sql, branch_params = _like_branch(
                    target, ph, keywords, match, date_from, date_to
                )
            branches.append(sql)
            params += branch_params

        union = " UNION ALL ".join(f"({b})" for b in branches)

        # COUNT(*) OVER () は UNION の「後」に置く。
        # 各ブランチの中に書くとそのブランチだけの件数になってしまう。
        sql = (
            f"WITH raw AS ({union}),"
            " hits AS (SELECT *, COUNT(*) OVER () AS total FROM raw)"
            " SELECT source, row_id, title, snippet, score, created_at, total FROM hits"
            " ORDER BY score DESC, created_at DESC, row_id DESC"
            f" OFFSET {ph} ROWS FETCH NEXT {ph} ROWS ONLY"
        )
        params += [(page - 1) * page_size, page_size]

        cur.execute(sql, tuple(params))
        rows = cur.fetchall()

    elapsed_ms = (time.perf_counter() - started) * 1000

    hits = [
        SearchHit(
            source=row[0],
            row_id=row[1],
            title=row[2],
            snippet=(row[3] or "").strip(),
            score=float(row[4] or 0),
            created_at=row[5],
        )
        for row in rows
    ]
    total = int(rows[0][6]) if rows else 0

    return SearchResult(
        hits=hits,
        total=total,
        page=page,
        page_size=page_size,
        elapsed_ms=elapsed_ms,
        mode=mode,
    )


def index_status(cfg: db.SqlConfig) -> list[tuple]:
    """全文索引の状態。populate_status が 0 ならアイドル（構築完了）。

    索引への反映は非同期なので、INSERT 直後は検索に出ないことがある。
    """
    with db.connection(cfg) as (cur, ph):
        cur.execute(
            "SELECT OBJECT_NAME(fi.object_id), c.name, fi.is_enabled,"
            " CAST(OBJECTPROPERTYEX(fi.object_id,'TableFullTextPopulateStatus') AS int)"
            " FROM sys.fulltext_indexes fi"
            " JOIN sys.fulltext_index_columns fic ON fic.object_id = fi.object_id"
            " JOIN sys.columns c ON c.object_id = fic.object_id"
            "   AND c.column_id = fic.column_id"
        )
        return [tuple(r) for r in cur.fetchall()]


def tokens(cfg: db.SqlConfig, target: str = TARGET_DOCUMENT, limit: int = 200) -> list[tuple]:
    """全文索引が実際に作ったトークンを覗く（日本語の分割を目で確認する）。"""
    meta = _TABLES[target]
    with db.connection(cfg) as (cur, ph):
        cur.execute(
            f"SELECT TOP {int(limit)} display_term, document_count"
            f" FROM sys.dm_fts_index_keywords(DB_ID(), OBJECT_ID('{meta['table']}'))"
            " WHERE display_term <> 'END OF FILE'"
            " ORDER BY document_count DESC, display_term"
        )
        return [tuple(r) for r in cur.fetchall()]
