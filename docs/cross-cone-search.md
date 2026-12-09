# Cross-cone rebuilding with an optional depth-two index

This is a bounded CPU search for new arithmetic value sets. It replaces an
exclusive dependency cone, allows an equal-cost replacement, and then rebuilds
recipes across the whole program. A new helper can therefore remove work outside
the replaced cone. Valid equal-length states are reused during the search.

## Run a bounded search

Use Python 3.10 or newer and a C++20 `g++` compiler on Linux. Supply the complete
official puzzle file and a complete validated scored incumbent. The output
directory must be new.

```sh
python3 solver/crosscone_search.py data/puzzles.csv private/best.csv private/crosscone-a \
  --seconds 6 --workers 4 --seed 124424 --d2 0 --min-cut 3 --max-cut 8 \
  --ids scored_0012,scored_0020,scored_0259,scored_0796

python3 solver/crosscone_search.py data/puzzles.csv private/best.csv private/crosscone-b \
  --seconds 6 --workers 4 --seed 124424 --d2 1 --min-cut 3 --max-cut 8 \
  --ids scored_0012,scored_0020,scored_0259,scored_0796
```

Omit `--ids` to search all 1,000 puzzles. `--seconds` is the native wall-time
budget per puzzle, excluding compilation and Python validation. Both arms use
the same initial program, per-puzzle seed, cone selection policy, and total
time allowance. The D2 arm spends part of that allowance on the deeper index,
so it can examine fewer cones. Record completed coverage as well as savings.

The wrapper snapshots the native sources before building, records source and
binary hashes, bounds each process and its output, and independently replays
every returned program. A malformed result batch is rejected in full. An
individual failed job retains its incumbent. Inputs are checked for changes
before the final output is written.

## What the two arms search

Both arms include:

- Exact hot-helper Horner construction of `T = A * (B * C +/- r1) +/- r0`,
  including both subtraction orientations. The new helper `B` has at least two
  arithmetic relations in the surviving graph; `C` is an existing value or costs
  one instruction to build. All construction costs are counted.
- Bounded depth-one through depth-four synthesis with shared-helper guidance.
- Whole-program grounded recipe closure and target-only pruning after each
  proposed cone replacement.
- A pool of up to eight validated states with different computed values.
  Later trials select from this pool, so a globally neutral rewrite can lead
  to another rewrite.
- Register-aware emission, alternative recipe choices, multiple schedules,
  and bounded register rescue. A shorter graph is accepted as an improvement
  only after a complete shorter program is emitted and replayed.

With `--d2 1`, the engine additionally builds a bounded index of values costing
at most two new instructions from surviving anchors. It queries independently
built branches, an extra finishing operation, scaled signed residuals, and
bilinear signed residuals. Shared prerequisites are deduplicated before the
actual cost is checked. A nominal six-operation shape can therefore fit a
smaller budget when branches share work.

The D2 stage receives the surviving pool directly and the complete cone budget,
capped at six instructions. It runs only on cones of size at least five. The
generic stage's optional hot-helper prefix is not charged to this separate
repair. This integration was revised after the exploratory pilot exposed
low-budget D2 calls that could not accommodate the intended deeper shapes.

The CPU index has explicit value, recipe, operation, query and time limits.
Query families receive separate time slices. It is not the exhaustive CUDA
Bloom-filter implementation from the cited GPU notebook, and CPU measurements
do not predict T4 throughput.

## Outputs and interpretation

| Output | Meaning |
| --- | --- |
| `candidate.csv` | Complete validated submission; only strictly shorter rows replace the incumbent |
| `variants.csv` | Complete validated alternative at the same per-puzzle lengths as the candidate |
| `alternatives.jsonl` | All retained, replayed value-distinct alternatives returned by successful jobs |
| `checkpoints/` | Per-job input identity, status, outputs and measurements |
| `jobs/` | Native input and bounded stdout/stderr for each job |
| `build/source/` | Exact native source snapshot used to compile this run |
| `manifest.json` | Input, source, binary and search configuration identities |
| `summary.json` | Actual merged score, savings, errors and aggregated search counters |

Use fresh directories after changing sources or settings. This wrapper is a
single bounded run; it does not automatically resume an existing directory.
Completed per-job checkpoints preserve the work if a search is interrupted.

Counter totals for indexed values, recipes and probes sum work across calls;
they are not counts of distinct useful programs. Equal-length states, shorter
graphs that do not yield shorter register programs, and historical controls
contribute zero new competition savings. Scheduling budget exhaustion is tracked
separately from actual attempted allocation failures.

Validate the full candidate before submission:

```sh
target/release/santa2026 validate-scored data/puzzles.csv private/crosscone-b/candidate.csv
python3 solver/audit.py data/puzzles.csv private/crosscone-b/candidate.csv
```

Merge separate runs per puzzle before adding up savings. Overlapping wins count
once. The runner does not upload or submit anything.

## Evidence and controls

On the confirmed 124,924 baseline, the independently replayed coverage census
found 214 programs at the 48-register peak, including 108 of the 131 programs
with at least 200 instructions. It found 945 exclusive target cones of size six
or more across 236 puzzles, and only three cones of size eight or more.

The unmodified published Cross-Cone generator completed all 1,000 puzzles and
all 945 eligible cones with zero savings on this baseline, zero errors and zero
timeouts. It did reproduce the historical `scored_0799` 218-to-217 improvement;
the current row is already 216. That historical recovery validates the
mechanism and does not improve the current submission.

Native controls cover a locally neutral replacement that removes an unrelated
helper, an active walk through several neutral value sets, exact divisions and
bounds, grounded-cycle rejection, duplicate operands, shared prerequisite
counting, deeper repair families, and register-pressure rejection. The new
generator also recovers the historical 218-to-217 mechanism without loading
the known answer. Control gains are excluded from scored savings.

The revised 32-puzzle exploratory comparison used six wall seconds per puzzle
per arm, four workers, seed 124424 and cone sizes 3–8. Both arms started from the
same confirmed 124,924 submission and preserved the independently known 124,919
submission when collecting results.

| Revised pilot measurement | Common cross-cone search | Common search plus D2 |
| --- | ---: | ---: |
| Completed puzzles | 32 | 32 |
| Search trials | 2,710 | 2,220 |
| Valid neutral program returns | 15 | 14 |
| Active-state switches | 443 | 380 |
| D2 query probes | 0 | 42,162,115 |
| Additional instructions saved | 0 | 0 |

There were no job errors. The D2 stage used 116 five-instruction budgets and 47
six-instruction budgets and returned no repair proposal in this pilot. These
measurements do not demonstrate a benefit from the bounded CPU index. A
separate evaluation cohort was selected before tuning; final per-run reports
remain the authority for its measured results.

The source and method attributions are recorded in
[the native search notice](../solver/native/NOTICE.md). These bounded searches
make no global optimality claim and do not establish that a requested
500-instruction reduction is attainable.
