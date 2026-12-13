cd /Users/jooaobrum/orca/workspaces/memhub-lite/campaign-2/evals
r=$1
for a in final a5_person_list; do
  uv run python campaign2/evaluate.py --run runs/$r --answer $a --label $a --adv 20 2>&1 | tail -1
done
