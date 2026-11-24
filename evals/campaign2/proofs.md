| Claim | Proof | Artifact | Pass |
|---|---|---|---|
| abstention improves | evaluate.py on dev2 stores, 2 salts, vs incumbent | runs/<dir>/eval-<label>.json | mean abstention up; target >= 70 |
| answerable accuracy holds | same | same | mean accuracy (cat 1-4) >= incumbent - 2 |
| search not hurt | same | same | recall@20 >= incumbent - 2 |
| scope isolation | same (scope block) | same | 0 cross-scope, 0 other-user hits |
| confirmed outside dev | evaluate.py on holdout2 stores, once | eval-<label>.json | abstention and accuracy directions hold |
