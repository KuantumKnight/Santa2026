"""Submit an audited Santa 2026 CSV only when it beats the live rank-49 cutoff."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time

from audit import audit


TARGET_RANK = 49
MAX_CHECK_AGE_SECONDS = 60


def leaderboard_cutoff(output):
    payload = "\n".join(line for line in output.splitlines() if not line.startswith("Next Page Token = "))
    rows = json.loads(payload)
    ranks = [int(row["score"]) for row in rows]
    if len(ranks) != TARGET_RANK or ranks != sorted(ranks):
        raise ValueError(f"Kaggle did not return {TARGET_RANK} ordered scores")
    if len({row["teamId"] for row in rows}) != TARGET_RANK:
        raise ValueError("Kaggle returned duplicate leaderboard teams")
    return ranks[-1]


def can_submit(score, cutoff, fetched_at, now):
    return score < cutoff and 0 <= now - fetched_at <= MAX_CHECK_AGE_SECONDS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("puzzles", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--submit", action="store_true")
    args = parser.parse_args()

    _, score = audit(args.puzzles, args.candidate)
    validated = subprocess.check_output([
        "cargo", "run", "--release", "--locked", "--quiet", "--",
        "validate-scored", str(args.puzzles), str(args.candidate),
    ], text=True)
    if not re.fullmatch(rf"valid: 1000 puzzles; {score} instructions\s*", validated):
        raise ValueError("Rust and independent scores disagree")

    fetched_at = time.monotonic()
    output = subprocess.check_output([
        "kaggle", "competitions", "leaderboard", "santa-2026", "-s",
        "--page-size", str(TARGET_RANK), "--format", "json",
    ], text=True, timeout=MAX_CHECK_AGE_SECONDS)
    cutoff = leaderboard_cutoff(output)
    print(f"Verified candidate {score:,}. Rank {TARGET_RANK} {cutoff:,}.", flush=True)
    if score >= cutoff:
        print(f"Needs at least {score - cutoff + 1:,} fewer instructions to beat the cutoff.")
        return 3
    if args.submit:
        digest = hashlib.sha256(args.candidate.read_bytes()).hexdigest()
        if not can_submit(score, cutoff, fetched_at, time.monotonic()):
            raise ValueError("Leaderboard check expired before submission")
        subprocess.run([
            "kaggle", "competitions", "submit", "santa-2026", "-f", str(args.candidate),
            "-m", f"Independent Rust {score}, SHA-256 {digest}", "--wait", "600",
        ], check=True)
    else:
        print("Candidate beats the live cutoff.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
