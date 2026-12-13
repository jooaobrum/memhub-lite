cd /Users/jooaobrum/orca/workspaces/memhub-lite/campaign-2/evals
r=$1; adv=$2
for a in final a5_person_list; do
  uv run python campaign2/evaluate.py --run $r --answer $a --label $a --adv $adv 2>&1 | tail -1
done
