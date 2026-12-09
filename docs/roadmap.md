# Research roadmap

## P0 — correctness
- Confirm official rules and replay the official sample submission.
- Generate and commit Cargo.lock after the first dependency resolution.
- Add differential tests against a separate reference interpreter and malformed CSV/JSON tests.
- Keep a known-valid incumbent; accept only validated strict per-puzzle improvements.

## P1 — baseline and profiling
- Summarize target counts, limits, score distribution and practice puzzle families.
- Start with the supplied valid sample; measure steps, time and improvements per puzzle.
- Implement a deterministic baseline and a solver interface in private code.
- Profile candidate generation before optimizing hot loops.

## P2 — search
- Explore multi-target addition/subtraction chains, factorization, shared constants, and multiplicative decompositions.
- Compare beam search, bounded exact search for small instances, and local rewrites.
- Separate arithmetic value DAG generation from 48-register allocation; independently replay emitted programs.
- Use deterministic per-puzzle seeds and parallel independent tasks (e.g. Rayon).
- Track run configuration, git revision, CPU time, and score per puzzle locally.

## P3 — improvement
- Use time-budgeted multi-start search, bottleneck prioritization, and incumbent checkpointing.
- Benchmark with the same practice split and compute budget; report improvement per worker elapsed hour and label separately measured CPU time.
- Preserve valid results on interruption and validate full scored IDs before submission.

Never commit private data, programs, credentials or proprietary solver code to this public repository.
