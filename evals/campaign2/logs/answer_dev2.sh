cd /Users/jooaobrum/orca/workspaces/memhub-lite/campaign-2/evals
for a in final a2_adaptive a5_person_list a6_premise a4_person; do
  for r in 20261124-092118-locomo-final 20261124-092121-locomo-final; do
    uv run python campaign2/evaluate.py --run runs/$r --answer $a --label $a --adv 20 2>&1 | tail -1
  done
done
