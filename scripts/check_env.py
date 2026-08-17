#!/usr/bin/env python3
"""① .env が正しく埋まっているかを確認する（Azure には接続しない）。

    ./.venv/bin/python scripts/check_env.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env  # noqa: E402

# (キー名, 必須か, 秘密か, 説明)
KEYS = [
    ("Azure OpenAI", [
        ("AZURE_OPENAI_ENDPOINT", True, False, "https://<リソース名>.openai.azure.com"),
        ("AZURE_OPENAI_API_KEY", True, True, "「キーとエンドポイント」の KEY 1"),
        ("AZURE_OPENAI_DEPLOYMENT", True, False, "モデル名ではなくデプロイ名"),
        ("AZURE_OPENAI_API_VERSION", False, False, "旧形式を使うときだけ必要"),
    ]),
    ("Azure SQL Database", [
        ("AZURE_SQL_SERVER", True, False, "<サーバー名>.database.windows.net"),
        ("AZURE_SQL_DATABASE", True, False, "データベース名（サーバー名とは別物）"),
        ("AZURE_SQL_USER", True, False, "SQL 認証の管理者ログイン"),
        ("AZURE_SQL_PASSWORD", True, True, "SQL 認証のパスワード"),
        ("SQL_DRIVER_LIB", False, False, "pyodbc（既定）または pymssql"),
    ]),
    ("Azure Speech Service", [
        ("AZURE_SPEECH_KEY", True, True, "「キーとエンドポイント」の KEY 1"),
        ("AZURE_SPEECH_REGION", True, False, "URL ではなくリージョン識別子（例: japaneast）"),
    ]),
]


def _is_unset(value: str) -> bool:
    """未設定・プレースホルダのままかどうか。"""
    return not value or value.startswith("<") or "xxxx" in value


def main() -> bool:
    _env.load()
    print(_env.bold("① .env の設定確認"))
    print(_env.dim(f"   {_env.ENV_PATH}"))
    print()

    missing: list[str] = []

    for group, keys in KEYS:
        print(f"  [{group}]")
        for key, required, secret, note in keys:
            value = (os.getenv(key) or "").strip()
            unset = _is_unset(value)

            if unset and required:
                missing.append(key)
                mark, shown = _env.ng("✗"), _env.dim(f"未設定 — {note}")
            elif unset:
                mark, shown = _env.dim("-"), _env.dim(f"未設定（任意） — {note}")
            else:
                mark = _env.ok("✓")
                shown = _env.mask(value) if secret else value

            print(f"    {mark} {key:<26} {shown}")
        print()

    if missing:
        print(_env.ng(f"未設定の必須項目が {len(missing)} 件あります。"))
        _env.hint(
            ".env を開いて上記の項目を埋めてください。値の取得場所は docs/azure-setup.md に書いてあります。",
        )
        return False

    print(_env.ok("必須項目はすべて設定されています。"))
    return True


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
