"""Replay official and generated CSVs independently of the Rust interpreter."""
import csv
import json
from pathlib import Path
import sys


def audit(puzzles_csv, programs_csv):
    with puzzles_csv.open(newline="") as source:
        puzzles = {row["id"]: row for row in csv.DictReader(source)}
    count = len(puzzles)
    total = 0
    with programs_csv.open(newline="") as source:
        rows = csv.DictReader(source)
        if rows.fieldnames != ["id", "program"]:
            raise ValueError("unexpected submission header")
        for row in rows:
            puzzle_id = row["id"]
            puzzle = puzzles.pop(puzzle_id)
            starting = json.loads(puzzle["starting_values"])
            missing = set(json.loads(puzzle["targets"])) - set(starting)
            limit = int(puzzle["value_limit"])
            registers = starting + [0] * (48 - len(starting))
            program = json.loads(row["program"])
            if len(program) > 4096 or len(row["program"].encode()) > 131072:
                raise ValueError(f"{puzzle_id}: program limit")
            for index, (operator, left, right, output) in enumerate(program, start=1):
                if not all(type(i) is int and 0 <= i < 48 for i in (left, right, output)):
                    raise ValueError(f"{puzzle_id}:{index} illegal register")
                a, b = registers[left], registers[right]
                if a == 0 or b == 0:
                    raise ValueError(f"{puzzle_id}:{index} undefined operand")
                if operator == "+":
                    result = a + b
                elif operator == "-":
                    result = a - b
                elif operator == "*":
                    result = a * b
                elif operator == "/" and a % b == 0:
                    result = a // b
                else:
                    raise ValueError(f"{puzzle_id}:{index} illegal operation")
                if not 0 < result <= limit:
                    raise ValueError(f"{puzzle_id}:{index} value outside bounds")
                registers[output] = result
                missing.discard(result)
            if missing:
                raise ValueError(f"{puzzle_id}: {len(missing)} missing targets")
            total += len(program)
    if puzzles:
        raise ValueError(f"{len(puzzles)} missing puzzle IDs")
    return count, total


if __name__ == "__main__":
    count, score = audit(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"Independent replay passed for {count} puzzles, {score} instructions.")
