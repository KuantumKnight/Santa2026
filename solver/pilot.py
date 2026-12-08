"""Rank follow-up jobs from matched pilot runs and print a compute allocation."""
import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import time


def allocation(puzzles, runs):
    digest = hashlib.sha256(puzzles.read_bytes()).hexdigest()
    with puzzles.open(newline="") as source:
        families = {}
        for puzzle in csv.DictReader(source):
            count = len(json.loads(puzzle["targets"]))
            families[puzzle["id"]] = "small" if count < 12 else "medium" if count < 24 else "large"
    scores = defaultdict(lambda: [0, 0])
    for run in runs:
        manifest = json.loads((run / "manifest.json").read_text())
        if manifest["input"] != digest:
            raise ValueError(f"{run} uses different puzzle inputs")
        for path in sorted(run.glob("[0-9]*.json")):
            checkpoint = json.loads(path.read_text())
            # The first trial is the common constructor, including in forced-operator runs.
            for trial in checkpoint["trials"][1:]:
                key = (families[checkpoint["id"]], trial["operator"])
                scores[key][0] += trial["saved"]
                scores[key][1] += trial["micros"]
    ranked = sorted(
        (
            {"family": family, "operator": operator, "saved": saved,
             "instructions_per_core_hour": round(saved * 3_600_000_000 / micros, 3)}
            for (family, operator), (saved, micros) in scores.items() if micros
        ),
        key=lambda row: (-row["instructions_per_core_hour"], row["family"], row["operator"]),
    )
    winners = [row for row in ranked if row["saved"] > 0][:3]
    total = sum(row["instructions_per_core_hour"] for row in winners)
    for row in ranked:
        row["followup_fraction"] = (
            0.8 * row["instructions_per_core_hour"] / total if row in winners and total else 0
        )
    return {"ranked": ranked, "exploration_fraction": 0.2 if total else 1.0}


def run_followups(plan, solver, puzzle_path, root, seconds, workers):
    jobs = [
        (row["family"], row["operator"], row["followup_fraction"])
        for row in plan["ranked"] if row["followup_fraction"] > 0
    ]
    jobs.append(("all", "mixed", plan["exploration_fraction"]))
    root.mkdir(parents=True, exist_ok=False)
    (root / "allocation.json").write_text(json.dumps(plan, indent=2) + "\n")
    for job, (family, operator, fraction) in enumerate(jobs):
        deadline = time.monotonic() + seconds * fraction
        restart = 0
        while (remaining := deadline - time.monotonic()) > 1:
            # Each restart explores an independent constructor order and recipe pool.
            run = root / f"{job:02}-{family}-{operator}-{restart:04}"
            seed = 1000 + job * 1_000_000 + restart
            try:
                subprocess.run([
                    str(solver), "solve", str(puzzle_path), str(run),
                    "--family", family, "--operator", operator, "--seed", str(seed),
                    "--workers", str(workers), "--work", "12",
                ], check=True, timeout=remaining)
            except subprocess.TimeoutExpired:
                break
            restart += 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("puzzles", type=Path)
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--solver", type=Path)
    parser.add_argument("--run-root", type=Path)
    parser.add_argument("--scored", type=Path)
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    plan = allocation(args.puzzles, args.runs)
    print(json.dumps(plan, indent=2), flush=True)
    rollout = (args.solver, args.run_root, args.scored, args.seconds)
    if any(value is not None for value in rollout):
        if not all(rollout) or args.seconds < 5 or args.workers < 1:
            parser.error("rollout requires --solver, --run-root, --scored, --seconds >= 5, and positive workers")
        run_followups(plan, args.solver, args.scored, args.run_root, args.seconds, args.workers)
