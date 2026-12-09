# Verified search additions — 9 December 2026

This change adds two opt-in search neighborhoods and fixes pilot accounting. The
starting revision was `d58e6afafe49dbc1af273ace49161c7418a4c4aa`. The implementation
was built and tested with Rust 1.100.1 (`20ddd0171`, 25 November 2026).

The official puzzle file and the user's current best submission were not present
in the checkout. No improvement on the competition score, including the requested
500-instruction reduction, has been established. The measurements below use
synthetic data to check specific mechanisms and the end-to-end CLI.

## Changes

- `closure-pair` runs the original strict closure, then jointly rewrites the two
  consumers of a non-target shared value. Neither individual rewrite needs to
  reduce the graph. The final graph must emit a valid, strictly shorter program.
  A successful paired phase receives a final strict cleanup.
- `recipes` augments the existing mixed search with bounded fork recipes. Each
  helper uses two original known values, and a final instruction combines known
  values and/or those independently constructed helpers. Shared helpers are
  stored once. Existing recipes are preserved.
- Checkpoints explicitly mark common unseeded constructor trials as baselines.
  Pilot accounting includes the first closure and joint trials, handles legacy
  checkpoints, and labels its rate as instructions per worker elapsed hour.
- Follow-ups carry the supplied incumbent into every job. Closure follow-ups
  require an incumbent and do not repeat a successful deterministic run with new
  seeds against unchanged input.
- `target_relation_census.py` records target relationships, input hashes, original
  metadata, and independently validated incumbent lengths. Its lower-bound gap
  is explicitly not a prediction of removable instructions.

The original `closure::improve` implementation is unchanged. Default `mixed`
search does not enable either new neighborhood. The new recipe source is part
of the build fingerprint used to protect checkpoint resumes.

## Focused regressions

| Case | Baseline | Observed result |
| --- | --- | --- |
| Starts `[3,4,5,7,9]`, targets `[15,21]`: shared `12=3*4`, then `15=12+3`, `21=12+9` | 3 instructions; original closure stays at 3 | `closure-pair`: 2 instructions using `15=3*5`, `21=3*7` |
| Same case with `12` also required as a target | 3 instructions | 3 instructions; historical target coverage is preserved |
| Starts `[9,24,47]`, target `657` | 4-instruction valid incumbent | `recipes`: 3 instructions, including the construction `9*9 + 24*24` |
| Starts `[23,61,66]`, target `3942` | 4-instruction valid incumbent | `recipes`: 3 instructions, including the construction `61*66 - (23+61)` |

The tests also cover repeated operands, exact division, value limits, overflowing
inverse products, descendant/cycle rejection, occupied initial registers,
existing dependency preservation, deterministic caps, and keeping an equally
short incumbent unchanged. Integration tests check emitted programs with an
independent interpreter and verify trial attribution.

## Frozen 100-puzzle synthetic check

The earlier research fixture contains 100 small puzzles selected for a
three-operation fork construction, generated with seed `20261209` and a value
limit of `1,000,000`. This is a deliberately selected mechanism test, not a
representative sample of the competition.

Its frozen 302-instruction baseline was the per-puzzle best of the previous
revision's `mixed` seeds 19 and 2026 and `joint-guided` seed 19, each at work 8,
followed by eight rounds of original closure. The new release binary was then
run with each operator below, always from that same frozen baseline, at work 8,
seed 19, and one worker.

| Operator | Final instructions | Saved | Improved puzzles | Regressions | Solve wall seconds | Sum of recorded trial seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original `closure` | 302 | 0 | 0 | 0 | 0.342273 | 0.001688 |
| `closure-pair` | 302 | 0 | 0 | 0 | 0.553841 | 0.012138 |
| `recipes` | 300 | 2 | 2 | 0 | 0.416751 | 0.020728 |

All three collected CSVs passed the Rust validator and the independent Python
audit for all 100 fixture IDs. The best-merged CSV also replayed at 300
instructions. Resuming the paired run with a different worker count preserved
every checkpoint byte. The baseline file was unchanged. Pilot parsing counted
all 1,000 recorded trials (100 per closure mode and 800 recipe trials).

The wall measurements include checkpoint creation and process overhead, while
the trial sums exclude those costs. They are single short runs on one machine;
equal work values are not equal compute budgets. These measurements establish
validity and the observed search capabilities, not a speed ranking or an
expected competition improvement.

SHA-256 identifiers for the immutable research inputs:

```text
puzzles:  3e5874f1d903bced521ec669bf96c46419b5c805db52520eeda280d0715bd5bf
baseline: 7d0a6575847e649fa489957e9214d2c12602631c40445ade0bab0c05284e0ad1
```

The synthetic fixture and raw experimental outputs remain outside the tracked
repository. The small arithmetic regressions above are committed as tests.

## Verification commands

```sh
cargo test --locked --all-targets
cargo clippy --locked --all-targets
cargo build --locked --release
cargo test --locked --all-targets --manifest-path solver/Cargo.toml
cargo clippy --locked --all-targets --manifest-path solver/Cargo.toml
cargo build --locked --release --manifest-path solver/Cargo.toml
python3 -m unittest discover -s solver -p 'test_*.py' -v
python3 solver/target_relation_census.py --self-test
```

Observed: 5 validator tests, 23 solver tests, and 19 Python tests passed. The
census self-test and both release builds passed. Clippy completed successfully;
the root validator has its existing `manual_is_multiple_of` style warning. The
solver Clippy check produced no warnings. CI now includes all Python tests and
the census self-test.

## Bounds and next measurement

The paired phase is limited to 64 eligible shared nodes, 16,384 anchor scans,
eight alternatives per consumer, and 256 pair evaluations across the invocation.
Each strict or paired phase uses at most `min(work,16)` rounds. Consequently,
`closure-pair` should not be assumed to dominate an original closure run with a
larger work budget. Replacements depending on either consumer's old descendant
graph are conservatively excluded.

Short-recipe expansion keeps at most 64 source anchors, including every start,
2,048 helper values, and four candidate extensions. It is not exhaustive
three-instruction synthesis and does not create a chain in which one new helper
depends on another new helper. Both modes use the existing final allocator and
exact replay gate.

The [runbook](../solver/README.md#coordinated-rewrites-and-short-recipes) contains
commands for the real incumbent comparison, per-puzzle best merge, and final
independent replay. Select parameters on a development subset and check a
disjoint subset with matched measured compute. Establish the 500-instruction
goal only by comparing the final fully validated 1,000-puzzle score with the
named original incumbent; overlapping trial gains cannot be added as if they
were independent score improvements.
