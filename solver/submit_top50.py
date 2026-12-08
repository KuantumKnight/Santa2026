"""Submit an audited Santa 2026 CSV only when it beats the live top-50 cutoff."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

from audit import audit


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

    output = subprocess.check_output([
        "kaggle", "competitions", "leaderboard", "santa-2026", "-s",
        "--page-size", "50", "--format", "json",
    ], text=True)
    payload = "\n".join(line for line in output.splitlines() if not line.startswith("Next Page Token = "))
    ranks = [int(row["score"]) for row in json.loads(payload)]
    if len(ranks) != 50 or ranks != sorted(ranks):
        raise ValueError("Kaggle did not return 50 ordered scores")
    cutoff = ranks[-1]
    print(f"Verified candidate {score:,}. Rank 50 {cutoff:,}.", flush=True)
    if score >= cutoff:
        print(f"Needs at least {score - cutoff + 1:,} fewer instructions to beat the cutoff.")
        return 3
    if args.submit:
        digest = hashlib.sha256(args.candidate.read_bytes()).hexdigest()
        subprocess.run([
            "kaggle", "competitions", "submit", "santa-2026", "-f", str(args.candidate),
            "-m", f"Independent Rust {score}, SHA-256 {digest}", "--wait", "600",
        ], check=True)
    else:
        print("Candidate beats the live cutoff.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
