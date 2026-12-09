# Santa search tools

Run commands from the workspace root. Keep competition inputs, checkpoints, and generated CSVs in the ignored local directories.

```sh
kaggle competitions download -c santa-2026 -p data
unzip -n data/santa-2026.zip -d data
cargo run --release -- validate-scored data/puzzles.csv data/sample_submission.csv
cargo test --manifest-path solver/Cargo.toml
cargo build --release --locked --manifest-path solver/Cargo.toml
```

Use the official sample to verify the validator. Every solver candidate is generated from the starting values in its puzzle.

## Import a versioned public portfolio

The importer requires a complete validated scored incumbent and an explicit dataset version. It reads public ZIP members as data, accepts only shorter programs that pass exact replay, and audits the complete result before writing `candidate.csv`.

```sh
python3 solver/public_portfolio.py data/puzzles.csv private/best.csv private/public-v822 \
  --source goodpjw2008/santa-2026-dag-lns-programs@822
```

Version 822 is a reproducible example, not an automatic latest-version selector. The [public portfolio runbook](../docs/public-portfolio.md) covers local archives, source attribution, size limits, error reports, and input preservation. Use a new output directory for each import.

## Resumable value-set annealing

The Python wrapper runs goodpjw2008's Apache-2.0 `triwalk` engine against a validated incumbent, keeps per-job checkpoints, and collects a complete submission with incumbent fallback. It can introduce new intermediate values and retain equal-length alternatives for later rounds. A candidate is accepted only after exact replay.

```sh
python3 solver/value_set_search.py data/puzzles.csv private/best.csv private/value-set-run \
  --seconds 10 --workers 4 --rounds 3 --seed 400 --profile cycle --budget 900
```

The [value-set search runbook](../docs/value-set-search.md) covers compiler requirements, resume identity, collection without launching a search, target-score stopping, validation, and attribution. Longer runs can still finish without finding a shorter program; use the measured merged score in `summary.json`.

## Cross-cone rebuilding and deeper repairs

The native cross-cone engine permits equal-cost cone rewrites and then changes
recipes across the whole program. It keeps a small active pool of valid states
with different intermediate values. The optional depth-two index adds balanced
five-operation repairs and finishing/residual families under explicit CPU bounds.

```sh
python3 solver/crosscone_search.py data/puzzles.csv private/best.csv private/crosscone-run \
  --seconds 6 --workers 4 --seed 124424 --d2 1 --min-cut 3 --max-cut 8
```

The [cross-cone runbook](../docs/cross-cone-search.md) explains matched comparison,
source attribution, per-job limits, neutral states, register pressure, and actual
score accounting. Use a new output directory for each bounded run. The complete
candidate preserves the incumbent on ties or failed jobs.

## Pilot and baseline

```sh
solver=solver/target/release/santa-search
for operator in mixed construct cone cross; do
  "$solver" solve data/practice_puzzles.csv "private/runs/practice-$operator" \
    --workers 8 --work 8 --seed 0 --operator "$operator"
done
python solver/pilot.py data/practice_puzzles.csv private/runs/practice-*
"$solver" collect data/practice_puzzles.csv private/practice.csv private/runs/practice-*
"$solver" solve data/puzzles.csv private/runs/base --workers 8 --work 8 --seed 0
"$solver" collect data/puzzles.csv private/candidate.csv private/runs/base
cargo run --release -- validate-scored data/puzzles.csv private/candidate.csv
```

Resume a run with the same seed, work, shard, operator, family, and incumbent. Worker count can change. Every checkpoint contains the program and observed gains. The manifest identifies the inputs, incumbent bytes, and exact build sources. Use new run directories after a code change or for follow-ups. Split the requested wall time using the fractions from the pilot. Spend exploration time on a fresh seed with `--operator mixed` and cover each family. Keep the initial complete run in future collection commands.

Pilot rates are instructions per worker elapsed hour, not measured CPU hours. New trials explicitly mark the common unseeded constructor as `baseline`; only those trials are excluded from allocation statistics. Legacy checkpoints exclude only the first unseeded `construct` trial for the four common construction operators. Closure, joint, seeded-constructor, and `recipes` trials are counted from the first trial. Gains from different runs can overlap: use validated merged CSV lengths to measure the submission improvement.

Use the same validated incumbent, puzzle set, and compute budget when comparing operators. In particular, unseeded `recipes` includes its initial construction gain, while the common constructor is excluded for the four original construction operators; those unseeded rates are not a matched comparison of incremental improvement.

To execute adaptive follow-up jobs locally, pass a wall-time budget and the scored inputs to the pilot. The same worker limit applies to each time slice. Timed-out slices retain their completed checkpoints.

```sh
python solver/pilot.py data/practice_puzzles.csv private/runs/practice-v2-* \
  --solver "$solver" --scored data/puzzles.csv --seconds 3600 --run-root private/followups \
  --incumbent private/best.csv
```

The optional incumbent must cover the follow-up puzzle file, not the pilot file. It is passed to every scheduled job, including exploration. Follow-ups with either closure operator require it. Each deterministic closure job runs once against those fixed bytes; new seeds do not change closure's search. Other operators can restart within their allotted slice.

Compare the CSV and sample scores with the independent audit when preparing a submission.

```sh
python solver/audit.py data/puzzles.csv private/candidate.csv
```

The exact search is bounded to the available recipes of small cuts. Large cuts use a bounded beam. The allocator tests multiple valid topological orders and tries per-target recomputation if a combined order fails. Every program must pass exact replay.

## Kaggle CPU

Build the portable amd64 binary with the portable target, then smoke-test it locally.

```sh
rustup target add x86_64-unknown-linux-musl
cargo build --release --locked --manifest-path solver/Cargo.toml --target x86_64-unknown-linux-musl
solver/target/x86_64-unknown-linux-musl/release/santa-search
```

The smoke command prints usage and returns a nonzero status. Package the executable in a private, internet-disabled CPU notebook. The notebook attaches only official competition data.

```sh
worker=solver/target/x86_64-unknown-linux-musl/release/santa-search
python solver/pack_notebook.py private/kaggle-run OWNER/NOTEBOOK "$worker" \
  '{"seed":100,"shard":"0/100","work":4,"timeout_seconds":600}'
kaggle kernels push -p private/kaggle-run --timeout 900
kaggle kernels status OWNER/NOTEBOOK
kaggle kernels output OWNER/NOTEBOOK -p private/runs/NOTEBOOK
unzip -n private/runs/NOTEBOOK/run.zip -d private/runs/NOTEBOOK
```

Start with a small shard. Increase the work and shard coverage after the smoke run. The worker stops after at most ten hours and preserves completed checkpoints. Pass the downloaded `run` directories to `collect`.

Check placement against the live rank-49 cutoff and submit only after passing both local validators.

```sh
python solver/submit_top50.py data/puzzles.csv private/best.csv
python solver/submit_top50.py data/puzzles.csv private/best.csv --submit
```

The second command uploads only if the candidate strictly beats the 49th-place score. Confirm actual placement in Kaggle after scoring. Each submission message includes the verified score and exact CSV hash.

For a joint search, seed the run with a complete, locally generated portfolio. The solver validates the input and records its hash in the checkpoint manifest.

```sh
"$solver" solve data/puzzles.csv private/runs/joint \
  --operator joint --incumbent private/candidate.csv --workers 8 --work 12
```

Use `--operator joint-guided` to prioritize targets linked by a small difference or an exact small quotient. `joint` uses input order for its two alternatives.

## Coordinated rewrites and short recipes

Both new modes are opt-in. The default `mixed` search and the original `closure` pass remain available for comparison.

| Operator | Search performed | Bounds |
| --- | --- | --- |
| `closure` | Existing single replacements using incumbent values; each accepted graph emits a shorter program | `--work` strict rounds |
| `closure-pair` | Original closure, then simultaneous replacements of two consumers of a shared non-target value, with a final closure cleanup after a successful pair | At most 16 rounds per phase, 64 shared nodes, 16,384 anchor scans, 8 alternatives per consumer, and 256 pair evaluations across the paired phase |
| `recipes` | Mixed construction/cone/crossover search augmented with short fork recipes: up to two independent one-operation helpers and one final operation | 64 source anchors (including all starts), 2,048 retained helper values, 4 recipe alternatives per target expansion |

`closure-pair` requires `--incumbent`. It excludes replacement operands that depend on the shared value, prunes the entire graph, allocates registers, and replays every accepted program. `recipes` can introduce new helper values; it preserves existing recipes and shares a helper when both operands use it. Its bounded search does not enumerate every possible three-instruction program. Both modes keep the best valid incumbent and accept only a strictly shorter replacement.

Compare the three operators from the same immutable, complete best CSV, using fresh output paths:

```sh
sha256sum data/puzzles.csv private/best.csv
for operator in closure closure-pair recipes; do
  "$solver" solve data/puzzles.csv "private/runs/verified-$operator" \
    --operator "$operator" --incumbent private/best.csv --workers 8 --work 8 --seed 19
  "$solver" collect data/puzzles.csv "private/$operator.csv" "private/runs/verified-$operator"
  cargo run --release -- validate-scored data/puzzles.csv "private/$operator.csv"
  python solver/audit.py data/puzzles.csv "private/$operator.csv"
done
cargo run --release -- merge data/puzzles.csv private/best.csv private/closure.csv private/merged-closure.csv
cargo run --release -- merge data/puzzles.csv private/merged-closure.csv private/closure-pair.csv private/merged-pairs.csv
cargo run --release -- merge data/puzzles.csv private/merged-pairs.csv private/recipes.csv private/merged-recipes.csv
cargo run --release -- validate-scored data/puzzles.csv private/merged-recipes.csv
python solver/audit.py data/puzzles.csv private/merged-recipes.csv
```

Record elapsed time and worker count: equal `--work` values do not imply equal compute. Tune budgets on a development subset before evaluating a disjoint subset. For a baseline length `B_i` and valid candidate lengths `C_i`, count each puzzle's saving once as `B_i - min(B_i, C_i)`. Compare the paired result with the original closure result as well as the frozen baseline. A 500-instruction improvement is established only by the final validated score across all 1,000 scored IDs.

## Target-relation census

The census records exact target ratios, repeated differences, pair-derived GCD groups, and bounded multiplier residuals. With an incumbent, it independently replays every program and reports per-puzzle lengths and the gap above the distinct-missing-target lower bound. That gap is not an estimate of removable instructions. Input hashes and original family/design metadata are retained in the report.

```sh
python solver/target_relation_census.py --puzzles data/puzzles.csv \
  --incumbent private/best.csv --out private/target-census.json
python solver/target_relation_census.py --self-test
```

Use a `.csv` output suffix for one row per puzzle. Reports refuse to overwrite existing files. The tool uses only Python's standard library (Python 3.10 or newer).
