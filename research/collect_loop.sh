#!/usr/bin/env bash
# 収集を約25分ずつ進め、そのたびに途中経過を research-data ブランチへ保存する（最大 MAX_ROUNDS 回）。
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
BR=research-data; WT=.research_data; MAX_ROUNDS="${MAX_ROUNDS:-4}"
save() {
  rm -rf "$WT"; git worktree prune
  if git ls-remote --exit-code --heads origin $BR >/dev/null 2>&1; then
    git fetch -q origin "+refs/heads/$BR:refs/remotes/origin/$BR" && git worktree add -q -B $BR "$WT" "origin/$BR"
  else
    git worktree add -q --detach "$WT" && (cd "$WT" && git checkout -q --orphan $BR && git rm -rfq . >/dev/null 2>&1; true)
  fi
  gzip -c data/research/early_coinbase_spends.csv > "$WT/early_coinbase_spends.csv.gz"
  n=$(($(wc -l < data/research/early_coinbase_spends.csv) - 1))
  (cd "$WT" && git add -A && git commit -qm "初期の採掘報酬の使用記録: ${n} ブロック" && \
     for i in 1 2 3 4; do git push -q -u origin $BR 2>/dev/null && break; sleep $((2**i)); done)
  git worktree remove --force "$WT"; echo "保存: ${n} ブロック"
}
# ブランチに途中経過があり、手元にない場合は復元する
if [ ! -f data/research/early_coinbase_spends.csv ] && git ls-remote --exit-code --heads origin $BR >/dev/null 2>&1; then
  mkdir -p data/research
  git fetch -q origin "+refs/heads/$BR:refs/remotes/origin/$BR"
  git show "origin/$BR:early_coinbase_spends.csv.gz" | gunzip > data/research/early_coinbase_spends.csv && echo "途中経過を復元しました"
fi
for r in $(seq 1 "$MAX_ROUNDS"); do
  python3 research/collect_old_coin_spends.py --max-minutes 25; code=$?
  save
  [ "$code" -eq 0 ] && { echo "完了"; exit 0; }
done
exit 3
