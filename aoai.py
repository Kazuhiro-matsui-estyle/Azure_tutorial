"""Azure OpenAI へのアクセスをまとめたモジュール。

UI（app.py）から使うことを前提にしているので、ここでは print も sys.exit もしない。
エラーは例外のまま呼び出し側へ返し、画面表示用の日本語は describe_error() が組み立てる。

scripts/check_openai.py と同じ v1 API 形式を使う。
  base_url = https://<リソース名>.openai.azure.com/openai/v1/
  model    = デプロイ名（モデル名ではない）
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import openai
from openai import OpenAI

ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / ".env"

REQUIRED_KEYS = ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_DEPLOYMENT")


class ConfigError(Exception):
    """.env の設定が足りないときに送出する。"""

    def __init__(self, missing: list[str]) -> None:
        self.missing = missing
        super().__init__("設定が不足しています: " + ", ".join(missing))


@dataclass(frozen=True)
class AoaiConfig:
    endpoint: str
    api_key: str
    deployment: str

    @property
    def base_url(self) -> str:
        # 本家 OpenAI との違いはここ。リソース固有のサブドメイン + /openai/v1/
        return f"{self.endpoint.rstrip('/')}/openai/v1/"


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int

    @classmethod
    def from_response(cls, response) -> "Usage":
        usage = getattr(response, "usage", None)
        if usage is None:
            return cls(0, 0, 0)
        return cls(
            prompt_tokens=usage.prompt_tokens or 0,
            completion_tokens=usage.completion_tokens or 0,
            total_tokens=usage.total_tokens or 0,
        )


# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
def load_config() -> AoaiConfig:
    """.env を読み、必要なキーが揃っていれば設定を返す。

    足りなければ ConfigError を送出する（不足キーをまとめて報告する）。
    """
    from dotenv import load_dotenv

    load_dotenv(ENV_PATH)

    values: dict[str, str] = {}
    missing: list[str] = []
    for key in REQUIRED_KEYS:
        value = (os.getenv(key) or "").strip()
        # .env.example のプレースホルダのままなら未設定とみなす
        if not value or value.startswith("<") or "xxxx" in value:
            missing.append(key)
        else:
            values[key] = value

    if missing:
        raise ConfigError(missing)

    return AoaiConfig(
        endpoint=values["AZURE_OPENAI_ENDPOINT"],
        api_key=values["AZURE_OPENAI_API_KEY"],
        deployment=values["AZURE_OPENAI_DEPLOYMENT"],
    )


def create_client(cfg: AoaiConfig, timeout: float = 30.0, max_retries: int = 0) -> OpenAI:
    """Azure OpenAI 用のクライアントを作る。

    timeout は秒数で渡す。openai 3.x は httpx ではなく httpx2 に依存しており、
    httpx.Timeout(...) を import できる保証がないため、float を使う。

    max_retries の既定を 0 にしているのは学習用。SDK の既定は 2 で、
    タイムアウトしても内部で再試行するぶん待ち時間が数倍に伸び、
    「タイムアウトが効いているのか」が分かりにくくなるため。
    """
    return OpenAI(
        base_url=cfg.base_url,
        api_key=cfg.api_key,
        timeout=timeout,
        max_retries=max_retries,
    )


def mask(secret: str) -> str:
    """キーを画面に出すときのマスク。"""
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:4]}{'*' * 8}{secret[-4:]}"


# ---------------------------------------------------------------------------
# プロンプト設計
#
# 【理解ポイント】プロンプト設計のコツ
#   1. 役割を与える（あなたは〜です）
#   2. 指示を明確にする（曖昧な「いい感じに」を避ける）
#   3. 出力形式を指定する（行数・記号・見出し）
#   4. やってほしくないことを書く（推測で補わない、前置きを書かない）
# 画面の「送信するプロンプトを見る」から実物を確認できるようにしてある。
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = (
    "あなたは日本語のビジネス文書を要約するアシスタントです。"
    "本文に書かれている事実だけを使い、推測で情報を補わないでください。"
    "「以下が要約です」のような前置きや挨拶は書かず、要約本文だけを出力してください。"
)

SUMMARY_STYLES: dict[str, dict[str, str]] = {
    "bullets": {
        "label": "3行の箇条書き",
        "instruction": (
            "次の文章を箇条書き3行で要約してください。\n"
            "出力形式:\n"
            "- 1行目\n"
            "- 2行目\n"
            "- 3行目\n"
            "各行は80文字以内にしてください。"
        ),
    },
    "paragraph": {
        "label": "200字程度の文章",
        "instruction": (
            "次の文章を200字程度の日本語の文章で要約してください。\n"
            "出力形式: 箇条書きを使わず、1段落の平文で書いてください。"
        ),
    },
    "actions": {
        "label": "決定事項とTODOを抽出",
        "instruction": (
            "次の文章から決定事項とTODOを抽出してください。\n"
            "出力形式:\n"
            "## 決定事項\n"
            "- （決まったこと。無ければ「なし」と書く）\n"
            "## TODO\n"
            "- 担当者: 内容（期限）\n"
            "担当者や期限が本文に無い場合は「未定」と書き、推測しないでください。"
        ),
    },
}


def build_messages(text: str, style: str) -> list[dict[str, str]]:
    """API に送るメッセージを組み立てる。画面での表示にも使う。"""
    if style not in SUMMARY_STYLES:
        raise ValueError(f"未知の要約形式です: {style}")
    instruction = SUMMARY_STYLES[style]["instruction"]
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"{instruction}\n\n---\n{text}"},
    ]


def content_hash(text: str) -> str:
    """キャッシュのキーになる本文のハッシュ（SHA-256 の16進64文字）。

    API へ実際に送る本文をそのままハッシュする。切り詰め上限を変えたときに
    古い要約がヒットしてしまうのを防ぐため。
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 呼び出し
# ---------------------------------------------------------------------------
def summarize(client: OpenAI, deployment: str, text: str, style: str) -> tuple[str, Usage]:
    """要約を1回実行して (要約本文, 使用トークン) を返す。"""
    response = client.chat.completions.create(
        model=deployment,  # ← デプロイ名。モデル名を渡すと 404 になる
        messages=build_messages(text, style),
    )
    summary = (response.choices[0].message.content or "").strip()
    return summary, Usage.from_response(response)


def ping(client: OpenAI, deployment: str) -> str:
    """接続確認用のごく短い1往復。"""
    response = client.chat.completions.create(
        model=deployment,
        messages=[{"role": "user", "content": "「疎通確認OK」とだけ返してください。"}],
    )
    return (response.choices[0].message.content or "").strip()


def chat_stream(client: OpenAI, deployment: str, messages: list[dict[str, str]]) -> Iterator[str]:
    """チャットの応答をストリーミングで少しずつ返す。"""
    stream = client.chat.completions.create(
        model=deployment,
        messages=messages,
        stream=True,
    )
    for chunk in stream:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        if delta and delta.content:
            yield delta.content


# ---------------------------------------------------------------------------
# エラーハンドリング
#
# 課題の必須項目（API接続失敗 / タイムアウト）を含む対応表。
# scripts/check_openai.py と同じ考え方だが、こちらは画面表示用に文字列を返すだけ。
# ---------------------------------------------------------------------------
def describe_error(exc: Exception) -> tuple[str, str, str]:
    """例外から (見出し, 対処の説明, troubleshooting.md の該当見出し) を組み立てる。"""
    if isinstance(exc, openai.APITimeoutError):
        return (
            "タイムアウトしました",
            "サイドバーのタイムアウト秒数を延ばすか、入力するテキストを短くしてください。"
            "長い文章ほど応答に時間がかかります。",
            "",
        )
    if isinstance(exc, openai.APIConnectionError):
        return (
            "API に接続できませんでした",
            "AZURE_OPENAI_ENDPOINT の綴り（https://<リソース名>.openai.azure.com）と、"
            "ネットワーク接続を確認してください。",
            "エンドポイントに接続できない",
        )
    if isinstance(exc, openai.NotFoundError):
        return (
            "デプロイが見つかりません (404)",
            "AZURE_OPENAI_DEPLOYMENT が Foundry ポータルのデプロイ名と一致しているか"
            "確認してください。モデル名ではなくデプロイ名を指定します。",
            "DeploymentNotFound (404)",
        )
    if isinstance(exc, openai.AuthenticationError):
        return (
            "認証に失敗しました (401)",
            "AZURE_OPENAI_API_KEY と AZURE_OPENAI_ENDPOINT が同じリソースのものか"
            "確認してください。",
            "401 Unauthorized (Azure OpenAI)",
        )
    if isinstance(exc, openai.RateLimitError):
        return (
            "レート制限またはクォータ不足です (429)",
            "少し待って再実行するか、Foundry ポータルの「クォータ」を確認してください。",
            "429 Too Many Requests",
        )
    if isinstance(exc, openai.APIStatusError):
        return (
            f"API エラー (HTTP {exc.status_code})",
            str(getattr(exc, "message", exc)),
            "",
        )
    return ("予期しないエラーが発生しました", f"{type(exc).__name__}: {exc}", "")
