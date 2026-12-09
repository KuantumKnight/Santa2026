# Import an explicitly versioned public program portfolio

`solver/public_portfolio.py` merges strictly shorter, exactly replayed programs
from selected public ZIP archives into a complete incumbent submission. It makes
the public import reproducible by recording the requested dataset version, ZIP
bytes, CSV member hashes, and the source row of every accepted improvement.

An unversioned Kaggle download can return stale or changing data. This command
requires a positive numeric version on every source. A versioned URL still does
not prove which upstream version the server returned: provenance explicitly
records `upstream_version_independently_verified: false`. The archive SHA-256
identifies the bytes actually inspected. For local archives, the source identity
is the label supplied by the caller.

## Run

Run from the repository root with the official puzzles and a valid incumbent
containing exactly `scored_0001` through `scored_1000`:

```bash
python solver/public_portfolio.py puzzles.csv incumbent.csv results/public-v822 \
  --source goodpjw2008/santa-2026-dag-lns-programs@822
```

This performs a public HTTP GET to:

```text
https://www.kaggle.com/api/v1/datasets/download/goodpjw2008/santa-2026-dag-lns-programs?datasetVersionNumber=822
```

To reproduce from an already downloaded ZIP without network access:

```bash
python solver/public_portfolio.py puzzles.csv incumbent.csv results/local-v822 \
  --archive goodpjw2008/santa-2026-dag-lns-programs@822 downloads/programs-v822.zip
```

Repeat `--source` or `--archive IDENTITY ZIP` to merge several archives. There is
no default source and no implicit `latest` version. Downloaded sources are
processed first, in their listed order, followed by local archives in their
listed order. ZIP members and CSV rows retain archive order. The first accepted
program at a given best length is retained if later candidates tie it.

The output directory must not exist, even if it is empty. Use a new directory
for each import. The importer does not resume interrupted imports; retained
archives can be supplied to a fresh run with `--archive`.

`--timeout SECONDS` sets the network socket timeout, default 30 seconds. It is
not a global deadline for the whole import. The importer uses the Python
standard library and the repository's existing validation functions; it does
not compile or launch a search engine.

## Exact merge rules

The puzzles and incumbent must contain the exact 1,000 scored IDs with no
duplicates or missing rows. Every incumbent program is replayed before archive
processing. Input hashes are captured before validation and checked again
before publication; changed inputs abort the run.

Each regular, safe `.csv` member with `id` and `program` columns is considered.
Additional columns are allowed. Partial source files are allowed, and repeated
IDs in historical CSVs are evaluated independently, row by row. CSVs without
the required columns and rows with unknown IDs cannot change the incumbent.

A source program must be a JSON list and have fewer instructions than the
current best for its puzzle before exact replay is attempted. Replay checks
every instruction, including instructions after the final target is reached:
legal operators and register indices, defined operands, positive bounded
integer results, exact division, and all required target values. A valid
shorter program replaces the current best. Invalid programs and equal or longer
programs leave it unchanged. Equal or longer source programs are not replayed
and are not certified by this import.

Before publishing `candidate.csv`, the complete merged CSV passes
`solver/audit.py`. Its total and every puzzle's length must be no worse than the
supplied incumbent. The importer reuses only `load_inputs` and `replay` from
`value_set_search.py`, alongside the independent audit; no search settings or
checkpoints are involved.

Archive code is never executed. Members are never extracted. Absolute paths,
parent traversal, backslashes, control characters, and symbolic-link members
are skipped. Encrypted members are skipped. The command only downloads or reads
public archive data; it has no upload or Kaggle submission operation.

## Outputs and failures

| Output | Contents |
| --- | --- |
| `candidate.csv` | Complete validated submission, IDs sorted, compact JSON programs. |
| `comparison.csv` | All 1,000 IDs with before/after counts; accepted source identity, ZIP/member hashes, member index, and one-based data-row number. |
| `provenance.json` | Input and validation-source hashes, requested versions and URLs, archive hashes, member scan statistics, and rejection samples. |
| `summary.json` | Actual merged score and savings, error counts, limits, and SHA-256 hashes of the three outputs above. |
| `archives/` | Exact bounded ZIP bytes read by the run, numbered in processing order. |

Outputs are written using temporary files and atomic renames. `summary.json` is
written last and is the completion marker; a directory without it is incomplete.
The run directory includes an ignore file to keep inputs and imported programs
out of source commits.

A failed download, corrupt archive, or malformed CSV member is recorded and
processing continues with the validated incumbent and any other accepted
improvements. A fully audited fallback is still published, and the CLI exits
with status 1 if any source or member failed. Invalid individual program rows
are counted and rejected without making the whole import fail. Unsupported,
unsafe, encrypted, or over-limit members have explicit skipped statuses in
provenance. An empty archive can therefore complete with zero savings.

Invalid inputs, changed input files, an existing run directory, or a failed final
audit abort publication. No candidate is published before complete validation.
The presence of a complete fallback is distinct from discovering an improvement;
check `saved` and the scan/error counts in `summary.json`.

## Resource bounds

| Limit | Bound |
| --- | ---: |
| Sources per run | 32 |
| Compressed archive bytes | 64 MiB per archive |
| ZIP members | 10,000 per archive |
| Expanded CSV member bytes | 32 MiB per member |
| Total expanded CSV bytes inspected | 256 MiB per archive |
| Data rows | 200,000 per CSV member |
| Program cell | 131,072 bytes |
| Program instructions | 4,096, also checked by replay |

Archives are copied or downloaded with a streaming byte cap. CSV members are
read under the separate expanded-size caps. Oversized archives fail that source;
over-limit members are skipped with their reason recorded. These bounds can
exclude candidates in unusually large portfolios and are not a claim of an
exhaustive search across all public data.

## Measured reproduction

On 9 December 2026, the supplied 124,924-instruction incumbent was merged with
the local ZIP labelled
[`goodpjw2008/santa-2026-dag-lns-programs@822`](https://www.kaggle.com/datasets/goodpjw2008/santa-2026-dag-lns-programs).
The importer inspected four program CSVs and 4,000 data rows with no source or
member errors. It reproduced these changes:

| Puzzle | Before | After | Saved |
| --- | ---: | ---: | ---: |
| `scored_0158` | 138 | 136 | 2 |
| `scored_0168` | 255 | 254 | 1 |
| `scored_0482` | 170 | 169 | 1 |
| **Complete 1,000-puzzle submission** | **124,924** | **124,920** | **4** |

The resulting complete CSV passed both the Rust `validate-scored` command and
the independent Python audit. The precise reproduction identities are:

```text
Archive bytes: 2314347
Archive SHA-256:
6fe6d387407d02aff694fea0eba6602738a63872c86b7227913c7f46ccc7d622
Incumbent SHA-256:
080a895800500c34b49dfa20d682d0c2c5ca4cb4ee95af28b10cb96acc2a6070
Candidate SHA-256:
f8bb2d7016c93b37c92d5181c457a93fddd8788e925b5cb5f82014c320e7cb8c
```

This is a measured four-instruction import from that incumbent and those exact
archive bytes. Savings depend on the incumbent and selected archives. This
importer does not establish that a further 500-instruction improvement exists.

## Verification

The unit tests use local ZIPs and a mocked HTTP response. They require no public
network access and cover valid improvements, invalid shorter programs, repeated
historical IDs, incumbent ties, exact scored IDs, unsafe member names, corrupt
archives, size caps, existing output preservation, and input changes during
acquisition.

```bash
python -m unittest discover -s solver -p test_public_portfolio.py -v
python solver/audit.py puzzles.csv results/public-v822/candidate.csv
target/release/santa2026 validate-scored puzzles.csv results/public-v822/candidate.csv
```
