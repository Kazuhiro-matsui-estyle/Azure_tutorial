# Azure 研修課題

Azure OpenAI / Azure SQL Database / Azure Speech to Text を使ったシステムの研修課題。

| 課題 | 内容 | 成果物 |
| --- | --- | --- |
| ① 環境構築 | 3 サービスのリソース作成とローカルからの接続 | `scripts/check_all.py` が ✅✅✅ |
| ② Streamlit アプリ | ファイルアップロード → 要約、chatbot | `streamlit run app.py` |
| ③ 要約と保存 | 要約結果の DB 保存、再要約を防ぐキャッシング | `dbo.summaries` |

## クイックスタート

```bash
python3.13 -m venv .venv
./.venv/bin/pip install -r requirements.txt
cp .env.example .env        # 値は docs/azure-setup.md を見ながら埋める

./.venv/bin/python scripts/check_all.py     # ① 環境の疎通確認
./.venv/bin/streamlit run app.py            # ②③ アプリの起動（http://localhost:8501）
```

## ドキュメント

| | |
| --- | --- |
| [docs/azure-setup.md](docs/azure-setup.md) | 環境構築手順（Azure ポータル版）★まずこれ |
| [docs/azure-setup-cli.md](docs/azure-setup-cli.md) | 環境構築手順（Azure CLI 版） |
| [docs/streamlit-app.md](docs/streamlit-app.md) | アプリの使い方・キャッシュの仕組み・エラー確認手順 |
| [docs/troubleshooting.md](docs/troubleshooting.md) | エラーメッセージ別の対処 |

## ファイル構成

```
.
├── app.py                    ★Streamlit アプリ（streamlit run app.py）
├── aoai.py                   Azure OpenAI: 設定・クライアント・プロンプト・エラーの日本語化
├── db.py                     Azure SQL: 接続・保存・キャッシュ検索
├── .env.example              キー名のテンプレート（.env は Git 管理外）
├── requirements.txt
├── docs/                     手順書とトラブルシューティング
├── sql/
│   ├── 001_init.sql          dbo.transcripts（環境構築の疎通確認用）
│   └── 002_summaries.sql     dbo.text_documents / dbo.summaries（アプリ本体）
├── samples/
│   └── sample_meeting.txt    動作確認用のダミー議事録
└── scripts/
    ├── provision.sh          Azure CLI で環境構築（既定は dry-run）
    ├── check_all.py          ①〜④をまとめて実行
    ├── check_env.py          ① .env の設定確認（Azure に接続しない）
    ├── check_openai.py       ② Azure OpenAI への要約リクエスト
    ├── check_sql.py          ③ SQL の接続と INSERT/SELECT/DELETE
    └── check_speech.py       ④ Speech Service への接続・文字起こし
```

`aoai.py` / `db.py` は Streamlit に依存していないので、CLI からも同じ関数を呼べる。

## テーブル

| テーブル | 役割 | 定義 |
| --- | --- | --- |
| `dbo.transcripts` | 環境構築の疎通確認専用（`check_sql.py` が使う） | `sql/001_init.sql` |
| `dbo.text_documents` | アップロードされたテキストの保管 | `sql/002_summaries.sql` |
| `dbo.summaries` | 要約結果の保存 + 再要約を防ぐキャッシュ | `sql/002_summaries.sql` |

## 注意

- **API キーをコードに直書きしない。** すべて `.env` から読む
- `.env` は `.gitignore` 済み。作業前に `git check-ignore -v .env` で確認する
- キーを漏らしてしまったら、履歴を消すより先に**ポータルでキーを再生成**して無効化する
- 研修が終わったら**リソースグループごと削除**して課金を止める
