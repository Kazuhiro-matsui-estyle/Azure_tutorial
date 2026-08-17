"""Azure OpenAI テキスト要約アプリ（Streamlit）

起動:
    ./.venv/bin/streamlit run app.py

課題の対応:
  - Streamlit と Azure OpenAI で正常に通信できるか確認  → サイドバーの「接続テスト」
  - chatbot                                            → 「チャット」タブ
  - テキストファイルのアップロード → 要約              → 「要約」タブ
  - エラーハンドリング（API接続失敗 / タイムアウト）   → aoai.describe_error()
  - 要約結果の DB 保存                                 → dbo.summaries
  - 同一テキストの再要約を防ぐキャッシング機構         → content_hash によるキャッシュ
  - トークン使用量の監視 / 費用見積もり                → 「使用量」タブ
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

import aoai
import db

# ---------------------------------------------------------------------------
# 定数
# ---------------------------------------------------------------------------
MAX_CHARS_DEFAULT = 8000
CHAT_SYSTEM_PROMPT = "あなたは日本語で簡潔に答えるアシスタントです。"
PRICING_URL = "https://azure.microsoft.com/ja-jp/pricing/details/cognitive-services/openai-service/"

st.set_page_config(page_title="テキスト要約アプリ", page_icon="📝", layout="wide")


# ---------------------------------------------------------------------------
# 共通のエラー表示
# ---------------------------------------------------------------------------
def show_error(exc: Exception, describe) -> None:
    """例外を、原因と対処が分かる形で表示する。

    トレースバックは既定では出さない（研修者が「何を直せばいいか」を掴めるようにする）。
    詳細は expander の中に入れておく。
    """
    title, advice, section = describe(exc)
    st.error(f"**{title}**\n\n{advice}")
    if section:
        st.caption(f"詳しくは docs/troubleshooting.md の「{section}」")
    with st.expander("エラーの詳細（開発者向け）"):
        st.code(f"{type(exc).__name__}: {exc}")


def decode_upload(raw: bytes) -> tuple[str, str | None]:
    """アップロードされたバイト列を文字列にする。

    日本語のテキストファイルは Shift_JIS(CP932) のことも多いので順に試す。
    戻り値は (本文, 警告メッセージ or None)。
    """
    for encoding in ("utf-8", "utf-8-sig", "cp932"):
        try:
            return raw.decode(encoding), None
        except UnicodeDecodeError:
            continue
    # どれでも読めない場合は化けた文字を置換して読む（処理は続行できる）
    return (
        raw.decode("utf-8", errors="replace"),
        "文字コードを判定できませんでした。読めない文字を「�」に置き換えています。"
        "UTF-8 で保存し直すと正しく読めます。",
    )


# ---------------------------------------------------------------------------
# 設定の読み込み（失敗したらここで止める）
# ---------------------------------------------------------------------------
try:
    cfg = aoai.load_config()
except aoai.ConfigError as exc:
    st.error("**.env の設定が足りません**\n\n" + "\n".join(f"- `{k}`" for k in exc.missing))
    st.caption("`cp .env.example .env` のあと、docs/azure-setup.md を見ながら値を埋めてください。")
    st.stop()


# ---------------------------------------------------------------------------
# サイドバー
# ---------------------------------------------------------------------------
with st.sidebar:
    st.header("接続設定")
    st.text_input("エンドポイント", cfg.endpoint, disabled=True)
    st.text_input("デプロイ名", cfg.deployment, disabled=True)
    st.text_input("APIキー", aoai.mask(cfg.api_key), disabled=True)

    st.divider()
    st.subheader("呼び出しの設定")
    timeout = st.slider(
        "タイムアウト（秒）", min_value=1, max_value=120, value=30,
        help="1秒にすると、わざとタイムアウトさせてエラーハンドリングを確認できます。",
    )
    max_retries = st.number_input(
        "リトライ回数", min_value=0, max_value=5, value=0,
        help="openai SDK の既定は 2。0 にするとタイムアウトの挙動が分かりやすくなります。",
    )
    max_chars = st.number_input(
        "入力の最大文字数", min_value=500, max_value=100000,
        value=MAX_CHARS_DEFAULT, step=500,
        help="これを超えた分は切り捨てて送信します。",
    )

    st.divider()
    st.subheader("単価（費用見積もり用）")
    st.caption(f"[Azure の料金ページ]({PRICING_URL})で使用モデルの単価を確認して入力してください。")
    price_in = st.number_input(
        "入力 1Kトークンあたり（円）", min_value=0.0, value=0.0, step=0.01, format="%.4f"
    )
    price_out = st.number_input(
        "出力 1Kトークンあたり（円）", min_value=0.0, value=0.0, step=0.01, format="%.4f"
    )

    st.divider()
    if st.button("接続テスト", use_container_width=True):
        client = aoai.create_client(cfg, timeout=float(timeout), max_retries=int(max_retries))
        try:
            with st.spinner("Azure OpenAI に接続中…"):
                reply = aoai.ping(client, cfg.deployment)
            st.success(f"接続成功: {reply}")
        except Exception as exc:  # noqa: BLE001 — 種類ごとの案内は describe_error が担当
            show_error(exc, aoai.describe_error)


client = aoai.create_client(cfg, timeout=float(timeout), max_retries=int(max_retries))


def estimate_cost(prompt_tokens: int, completion_tokens: int) -> float | None:
    """単価が入力されていれば概算費用を返す。未入力なら None。"""
    if price_in <= 0 and price_out <= 0:
        return None
    return prompt_tokens / 1000 * price_in + completion_tokens / 1000 * price_out


# セッション内の集計（キャッシュで節約できたトークン）
st.session_state.setdefault("saved_tokens", 0)
st.session_state.setdefault("cache_hits", 0)
st.session_state.setdefault("api_calls", 0)


st.title("📝 テキスト要約アプリ")
st.caption("Azure OpenAI でテキストを要約し、結果を Azure SQL Database に保存します。")

tab_summary, tab_chat, tab_usage = st.tabs(["要約", "チャット", "使用量"])


# ===========================================================================
# 要約タブ
# ===========================================================================
with tab_summary:
    uploaded = st.file_uploader("テキストファイルを選択", type=["txt", "md"])

    if uploaded is None:
        st.info("`.txt` または `.md` のファイルをアップロードしてください。"
                "`samples/sample_meeting.txt` を試せます。")
    else:
        text, warning = decode_upload(uploaded.getvalue())
        if warning:
            st.warning(warning)

        # 上限を超えたら切り詰める。何が起きたかを必ず画面に出す
        truncated = len(text) > max_chars
        sent_text = text[: int(max_chars)] if truncated else text

        col1, col2 = st.columns(2)
        col1.metric("ファイルの文字数", f"{len(text):,}")
        col2.metric("送信する文字数", f"{len(sent_text):,}")
        if truncated:
            st.warning(
                f"ファイルが長いため、先頭 {int(max_chars):,} 文字だけを送信します。"
                "全文を要約したい場合はサイドバーの上限を上げてください。"
            )

        with st.expander("本文のプレビュー"):
            st.text(sent_text[:2000] + ("…" if len(sent_text) > 2000 else ""))

        style = st.selectbox(
            "要約の形式",
            options=list(aoai.SUMMARY_STYLES),
            format_func=lambda key: aoai.SUMMARY_STYLES[key]["label"],
        )

        with st.expander("送信するプロンプトを見る（プロンプト設計の確認）"):
            for message in aoai.build_messages("（ここに本文が入ります）", style):
                st.markdown(f"**{message['role']}**")
                st.code(message["content"], language="text")

        force = st.checkbox(
            "キャッシュを無視して再要約する",
            help="同じ本文・同じ形式でも、必ず API を呼び直します。キャッシュの効き目を比較できます。",
        )
        save_document = st.checkbox("本文も text_documents に保存する", value=True)

        if st.button("要約する", type="primary"):
            digest = aoai.content_hash(sent_text)

            # --- DB 設定（DB が使えなくても要約はできるようにする） ---------
            sql_cfg = None
            try:
                sql_cfg = db.load_config()
            except db.ConfigError:
                st.warning(".env に SQL の設定が無いため、キャッシュと保存は行いません。")

            # --- キャッシュ確認 --------------------------------------------
            cached = None   # キャッシュヒットした要約
            result = None   # API を呼んで得た (要約, 使用トークン)
            if sql_cfg and not force:
                try:
                    with st.spinner("キャッシュを確認中…"):
                        cached = db.find_cached_summary(
                            sql_cfg, digest, style, cfg.deployment
                        )
                except Exception as exc:  # noqa: BLE001
                    show_error(exc, db.describe_error)
                    sql_cfg = None  # 以降の DB 操作は諦め、要約だけ続行

            if cached is not None:
                st.success(
                    f"**キャッシュヒット** — API を呼び出していません"
                    f"（{cached.created_at} に生成、summary_id={cached.summary_id}）"
                )
                st.markdown(cached.summary)
                st.session_state["cache_hits"] += 1
                st.session_state["saved_tokens"] += cached.total_tokens
                st.caption(
                    f"この呼び出しで節約したトークン: {cached.total_tokens:,}"
                    f"（本来 入力 {cached.prompt_tokens:,} / 出力 {cached.completion_tokens:,}）"
                )
            else:
                # --- API 呼び出し ------------------------------------------
                try:
                    with st.spinner("Azure OpenAI で要約中…"):
                        result = aoai.summarize(client, cfg.deployment, sent_text, style)
                except Exception as exc:  # noqa: BLE001
                    # st.stop() は使わない。他のタブまで描画が止まってしまうため
                    show_error(exc, aoai.describe_error)

            if cached is None and result is not None:
                summary, usage = result
                st.session_state["api_calls"] += 1
                st.subheader("要約結果")
                st.markdown(summary)

                m1, m2, m3, m4 = st.columns(4)
                m1.metric("入力トークン", f"{usage.prompt_tokens:,}")
                m2.metric("出力トークン", f"{usage.completion_tokens:,}")
                m3.metric("合計", f"{usage.total_tokens:,}")
                cost = estimate_cost(usage.prompt_tokens, usage.completion_tokens)
                m4.metric("概算費用", f"{cost:.4f} 円" if cost is not None else "単価未設定")

                # --- DB 保存 ------------------------------------------------
                if sql_cfg:
                    try:
                        doc_id = None
                        if save_document:
                            doc_id = db.save_document(sql_cfg, uploaded.name, text)
                        summary_id = db.save_summary(
                            sql_cfg,
                            content_hash=digest,
                            style=style,
                            deployment=cfg.deployment,
                            summary=summary,
                            prompt_tokens=usage.prompt_tokens,
                            completion_tokens=usage.completion_tokens,
                            total_tokens=usage.total_tokens,
                            doc_id=doc_id,
                        )
                        saved = f"要約を保存しました（summary_id={summary_id}"
                        saved += f" / doc_id={doc_id}）" if doc_id else "）"
                        st.success(saved)
                    except Exception as exc:  # noqa: BLE001
                        show_error(exc, db.describe_error)


# ===========================================================================
# チャットタブ
# ===========================================================================
with tab_chat:
    st.caption("Azure OpenAI との対話。通信が正常かを対話形式で確認できます。")

    if st.button("履歴をクリア"):
        st.session_state["messages"] = []

    st.session_state.setdefault("messages", [])

    for message in st.session_state["messages"]:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    if prompt := st.chat_input("メッセージを入力"):
        st.session_state["messages"].append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        history = [{"role": "system", "content": CHAT_SYSTEM_PROMPT}]
        history += st.session_state["messages"]

        with st.chat_message("assistant"):
            try:
                reply = st.write_stream(aoai.chat_stream(client, cfg.deployment, history))
            except Exception as exc:  # noqa: BLE001
                show_error(exc, aoai.describe_error)
                # 応答できなかった user の発言は履歴から戻す（次回に引きずらない）
                st.session_state["messages"].pop()
            else:
                st.session_state["messages"].append({"role": "assistant", "content": reply})


# ===========================================================================
# 使用量タブ
# ===========================================================================
with tab_usage:
    st.subheader("このセッション")
    s1, s2, s3 = st.columns(3)
    s1.metric("API 呼び出し", st.session_state["api_calls"])
    s2.metric("キャッシュヒット", st.session_state["cache_hits"])
    s3.metric("節約したトークン", f"{st.session_state['saved_tokens']:,}")

    st.divider()
    st.subheader("データベース全体")
    st.caption("実際に API を呼んで生成した分の累計。キャッシュヒットは API を呼んでいないので含まれません。")

    try:
        sql_cfg = db.load_config()
    except db.ConfigError as exc:
        st.warning(".env に SQL の設定がありません: " + ", ".join(exc.missing))
    else:
        if st.button("DB から読み込む"):
            try:
                count, prompt_tokens, completion_tokens, total_tokens = db.usage_totals(sql_cfg)
                u1, u2, u3, u4 = st.columns(4)
                u1.metric("要約件数", f"{count:,}")
                u2.metric("入力トークン", f"{prompt_tokens:,}")
                u3.metric("出力トークン", f"{completion_tokens:,}")
                cost = estimate_cost(prompt_tokens, completion_tokens)
                u4.metric("概算費用", f"{cost:.2f} 円" if cost is not None else "単価未設定")

                st.markdown("**要約の履歴**")
                rows = db.list_summaries(sql_cfg)
                if rows:
                    st.dataframe(
                        pd.DataFrame(
                            rows,
                            columns=["summary_id", "形式", "デプロイ名", "トークン",
                                     "要約（先頭）", "作成日時(UTC)"],
                        ),
                        hide_index=True,
                        use_container_width=True,
                    )
                else:
                    st.info("まだ要約がありません。")

                st.markdown("**保存済みテキスト**")
                docs = db.list_documents(sql_cfg)
                if docs:
                    st.dataframe(
                        pd.DataFrame(
                            docs,
                            columns=["doc_id", "ファイル名", "文字数", "作成日時(UTC)"],
                        ),
                        hide_index=True,
                        use_container_width=True,
                    )
                else:
                    st.info("まだ保存されたテキストがありません。")
            except Exception as exc:  # noqa: BLE001
                show_error(exc, db.describe_error)
