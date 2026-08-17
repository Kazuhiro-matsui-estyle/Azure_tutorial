"""各 check_*.py が共通で使う .env の読み込みと検証。

キーはコードに直書きせず、必ずここを通して .env から読む。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# リポジトリのルート（このファイルの1つ上）
ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"

# ターミナルに色を出す（パイプに流したときは無効化する）
_COLOR = sys.stdout.isatty()


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def ok(text: str) -> str:
    return _c("32", text)


def ng(text: str) -> str:
    return _c("31", text)


def dim(text: str) -> str:
    return _c("2", text)


def bold(text: str) -> str:
    return _c("1", text)


def load() -> None:
    """.env を環境変数に読み込む。無ければ案内して終了する。"""
    try:
        from dotenv import load_dotenv
    except ModuleNotFoundError:
        print(ng("python-dotenv がインストールされていません。"))
        print("  python3.13 -m venv .venv")
        print("  ./.venv/bin/pip install -r requirements.txt")
        sys.exit(1)

    if not ENV_PATH.exists():
        print(ng(f".env が見つかりません: {ENV_PATH}"))
        print("  cp .env.example .env")
        print("  # そのあと docs/azure-setup.md を見ながら値を埋める")
        sys.exit(1)

    load_dotenv(ENV_PATH)


def require(*keys: str) -> dict[str, str]:
    """必須キーが空でないことを確認して返す。

    足りないものは全部まとめて表示する（1つずつ直させない）。
    """
    values: dict[str, str] = {}
    missing: list[str] = []

    for key in keys:
        value = (os.getenv(key) or "").strip()
        # .env.example のプレースホルダのまま = 未設定とみなす
        if not value or value.startswith("<") or "xxxx" in value:
            missing.append(key)
        else:
            values[key] = value

    if missing:
        print(ng(".env の以下の項目が未設定です:"))
        for key in missing:
            print(f"  - {key}")
        print(dim(f"  → {ENV_PATH} を編集してください（docs/azure-setup.md 参照）"))
        sys.exit(1)

    return values


def get(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


def mask(secret: str) -> str:
    """キーをログに出すときのマスク。先頭4文字だけ見せる。"""
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:4]}{'*' * (len(secret) - 8)}{secret[-4:]}"


def hint(message: str, section: str = "") -> None:
    """失敗時の「次に何をすればいいか」を表示する。"""
    print()
    print(bold("→ 対処: ") + message)
    if section:
        print(dim(f"   詳細: docs/troubleshooting.md の「{section}」"))
