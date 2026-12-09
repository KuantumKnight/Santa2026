# Santa 2026 — The Elf Calculator

Rust-first research workspace for [Kaggle Santa 2026](https://www.kaggle.com/competitions/santa-2026).

Objective: minimize total instruction count over 1,000 puzzles, without producing a single invalid program.

## Setup

Install stable Rust via [rustup](https://rustup.rs/), accept the [competition rules](https://www.kaggle.com/competitions/santa-2026/rules), then download the official data locally using your Kaggle account.

```sh
git clone https://github.com/KuantumKnight/Santa2026.git
cd Santa2026
mkdir -p data results private experiments
# Place Kaggle's puzzles.csv, practice_puzzles.csv and sample_submission.csv in data/.
cargo test
cargo build --release
cargo run --release -- validate-scored data/puzzles.csv data/sample_submission.csv
```

Compare two complete valid candidate files without losing per-puzzle improvements:

```sh
cargo run --release -- merge data/puzzles.csv data/sample_submission.csv results/candidate.csv results/best.csv
cargo run --release -- validate-scored data/puzzles.csv results/best.csv
```

Merge refuses to overwrite an existing output file. For practice data use `validate` rather than `validate-scored`.

## Architecture

- `src/lib.rs`: exact calculator replay, strict submission loading, scoring and best-program merge.
- `src/main.rs`: CLI.
- `solver/`: independent Rust search, checkpoints, Kaggle CPU runner, and submission check.
- `docs/roadmap.md`: research priorities.
- `data/`, `results/`, `private/`, `experiments/`: ignored local files.

The validator uses 48 registers, positive bounded integers, exact division, read-before-write semantics, historical target coverage, and program size limits. Arithmetic intermediates use u128 so legal input values cannot overflow multiplication before checking the limit.

## Solver

The [solver runbook](solver/README.md) covers building the Rust search, collecting the shortest validated programs, and benchmarking against the live Kaggle leaderboard. It includes opt-in coordinated incumbent rewrites (`closure-pair`), bounded new-helper synthesis (`recipes`), and a target-relation census. The official sample and the generated candidates can be replayed with both the Rust validator and a separate Python interpreter.

The [resumable value-set search](docs/value-set-search.md) adds a checkpointed wrapper around goodpjw2008's credited Apache-2.0 `triwalk` engine. It validates local inputs and outputs, preserves the complete incumbent, and supports collecting completed work without launching the engine.

The [public portfolio importer](docs/public-portfolio.md) merges exactly replayed improvements from explicitly versioned public dataset ZIPs. It preserves the incumbent on ties, handles historical candidate rows, and records archive, member, and accepted-program hashes. Local archives can be used to reproduce an import without a download.

The [cross-cone search](docs/cross-cone-search.md) rebuilds exclusive dependency cones, reconsiders recipes across the whole program, and actively reuses valid equal-cost states. An optional bounded CPU depth-two index adds deeper repairs. The runner snapshots sources, records matched-budget measurements, and accepts gains only after register emission and independent replay.

Keep official inputs, generated submissions, and checkpoints in the ignored local directories.

See the [verified search results](docs/verified-search.md) for executed regression checks, synthetic measurements, and the limits of the current evidence.

References: [official data](https://www.kaggle.com/competitions/santa-2026/data), [evaluation](https://www.kaggle.com/competitions/santa-2026/overview/evaluation), [discussions](https://www.kaggle.com/competitions/santa-2026/discussion), [overview mirror](https://github.com/HamzaPecenek/Santa-2026---The-Elf-Calculator/blob/main/overview.txt).
