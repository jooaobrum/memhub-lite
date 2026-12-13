cd /Users/jooaobrum/orca/workspaces/memhub-lite/campaign-2/evals
OLD=/Users/jooaobrum/orca/workspaces/memhub-lite/E2E-Tests/evals/runs
for a in a4_person a5_person_list a6_premise; do
  for r in 20261123-204315-locomo-l3_judge 20261123-235122-locomo-final; do
    uv run python campaign2/evaluate.py --run $OLD/$r --answer $a --label $a --adv 25 2>&1 | tail -1
  done
done
