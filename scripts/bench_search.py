#!/usr/bin/env python3
"""FULL TEXT SEARCH と LIKE を実測で比較する。

    # 現在のデータで比較
    ./.venv/bin/python scripts/bench_search.py

    # ダミーデータを 2000 件入れてから比較（規模の効果を見る）
    ./.venv/bin/python scripts/bench_search.py --seed 2000

    # ダミーデータを消す
    ./.venv/bin/python scripts/bench_search.py --cleanup

課題の理解ポイントを数字で確認するためのスクリプト。
  - LIKE と FULL TEXT SEARCH の使い分け
  - インデックス戦略（検索性能向上）
  - 大規模データ対応

ダミーデータは filename が 'bench_' で始まる行だけを対象にするので、
自分でアップロードしたデータは触らない。
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import db      # noqa: E402
import search  # noqa: E402

BENCH_PREFIX = "bench_"

# ダミー文書の材料。「1.5倍」のように数字と単位がくっついた語を混ぜておく
# （FTS が語中で切らないケースを再現するため）
PARTS = [
    "在庫管理機能のリリース後の状況を確認した。",
    "夜間バッチのスケジュール設定ミスが原因だった。",
    "繁忙期に向けてサーバー増強の方針を議論した。",
    "負荷試験では想定アクセスの1.5倍まで耐えられた。",
    "2倍を超えるとレスポンスタイムが悪化する。",
    "オートスケールの導入案と、サーバーを2台追加する案が出た。",
    "問い合わせ対応を輪番制にすることが決まった。",
    "担当表は今週金曜日までに共有する。",
    "コスト影響を再算出して来週の会議で判断する。",
    "再発防止としてレビュー対象に含めることとした。",
]

# 比較するキーワード。FTS が取りこぼすものを意図的に含める
KEYWORDS = ["サーバー", "増強", "倍", "オートスケール", "輪番制", "バッチ", "1.5倍"]

REPEAT = 5  # ウォームアップの影響を避けるため複数回測って最小値を取る


def measure(fn, repeat: int = REPEAT):
    """(結果, 最小所要ms, 中央値ms) を返す。初回はウォームアップとして捨てる。"""
    times: list[float] = []
    result = None
    for i in range(repeat + 1):
        started = time.perf_counter()
        result = fn()
        elapsed = (time.perf_counter() - started) * 1000
        if i > 0:  # 1回目は捨てる
            times.append(elapsed)
    times.sort()
    median = times[len(times) // 2]
    return result, min(times), median


def seed(cfg: db.SqlConfig, count: int) -> None:
    print(f"ダミーデータを {count} 件挿入します…")
    random.seed(42)  # 再現性のため固定
    rows = []
    for i in range(count):
        body = "".join(random.choice(PARTS) for _ in range(random.randint(8, 20)))
        rows.append((f"{BENCH_PREFIX}{i:05d}.txt", body))

    with db.connection(cfg) as (cur, ph):
        # 1行ずつ実行するとネットワーク往復で時間がかかるので、まとめて送る。
        # pyodbc は fast_executemany で1回のラウンドトリップにまとめられる。
        try:
            cur.fast_executemany = True
        except AttributeError:
            pass  # pymssql には無い

        sql = f"INSERT INTO dbo.text_documents (filename, content) VALUES ({ph}, {ph})"
        chunk = 500
        for start in range(0, len(rows), chunk):
            cur.executemany(sql, rows[start:start + chunk])
            print(f"  {min(start + chunk, len(rows))}/{count}")
    print("挿入完了")

    # 全文索引への反映は非同期。完了を待つ
    print("全文索引の構築を待っています（非同期なので INSERT 直後は検索に出ない）…")
    for i in range(60):
        status = search.index_status(cfg)
        if all(row[3] == 0 for row in status):
            print(f"  {i * 2}秒で完了")
            return
        time.sleep(2)
    print("  タイムアウト。索引が未完成のまま計測すると件数が少なく出ます")


def cleanup(cfg: db.SqlConfig) -> None:
    with db.connection(cfg) as (cur, ph):
        cur.execute(
            f"DELETE FROM dbo.text_documents WHERE filename LIKE {ph}",
            (f"{BENCH_PREFIX}%",),
        )
    print("ダミーデータを削除しました")


def row_counts(cfg: db.SqlConfig) -> tuple[int, int]:
    with db.connection(cfg) as (cur, ph):
        cur.execute(
            "SELECT (SELECT COUNT(*) FROM dbo.text_documents),"
            " (SELECT COUNT(*) FROM dbo.summaries)"
        )
        return tuple(cur.fetchone())  # type: ignore[return-value]


def compare(cfg: db.SqlConfig) -> None:
    docs, sums = row_counts(cfg)
    print(f"\nデータ件数: text_documents={docs:,} / summaries={sums:,}")
    print(f"（各クエリを {REPEAT} 回測って最小値を採用。1回目はウォームアップとして捨てる）\n")

    header = f"{'キーワード':<12} {'FTS件数':>7} {'FTS ms':>8} {'LIKE件数':>8} {'LIKE ms':>8}   判定"
    print(header)
    print("-" * len(header))

    for kw in KEYWORDS:
        fts, fts_min, _ = measure(
            lambda k=kw: search.search(cfg, [k], mode="fulltext", page_size=1)
        )
        like, like_min, _ = measure(
            lambda k=kw: search.search(cfg, [k], mode="like", page_size=1)
        )

        if fts.total < like.total:
            verdict = f"★FTSが{like.total - fts.total}件取りこぼし"
        elif fts.total > like.total:
            verdict = "FTSが多い"
        elif like_min > fts_min * 1.5:
            verdict = f"FTSが{like_min / fts_min:.1f}倍速い"
        elif fts_min > like_min * 1.5:
            verdict = f"LIKEが{fts_min / like_min:.1f}倍速い"
        else:
            verdict = "同等"

        print(
            f"{kw:<12} {fts.total:>7,} {fts_min:>8.1f} {like.total:>8,} {like_min:>8.1f}   {verdict}"
        )

    print("\n読み方:")
    print("  ・件数が違う → FTS がトークンの先頭以外に含まれる語を拾えていない")
    print("  ・件数が同じで速度が違う → 索引が効いているかどうかの差")
    print("  ・データが少ないうちは FTS のオーバーヘッドが勝ち、LIKE のほうが速いこともある")
    print("    → --seed で件数を増やすと逆転する（大規模データ対応）")


def show_tokens(cfg: db.SqlConfig, limit: int = 25) -> None:
    print("\n=== 日本語ワードブレーカーが作ったトークン（先頭 %d 件）===" % limit)
    print("空白ではなく形態素で切られていることが分かる")
    rows = search.tokens(cfg, limit=limit)
    for term, count in rows:
        print(f"  {term!r:<24} docs={count}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="FTS と LIKE の比較")
    parser.add_argument("--seed", type=int, metavar="N", help="ダミーデータを N 件挿入してから比較")
    parser.add_argument("--cleanup", action="store_true", help="ダミーデータを削除して終了")
    parser.add_argument("--tokens", action="store_true", help="索引のトークンも表示")
    args = parser.parse_args(argv[1:])

    cfg = db.load_config()

    try:
        if args.cleanup:
            cleanup(cfg)
            return 0
        if args.seed:
            seed(cfg, args.seed)
        compare(cfg)
        if args.tokens:
            show_tokens(cfg)
    except Exception as exc:  # noqa: BLE001
        title, advice, section = db.describe_error(exc)
        print(f"\n{title}: {advice}", file=sys.stderr)
        if section:
            print(f"docs/troubleshooting.md の「{section}」", file=sys.stderr)
        print(f"\n{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
