#!/usr/bin/env python3
"""④ Azure Speech Service に接続できることを確認する（応用課題）。

    # 接続確認だけ（マイク不要・数秒で終わる）
    ./.venv/bin/python scripts/check_speech.py

    # 音声ファイルを文字起こしする（16kHz / モノラル / 16bit PCM の WAV）
    ./.venv/bin/python scripts/check_speech.py --file samples/hello.wav

    # マイクから1発話を文字起こしする
    ./.venv/bin/python scripts/check_speech.py --mic

【研修課題の理解ポイント】
Speech Service は「キー + リージョン」の組で認証する（エンドポイント URL ではない）。
リソースを作ったリージョンと AZURE_SPEECH_REGION がずれていると 401 になる。
"""

from __future__ import annotations

import argparse
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env  # noqa: E402

# キーとリージョンの組み合わせが正しいかを、音声なしで検証できるエンドポイント
TOKEN_URL = "https://{region}.api.cognitive.microsoft.com/sts/v1.0/issueToken"


def check_credentials(key: str, region: str) -> bool:
    """アクセストークンを発行してみて、キー＋リージョンが有効か確認する。"""
    request = urllib.request.Request(
        TOKEN_URL.format(region=region),
        data=b"",
        headers={
            "Ocp-Apim-Subscription-Key": key,
            "Content-Length": "0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            token = response.read().decode()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            print(_env.ng(f"   認証に失敗しました (HTTP {exc.code})"))
            _env.hint(
                f"AZURE_SPEECH_KEY と AZURE_SPEECH_REGION='{region}' の組み合わせが違います。"
                " ポータルの Speech リソース →「キーとエンドポイント」で"
                " 場所/リージョンの表記（例: Japan East → japaneast）を確認してください。",
                "Speech で 401 / リージョン不一致",
            )
        else:
            print(_env.ng(f"   トークン発行に失敗しました (HTTP {exc.code})"))
            print(_env.dim(f"   {exc.reason}"))
        return False
    except urllib.error.URLError as exc:
        print(_env.ng("   Speech のエンドポイントに到達できません"))
        print(_env.dim(f"   {exc.reason}"))
        _env.hint(f"AZURE_SPEECH_REGION='{region}' の綴りとネットワーク接続を確認してください。")
        return False

    print(_env.ok(f"   キーとリージョンは有効（トークン {len(token)} 文字を取得）"))
    return True


def recognize(key: str, region: str, language: str, wav_path: str | None) -> bool:
    """SDK で1発話を認識する。wav_path が None ならマイクから拾う。"""
    try:
        import azure.cognitiveservices.speech as speechsdk
    except ModuleNotFoundError:
        print(_env.ng("azure-cognitiveservices-speech がインストールされていません。"))
        _env.hint("./.venv/bin/pip install -r requirements.txt")
        return False

    speech_config = speechsdk.SpeechConfig(subscription=key, region=region)
    speech_config.speech_recognition_language = language

    if wav_path:
        if not os.path.exists(wav_path):
            print(_env.ng(f"   ファイルがありません: {wav_path}"))
            return False
        audio_config = speechsdk.audio.AudioConfig(filename=wav_path)
        print(_env.dim(f"   入力: {wav_path}"))
    else:
        audio_config = speechsdk.audio.AudioConfig(use_default_microphone=True)
        print(_env.bold("   マイクに向かって話してください（1発話で自動的に止まります）…"))

    recognizer = speechsdk.SpeechRecognizer(
        speech_config=speech_config, audio_config=audio_config
    )
    result = recognizer.recognize_once_async().get()

    if result.reason == speechsdk.ResultReason.RecognizedSpeech:
        print(_env.bold("   --- 認識結果 ---"))
        print(f"   {result.text}")
        return True

    if result.reason == speechsdk.ResultReason.NoMatch:
        print(_env.ng("   音声を認識できませんでした（無音として扱われました）"))
        if wav_path:
            _env.hint(
                "WAV が 16kHz / モノラル / 16bit PCM か確認してください。"
                " 変換: ffmpeg -i in.m4a -ar 16000 -ac 1 -c:a pcm_s16le out.wav",
                "Speech で無音のまま終わる",
            )
        else:
            _env.hint(
                "ターミナルにマイク権限があるか確認してください。"
                " システム設定 →「プライバシーとセキュリティ」→「マイク」で"
                " 実行中のターミナルアプリを ON にします。",
                "Speech で無音のまま終わる",
            )
        return False

    if result.reason == speechsdk.ResultReason.Canceled:
        details = result.cancellation_details
        print(_env.ng(f"   キャンセルされました: {details.reason}"))
        if details.error_details:
            print(_env.dim(f"   {details.error_details}"))
        _env.hint(
            "キー・リージョン・入力デバイスのいずれかに問題があります。",
            "Speech で 401 / リージョン不一致",
        )
        return False

    print(_env.ng(f"   想定外の結果: {result.reason}"))
    return False


def main(argv: list[str] | None = None) -> bool:
    parser = argparse.ArgumentParser(description="Azure Speech Service の疎通確認")
    parser.add_argument("--file", help="文字起こしする WAV ファイル（16kHz/モノラル/16bit PCM）")
    parser.add_argument("--mic", action="store_true", help="マイクから1発話を文字起こしする")
    parser.add_argument("--language", default="ja-JP", help="認識する言語（既定: ja-JP）")
    args = parser.parse_args(argv)

    _env.load()
    print(_env.bold("④ Azure Speech Service への接続"))

    cfg = _env.require("AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION")
    key = cfg["AZURE_SPEECH_KEY"]
    region = cfg["AZURE_SPEECH_REGION"]

    print(_env.dim(f"   リージョン: {region}"))
    print(_env.dim(f"   キー      : {_env.mask(key)}"))
    print()

    # まずキー＋リージョンの検証（音声なしで済む＝ここで落ちれば原因は設定側）
    if not check_credentials(key, region):
        return False

    # SDK が読み込めること自体も確認しておく
    try:
        import azure.cognitiveservices.speech as speechsdk  # noqa: F401
    except ModuleNotFoundError:
        print(_env.ng("   azure-cognitiveservices-speech がインストールされていません。"))
        _env.hint("./.venv/bin/pip install -r requirements.txt")
        return False
    print(_env.ok("   Speech SDK の読み込み OK"))

    if not args.file and not args.mic:
        print()
        print(_env.ok("Python から Speech API に接続できる状態です。"))
        print(_env.dim("   実際に文字起こしを試すには --mic または --file <wav> を付けて実行してください。"))
        return True

    print()
    if not recognize(key, region, args.language, args.file):
        return False

    print()
    print(_env.ok("Speech to Text の文字起こしに成功しました。"))
    return True


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
