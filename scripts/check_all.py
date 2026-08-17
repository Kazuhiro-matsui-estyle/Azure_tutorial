#!/usr/bin/env python3
"""環境構築の疎通確認をまとめて実行する。

    ./.venv/bin/python scripts/check_all.py

4つの確認をこの順に実行し、最後に一覧を出す。
Speech は既定ではマイクを使わない（キーとリージョンの検証まで）。
実際の文字起こしは scripts/check_speech.py --mic / --file で個別に試す。
"""

from __future__ import annotations

import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env  # noqa: E402

SCRIPTS = [
    ("check_env.py", ".env の設定", "docs/azure-setup.md の「6. .env とシークレット管理」"),
    ("check_openai.py", "Azure OpenAI", "docs/azure-setup.md の「3. Azure OpenAI」"),
    ("check_sql.py", "Azure SQL Database", "docs/azure-setup.md の「4. Azure SQL Database」"),
    ("check_speech.py", "Azure Speech Service", "docs/azure-setup.md の「5. Azure Speech Service」"),
]

SEP = "─" * 68


def run(script: str) -> bool:
    path = os.path.join(_env.ROOT, "scripts", script)
    # 子プロセスの出力と混ざらないよう、自分の出力を先に吐き出しておく
    # （パイプに流したときはバッファリングされ、順序が入れ替わるため）
    sys.stdout.flush()
    result = subprocess.run([sys.executable, path], cwd=_env.ROOT)
    return result.returncode == 0


def main() -> bool:
    print(SEP)
    print(_env.bold(" Azure 環境構築 — 疎通確認"))
    print(SEP)

    results: list[tuple[str, str, bool, str]] = []

    for script, label, doc in SCRIPTS:
        print()
        passed = run(script)
        results.append((script, label, passed, doc))
        print(SEP)

        # .env が埋まっていない状態で先に進んでも同じエラーが並ぶだけなので止める
        if script == "check_env.py" and not passed:
            print()
            print(_env.ng("  .env が未完成のため、以降の確認をスキップしました。"))
            for rest_script, rest_label, rest_doc in SCRIPTS[1:]:
                results.append((rest_script, rest_label, False, rest_doc))
            break

    print()
    print(_env.bold(" 結果"))
    for _, label, passed, doc in results:
        mark = _env.ok("✅") if passed else _env.ng("❌")
        print(f"  {mark}  {label}")
        if not passed:
            print(_env.dim(f"       → {doc}"))

    failed = [label for _, label, passed, _ in results if not passed]
    print()
    if failed:
        print(_env.ng(f" 未完了: {len(failed)} 件（{' / '.join(failed)}）"))
        print(_env.dim(" エラーメッセージ別の対処は docs/troubleshooting.md にまとめてあります。"))
        return False

    print(_env.ok(" すべて完了。本実装に進める状態です。"))
    print(_env.dim(" マイクからの文字起こしも試す場合:"
                   " ./.venv/bin/python scripts/check_speech.py --mic"))
    return True


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
