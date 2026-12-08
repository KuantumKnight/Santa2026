# Independent Santa search

Run commands from the workspace root. Keep competition inputs, checkpoints, and generated CSVs in the ignored local directories.

```sh
kaggle competitions download -c santa-2026 -p data
unzip -n data/santa-2026.zip -d data
cargo run --release -- validate-scored data/puzzles.csv data/sample_submission.csv
cargo test --manifest-path solver/Cargo.toml
cargo build --release --locked --manifest-path solver/Cargo.toml
```

Use the official sample to verify the validator. Every solver candidate is generated from the starting values in its puzzle.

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

Resume a run with the same seed, work, shard, operator, and family. Worker count can change. Every checkpoint contains the program and observed gains. The manifest identifies the inputs and exact build sources. Use new run directories for follow-ups. Split the requested CPU time using the fractions from the pilot. Spend exploration time on a fresh seed with `--operator mixed` and cover each family. Keep the initial complete run in future collection commands.

To execute adaptive follow-up jobs locally, pass a wall-time budget and the scored inputs to the pilot. The same worker limit applies to each time slice. Timed-out slices retain their completed checkpoints.

```sh
python solver/pilot.py data/practice_puzzles.csv private/runs/practice-v2-* \
  --solver "$solver" --scored data/puzzles.csv --seconds 3600 --run-root private/followups
```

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
