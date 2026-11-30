# Pilot20 baseline

These measurements come from commit `57d27734a01862a88e0d30175595893b5a701d6c`.
The pilot covers the 20 publications in `m1/configs/ids.txt`
(`2507.01659` through `2507.01678`) and their 34 versions in
`experiments/B_test01`. The five historical outputs are stored under
`experiments/baselines/57d2773/pilot20/`. For a fresh checkout, recover those
exact files from the historical commit into the ignored `experiments/` directory.

```sh
mkdir -p experiments
git archive 6685cf349d9cd9b542b864957e65f1074bae54f1 \
  baselines/57d2773/pilot20/{compare.tsv,preserve.json,texbib.json,without_bbl_keys.json,audit.json} |
  tar -x -C experiments
```

| File | Contents |
| --- | --- |
| `compare.tsv` | One row per publication and version, comparing parse status, selected root, bibliography keys and diagnostics. The `archive_sha256` column identifies the input archive for that row. All 34 digests were checked against the archive at `archive_path` in the corresponding `B_test01` version manifest. |
| `preserve.json` | Detailed per-version parser results for preserved and converted source assets, including bibliography entries and cited keys. |
| `texbib.json` | The same measurements with extraction limited to original `.tex` and `.bib` files. |
| `without_bbl_keys.json` | Bibliography keys by publication and version after removing BBL inputs before conversion. This comparison isolates key gains attributable to BBL. |
| `audit.json` | M1 source audit for the preserve run, including per-version findings and retry candidates. |

`root_choices.json` is the reviewed root-selection config for M2. For a fresh
preserve run, use `m1/configs/pilot20_preserve.yaml` and follow the offline
preparation, M2 processing and reporting steps in [the pilot guide](../../../m1/docs/PILOT.md).
To inspect references to filtered files from that run, run the tracked script
from the repository root. It writes `graphics.tsv`, `filtered.tsv` and
`mentions.tsv` to the artifact directory.

```sh
PYTHONPATH=. python baselines/57d2773/pilot20/scan.py \
  --run-dir <preserve_run_dir> --output experiments/baselines/57d2773/pilot20
```
