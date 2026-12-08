"""CPU notebook entry point. The mounted executable does all puzzle search."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys


def main(binary, puzzles, output, config):
    output.mkdir(parents=True, exist_ok=True)
    worker = output / "santa-search"
    shutil.copyfile(binary, worker)
    worker.chmod(0o700)
    print("binary sha256", hashlib.sha256(worker.read_bytes()).hexdigest(), flush=True)
    search = [
        str(worker), "solve", str(puzzles), str(output / "run"),
        "--workers", str(config.get("workers", 4)),
        "--work", str(config.get("work", 8)),
        "--seed", str(config.get("seed", 0)),
        "--shard", config.get("shard", "0/1"),
        "--operator", config.get("operator", "mixed"),
        "--family", config.get("family", "all"),
    ]
    timeout = min(int(config.get("timeout_seconds", 36000)), 36000)
    try:
        subprocess.run(search, check=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        if not any((output / "run").glob("[0-9]*.json")):
            raise
        print("Time budget reached. Completed checkpoints are in run/.", flush=True)
    finally:
        worker.unlink(missing_ok=True)


if __name__ == "__main__":
    executable, puzzles, output = map(Path, sys.argv[1:4])
    main(executable, puzzles, output, json.loads(sys.argv[4]))
