#!/usr/bin/env python3
"""② Azure OpenAI に要約リクエストを送れることを確認する。

    ./.venv/bin/python scripts/check_openai.py

【研修課題の理解ポイント】
本家 OpenAI との違いは次の2点だけ。

  1. エンドポイントがリソース固有のサブドメインになる
       本家   : https://api.openai.com/v1/
       Azure  : https://<リソース名>.openai.azure.com/openai/v1/
  2. model に渡すのは「モデル名」ではなく「デプロイ名」
     （Foundry ポータルでモデルをデプロイして初めて呼べるようになる）

なお Azure OpenAI には v1 API（このスクリプトで使う形式）と、
日付付き api-version を指定する旧形式がある。旧形式は末尾のコメント参照。
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env  # noqa: E402

# 要約させるダミーの議事録。本実装では Speech to Text の出力がここに入る。
SAMPLE_TEXT = """\
本日の定例会では、まず先週リリースした在庫管理機能の稼働状況を確認した。
リリース直後に一部の店舗で在庫数の反映が最大10分遅れる事象が報告されたが、
原因はバッチ処理のスケジュール設定ミスであり、木曜日の修正で解消済みである。
次に、来月の繁忙期に向けたサーバー増強の方針を議論した。
現行の構成では想定アクセスの1.5倍までしか耐えられないという試算が共有され、
コスト影響を再算出したうえで来週の会議で最終判断することになった。
最後に、問い合わせ対応の一次受けを来月からチーム内で輪番制にすることが決まった。
担当表は佐藤が作成し、今週金曜日までに共有する。
"""

SYSTEM_PROMPT = "あなたは日本語の議事録を要約するアシスタントです。事実だけを簡潔にまとめてください。"
USER_PROMPT = "次の議事録を、箇条書き3行で要約してください。\n\n---\n{text}"


def main() -> bool:
    _env.load()
    print(_env.bold("② Azure OpenAI への要約リクエスト"))

    cfg = _env.require(
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_OPENAI_API_KEY",
        "AZURE_OPENAI_DEPLOYMENT",
    )
    endpoint = cfg["AZURE_OPENAI_ENDPOINT"].rstrip("/")
    deployment = cfg["AZURE_OPENAI_DEPLOYMENT"]
    base_url = f"{endpoint}/openai/v1/"

    print(_env.dim(f"   base_url   : {base_url}"))
    print(_env.dim(f"   デプロイ名 : {deployment}"))
    print()

    try:
        from openai import OpenAI
    except ModuleNotFoundError:
        print(_env.ng("openai がインストールされていません。"))
        _env.hint("./.venv/bin/pip install -r requirements.txt")
        return False

    import openai

    client = OpenAI(base_url=base_url, api_key=cfg["AZURE_OPENAI_API_KEY"])

    try:
        response = client.chat.completions.create(
            model=deployment,  # ← ここがデプロイ名。モデル名を書くと 404 になる
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": USER_PROMPT.format(text=SAMPLE_TEXT)},
            ],
        )
    except openai.NotFoundError:
        print(_env.ng("デプロイが見つかりません (404 DeploymentNotFound)"))
        _env.hint(
            f"AZURE_OPENAI_DEPLOYMENT='{deployment}' が Foundry ポータルの"
            " デプロイ名と一致しているか確認してください（モデル名ではありません）。",
            "DeploymentNotFound (404)",
        )
        return False
    except openai.AuthenticationError:
        print(_env.ng("認証に失敗しました (401)"))
        _env.hint(
            "AZURE_OPENAI_API_KEY と AZURE_OPENAI_ENDPOINT が"
            " 同じリソースのものか確認してください。",
            "401 Unauthorized (Azure OpenAI)",
        )
        return False
    except openai.RateLimitError:
        print(_env.ng("レート制限またはクォータ不足です (429)"))
        _env.hint(
            "Foundry ポータルの「クォータ」を確認するか、"
            "デプロイの種類を Global Standard にして作り直してください。",
            "429 Too Many Requests",
        )
        return False
    except openai.APIConnectionError:
        print(_env.ng("エンドポイントに接続できません"))
        _env.hint(
            f"AZURE_OPENAI_ENDPOINT='{endpoint}' の綴りを確認してください"
            "（https://<リソース名>.openai.azure.com）。",
            "エンドポイントに接続できない",
        )
        return False
    except openai.APIStatusError as exc:
        print(_env.ng(f"API エラー (HTTP {exc.status_code})"))
        print(_env.dim(f"   {exc.message}"))
        return False

    summary = (response.choices[0].message.content or "").strip()
    if not summary:
        print(_env.ng("応答は返りましたが本文が空でした。"))
        return False

    print(_env.bold("   --- 要約結果 ---"))
    for line in summary.splitlines():
        print(f"   {line}")
    print()

    usage = response.usage
    if usage:
        print(_env.dim(
            f"   トークン: 入力 {usage.prompt_tokens} / 出力 {usage.completion_tokens}"
            f" / 合計 {usage.total_tokens}"
        ))

    print(_env.ok("Azure OpenAI への要約リクエストに成功しました。"))
    return True


# ---------------------------------------------------------------------------
# 【参考】日付付き api-version を使う旧形式
#
#   from openai import AzureOpenAI
#   client = AzureOpenAI(
#       azure_endpoint=endpoint,                  # /openai/v1/ は付けない
#       api_key=api_key,
#       api_version="2024-10-21",                 # ← GA の最新は 2024-10-21
#   )
#   client.chat.completions.create(model=deployment, messages=[...])
#
# 社内の他の資料やネット上の記事はこちらの形式で書かれていることが多い。
# v1 API は api-version の指定が不要（陳腐化しない）ため、本スクリプトでは v1 を採用している。
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
