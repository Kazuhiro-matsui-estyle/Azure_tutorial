#!/usr/bin/env python3
"""③ Azure SQL Database に接続して SQL を実行できることを確認する。

    ./.venv/bin/python scripts/check_sql.py

テスト行を1件 INSERT → SELECT で読み戻し → DELETE する。
日本語をそのまま往復させるので、NVARCHAR / 照合順序の確認も兼ねている。

ドライバは .env の SQL_DRIVER_LIB で切り替える。
  pyodbc  … 既定。別途 ODBC Driver 18 のインストールが必要
  pymssql … pip install pymssql だけで動く（ODBC 不要）。macOS で詰まったときの逃げ道
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env  # noqa: E402

ODBC_DRIVER = "ODBC Driver 18 for SQL Server"
TABLE = "dbo.transcripts"

# 日本語を往復させて文字化けしないことを確認する
TEST_TITLE = "疎通確認（このレコードは自動削除されます）"
TEST_TEXT = "日本語のテキストが化けずに保存できるかを確認するためのテストです。①②③ ＡＢＣ 😀"

# サーバーレスの自動一時停止から復帰するのを待つためのリトライ設定
MAX_ATTEMPTS = 3
RETRY_WAIT_SEC = 20

# 一時停止からの復帰待ちなど「待てば直る」エラーの目印
RETRYABLE_MARKERS = (
    "40613",                      # Database is not currently available
    "is not currently available",
    "Login timeout expired",
    "timeout expired",
    "40501",                      # service is busy
)

# ファイアウォール未設定など「待っても直らない」エラーの目印
FIREWALL_MARKERS = (
    "40615",
    "Client with IP address",
    "not allowed to access the server",
)

# サーバー名そのものが間違っている（名前解決できない）ときの目印
HOST_MARKERS = (
    "Adaptive Server is unavailable",
    "server was not found",
    "getaddrinfo",
    "Name or service not known",
    "nodename nor servname",
)

# ODBC まわりの不備。pyodbc は import した時点で dlopen に失敗することがあるので、
# ドライバ名だけでなく unixODBC の共有ライブラリ名も見る
ODBC_MARKERS = (
    ODBC_DRIVER,
    "Can't open lib",
    "libodbc",
    "unixodbc",
    "Library not loaded",
    "dlopen",
)


def _msg(exc: Exception) -> str:
    return str(exc)


def _connect(cfg: dict[str, str], lib: str):
    """(connection, パラメータのプレースホルダ) を返す。

    プレースホルダは DB-API の paramstyle が異なるため分岐する。
      pyodbc  → qmark    ('?')
      pymssql → pyformat ('%s')
    """
    server = cfg["AZURE_SQL_SERVER"]
    database = cfg["AZURE_SQL_DATABASE"]
    user = cfg["AZURE_SQL_USER"]
    password = cfg["AZURE_SQL_PASSWORD"]

    if lib == "pymssql":
        import pymssql

        conn = pymssql.connect(
            server=server,
            user=user,
            password=password,
            database=database,
            login_timeout=60,   # サーバーレス復帰待ちのため長め
            timeout=60,
        )
        return conn, "%s"

    import pyodbc

    available = pyodbc.drivers()
    if ODBC_DRIVER not in available:
        raise RuntimeError(
            f"ODBC ドライバ '{ODBC_DRIVER}' が見つかりません。"
            f" 検出されたドライバ: {available or 'なし'}"
        )

    conn_str = (
        f"DRIVER={{{ODBC_DRIVER}}};"
        f"SERVER=tcp:{server},1433;"
        f"DATABASE={database};"
        f"UID={user};"
        f"PWD={password};"
        "Encrypt=yes;"
        "TrustServerCertificate=no;"
        "Connection Timeout=60;"   # サーバーレス復帰待ちのため長め
    )
    return pyodbc.connect(conn_str), "?"


def _connect_with_retry(cfg: dict[str, str], lib: str):
    last: Exception | None = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return _connect(cfg, lib)
        except Exception as exc:  # noqa: BLE001 — ドライバごとに例外型が違うため
            last = exc
            text = _msg(exc)

            if any(m in text for m in FIREWALL_MARKERS):
                break  # 待っても直らないので即座に諦める

            if any(m in text for m in RETRYABLE_MARKERS) and attempt < MAX_ATTEMPTS:
                print(_env.dim(
                    f"   サーバーレスの復帰待ち… {RETRY_WAIT_SEC}秒後に再試行"
                    f" ({attempt}/{MAX_ATTEMPTS - 1})"
                ))
                time.sleep(RETRY_WAIT_SEC)
                continue
            break

    assert last is not None
    raise last


def _explain(exc: Exception, lib: str) -> None:
    """例外の内容から「次に何をすればいいか」を出す。"""
    text = _msg(exc)

    if any(m in text for m in FIREWALL_MARKERS):
        _env.hint(
            "SQL サーバーのファイアウォールに自分の IP が登録されていません。"
            " ポータル → SQL Server → 「ネットワーク」→「クライアント IPv4 アドレスを追加」。"
            " ネットワークを変えると IP も変わるので、その都度追加が必要です。",
            "Client with IP address ... is not allowed",
        )
    elif "Login failed for user" in text or "18456" in text:
        _env.hint(
            "SQL 認証のユーザー名かパスワードが違います。"
            " サーバー作成時に「Microsoft Entra 認証のみ」を選んでいると SQL 認証は使えません。",
            "Login failed for user",
        )
    elif "Cannot open database" in text or "4060" in text:
        _env.hint(
            f"データベース '{os.getenv('AZURE_SQL_DATABASE')}' が見つかりません。"
            " AZURE_SQL_DATABASE にはサーバー名ではなくデータベース名を入れます。",
            "Cannot open database",
        )
    elif any(m in text for m in HOST_MARKERS):
        _env.hint(
            f"サーバー '{os.getenv('AZURE_SQL_SERVER')}' に到達できません。"
            " AZURE_SQL_SERVER が <サーバー名>.database.windows.net の形式か、"
            " 綴りが合っているか確認してください。",
            "サーバーに到達できない",
        )
    elif any(m in text for m in RETRYABLE_MARKERS):
        _env.hint(
            "サーバーレスが一時停止から復帰しきっていません。1分ほど待ってもう一度実行してください。",
            "Error 40613 / ログインタイムアウト",
        )
    elif isinstance(exc, ModuleNotFoundError):
        pkg = "pymssql" if lib == "pymssql" else "pyodbc"
        _env.hint(f"./.venv/bin/pip install {pkg}")
    elif any(m in text for m in ODBC_MARKERS):
        # ODBC 側の問題は「ドライバ未導入」と「unixODBC 未導入（import 時に dlopen で失敗）」の
        # 2 パターンあるが、対処は同じなのでまとめて案内する
        _env.hint(
            "ODBC まわりが未整備です。次のどちらかで解決します。\n"
            "     (a) brew tap microsoft/mssql-release https://github.com/Microsoft/homebrew-mssql-release\n"
            "         brew update && HOMEBREW_ACCEPT_EULA=Y brew install msodbcsql18\n"
            "         （unixodbc も依存として一緒に入る）\n"
            "     (b) ODBC を使わない方法に切り替える（手っ取り早い）:\n"
            "         ./.venv/bin/pip install pymssql\n"
            "         .env に SQL_DRIVER_LIB=pymssql を設定",
            "Can't open lib 'ODBC Driver 18 for SQL Server'",
        )
    else:
        _env.hint("エラーメッセージで docs/troubleshooting.md を検索してください。")


def main() -> bool:
    _env.load()
    print(_env.bold("③ Azure SQL Database への接続と SQL 実行"))

    cfg = _env.require(
        "AZURE_SQL_SERVER",
        "AZURE_SQL_DATABASE",
        "AZURE_SQL_USER",
        "AZURE_SQL_PASSWORD",
    )
    lib = _env.get("SQL_DRIVER_LIB", "pyodbc").lower()
    if lib not in ("pyodbc", "pymssql"):
        print(_env.ng(f"SQL_DRIVER_LIB の値が不正です: {lib}（pyodbc か pymssql）"))
        return False

    print(_env.dim(f"   サーバー   : {cfg['AZURE_SQL_SERVER']}"))
    print(_env.dim(f"   データベース: {cfg['AZURE_SQL_DATABASE']}"))
    print(_env.dim(f"   ドライバ   : {lib}"))
    print()

    try:
        conn, ph = _connect_with_retry(cfg, lib)
    except Exception as exc:  # noqa: BLE001
        print(_env.ng("接続に失敗しました。"))
        print(_env.dim(f"   {_msg(exc)}"))
        _explain(exc, lib)
        return False

    try:
        cur = conn.cursor()

        # --- サーバー情報 -----------------------------------------------------
        cur.execute("SELECT @@VERSION, DB_NAME(), SUSER_SNAME()")
        version, dbname, login = cur.fetchone()
        print(_env.ok("   接続成功"))
        print(_env.dim(f"   {version.splitlines()[0]}"))
        print(_env.dim(f"   database={dbname} / login={login}"))
        print()

        # --- テーブルの存在確認 -----------------------------------------------
        cur.execute(
            "SELECT COUNT(*) FROM sys.tables"
            " WHERE name = 'transcripts' AND schema_id = SCHEMA_ID('dbo')"
        )
        if cur.fetchone()[0] == 0:
            print(_env.ng(f"テーブル {TABLE} がありません。"))
            _env.hint(
                "sql/001_init.sql をポータルのクエリエディター（または sqlcmd）で実行してください。",
                "テーブルが存在しない",
            )
            return False
        print(_env.ok(f"   テーブル {TABLE} を確認"))

        # --- INSERT → SELECT → DELETE ----------------------------------------
        # 値は必ずプレースホルダで渡す（文字列連結は SQL インジェクションの原因になる）
        cur.execute(
            f"INSERT INTO {TABLE} (title, source_file, raw_text)"
            f" OUTPUT INSERTED.id VALUES ({ph}, {ph}, {ph})",
            (TEST_TITLE, "check_sql.py", TEST_TEXT),
        )
        new_id = cur.fetchone()[0]
        print(_env.ok(f"   INSERT 成功 (id={new_id})"))

        cur.execute(
            f"SELECT title, raw_text, created_at FROM {TABLE} WHERE id = {ph}",
            (new_id,),
        )
        title, text, created_at = cur.fetchone()
        print(_env.ok(f"   SELECT 成功 (created_at={created_at} UTC)"))

        matched = title == TEST_TITLE and text == TEST_TEXT
        if matched:
            print(_env.ok("   日本語の往復も一致"))

        # 一致していてもいなくても、テスト行は必ず消す
        cur.execute(f"DELETE FROM {TABLE} WHERE id = {ph}", (new_id,))
        conn.commit()
        print(_env.ok("   DELETE 成功（テスト行は残していません）"))

        if not matched:
            print(_env.ng("   読み戻した値が書き込んだ値と一致しません（文字化けの可能性）"))
            print(_env.dim(f"     期待: {TEST_TEXT}"))
            print(_env.dim(f"     実際: {text}"))
            _env.hint(
                "列が VARCHAR になっていないか確認してください。日本語には NVARCHAR が必要です。",
                "日本語が ??? になる",
            )
            return False
    except Exception as exc:  # noqa: BLE001
        print(_env.ng("SQL の実行に失敗しました。"))
        print(_env.dim(f"   {_msg(exc)}"))
        _explain(exc, lib)
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001 — 後始末なので失敗は無視
            pass
        return False
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    print()
    print(_env.ok("ローカルから Azure SQL Database に接続し、SQL を実行できました。"))
    return True


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
