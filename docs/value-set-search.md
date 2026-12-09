# Search a validated submission with value-set annealing

`solver/value_set_search.py` runs goodpjw2008's public `triwalk` engine against a complete, valid incumbent. The Apache-2.0 engine and its attribution are in `solver/third_party/goodpjw2008/`. It searches over the values a program computes, allowing different arithmetic derivations and intermediate values. A smaller value set becomes a submission improvement only after it can be scheduled into 48 registers and replayed exactly.

The wrapper keeps the complete incumbent as a fallback, validates returned programs, and selects strictly shorter programs puzzle by puzzle. Equal-length alternatives can seed a later round. It writes checkpoints after each completed job, so longer searches can be resumed and collected without repeating completed work.

## Run

Run from the repository root with Python 3 and a C++17-capable `g++`. Keep official puzzles, submissions, and run directories in the ignored local directories.

```sh
python3 solver/value_set_search.py data/puzzles.csv private/incumbent.csv private/value-set-run \
  --seconds 10 --workers 4 --rounds 3 --seed 400 \
  --profile cycle --budget 900 --target-instructions 124533
```

`--seconds` is the search duration requested for each puzzle and round. Initialization and scheduling add overhead; each engine process also has a hard timeout. `--budget` bounds search wall time, including active engine processes, and excludes compilation and validation. Budget-interrupted jobs remain resumable. `--target-instructions` stops launching new jobs once the validated merged total reaches the requested score; it does not guarantee that score is reachable within the run.

For a pilot, add `--ids scored_0001,scored_0002`. The output still contains every puzzle, with the incumbent retained for puzzles outside the selection.

`--profile cycle` rotates the engine's supplied configurations. The named alternatives are `balanced`, `deep`, `wide`, `wide-deep`, `cap3`, and `no-deep`. These are search choices, not promises of improvement. Compare complete merged scores, because gains from different runs can overlap.

## Resume and collect

Resume with the same input files and run directory. Omitted search flags inherit the seed, IDs, profile, seconds, and rounds from the existing manifest; explicitly changed search settings are rejected. Worker count, invocation budget, and target score may change. The manifest also checks the engine, wrapper, and audit source hashes. Use a new run directory after a search-code or search-configuration change.

```sh
python3 solver/value_set_search.py data/puzzles.csv private/incumbent.csv private/value-set-run \
  --seconds 10 --workers 6 --rounds 3 --seed 400 \
  --profile cycle --budget 3600 --target-instructions 124533
```

To collect completed checkpoints without compiling or launching the engine, add `--collect`. Search settings are inherited from the manifest:

```sh
python3 solver/value_set_search.py data/puzzles.csv private/incumbent.csv private/value-set-run \
  --collect
```

The run directory contains:

| File | Meaning |
| --- | --- |
| `manifest.json` | Input and source identities plus the search configuration |
| Per-job checkpoints | Returned program, validation outcome, and execution details |
| `candidate.csv` | Complete submission containing the shortest validated program selected for each puzzle |
| `variants.csv` | Valid alternatives available for subsequent work |
| `summary.json` | Actual merged score, savings, coverage, errors, and elapsed time |

Build artifacts remain in the run directory. The tool reads local files and launches the local engine; it does not download portfolios or submit anything to Kaggle.

## Verify the result independently

```sh
cargo run --release -- validate-scored data/puzzles.csv private/value-set-run/candidate.csv
python3 solver/audit.py data/puzzles.csv private/value-set-run/candidate.csv
```

Preserve the incumbent when a search times out, fails to schedule, produces an invalid program, or finds no improvement. A lower graph-node count alone is insufficient evidence: recomputation and register pressure can make the emitted program longer. The final complete CSV and its exact replay determine the saving.

## Attribution

The engine is goodpjw2008's `triwalk.cpp`, published in [Santa 2026 DAG-LNS programs](https://www.kaggle.com/datasets/goodpjw2008/santa-2026-dag-lns-programs), under Apache-2.0. The reviewed copy was obtained from [yasumorishima/kaggle-competitions](https://github.com/yasumorishima/kaggle-competitions/tree/main/santa-2026/third_party/goodpjw2008). The wrapper, checkpoint protocol, validation gates, and tests are maintained in this repository. See the bundled `NOTICE.md` and `LICENSE` for the engine's attribution and license.
