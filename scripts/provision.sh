#!/usr/bin/env bash
#
# Azure 研修課題 — 環境構築を Azure CLI でまとめて実行する。
# docs/azure-setup-cli.md の手順を1本にしたもの。
#
#   ./scripts/provision.sh            # dry-run: 実行するコマンドを表示するだけ（既定）
#   ./scripts/provision.sh --apply    # 実際に作成する
#
# ⚠ 注意
#   - --apply すると Azure 上にリソースが作られ、課金が発生します。
#   - 冪等ではありません。同じ名前で2回目を実行するとエラーになります。
#     作り直すときは先にリソースグループごと削除してください:
#       az group delete -n <RG> --yes
#   - パスワードはソースにもコマンド履歴にも残さないよう、実行時に入力します。
#
set -euo pipefail

# ---------------------------------------------------------------------------
# 設定（環境変数で上書きできる）
#   例: SUFFIX=taro ./scripts/provision.sh --apply
# ---------------------------------------------------------------------------
LOC="${LOC:-japaneast}"
SUFFIX="${SUFFIX:-$(whoami)}"

RG="${RG:-rg-training-${SUFFIX}}"
AOAI="${AOAI:-aoai-training-${SUFFIX}}"     # グローバル一意（エンドポイントのサブドメインになる）
DEPLOY="${DEPLOY:-chat-summary}"            # デプロイ名 = コードから呼ぶ名前
SQLSRV="${SQLSRV:-sql-training-${SUFFIX}}"  # グローバル一意・小文字のみ
SQLDB="${SQLDB:-sqldb-training}"
SQLADMIN="${SQLADMIN:-sqladmin}"
SPEECH="${SPEECH:-speech-training-${SUFFIX}}"

# az cognitiveservices model list -l japaneast -o table で確認して指定する
MODEL_NAME="${MODEL_NAME:-}"
MODEL_VERSION="${MODEL_VERSION:-}"
MODEL_SKU="${MODEL_SKU:-GlobalStandard}"    # 通らない場合は Standard を試す
MODEL_CAPACITY="${MODEL_CAPACITY:-10}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# ---------------------------------------------------------------------------
DRY_RUN=1
for arg in "$@"; do
  case "$arg" in
    --apply) DRY_RUN=0 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "不明なオプション: $arg" >&2; exit 2 ;;
  esac
done

bold() { printf '\033[1m%s\033[0m\n' "$1"; }
dim()  { printf '\033[2m%s\033[0m\n' "$1"; }
step() { printf '\n'; bold "▸ $1"; }

run() {
  if [ "$DRY_RUN" = "1" ]; then
    printf '    %s\n' "$*"
  else
    printf '\033[2m$ %s\033[0m\n' "$*"
    "$@"
  fi
}

# 値を取得する系（dry-run ではプレースホルダを返す）
capture() {
  local placeholder="$1"; shift
  if [ "$DRY_RUN" = "1" ]; then
    printf '    %s\n' "$*" >&2
    printf '%s' "$placeholder"
  else
    "$@"
  fi
}

# ---------------------------------------------------------------------------
if [ "$DRY_RUN" = "1" ]; then
  bold "=== DRY-RUN ==="
  dim "実行されるコマンドを表示するだけです。実際に作成するには --apply を付けてください。"
else
  bold "=== APPLY ==="
  dim "Azure 上にリソースを作成します（課金が発生します）。"
fi

cat <<EOF

  リージョン        : ${LOC}
  リソースグループ  : ${RG}
  Azure OpenAI      : ${AOAI}  (デプロイ名: ${DEPLOY})
  SQL Server        : ${SQLSRV}
  SQL Database      : ${SQLDB}  (管理者: ${SQLADMIN})
  Speech            : ${SPEECH}
EOF

if [ "$DRY_RUN" = "0" ]; then
  command -v az >/dev/null || { echo "az が見つかりません: brew install azure-cli" >&2; exit 1; }
  command -v sqlcmd >/dev/null || { echo "sqlcmd が見つかりません: brew install sqlcmd" >&2; exit 1; }

  # リソースを1つも作らないうちに、足りない入力を先に洗い出す
  if [ -z "$MODEL_NAME" ] || [ -z "$MODEL_VERSION" ]; then
    cat >&2 <<EOF
MODEL_NAME / MODEL_VERSION が未指定です。

  デプロイできるモデルはリージョンと時期で変わります。まず一覧を確認してください:
    az cognitiveservices model list -l ${LOC} -o table

  要約に使う小型モデルの Model Name と Version を控えて、指定して実行します:
    MODEL_NAME=<モデル名> MODEL_VERSION=<バージョン> $0 --apply
EOF
    exit 1
  fi

  echo
  az account show --query "{subscription:name, tenant:tenantId}" -o table
  read -rp "このサブスクリプションに作成します。よろしいですか？ [y/N] " answer
  [ "$answer" = "y" ] || { echo "中止しました。"; exit 0; }

  read -rsp "SQL 管理者パスワードを入力してください（8文字以上・英大小/数字/記号）: " SQLPASS
  echo
  [ -n "$SQLPASS" ] || { echo "パスワードが空です。" >&2; exit 1; }
else
  SQLPASS='<実行時に入力>'
fi

# --- 1. リソースグループ ----------------------------------------------------
step "1. リソースグループを作成"
run az group create -n "$RG" -l "$LOC" -o none

# --- 2. Azure OpenAI --------------------------------------------------------
step "2. Azure OpenAI リソースを作成"
dim "   --custom-domain を付けないと *.openai.azure.com のエンドポイントが生えない"
run az cognitiveservices account create \
  -n "$AOAI" -g "$RG" -l "$LOC" \
  --kind OpenAI --sku s0 --custom-domain "$AOAI" --yes -o none

step "3. モデルをデプロイ"
if [ -z "$MODEL_NAME" ] || [ -z "$MODEL_VERSION" ]; then
  # ここに来るのは dry-run のときだけ（--apply では冒頭で弾いている）
  dim "   使えるモデルはリージョンと時期で変わるため、まず一覧を確認する:"
  printf '    %s\n' "az cognitiveservices model list -l $LOC -o table"
  dim "   確認したら MODEL_NAME / MODEL_VERSION を指定して実行する:"
  printf '    %s\n' "MODEL_NAME=<モデル名> MODEL_VERSION=<バージョン> $0 --apply"
  MODEL_NAME="<モデル名>"
  MODEL_VERSION="<バージョン>"
fi
run az cognitiveservices account deployment create \
  -n "$AOAI" -g "$RG" \
  --deployment-name "$DEPLOY" \
  --model-name "$MODEL_NAME" --model-version "$MODEL_VERSION" --model-format OpenAI \
  --sku-name "$MODEL_SKU" --sku-capacity "$MODEL_CAPACITY" -o none

AOAI_ENDPOINT=$(capture "https://${AOAI}.openai.azure.com/" \
  az cognitiveservices account show -n "$AOAI" -g "$RG" --query properties.endpoint -o tsv)
AOAI_KEY=$(capture "<KEY1>" \
  az cognitiveservices account keys list -n "$AOAI" -g "$RG" --query key1 -o tsv)

# --- 3. Azure SQL Database --------------------------------------------------
step "4. SQL 論理サーバーを作成"
dim "   「SQL Server（接続先）」と「SQL Database（実体）」は別物。まずサーバーを作る"
run az sql server create \
  -n "$SQLSRV" -g "$RG" -l "$LOC" \
  --admin-user "$SQLADMIN" --admin-password "$SQLPASS" -o none

step "5. データベースを作成（General Purpose / サーバーレス）"
dim "   --use-free-limit が弾かれるサブスクリプションでは最後の2オプションを外す"
run az sql db create \
  -g "$RG" -s "$SQLSRV" -n "$SQLDB" \
  -e GeneralPurpose -f Gen5 -c 2 --compute-model Serverless \
  --min-capacity 0.5 --auto-pause-delay 60 \
  --backup-storage-redundancy Local \
  --use-free-limit --free-limit-exhaustion-behavior AutoPause -o none

step "6. ファイアウォールを設定"
dim "   0.0.0.0-0.0.0.0 は IP 範囲ではなく「Azure サービスからの接続を許可」の特殊表現"
run az sql server firewall-rule create \
  -g "$RG" -s "$SQLSRV" -n AllowAzureServices \
  --start-ip-address 0.0.0.0 --end-ip-address 0.0.0.0 -o none

MYIP=$(capture "<自分のグローバルIP>" curl -fsS https://api.ipify.org)
dim "   自分のグローバル IP: ${MYIP}"
run az sql server firewall-rule create \
  -g "$RG" -s "$SQLSRV" -n MyLocalIP \
  --start-ip-address "$MYIP" --end-ip-address "$MYIP" -o none

step "7. 初期テーブルを作成"
dim "   Go 版 sqlcmd は ODBC ドライバ不要（brew install sqlcmd）"
dim "   サーバーレスの復帰待ちで1回目が失敗することがある。その場合はもう一度実行する"
run sqlcmd -S "${SQLSRV}.database.windows.net" -d "$SQLDB" \
  -U "$SQLADMIN" -P "$SQLPASS" -C -i "${ROOT}/sql/001_init.sql"

# --- 4. Speech --------------------------------------------------------------
step "8. Speech Service を作成"
run az cognitiveservices account create \
  -n "$SPEECH" -g "$RG" -l "$LOC" \
  --kind SpeechServices --sku S0 --yes -o none

SPEECH_KEY=$(capture "<KEY1>" \
  az cognitiveservices account keys list -n "$SPEECH" -g "$RG" --query key1 -o tsv)

# --- 5. .env ----------------------------------------------------------------
step "9. .env を生成"
ENV_OUT="${ROOT}/.env"
if [ -f "$ENV_OUT" ]; then
  ENV_OUT="${ROOT}/.env.generated"
  dim "   既存の .env は上書きせず ${ENV_OUT} に書き出します"
fi

ENV_BODY="$(cat <<EOF
AZURE_OPENAI_ENDPOINT=${AOAI_ENDPOINT%/}
AZURE_OPENAI_API_KEY=${AOAI_KEY}
AZURE_OPENAI_DEPLOYMENT=${DEPLOY}
AZURE_OPENAI_API_VERSION=2024-10-21

AZURE_SQL_SERVER=${SQLSRV}.database.windows.net
AZURE_SQL_DATABASE=${SQLDB}
AZURE_SQL_USER=${SQLADMIN}
AZURE_SQL_PASSWORD=${SQLPASS}
SQL_DRIVER_LIB=pyodbc

AZURE_SPEECH_KEY=${SPEECH_KEY}
AZURE_SPEECH_REGION=${LOC}
EOF
)"

if [ "$DRY_RUN" = "1" ]; then
  dim "   ${ENV_OUT} に以下を書き出します:"
  printf '%s\n' "$ENV_BODY" | sed 's/^/    /'
else
  printf '%s\n' "$ENV_BODY" > "$ENV_OUT"
  chmod 600 "$ENV_OUT"
  echo "   → ${ENV_OUT}"
fi

# --- 完了 -------------------------------------------------------------------
step "完了"
cat <<EOF

  疎通確認:
    ./.venv/bin/python scripts/check_all.py

  研修が終わったらリソースグループごと削除する（課金を止める）:
    az group delete -n ${RG} --yes --no-wait
EOF

if [ "$DRY_RUN" = "1" ]; then
  echo
  dim "  ここまで dry-run です。実際に作成するには --apply を付けて実行してください。"
fi
