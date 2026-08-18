"""Azure SQL Database へのアクセスをまとめたモジュール。

接続部分は scripts/check_sql.py と同じ方式（実績があるので作り直さない）。
  SQL_DRIVER_LIB=pyodbc  … 既定。ODBC Driver 18 が必要
  SQL_DRIVER_LIB=pymssql … ODBC ドライバ不要

DB-API の paramstyle がドライバごとに違うため、プレースホルダを出し分ける。
  pyodbc  → qmark    ('?')
  pymssql → pyformat ('%s')

例外はそのまま送出する。画面表示は呼び出し側（app.py）が行う。
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / ".env"

ODBC_DRIVER = "ODBC Driver 18 for SQL Server"
REQUIRED_KEYS = (
    "AZURE_SQL_SERVER",
    "AZURE_SQL_DATABASE",
    "AZURE_SQL_USER",
    "AZURE_SQL_PASSWORD",
)


class ConfigError(Exception):
    def __init__(self, missing: list[str]) -> None:
        self.missing = missing
        super().__init__("設定が不足しています: " + ", ".join(missing))


@dataclass(frozen=True)
class SqlConfig:
    server: str
    database: str
    user: str
    password: str
    driver_lib: str


@dataclass(frozen=True)
class CachedSummary:
    """キャッシュから取り出した要約。"""

    summary_id: int
    summary: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    created_at: object


def load_config() -> SqlConfig:
    from dotenv import load_dotenv

    load_dotenv(ENV_PATH)

    values: dict[str, str] = {}
    missing: list[str] = []
    for key in REQUIRED_KEYS:
        value = (os.getenv(key) or "").strip()
        if not value or value.startswith("<") or "xxxx" in value:
            missing.append(key)
        else:
            values[key] = value

    if missing:
        raise ConfigError(missing)

    return SqlConfig(
        server=values["AZURE_SQL_SERVER"],
        database=values["AZURE_SQL_DATABASE"],
        user=values["AZURE_SQL_USER"],
        password=values["AZURE_SQL_PASSWORD"],
        driver_lib=(os.getenv("SQL_DRIVER_LIB") or "pyodbc").strip().lower(),
    )


def _connect(cfg: SqlConfig, autocommit: bool = False):
    """(connection, プレースホルダ) を返す。

    autocommit=True が必要な場面がある。CREATE FULLTEXT CATALOG などの一部の DDL は
    「ユーザートランザクション内では実行できない」ため、暗黙のトランザクションを
    開かせないようにする必要がある。
    """
    if cfg.driver_lib == "pymssql":
        import pymssql

        conn = pymssql.connect(
            server=cfg.server,
            user=cfg.user,
            password=cfg.password,
            database=cfg.database,
            login_timeout=60,  # サーバーレスの復帰待ちのため長め
            timeout=60,
            autocommit=autocommit,
        )
        return conn, "%s"

    import pyodbc

    conn_str = (
        f"DRIVER={{{ODBC_DRIVER}}};"
        f"SERVER=tcp:{cfg.server},1433;"
        f"DATABASE={cfg.database};"
        f"UID={cfg.user};"
        f"PWD={cfg.password};"
        "Encrypt=yes;"
        "TrustServerCertificate=no;"
        "Connection Timeout=60;"
    )
    return pyodbc.connect(conn_str, autocommit=autocommit), "?"


@contextmanager
def connection(cfg: SqlConfig, autocommit: bool = False):
    """接続を開いて (cursor, プレースホルダ) を渡し、終わったら必ず閉じる。"""
    conn, ph = _connect(cfg, autocommit)
    try:
        yield conn.cursor(), ph
        if not autocommit:
            conn.commit()
    except Exception:
        if not autocommit:
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001 — 後始末なので失敗は無視
                pass
        raise
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# text_documents
# ---------------------------------------------------------------------------
def save_document(cfg: SqlConfig, filename: str, content: str) -> int:
    """アップロードされたテキストを保存し、採番された doc_id を返す。"""
    with connection(cfg) as (cur, ph):
        cur.execute(
            f"INSERT INTO dbo.text_documents (filename, content)"
            f" OUTPUT INSERTED.doc_id VALUES ({ph}, {ph})",
            (filename, content),
        )
        return cur.fetchone()[0]


def list_documents(cfg: SqlConfig, limit: int = 20) -> list[tuple]:
    """保存済みテキストの一覧（新しい順）。本文は長いので文字数だけ返す。"""
    with connection(cfg) as (cur, ph):
        cur.execute(
            f"SELECT TOP {int(limit)} doc_id, filename, LEN(content) AS chars, created_at"
            " FROM dbo.text_documents ORDER BY doc_id DESC"
        )
        return [tuple(row) for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# summaries（要約の保存 + キャッシュ）
# ---------------------------------------------------------------------------
def find_cached_summary(
    cfg: SqlConfig, content_hash: str, style: str, deployment: str
) -> CachedSummary | None:
    """同一テキスト・同一条件の要約が既にあれば返す（キャッシュヒット）。

    キーに style と deployment を含めるのは、同じ本文でも形式やモデルが違えば
    別の要約になるため。本文だけをキーにすると誤ったヒットが起きる。
    """
    with connection(cfg) as (cur, ph):
        cur.execute(
            "SELECT summary_id, summary, prompt_tokens, completion_tokens, total_tokens, created_at"
            f" FROM dbo.summaries"
            f" WHERE content_hash = {ph} AND style = {ph} AND deployment = {ph}",
            (content_hash, style, deployment),
        )
        row = cur.fetchone()

    if row is None:
        return None
    return CachedSummary(
        summary_id=row[0],
        summary=row[1],
        prompt_tokens=row[2],
        completion_tokens=row[3],
        total_tokens=row[4],
        created_at=row[5],
    )


def save_summary(
    cfg: SqlConfig,
    *,
    content_hash: str,
    style: str,
    deployment: str,
    summary: str,
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    doc_id: int | None = None,
) -> int:
    """要約を保存して summary_id を返す。

    同じキーが既にあれば UNIQUE 制約違反になるので、その場合は既存行を更新する
    （キャッシュを無視して再要約したときの経路）。
    """
    with connection(cfg) as (cur, ph):
        cur.execute(
            "SELECT summary_id FROM dbo.summaries"
            f" WHERE content_hash = {ph} AND style = {ph} AND deployment = {ph}",
            (content_hash, style, deployment),
        )
        existing = cur.fetchone()

        if existing:
            summary_id = existing[0]
            cur.execute(
                "UPDATE dbo.summaries SET"
                f" summary = {ph}, prompt_tokens = {ph}, completion_tokens = {ph},"
                f" total_tokens = {ph}, created_at = SYSUTCDATETIME()"
                f" WHERE summary_id = {ph}",
                (summary, prompt_tokens, completion_tokens, total_tokens, summary_id),
            )
            return summary_id

        cur.execute(
            "INSERT INTO dbo.summaries"
            " (content_hash, style, deployment, summary,"
            "  prompt_tokens, completion_tokens, total_tokens, doc_id)"
            f" OUTPUT INSERTED.summary_id"
            f" VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph})",
            (
                content_hash,
                style,
                deployment,
                summary,
                prompt_tokens,
                completion_tokens,
                total_tokens,
                doc_id,
            ),
        )
        return cur.fetchone()[0]


def list_summaries(cfg: SqlConfig, limit: int = 20) -> list[tuple]:
    """要約の一覧（新しい順）。"""
    with connection(cfg) as (cur, ph):
        cur.execute(
            f"SELECT TOP {int(limit)} summary_id, style, deployment, total_tokens,"
            " LEFT(summary, 60) AS preview, created_at"
            " FROM dbo.summaries ORDER BY summary_id DESC"
        )
        return [tuple(row) for row in cur.fetchall()]


def usage_totals(cfg: SqlConfig) -> tuple[int, int, int, int]:
    """DB 全体の累計を (件数, 入力, 出力, 合計トークン) で返す。

    実際に API を呼んで生成した回数ぶんの使用量。キャッシュヒットは
    API を呼んでいないのでここには積み上がらない。
    """
    with connection(cfg) as (cur, ph):
        cur.execute(
            "SELECT COUNT(*), ISNULL(SUM(prompt_tokens), 0), ISNULL(SUM(completion_tokens), 0),"
            " ISNULL(SUM(total_tokens), 0) FROM dbo.summaries"
        )
        row = cur.fetchone()
        return (int(row[0]), int(row[1]), int(row[2]), int(row[3]))


def describe_error(exc: Exception) -> tuple[str, str, str]:
    """DB の例外から (見出し, 対処, troubleshooting.md の見出し) を組み立てる。"""
    text = str(exc)

    if "Client with IP address" in text or "40615" in text:
        return (
            "ファイアウォールに拒否されました",
            "SQL Server の「ネットワーク」で、現在のクライアント IP を追加してください。"
            "ネットワークを変えると IP も変わります。",
            "Client with IP address ... is not allowed",
        )
    if "40613" in text or "is not currently available" in text or "timeout expired" in text.lower():
        return (
            "データベースが一時停止から復帰中です",
            "サーバーレスの自動一時停止から復帰するのに数十秒かかります。少し待って再実行してください。",
            "Error 40613 / ログインタイムアウト",
        )
    if "Login failed for user" in text or "18456" in text:
        return (
            "ログインに失敗しました",
            "AZURE_SQL_USER と AZURE_SQL_PASSWORD を確認してください。",
            "Login failed for user",
        )
    if "Invalid object name" in text:
        return (
            "テーブルがありません",
            "sql/002_summaries.sql をクエリエディター（または sqlcmd）で実行してください。",
            "テーブルが存在しない",
        )
    if "Adaptive Server is unavailable" in text or "server was not found" in text:
        return (
            "サーバーに到達できません",
            "AZURE_SQL_SERVER が <サーバー名>.database.windows.net の形式か確認してください。",
            "サーバーに到達できない",
        )
    if "libodbc" in text or "Can't open lib" in text or "dlopen" in text:
        return (
            "ODBC ドライバを読み込めません",
            "brew install msodbcsql18 を実行するか、.env に SQL_DRIVER_LIB=pymssql を設定してください。",
            "Can't open lib 'ODBC Driver 18 for SQL Server'",
        )
    return ("データベースエラー", f"{type(exc).__name__}: {exc}", "")
