"""Rank follow-up jobs from matched pilot runs and print a compute allocation."""
import argparse
from collections import defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import time


OPERATORS = {
    "mixed", "construct", "cone", "cross", "joint", "joint-guided", "closure",
    "closure-pair", "recipes",
}
COMMON_CONSTRUCTOR_OPERATORS = {"mixed", "construct", "cone", "cross"}
DETERMINISTIC_OPERATORS = {"closure", "closure-pair"}
FAMILIES = {"all", "small", "medium", "large"}
ACCOUNTING_NOTE = (
    "Saved instructions sum trial improvements within each run. Gains from different "
    "runs may overlap and are not the merged submission-score gain. Worker elapsed "
    "time sums the recorded trial wall times; it is not measured CPU time. Common "
    "unseeded constructor trials are excluded from allocation statistics."
)


def baseline_trial(trial, index, manifest):
    if "baseline" in trial:
        if not isinstance(trial["baseline"], bool):
            raise ValueError("trial baseline marker must be a boolean")
        return trial["baseline"]
    # Legacy runs do not have the marker. Only these operators share the initial
    # unseeded constructor; closure and joint trials can improve on trial zero.
    return (
        index == 0
        and trial["operator"] == "construct"
        and manifest["operator"] in COMMON_CONSTRUCTOR_OPERATORS
        and not manifest.get("incumbent")
    )


def allocation(puzzles, runs):
    digest = hashlib.sha256(puzzles.read_bytes()).hexdigest()
    with puzzles.open(newline="") as source:
        families = {}
        for puzzle in csv.DictReader(source):
            count = len(json.loads(puzzle["targets"]))
            families[puzzle["id"]] = "small" if count < 12 else "medium" if count < 24 else "large"
    scores = defaultdict(lambda: [0, 0, 0])
    skipped = 0
    for run in runs:
        manifest = json.loads((run / "manifest.json").read_text())
        if manifest["input"] != digest:
            raise ValueError(f"{run} uses different puzzle inputs")
        for path in sorted(run.glob("[0-9]*.json")):
            checkpoint = json.loads(path.read_text())
            for index, trial in enumerate(checkpoint["trials"]):
                if trial["operator"] not in OPERATORS:
                    raise ValueError(f"{path}: unsupported trial operator {trial['operator']!r}")
                if any(type(trial[field]) is not int or trial[field] < 0 for field in ("saved", "micros")):
                    raise ValueError(f"{path}: trial saved and micros must be nonnegative integers")
                if baseline_trial(trial, index, manifest):
                    skipped += 1
                    continue
                key = (families[checkpoint["id"]], trial["operator"])
                scores[key][0] += trial["saved"]
                scores[key][1] += trial["micros"]
                scores[key][2] += 1
    ranked = sorted(
        (
            {"family": family, "operator": operator, "saved": saved, "trials": trials,
             "worker_elapsed_micros": micros,
             "instructions_per_worker_hour": round(saved * 3_600_000_000 / micros, 3) if micros else None}
            for (family, operator), (saved, micros, trials) in scores.items()
        ),
        key=lambda row: (-(row["instructions_per_worker_hour"] or 0), row["family"], row["operator"]),
    )
    winners = [row for row in ranked if row["saved"] > 0 and row["instructions_per_worker_hour"]][:3]
    total = sum(row["instructions_per_worker_hour"] for row in winners)
    for row in ranked:
        row["followup_fraction"] = (
            0.8 * row["instructions_per_worker_hour"] / total if row in winners and total else 0
        )
    return {
        "ranked": ranked,
        "exploration_fraction": 0.2 if total else 1.0,
        "totals": {
            "saved": sum(row["saved"] for row in ranked),
            "worker_elapsed_micros": sum(row["worker_elapsed_micros"] for row in ranked),
            "trials": sum(row["trials"] for row in ranked),
            "baseline_trials_skipped": skipped,
        },
        "accounting_note": ACCOUNTING_NOTE,
    }


def run_followups(plan, solver, puzzle_path, root, seconds, workers, incumbent=None):
    if type(seconds) is not int or seconds < 5 or type(workers) is not int or workers < 1:
        raise ValueError("follow-ups require seconds >= 5 and positive integer workers")
    jobs = [
        (row["family"], row["operator"], row["followup_fraction"])
        for row in plan["ranked"]
    ]
    jobs.append(("all", "mixed", plan["exploration_fraction"]))
    for family, operator, fraction in jobs:
        if family not in FAMILIES or operator not in OPERATORS:
            raise ValueError(f"unsupported follow-up family/operator: {family}/{operator}")
        if type(fraction) not in (float, int) or not math.isfinite(fraction) or not 0 <= fraction <= 1:
            raise ValueError("follow-up fractions must be finite numbers between zero and one")
    if not math.isclose(sum(fraction for _, _, fraction in jobs), 1.0):
        raise ValueError("follow-up fractions must sum to one")
    jobs = [(family, operator, fraction) for family, operator, fraction in jobs if fraction > 0]
    if incumbent is None and any(operator in DETERMINISTIC_OPERATORS for _, operator, _ in jobs):
        raise ValueError("closure follow-ups require --incumbent for the scored puzzle file")
    if incumbent is not None and not Path(incumbent).is_file():
        raise ValueError(f"incumbent file does not exist: {incumbent}")
    root.mkdir(parents=True, exist_ok=False)
    (root / "allocation.json").write_text(json.dumps(plan, indent=2) + "\n")
    for job, (family, operator, fraction) in enumerate(jobs):
        deadline = time.monotonic() + seconds * fraction
        restart = 0
        while (remaining := deadline - time.monotonic()) > 1:
            # Stochastic restarts explore a fresh constructor order and recipe pool.
            run = root / f"{job:02}-{family}-{operator}-{restart:04}"
            seed = 1000 + job * 1_000_000 + restart
            try:
                command = [
                    str(solver), "solve", str(puzzle_path), str(run),
                    "--family", family, "--operator", operator, "--seed", str(seed),
                    "--workers", str(workers), "--work", "12",
                ]
                if incumbent is not None:
                    command.extend(["--incumbent", str(incumbent)])
                subprocess.run(command, check=True, timeout=remaining)
            except subprocess.TimeoutExpired:
                break
            if operator in DETERMINISTIC_OPERATORS:
                # These modes ignore the seed. Repeating against the same immutable
                # incumbent would regenerate the identical candidate.
                break
            restart += 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("puzzles", type=Path)
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--solver", type=Path)
    parser.add_argument("--run-root", type=Path)
    parser.add_argument("--scored", type=Path)
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--incumbent", type=Path, help="complete incumbent CSV for --scored follow-up jobs")
    args = parser.parse_args(argv)
    rollout = (args.solver, args.run_root, args.scored, args.seconds)
    execute = any(value is not None for value in (*rollout, args.incumbent))
    if args.workers < 1:
        parser.error("workers must be positive")
    if execute:
        if any(value is None for value in rollout) or args.seconds < 5:
            parser.error("rollout requires --solver, --run-root, --scored, --seconds >= 5, and positive workers")
    plan = allocation(args.puzzles, args.runs)
    print(json.dumps(plan, indent=2), flush=True)
    if execute:
        try:
            run_followups(plan, args.solver, args.scored, args.run_root, args.seconds, args.workers, args.incumbent)
        except ValueError as error:
            parser.error(str(error))


if __name__ == "__main__":
    main()
