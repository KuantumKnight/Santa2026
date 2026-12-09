#!/usr/bin/env python3
"""Measure Santa arithmetic structure; never estimate achievable score savings.

Usage:
    python target_relation_census.py --puzzles data/puzzles.csv \
        --incumbent private/best.csv --out private/census.json

The report uses distinct target values for relations and the lower bound. The
target-count bin uses the original target-list length, matching the repository's
small (0..11), medium (12..23), large (24+) bins. Original CSV metadata, including
family and design_tier when supplied, is retained separately.

Definitions:
* Exact ratio: hi = ratio * lo for distinct targets lo < hi, ratio >= 2.
* Repeated difference: hi - lo = d > 0 occurs for at least two distinct pairs.
* GCD groups: g = gcd(lo, hi) > 1; members are all targets divisible by g.
  These are pair-discovered groups, not exhaustive factorizations.
* Multiplier residual: target = k * anchor + signed_residual, target != anchor,
  2 <= k <= --max-multiplier, 0 < abs(residual) <= value_limit, and
  k * anchor <= value_limit. Group by abs(residual), preserving signs in examples.
  --max-residual optionally adds a magnitude cap; the default adds none.
* Lower bound: L = |set(targets) - set(starting_values)|. Each new distinct target
  requires at least one instruction output. This is a valid but generally loose
  lower bound, independent of multiplication or division.
* Incumbent excess: replayed_instruction_count - L. It is headroom above that
  loose bound, NOT a claim that this many instructions can be removed.

All arithmetic uses Python integers. An optional incumbent is fully replayed:
48 registers, read-before-write, historical target coverage, positive bounded
values, exact division, <=4096 steps, and <=131072 UTF-8 bytes per program cell.
No external packages or network access are used. Outputs are created exclusively;
an existing output is never replaced. Relation work is O(n^2 * max_multiplier)
per puzzle for n distinct targets. Use --self-test for synthetic checks.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import itertools
import json
import math
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


VERSION = "1.0"
REGISTERS = 48
MAX_VALUE = 10**18
MAX_STEPS = 4096
MAX_CELL_BYTES = 131072
WARNING = (
    "Relation occurrence is not achievable gain. Incumbent excess is the gap "
    "above a loose lower bound, not a predicted instruction saving."
)
FORMULAS = {
    "exact_ratio": "hi = ratio * lo; distinct targets lo < hi; ratio >= 2",
    "repeated_difference": "hi - lo = d > 0 for at least two distinct target pairs",
    "gcd_groups": "pair-discovered gcd(lo, hi) > 1; members are targets divisible by gcd",
    "residual": (
        "target = k * anchor + signed_residual; target != anchor; 2 <= k <= M; "
        "0 < abs(residual) <= value_limit; k * anchor <= value_limit; "
        "optional max_residual magnitude cap"
    ),
    "lower_bound": "L = len(set(targets) - set(starting_values))",
    "incumbent_excess": "validated program length - L; not achievable savings",
    "helper_access": (
        "starting / one_instruction / not_in_one_instruction_frontier; "
        "relative to original starts, ignoring register scheduling"
    ),
}


@dataclass(frozen=True)
class Puzzle:
    id: str
    starting_values: tuple[int, ...]
    targets: tuple[int, ...]
    value_limit: int
    metadata: dict[str, str]


def decode_json(raw: str, label: str) -> Any:
    def reject_constant(token: str) -> None:
        raise ValueError(f"{label}: non-JSON numeric constant {token}")

    try:
        return json.loads(raw, parse_constant=reject_constant)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError(f"{label}: invalid JSON") from exc


def natural_field(raw: str, label: str) -> int:
    if not raw or not raw.isascii() or not raw.isdecimal():
        raise ValueError(f"{label}: expected a nonnegative decimal integer")
    return int(raw)


def rows_from_bytes(data: bytes, label: str) -> tuple[list[str], list[dict[str, str]]]:
    # Read and hash the same immutable byte snapshot so the metadata identifies
    # exactly the input that was validated, even if another process edits a file.
    try:
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
        fields = reader.fieldnames
        if not fields or any(not name for name in fields) or len(set(fields)) != len(fields):
            raise ValueError(f"{label}: missing, empty, or duplicate CSV column names")
        rows = []
        for row_number, row in enumerate(reader, 2):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{label}: row {row_number}: inconsistent column count")
            rows.append(row)
        return fields, rows
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError(f"{label}: invalid UTF-8 CSV: {exc}") from exc


def parse_puzzles(data: bytes) -> list[Puzzle]:
    fields, rows = rows_from_bytes(data, "puzzles")
    required = {"id", "starting_values", "targets", "value_limit", "registers"}
    if not required.issubset(fields):
        raise ValueError(f"puzzles: missing columns {sorted(required - set(fields))}")
    puzzles: list[Puzzle] = []
    seen: set[str] = set()
    for row in rows:
        puzzle_id = row["id"]
        if not puzzle_id or puzzle_id in seen:
            raise ValueError(f"puzzles: empty or duplicate ID {puzzle_id!r}")
        seen.add(puzzle_id)
        limit = natural_field(row["value_limit"], f"{puzzle_id}: value_limit")
        registers = natural_field(row["registers"], f"{puzzle_id}: registers")
        if not 1 <= limit <= MAX_VALUE or registers != REGISTERS:
            raise ValueError(f"{puzzle_id}: require 1 <= value_limit <= 10^18 and registers = 48")
        starting = decode_json(row["starting_values"], f"{puzzle_id}: starting_values")
        targets = decode_json(row["targets"], f"{puzzle_id}: targets")
        if not isinstance(starting, list) or not 1 <= len(starting) <= REGISTERS:
            raise ValueError(f"{puzzle_id}: require 1..48 starting values")
        if not isinstance(targets, list):
            raise ValueError(f"{puzzle_id}: targets must be a JSON array")
        if any(type(value) is not int or not 1 <= value <= limit for value in starting + targets):
            raise ValueError(f"{puzzle_id}: all values must be positive integers within value_limit")
        puzzles.append(Puzzle(
            puzzle_id, tuple(starting), tuple(targets), limit,
            {key: row[key] for key in fields if key not in required},
        ))
    if not puzzles:
        raise ValueError("puzzles: empty puzzle file")
    return puzzles


def replay(puzzle: Puzzle, program: Any) -> int:
    if not isinstance(program, list) or len(program) > MAX_STEPS:
        raise ValueError(f"{puzzle.id}: program must be an array with at most 4096 instructions")
    registers: list[int | None] = list(puzzle.starting_values) + [None] * (
        REGISTERS - len(puzzle.starting_values)
    )
    missing = set(puzzle.targets) - set(puzzle.starting_values)
    for number, instruction in enumerate(program, 1):
        label = f"{puzzle.id}: instruction {number}"
        if not isinstance(instruction, list) or len(instruction) != 4:
            raise ValueError(f"{label}: expected [operator, left, right, destination]")
        operator, left, right, destination = instruction
        if type(operator) is not str or operator not in ("+", "-", "*", "/"):
            raise ValueError(f"{label}: illegal operator")
        if any(type(index) is not int or not 0 <= index < REGISTERS for index in (left, right, destination)):
            raise ValueError(f"{label}: illegal register")
        a, b = registers[left], registers[right]
        if a is None or b is None:
            raise ValueError(f"{label}: undefined operand")
        if operator == "+":
            value = a + b
        elif operator == "-":
            value = a - b
        elif operator == "*":
            value = a * b
        else:
            if a % b:
                raise ValueError(f"{label}: division must be exact")
            value = a // b
        if not 1 <= value <= puzzle.value_limit:
            raise ValueError(f"{label}: result outside value_limit")
        registers[destination] = value
        missing.discard(value)
    if missing:
        raise ValueError(f"{puzzle.id}: {len(missing)} targets were never produced")
    return len(program)


def parse_incumbent(data: bytes, puzzles: list[Puzzle]) -> dict[str, int]:
    fields, rows = rows_from_bytes(data, "incumbent")
    if fields != ["id", "program"]:
        raise ValueError("incumbent: expected exactly CSV header id,program")
    by_id = {puzzle.id: puzzle for puzzle in puzzles}
    lengths: dict[str, int] = {}
    for row in rows:
        puzzle_id = row["id"]
        if not puzzle_id or puzzle_id not in by_id or puzzle_id in lengths:
            raise ValueError(f"incumbent: unknown, empty, or duplicate ID {puzzle_id!r}")
        raw = row["program"]
        if len(raw.encode("utf-8")) > MAX_CELL_BYTES:
            raise ValueError(f"{puzzle_id}: program cell exceeds 131072 UTF-8 bytes")
        lengths[puzzle_id] = replay(by_id[puzzle_id], decode_json(raw, f"{puzzle_id}: program"))
    if set(lengths) != set(by_id):
        missing = sorted(set(by_id) - set(lengths))
        raise ValueError(f"incumbent: missing {len(missing)} puzzle IDs; first: {missing[:5]}")
    return lengths


def one_step_values(puzzle: Puzzle) -> set[int]:
    result: set[int] = set()
    for a, b in itertools.combinations_with_replacement(set(puzzle.starting_values), 2):
        candidates = [a + b, a - b, b - a, a * b]
        if a % b == 0:
            candidates.append(a // b)
        if b % a == 0:
            candidates.append(b // a)
        result.update(value for value in candidates if 1 <= value <= puzzle.value_limit)
    return result - set(puzzle.starting_values)


def add_relation(groups: dict[int, dict[str, Any]], key: int, example: dict[str, int], top: int) -> None:
    group = groups.setdefault(key, {"occurrences": 0, "examples": []})
    group["occurrences"] += 1
    if len(group["examples"]) < top:
        group["examples"].append(example)


def census(puzzle: Puzzle, length: int | None, max_multiplier: int, max_residual: int | None, top: int) -> dict[str, Any]:
    targets = sorted(set(puzzle.targets))
    starts = set(puzzle.starting_values)
    frontier = one_step_values(puzzle)

    def access(value: int) -> str:
        return "starting" if value in starts else (
            "one_instruction" if value in frontier else "not_in_one_instruction_frontier"
        )

    differences: dict[int, dict[str, Any]] = {}
    ratios: dict[int, dict[str, Any]] = {}
    gcds: dict[int, dict[str, Any]] = {}
    residuals: dict[int, dict[str, Any]] = {}
    for lo, hi in itertools.combinations(targets, 2):
        example = {"lo": lo, "hi": hi}
        add_relation(differences, hi - lo, example, top)
        if hi % lo == 0:
            add_relation(ratios, hi // lo, example, top)
        g = math.gcd(lo, hi)
        if g > 1:
            add_relation(gcds, g, example, top)
    skipped_products = 0
    for anchor in targets:
        for multiplier in range(2, max_multiplier + 1):
            product = multiplier * anchor
            if product > puzzle.value_limit:
                skipped_products += len(targets) - 1
                continue
            for target in targets:
                if target == anchor:
                    continue
                residual = target - product
                magnitude = abs(residual)
                if magnitude == 0 or (max_residual is not None and magnitude > max_residual):
                    continue
                add_relation(residuals, magnitude, {
                    "target": target, "anchor": anchor, "multiplier": multiplier,
                    "signed_residual": residual,
                }, top)

    def top_groups(groups: dict[int, dict[str, Any]], field: str, repeated: bool = False) -> list[dict[str, Any]]:
        selected = ((key, value) for key, value in groups.items() if not repeated or value["occurrences"] >= 2)
        ordered = sorted(selected, key=lambda item: (-item[1]["occurrences"], item[0]))[:top]
        return [{field: key, "helper_access": access(key), **value} for key, value in ordered]

    repeated_differences = [value for value in differences.values() if value["occurrences"] >= 2]
    repeated_residuals = [value for value in residuals.values() if value["occurrences"] >= 2]
    top_gcds = top_groups(gcds, "gcd")
    for group in top_gcds:
        members = [target for target in targets if target % group["gcd"] == 0]
        group["member_count"] = len(members)
        group["member_examples"] = members[:top]
    lower_bound = len(set(targets) - starts)
    raw_count = len(puzzle.targets)
    return {
        "id": puzzle.id,
        "source_metadata": puzzle.metadata,
        "target_count_bin": "small" if raw_count <= 11 else "medium" if raw_count <= 23 else "large",
        "raw_target_count": raw_count,
        "distinct_target_count": len(targets),
        "starting_value_count": len(puzzle.starting_values),
        "distinct_starting_value_count": len(starts),
        "value_limit": puzzle.value_limit,
        "missing_target_lower_bound": lower_bound,
        "incumbent_instructions": length,
        "incumbent_excess_over_lower_bound": None if length is None else length - lower_bound,
        "one_instruction_target_count_from_starts": len(set(targets) & frontier),
        "exact_ratio_pair_count": sum(group["occurrences"] for group in ratios.values()),
        "distinct_exact_ratio_count": len(ratios),
        "top_exact_ratios": top_groups(ratios, "ratio"),
        "repeated_difference_group_count": len(repeated_differences),
        "pairs_in_repeated_difference_groups": sum(group["occurrences"] for group in repeated_differences),
        "top_repeated_differences": top_groups(differences, "difference", repeated=True),
        "nontrivial_gcd_pair_count": sum(group["occurrences"] for group in gcds.values()),
        "pair_discovered_gcd_group_count": len(gcds),
        "top_gcd_groups": top_gcds,
        "admissible_nonzero_multiplier_residual_count": sum(group["occurrences"] for group in residuals.values()),
        "distinct_residual_magnitude_count": len(residuals),
        "repeated_residual_group_count": len(repeated_residuals),
        "top_multiplier_residuals": top_groups(residuals, "magnitude"),
        "multiplier_relations_skipped_for_product_limit": skipped_products,
    }


def make_report(puzzles_path: Path, incumbent_path: Path | None, max_multiplier: int = 8, max_residual: int | None = None, top: int = 5) -> dict[str, Any]:
    if not 2 <= max_multiplier <= 64 or not 1 <= top <= 100:
        raise ValueError("require max_multiplier in 2..64 and top in 1..100")
    if max_residual is not None and not 1 <= max_residual <= MAX_VALUE:
        raise ValueError("max_residual must be in 1..10^18")
    # A valid program cell can occupy exactly MAX_CELL_BYTES characters; account
    # for larger malformed cells too, so the explicit UTF-8 byte check handles it.
    csv.field_size_limit(max(csv.field_size_limit(), MAX_CELL_BYTES * 8))
    puzzle_bytes = puzzles_path.read_bytes()
    puzzles = parse_puzzles(puzzle_bytes)
    incumbent_bytes = incumbent_path.read_bytes() if incumbent_path is not None else None
    lengths = parse_incumbent(incumbent_bytes, puzzles) if incumbent_bytes is not None else None
    rows = [census(puzzle, None if lengths is None else lengths[puzzle.id], max_multiplier, max_residual, top) for puzzle in puzzles]
    lower_bound = sum(row["missing_target_lower_bound"] for row in rows)
    total = sum(lengths.values()) if lengths is not None else None
    return {
        "schema_version": VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "warning": WARNING,
        "inputs": {
            "puzzles": {"path": str(puzzles_path), "sha256": hashlib.sha256(puzzle_bytes).hexdigest()},
            "incumbent": None if incumbent_bytes is None else {
                "path": str(incumbent_path), "sha256": hashlib.sha256(incumbent_bytes).hexdigest(),
            },
        },
        "parameters": {"max_multiplier": max_multiplier, "max_residual": max_residual, "top": top},
        "formulas": FORMULAS,
        "summary": {
            "puzzle_count": len(puzzles),
            "incumbent_validated": lengths is not None,
            "incumbent_instruction_total": total,
            "missing_target_lower_bound_total": lower_bound,
            "incumbent_excess_over_lower_bound_total": None if total is None else total - lower_bound,
            "puzzles_with_repeated_differences": sum(bool(row["repeated_difference_group_count"]) for row in rows),
            "puzzles_with_exact_target_ratios": sum(bool(row["exact_ratio_pair_count"]) for row in rows),
            "puzzles_with_nontrivial_pair_gcd": sum(bool(row["nontrivial_gcd_pair_count"]) for row in rows),
            "puzzles_with_repeated_residual_magnitudes": sum(bool(row["repeated_residual_group_count"]) for row in rows),
        },
        "puzzles": rows,
    }


def write_report(report: dict[str, Any], output: Path) -> None:
    suffix = output.suffix.lower()
    if suffix not in (".json", ".csv"):
        raise ValueError("--out must end with .json or .csv")
    if suffix == ".json":
        content = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    else:
        # CSV keeps one row per puzzle. Repeated provenance fields make an
        # extracted subset independently attributable without a sidecar file.
        provenance = {
            "schema_version": report["schema_version"],
            "generated_at_utc": report["generated_at_utc"],
            "puzzles_sha256": report["inputs"]["puzzles"]["sha256"],
            "incumbent_sha256": (report["inputs"]["incumbent"] or {}).get("sha256", ""),
            **report["parameters"],
            "interpretation_warning": report["warning"],
        }
        csv_rows = []
        for row in report["puzzles"]:
            flattened = {
                "id": row["id"],
                "source_family": row["source_metadata"].get("family", ""),
                "source_design_tier": row["source_metadata"].get("design_tier", ""),
                **row,
                **provenance,
            }
            csv_rows.append({key: json.dumps(value, ensure_ascii=False, separators=(",", ":")) if isinstance(value, (dict, list)) else value for key, value in flattened.items()})
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=list(csv_rows[0]))
        writer.writeheader()
        writer.writerows(csv_rows)
        content = stream.getvalue()
    # Open with x only after all validation and report generation have succeeded.
    with output.open("x", encoding="utf-8", newline="") as destination:
        destination.write(content)


def self_test() -> None:
    def reject(function: Any, *args: Any) -> None:
        try:
            function(*args)
        except ValueError:
            return
        raise AssertionError("invalid input was accepted")

    def csv_bytes(fields: list[str], rows: list[dict[str, Any]]) -> bytes:
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fields)
        writer.writeheader()
        writer.writerows(rows)
        return stream.getvalue().encode()

    fields = ["id", "starting_values", "targets", "value_limit", "registers", "family", "design_tier"]
    toy = {"id": "synthetic", "starting_values": "[3]", "targets": "[3,6,9,12]", "value_limit": "100", "registers": "48", "family": "synthetic_arithmetic_progression", "design_tier": "self_test"}
    puzzle_data = csv_bytes(fields, [toy])
    puzzles = parse_puzzles(puzzle_data)
    valid_program = [["+", 0, 0, 1], ["+", 1, 0, 2], ["+", 2, 0, 0]]
    assert replay(puzzles[0], valid_program) == 3
    row = census(puzzles[0], 3, 3, None, 5)
    assert row["missing_target_lower_bound"] == 3
    assert row["incumbent_excess_over_lower_bound"] == 0
    assert row["exact_ratio_pair_count"] == 4
    assert row["repeated_difference_group_count"] == 2
    assert row["top_repeated_differences"][0]["difference"] == 3
    assert row["top_repeated_differences"][0]["occurrences"] == 3
    assert row["source_metadata"]["family"] == "synthetic_arithmetic_progression"
    assert row["target_count_bin"] == "small"
    assert all(group["magnitude"] > 0 for group in row["top_multiplier_residuals"])
    reject(parse_puzzles, csv_bytes(fields, [toy, toy]))
    reject(parse_puzzles, csv_bytes(fields, [{**toy, "starting_values": "[true]"}]))
    reject(parse_puzzles, csv_bytes(fields, [{**toy, "targets": "[0]"}]))
    reject(parse_puzzles, csv_bytes(fields, [{**toy, "targets": "[101]"}]))
    reject(parse_puzzles, csv_bytes(fields, [{**toy, "value_limit": str(MAX_VALUE + 1)}]))
    reject(parse_puzzles, csv_bytes(fields, [{**toy, "registers": "47"}]))
    reject(replay, puzzles[0], [["+", 0, True, 1]])
    reject(replay, puzzles[0], [["+", 0, 47, 1]])
    reject(replay, puzzles[0], [["-", 0, 0, 1]])
    reject(replay, puzzles[0], valid_program + [["?", 0, 0, 1]])
    reject(replay, puzzles[0], [["+", 0, 0, 1], ["/", 0, 1, 2]])
    reject(replay, puzzles[0], [])
    reject(replay, puzzles[0], [["/", 0, 0, 1]] * (MAX_STEPS + 1))
    historical = Puzzle("historical", (3,), (3, 6, 36), 100, {})
    assert replay(historical, [["+", 0, 0, 0], ["*", 0, 0, 0]]) == 2
    big = Puzzle("big", (MAX_VALUE,), (MAX_VALUE,), MAX_VALUE, {})
    reject(replay, big, [["*", 0, 0, 0]])
    baseline = csv_bytes(["id", "program"], [{"id": "synthetic", "program": json.dumps(valid_program)}])
    assert parse_incumbent(baseline, puzzles) == {"synthetic": 3}
    reject(parse_incumbent, csv_bytes(["id", "program"], []), puzzles)
    reject(parse_incumbent, csv_bytes(["id", "program"], [{"id": "missing", "program": "[]"}]), puzzles)
    reject(parse_incumbent, csv_bytes(["id", "program"], [{"id": "synthetic", "program": json.dumps(valid_program)}] * 2), puzzles)
    reject(parse_incumbent, csv_bytes(["id", "program"], [{"id": "synthetic", "program": " " * MAX_CELL_BYTES + "[]"}]), puzzles)
    with tempfile.TemporaryDirectory(prefix="santa-census-test-") as directory:
        root = Path(directory)
        (root / "puzzles.csv").write_bytes(puzzle_data)
        (root / "incumbent.csv").write_bytes(baseline)
        report = make_report(root / "puzzles.csv", root / "incumbent.csv", 3)
        assert report["summary"]["incumbent_instruction_total"] == 3
        assert report["inputs"]["puzzles"]["sha256"] == hashlib.sha256(puzzle_data).hexdigest()
        write_report(report, root / "report.json")
        write_report(report, root / "report.csv")
        assert json.loads((root / "report.json").read_text())["summary"]["incumbent_validated"]
        _, csv_rows = rows_from_bytes((root / "report.csv").read_bytes(), "report")
        assert csv_rows[0]["source_family"] == toy["family"]
        try:
            write_report(report, root / "report.json")
        except FileExistsError:
            pass
        else:
            raise AssertionError("existing report was overwritten")
        no_baseline = make_report(root / "puzzles.csv", None)
        assert no_baseline["summary"]["incumbent_instruction_total"] is None
    print("PASS: synthetic relations, strict parsing, exact replay, provenance, CSV/JSON output, and overwrite refusal.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--puzzles", type=Path, help="Santa puzzle CSV (required unless --self-test)")
    parser.add_argument("--incumbent", type=Path, help="optional complete submission CSV to replay")
    parser.add_argument("--out", type=Path, help="new .json or .csv report path")
    parser.add_argument("--max-multiplier", type=int, default=8, help="largest multiplier tested, 2..64 (default: 8)")
    parser.add_argument("--max-residual", type=int, help="optional cap on residual magnitude; no additional cap by default")
    parser.add_argument("--top", type=int, default=5, help="number of relation groups/examples retained, 1..100 (default: 5)")
    parser.add_argument("--self-test", action="store_true", help="run synthetic checks and exit")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return 0
    if args.puzzles is None or args.out is None:
        parser.error("--puzzles and --out are required unless --self-test is used")
    try:
        if args.out.exists():
            raise FileExistsError(f"output exists; choose a new path: {args.out}")
        report = make_report(args.puzzles, args.incumbent, args.max_multiplier, args.max_residual, args.top)
        write_report(report, args.out)
    except (ValueError, OSError, csv.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"output": str(args.out), "summary": report["summary"], "warning": WARNING}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
