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
- `docs/roadmap.md`: implementation and research priorities.
- `data/`, `results/`, `private/`, `experiments/`: ignored local files.

The validator uses 48 registers, positive bounded integers, exact division, read-before-write semantics, historical target coverage, and program size limits. Arithmetic intermediates use u128 so legal input values cannot overflow multiplication before checking the limit.

## Status

Starter infrastructure only. No competitive solver or official dataset is included. The validator must be checked against the official sample before trusting competition submissions. No public datasets or competitor code have been imported. The repository is public; develop unpublished algorithms in a separate private repository, or in the ignored private directory. Gitignore is not a confidentiality guarantee; inspect staged changes.

References: [official data](https://www.kaggle.com/competitions/santa-2026/data), [evaluation](https://www.kaggle.com/competitions/santa-2026/overview/evaluation), [discussions](https://www.kaggle.com/competitions/santa-2026/discussion), [overview mirror](https://github.com/HamzaPecenek/Santa-2026---The-Elf-Calculator/blob/main/overview.txt).
