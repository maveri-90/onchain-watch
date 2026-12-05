#!/usr/bin/env bash
# クラウドの定期タスクから呼ぶスクリプト。
# 前回の続きから最新ブロックまでを1回確認し、状態と検出記録を専用ブランチ（既定: watch-state）に保存する。
#
#   bash scripts/cloud_watch_run.sh
#
# 終了コード（「やること」）: 0 = なし（記録のみ） / 10 = 買うのを控える / 20 = 買わない・保有0%へ
#                            1 = 確認に失敗 / 2 = 記録の保存に失敗
# 日曜 JST 21時台の回は、直近7日間のまとめも表示する（週1回の報告）
set -uo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DATA_BRANCH="${DATA_BRANCH:-watch-state}"
WT="${REPO_DIR}/.watch_state"
NOW="$(TZ=Asia/Tokyo date '+%F %H:%M')"

cd "$REPO_DIR" || exit 1
git config user.name >/dev/null || git config user.name "onchain-watch-bot"
git config user.email >/dev/null || git config user.email "onchain-watch-bot@users.noreply.github.com"

# --- 記録用ブランチを .watch_state に用意する
rm -rf "$WT"
git worktree prune
if git ls-remote --exit-code --heads origin "$DATA_BRANCH" >/dev/null 2>&1; then
  git fetch -q --depth=30 origin "+refs/heads/${DATA_BRANCH}:refs/remotes/origin/${DATA_BRANCH}" || exit 2
  git worktree add -q -B "$DATA_BRANCH" "$WT" "origin/${DATA_BRANCH}" || exit 2
else
  echo "記録用ブランチ ${DATA_BRANCH} がないため新規作成します（初回は最新ブロックから監視を始めます）"
  git worktree add -q --detach "$WT" || exit 2
  (cd "$WT" && git checkout -q --orphan "$DATA_BRANCH" && git rm -rfq . >/dev/null 2>&1; true)
  printf '*.tmp\n' > "$WT/.gitignore"
  printf '# onchain-watch の記録\n\nscripts/cloud_watch_run.sh が更新します。手で編集しないでください。\n' > "$WT/README.md"
fi

# --- 取引所のアドレス一覧（OKX）: 1日1回（JST 10時台）新しいファイルを確認し、記録用ブランチに保存する
mkdir -p "$WT/state/exchanges"
if [ "$(TZ=Asia/Tokyo date +%H)" = "10" ] || [ "${FORCE_EXCHANGE_REFRESH:-0}" = "1" ]; then
  python3 scripts/refresh_okx.py --out "$WT/state/exchanges/okx_btc.json" || echo "⚠️ OKX の一覧の更新に失敗しました（前回の一覧で続けます）"
fi
[ -f "$WT/state/exchanges/okx_btc.json" ] && cp "$WT/state/exchanges/okx_btc.json" data/exchanges/okx_btc.json

# --- 1回確認する（取りこぼしがあっても1回24ブロックまで。残りは次回）
SUMMARY=()
if [ "$(TZ=Asia/Tokyo date +%u%H)" = "721" ] || [ "${FORCE_SUMMARY:-0}" = "1" ]; then SUMMARY=(--summary --summary-hours 168); fi
python3 main.py watch --once --max-blocks 24 \
  --state "$WT/state/watch_state.json" --alert-log "$WT/state/alerts.jsonl" \
  --action-file "$WT/state/action.json" "${SUMMARY[@]}"
CODE=$?
case "$CODE" in 0) STATUS=ok ;; 10) STATUS=caution ;; 20) STATUS=stop ;; *) STATUS=error ;; esac

mkdir -p "$WT/state"
[ -f "$WT/state/run_log.csv" ] || echo "time_jst,status" > "$WT/state/run_log.csv"
echo "${NOW},${STATUS}" >> "$WT/state/run_log.csv"

# --- 記録をプッシュ（失敗時は最大4回まで間隔をあけて再試行）
cd "$WT" || exit 2
git add -A
if ! git diff --cached --quiet; then
  git commit -q -m "watch: ${NOW} JST (${STATUS})"
  pushed=0
  for i in 1 2 3 4; do
    if git push -q -u origin "$DATA_BRANCH" 2>/dev/null; then pushed=1; break; fi
    sleep $((2 ** i))
  done
  if [ "$pushed" -ne 1 ]; then
    echo "❌ 記録のプッシュに失敗しました（確認結果: ${STATUS}）"
    exit 2
  fi
fi
cd "$REPO_DIR" && git worktree remove --force "$WT" >/dev/null 2>&1
echo "結果: ${STATUS}"
[ "$CODE" -eq 0 ] || [ "$CODE" -eq 10 ] || [ "$CODE" -eq 20 ] || exit 1
exit "$CODE"
