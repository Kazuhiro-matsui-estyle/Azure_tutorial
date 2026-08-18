#!/usr/bin/env python3
"""SQL ファイルを Azure SQL Database に適用する小さなランナー。

    ./.venv/bin/python scripts/apply_sql.py sql/003_fulltext.sql

ポータルのクエリエディターを開かずに Mac から DDL を流せる。
`GO`（単独行）でバッチに分割して順に実行するので、GO を含むスクリプトも扱える。
サーバーレスの一時停止から復帰するのを待つリトライ付き。
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import db  # noqa: E402

# 単独行の GO（前後の空白と行コメントは許容）
GO_PATTERN = re.compile(r"^\s*GO\s*(?:--.*)?$", re.IGNORECASE | re.MULTILINE)

MAX_ATTEMPTS = 4
RETRY_WAIT_SEC = 20


def split_batches(sql: str) -> list[str]:
    return [b.strip() for b in GO_PATTERN.split(sql) if b.strip()]


def run_batch(cur, batch: str) -> None:
    """1バッチを実行し、結果セットがあれば表示する。"""
    cur.execute(batch)
    while True:
        if cur.description:
            headers = [d[0] for d in cur.description]
            rows = cur.fetchall()
            if rows:
                print("      " + " | ".join(headers))
                for row in rows:
                    print("      " + " | ".join("" if v is None else str(v) for v in row))
        if not cur.nextset():
            break


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(f"使い方: {Path(argv[0]).name} <SQLファイル>", file=sys.stderr)
        return 2

    path = Path(argv[1])
    if not path.is_absolute():
        path = ROOT / path
    if not path.exists():
        print(f"ファイルがありません: {path}", file=sys.stderr)
        return 1

    sql = path.read_text(encoding="utf-8")
    batches = split_batches(sql)
    print(f"{path.relative_to(ROOT)} — {len(batches)} バッチ")

    cfg = db.load_config()

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with db.connection(cfg, autocommit=True) as (cur, _ph):
                for i, batch in enumerate(batches, 1):
                    head = batch.splitlines()[0][:60]
                    print(f"  [{i}/{len(batches)}] {head}…")
                    run_batch(cur, batch)
            print("完了")
            return 0
        except Exception as exc:  # noqa: BLE001
            text = str(exc)
            retryable = any(
                m in text for m in ("40613", "is not currently available", "timeout expired")
            )
            if retryable and attempt < MAX_ATTEMPTS:
                print(f"  サーバーレスの復帰待ち… {RETRY_WAIT_SEC}秒後に再試行")
                time.sleep(RETRY_WAIT_SEC)
                continue
            print(f"\n失敗: {exc}", file=sys.stderr)
            title, advice, section = db.describe_error(exc)
            print(f"→ {title}: {advice}", file=sys.stderr)
            if section:
                print(f"   docs/troubleshooting.md の「{section}」", file=sys.stderr)
            return 1

    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
