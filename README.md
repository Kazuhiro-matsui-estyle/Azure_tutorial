# Azure 研修課題 — 環境構築

Azure OpenAI / Azure SQL Database / Azure Speech to Text を使うシステムの、**本実装に入る前の環境構築**。
ローカル PC から 3 サービスすべてに接続できる状態を作る。

## ゴール

```bash
./.venv/bin/python scripts/check_all.py
```

```
 結果
  ✅  .env の設定
  ✅  Azure OpenAI
  ✅  Azure SQL Database
  ✅  Azure Speech Service
```

| 研修課題の成果物 | 確認するスクリプト |
| --- | --- |
| Python から要約リクエストが送れる状態 | `scripts/check_openai.py` |
| ローカル PC から DB に接続でき、SQL 実行が可能 | `scripts/check_sql.py` |
| Python から Speech API に接続できる状態 | `scripts/check_speech.py` |

## 進め方

1. **[docs/azure-setup.md](docs/azure-setup.md)** を上から順に実施する（Azure ポータルでの手順・30〜60 分）
2. エラーが出たら **[docs/troubleshooting.md](docs/troubleshooting.md)** をエラーメッセージで検索する
3. コマンドで作り直したくなったら **[docs/azure-setup-cli.md](docs/azure-setup-cli.md)**（Azure CLI 版）

## セットアップ（ローカル）

```bash
python3.13 -m venv .venv
./.venv/bin/pip install -r requirements.txt
cp .env.example .env        # 値は docs/azure-setup.md を見ながら埋める
```

## ファイル構成

```
.
├── .env.example              キー名のテンプレート（.env は Git 管理外）
├── requirements.txt
├── docs/
│   ├── azure-setup.md        手順書（Azure ポータル版）★まずこれ
│   ├── azure-setup-cli.md    手順書（Azure CLI 版）
│   └── troubleshooting.md    エラー別の対処
├── sql/
│   └── 001_init.sql          初期テーブル（クエリエディター / sqlcmd どちらでも実行可）
└── scripts/
    ├── provision.sh          CLI 版を1本にしたもの（既定は dry-run）
    ├── check_all.py          ①〜④をまとめて実行
    ├── check_env.py          ① .env の設定確認（Azure に接続しない）
    ├── check_openai.py       ② Azure OpenAI への要約リクエスト
    ├── check_sql.py          ③ SQL の接続と INSERT/SELECT/DELETE
    └── check_speech.py       ④ Speech Service への接続・文字起こし
```

## 注意

- **API キーをコードに直書きしない。** すべて `.env` から読む
- `.env` は `.gitignore` 済み。作業前に `git check-ignore -v .env` で確認する
- キーを漏らしてしまったら、履歴を消すより先に**ポータルでキーを再生成**して無効化する
- 研修が終わったら**リソースグループごと削除**して課金を止める
