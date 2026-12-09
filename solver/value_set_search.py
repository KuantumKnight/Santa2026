"""Run the credited value-set annealer with exact replay and resumable checkpoints.

Example: python solver/value_set_search.py puzzles.csv incumbent.csv results/walk
         --seconds 10 --workers 2 --rounds 3 --seed 1 --budget 600
Repeat the command to resume, or add --collect to merge without compiling/searching.
Unspecified search options are inherited from an existing manifest. Explicit search
changes require a new run directory; workers, budget, and target may change.
"""
import argparse
import concurrent.futures as futures
from contextlib import contextmanager
import csv
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import threading
import time

if __package__:
    from .audit import audit
else:
    from audit import audit

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "third_party" / "goodpjw2008" / "triwalk.cpp"
MAX_BYTES, MAX_STEPS, MAX_VALUE = 131072, 4096, 10**18
BUILD_FLAGS = ["-O3", "-std=c++17"]
PROFILES = {
    "balanced": ["--cap", "1", "--T", "0.2", "--rb", "0.6", "--deep", "0.1"],
    "deep": ["--cap", "1", "--T", "0.2", "--rb", "0.85", "--deep", "0.4"],
    "wide": ["--cap", "2", "--T", "0.2", "--rb", "0.6", "--deep", "0.1"],
    "wide-deep": ["--cap", "2", "--T", "0.2", "--rb", "0.85", "--deep", "0.4"],
    "cap3": ["--cap", "3", "--T", "0.2", "--rb", "0.85", "--deep", "0.2"],
    "no-deep": ["--cap", "2", "--T", "0.2", "--rb", "0.85", "--deep", "0"],
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def program_hash(program):
    return digest(json_bytes(program))


def replay(puzzle, program):
    """Strict per-program validation; full CSVs also pass the repository audit."""
    if not isinstance(program, list) or len(program) > MAX_STEPS:
        raise ValueError("program must be a list of at most 4096 instructions")
    if len(json_bytes(program)) > MAX_BYTES:
        raise ValueError("program cell exceeds byte limit")
    registers = puzzle["starting_values"] + [0] * (48 - len(puzzle["starting_values"]))
    missing = set(puzzle["targets"]) - set(puzzle["starting_values"])
    for step, instruction in enumerate(program, 1):
        if not isinstance(instruction, list) or len(instruction) != 4:
            raise ValueError(f"instruction {step}: expected [operator,left,right,output]")
        op, a, b, output = instruction
        if type(op) is not str or op not in ("+", "-", "*", "/"):
            raise ValueError(f"instruction {step}: illegal operator")
        if any(type(i) is not int or not 0 <= i < 48 for i in (a, b, output)):
            raise ValueError(f"instruction {step}: illegal register")
        x, y = registers[a], registers[b]
        if not x or not y:
            raise ValueError(f"instruction {step}: undefined operand")
        if op == "+":
            value = x + y
        elif op == "-":
            value = x - y
        elif op == "*":
            value = x * y
        elif x % y == 0:
            value = x // y
        else:
            raise ValueError(f"instruction {step}: inexact division")
        if not 0 < value <= puzzle["value_limit"]:
            raise ValueError(f"instruction {step}: value outside bounds")
        registers[output] = value
        missing.discard(value)
    if missing:
        raise ValueError(f"{len(missing)} missing targets")
    return len(program)


def read_rows(path, required, exact=False):
    csv.field_size_limit(MAX_BYTES * 2)
    with path.open(newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source)
        header = reader.fieldnames or []
        if len(header) != len(set(header)) or not set(required) <= set(header):
            raise ValueError(f"{path}: unexpected or duplicate CSV columns")
        if exact and header != required:
            raise ValueError(f"{path}: expected CSV header {','.join(required)}")
        result = {}
        for row in reader:
            ident = row["id"]
            if None in row or any(row.get(key) is None for key in required):
                raise ValueError(f"{path}: malformed CSV row")
            if not ident or any(c.isspace() or ord(c) < 32 for c in ident):
                raise ValueError(f"{path}: puzzle IDs must be nonempty tokens")
            if ident in result:
                raise ValueError(f"{path}: duplicate ID {ident}")
            result[ident] = row
    return result


def load_inputs(puzzles_path, incumbent_path):
    rows = read_rows(puzzles_path, ["id", "starting_values", "targets", "value_limit", "registers"])
    if not rows:
        raise ValueError("empty puzzle file")
    if any(ident.startswith("scored_") for ident in rows):
        if set(rows) != {f"scored_{i:04}" for i in range(1, 1001)}:
            raise ValueError("scored inputs require exactly scored_0001 through scored_1000")
    puzzles = {}
    for ident, row in rows.items():
        limit, registers = int(row["value_limit"]), int(row["registers"])
        starts, targets = json.loads(row["starting_values"]), json.loads(row["targets"])
        if not 1 <= limit <= MAX_VALUE or registers != 48:
            raise ValueError(f"{ident}: invalid value limit or register count")
        if not isinstance(starts, list) or not 1 <= len(starts) <= 48 or not isinstance(targets, list):
            raise ValueError(f"{ident}: invalid starting values or targets")
        if any(type(v) is not int or not 1 <= v <= limit for v in starts + targets):
            raise ValueError(f"{ident}: values must be positive bounded integers")
        puzzles[ident] = {"id": ident, "starting_values": starts, "targets": targets, "value_limit": limit}
    programs = read_rows(incumbent_path, ["id", "program"], exact=True)
    if programs.keys() != puzzles.keys():
        raise ValueError("puzzle/incumbent IDs differ (missing or unexpected IDs)")
    for ident, row in programs.items():
        if len(row["program"].encode()) > MAX_BYTES:
            raise ValueError(f"{ident}: program cell exceeds byte limit")
        programs[ident] = json.loads(row["program"])
        replay(puzzles[ident], programs[ident])
    audit(puzzles_path, incumbent_path)
    return puzzles, programs


def atomic_json(path, value, compact=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".tmp-", delete=False) as output:
            temporary = Path(output.name)
            json.dump(value, output, indent=None if compact else 2, sort_keys=True,
                      separators=(",", ":") if compact else None, allow_nan=False)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@contextmanager
def run_lock(root, collect):
    if collect and not (root / "manifest.json").is_file():
        raise ValueError("--collect requires an existing run manifest")
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("run directory is already in use") from error
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def make_manifest(args, puzzles, previous):
    if previous is not None and (not isinstance(previous, dict) or
                                not isinstance(previous.get("identity"), dict) or
                                not isinstance(previous["identity"].get("search"), dict)):
        raise ValueError("malformed run manifest")
    prior = previous.get("identity", {}).get("search", {}) if previous else {}
    settings = {key: getattr(args, key) if getattr(args, key) is not None else prior.get(key, default)
                for key, default in (("seconds", 10.0), ("rounds", 1), ("seed", 1), ("profile", "cycle"))}
    selected = args.ids.split(",") if args.ids is not None else prior.get("ids", sorted(puzzles))
    if (not isinstance(selected, list) or not selected or any(type(i) is not str for i in selected) or
            len(selected) != len(set(selected)) or not set(selected) <= puzzles.keys()):
        raise ValueError("--ids must contain distinct IDs present in the complete puzzle file")
    settings["ids"] = sorted(selected)
    if (type(settings["seconds"]) not in (int, float) or
            not math.isfinite(settings["seconds"]) or settings["seconds"] <= 0):
        raise ValueError("--seconds must be positive and finite")
    if (type(settings["rounds"]) is not int or type(settings["seed"]) is not int or
            settings["rounds"] < 1 or not 0 <= settings["seed"] < 2**63):
        raise ValueError("--rounds must be positive and --seed must be in [0, 2^63)")
    if settings["profile"] not in ("cycle", *PROFILES):
        raise ValueError("unknown search profile")
    identity = {
        "schema": 1, "puzzles_sha256": digest(args.puzzles.read_bytes()),
        "incumbent_sha256": digest(args.incumbent.read_bytes()), "engine_source_sha256": digest(SOURCE.read_bytes()),
        "wrapper_sha256": digest(Path(__file__).read_bytes()), "audit_sha256": digest((HERE / "audit.py").read_bytes()),
        "build_flags": BUILD_FLAGS, "profiles": PROFILES, "search": settings,
    }
    fingerprint = digest(json_bytes(identity))
    if previous:
        if previous.get("identity") != identity or previous.get("fingerprint") != fingerprint:
            raise ValueError("resume mismatch: inputs, source, or search configuration changed; use a new run directory")
        return previous
    return {"identity": identity, "fingerprint": fingerprint, "engine": None}


def ensure_engine(root, manifest):
    """Build only the vendored source; never fetch an executable or source file."""
    build = root / "build"
    binary = build / "triwalk"
    recorded = manifest.get("engine")
    if binary.exists() and recorded:
        if digest(binary.read_bytes()) != recorded.get("sha256"):
            raise ValueError("cached engine binary hash mismatch")
        return binary, recorded
    # A crash can publish the binary before its hash reaches the manifest.
    # Rebuild that unrecorded state from pinned source; never adopt its bytes.
    build.mkdir(exist_ok=True)
    temporary = build / "triwalk.tmp"
    temporary.unlink(missing_ok=True)
    try:
        command = ["g++", *BUILD_FLAGS, str(SOURCE), "-o", str(temporary)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=120)
        (build / "compiler.log").write_text(result.stdout + result.stderr)
        if result.returncode:
            raise ValueError("engine build failed; see build/compiler.log")
        version = subprocess.run(["g++", "--version"], check=True, capture_output=True, text=True, timeout=10).stdout.splitlines()
        if not version:
            raise ValueError("compiler did not report its version")
        metadata = {"sha256": digest(temporary.read_bytes()), "flags": BUILD_FLAGS, "compiler": version[0]}
        if recorded and metadata != recorded:
            raise ValueError("rebuilt engine differs from the recorded binary/compiler")
        os.replace(temporary, binary)
        return binary, metadata
    finally:
        temporary.unlink(missing_ok=True)


def job_binding(manifest, index, ident, round_number, program):
    settings = manifest["identity"]["search"]
    material = f"{settings['seed']}\0{ident}\0{round_number}".encode()
    seed = int.from_bytes(hashlib.sha256(material).digest()[:8], "big") % (2**63 - 1) + 1
    profile = list(PROFILES)[seed % len(PROFILES)] if settings["profile"] == "cycle" else settings["profile"]
    return {"run_sha256": manifest["fingerprint"], "engine_sha256": manifest["engine"]["sha256"],
            "index": index, "id": ident, "round": round_number, "seed": seed, "profile": profile,
            "input_sha256": program_hash(program), "input_length": len(program)}


def checkpoint_path(root, index, round_number):
    return root / "checkpoints" / f"{round_number:05d}-{index:05d}.json"


def read_state(root, manifest, puzzles, originals):
    best, variants, completed, records = originals.copy(), originals.copy(), set(), []
    settings = manifest["identity"]["search"]
    expected = {checkpoint_path(root, i, r) for i, _ in enumerate(settings["ids"]) for r in range(settings["rounds"])}
    if set((root / "checkpoints").glob("*.json")) - expected:
        raise ValueError("unexpected checkpoint filename")
    for index, ident in enumerate(settings["ids"]):
        gap = False
        for round_number in range(settings["rounds"]):
            path = checkpoint_path(root, index, round_number)
            if not path.exists():
                gap = True
                continue
            if gap or not manifest.get("engine"):
                raise ValueError(f"{path.name}: missing earlier checkpoint or engine metadata")
            if path.stat().st_size > MAX_BYTES * 4 + len(json_bytes(ident)):
                raise ValueError(f"{path.name}: oversized checkpoint")
            record = json.loads(path.read_text())
            if not isinstance(record, dict):
                raise ValueError(f"{path.name}: checkpoint must be an object")
            expected_binding = job_binding(manifest, index, ident, round_number, variants[ident])
            if any(type(record.get(k)) is not type(v) or record.get(k) != v for k, v in expected_binding.items()):
                raise ValueError(f"{path.name}: checkpoint identity or input-program mismatch")
            status = record.get("status")
            program = record.get("program")
            elapsed = record.get("elapsed_seconds")
            code = record.get("returncode")
            if (type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0 or
                    code is not None and type(code) is not int):
                raise ValueError(f"{path.name}: invalid checkpoint counters")
            if status == "ok":
                replay(puzzles[ident], program)
                length = len(program)
                if (code != 0 or type(record.get("output_length")) is not int or
                        record.get("output_length") != length or length > len(variants[ident])):
                    raise ValueError(f"{path.name}: invalid output length or regression")
                if record.get("tag") != ("R" if length < len(variants[ident]) else "V"):
                    raise ValueError(f"{path.name}: invalid result tag")
                variants[ident] = program
                if length < len(best[ident]):
                    best[ident] = program
            elif status not in ("no_result", "error", "interrupted") or program is not None:
                raise ValueError(f"{path.name}: invalid checkpoint status/program")
            elif record.get("output_length") is not None or record.get("tag") is not None:
                raise ValueError(f"{path.name}: unexpected output metadata")
            elif status == "no_result" and code != 0:
                raise ValueError(f"{path.name}: failed engine marked as no-result")
            elif status in ("error", "interrupted") and not isinstance(record.get("error"), str):
                raise ValueError(f"{path.name}: missing error description")
            records.append(record)
            if status == "interrupted":
                gap = True
            else:
                completed.add((index, round_number))
    return best, variants, completed, records


class Processes:
    def __init__(self):
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.active = set()

    @staticmethod
    def kill(process):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def cancel(self):
        self.stopped.set()
        with self.lock:
            for process in self.active:
                self.kill(process)

    def execute(self, command, data, timeout):
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, start_new_session=True) as process:
            with self.lock:
                self.active.add(process)
                if self.stopped.is_set():
                    self.kill(process)
            try:
                try:
                    stdout, stderr = process.communicate(data, timeout=timeout)
                except subprocess.TimeoutExpired:
                    self.kill(process)
                    process.communicate()
                    raise
                return process.returncode, stdout, stderr
            finally:
                with self.lock:
                    self.active.discard(process)


def parse_output(text, puzzle, original_length):
    if len(text.encode()) > MAX_BYTES + len(puzzle["id"].encode()) + 256:
        raise ValueError("oversized engine output")
    lines = text.strip().splitlines()
    if not lines:
        return None, None
    header = lines[0].split()
    if len(header) != 4:
        raise ValueError("malformed engine header")
    tag, ident, old, new = header
    count = int(new)
    if ident != puzzle["id"] or int(old) != original_length or not 0 <= count <= MAX_STEPS:
        raise ValueError("engine header identity/count mismatch")
    if len(lines) != count + 1 or tag != ("R" if count < original_length else "V") or count > original_length:
        raise ValueError("incomplete output, invalid tag, or regression")
    program = []
    for line in lines[1:]:
        parts = line.split()
        if len(parts) != 4:
            raise ValueError("malformed engine instruction")
        program.append([parts[0], *(int(n) for n in parts[1:])])
    replay(puzzle, program)
    return program, tag


def run_job(root, binary, manifest, index, ident, round_number, program, puzzle, deadline, processes):
    record = job_binding(manifest, index, ident, round_number, program)
    record.update(status="error", program=None, output_length=None, tag=None, returncode=None)
    started = time.monotonic()
    seconds = manifest["identity"]["search"]["seconds"]
    hard_timeout = seconds * 4 + 10
    remaining = deadline - started
    try:
        if remaining <= 0 or processes.stopped.is_set():
            record.update(status="interrupted", error="search budget exhausted or interrupted")
        else:
            starts, targets = puzzle["starting_values"], puzzle["targets"]
            data = " ".join(map(str, ["P", ident, len(starts), *starts, len(targets), *targets,
                                      puzzle["value_limit"], 48, len(program)])) + "\n"
            data += "".join(f"{op} {a} {b} {out}\n" for op, a, b, out in program)
            command = [str(binary), "--time", str(seconds), "--seed", str(record["seed"]), "--verbose",
                       *PROFILES[record["profile"]]]
            code, stdout, stderr = processes.execute(command, data, min(hard_timeout, remaining))
            record.update(returncode=code, stderr=stderr[-8192:])
            if processes.stopped.is_set():
                record.update(status="interrupted", error="interrupted")
            elif code:
                record["error"] = f"engine exited with status {code}"
            else:
                result, tag = parse_output(stdout, puzzle, len(program))
                record.update(status="no_result" if result is None else "ok", program=result, tag=tag,
                              output_length=None if result is None else len(result))
    except subprocess.TimeoutExpired:
        record.update(status="interrupted" if processes.stopped.is_set() or remaining <= hard_timeout else "error",
                      error="engine timeout")
    except (OSError, ValueError) as error:
        record["error"] = str(error)
    record["elapsed_seconds"] = time.monotonic() - started
    atomic_json(checkpoint_path(root, index, round_number), record, compact=True)
    return record


def search(root, binary, manifest, puzzles, originals, args):
    best, variants, completed, _ = read_state(root, manifest, puzzles, originals)
    settings = manifest["identity"]["search"]
    deadline = math.inf if args.budget is None else time.monotonic() + args.budget
    processes = Processes()
    interrupted = False
    def should_stop():
        return (time.monotonic() >= deadline or processes.stopped.is_set() or
                args.target_instructions is not None and sum(map(len, best.values())) <= args.target_instructions)
    with futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        try:
            for round_number in range(settings["rounds"]):
                pending = iter((i, ident) for i, ident in enumerate(settings["ids"]) if (i, round_number) not in completed)
                active = set()
                def fill():
                    while len(active) < args.workers and not should_stop():
                        try:
                            index, ident = next(pending)
                        except StopIteration:
                            break
                        active.add(pool.submit(run_job, root, binary, manifest, index, ident, round_number,
                                               variants[ident], puzzles[ident], deadline, processes))
                fill()
                while active:
                    done, active = futures.wait(active, return_when=futures.FIRST_COMPLETED)
                    for future in done:
                        record = future.result()
                        ident, program = record["id"], record["program"]
                        if record["status"] != "interrupted":
                            completed.add((record["index"], round_number))
                        if record["status"] == "ok":
                            variants[ident] = program
                            if len(program) < len(best[ident]):
                                best[ident] = program
                                print(json.dumps({"id": ident, "total": sum(map(len, best.values())),
                                                  "saved": sum(len(originals[k]) - len(best[k]) for k in originals)}), flush=True)
                    fill()
                if should_stop():
                    break
        except KeyboardInterrupt:
            interrupted = True
            processes.cancel()
        except BaseException:
            processes.cancel()
            raise
    return interrupted


def write_programs(path, puzzles_path, programs):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", newline="", dir=path.parent, prefix=".csv-", delete=False) as output:
            temporary = Path(output.name)
            writer = csv.writer(output)
            writer.writerow(["id", "program"])
            writer.writerows((ident, json.dumps(programs[ident], separators=(",", ":"))) for ident in sorted(programs))
            output.flush()
            os.fsync(output.fileno())
        audit(puzzles_path, temporary)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run(args):
    started = time.monotonic()
    if args.workers < 1 or args.budget is not None and (not math.isfinite(args.budget) or args.budget < 0):
        raise ValueError("workers must be positive; budget must be finite and nonnegative")
    if args.target_instructions is not None and args.target_instructions < 0:
        raise ValueError("target instructions must be nonnegative")
    args.puzzles, args.incumbent, args.run_dir = args.puzzles.resolve(), args.incumbent.resolve(), args.run_dir.resolve()
    for name in ("candidate.csv", "variants.csv"):
        if (args.run_dir / name).resolve() in (args.puzzles, args.incumbent):
            raise ValueError("run outputs must not overwrite either input")
    puzzles, originals = load_inputs(args.puzzles, args.incumbent)
    with run_lock(args.run_dir, args.collect):
        manifest_path = args.run_dir / "manifest.json"
        previous = json.loads(manifest_path.read_text()) if manifest_path.exists() else None
        manifest = make_manifest(args, puzzles, previous)
        if previous is None:
            if any(p.name != ".lock" for p in args.run_dir.iterdir()):
                raise ValueError("new run directory must be empty")
            (args.run_dir / ".gitignore").write_text("*\n")
            atomic_json(manifest_path, manifest)
        best, _, completed, _ = read_state(args.run_dir, manifest, puzzles, originals)
        settings = manifest["identity"]["search"]
        total_jobs = len(settings["ids"]) * settings["rounds"]
        target_met = args.target_instructions is not None and sum(map(len, best.values())) <= args.target_instructions
        interrupted = False
        if not args.collect and len(completed) < total_jobs and args.budget != 0 and not target_met:
            binary, metadata = ensure_engine(args.run_dir, manifest)
            manifest["engine"] = metadata
            atomic_json(manifest_path, manifest)
            interrupted = search(args.run_dir, binary, manifest, puzzles, originals, args)
        best, variants, completed, records = read_state(args.run_dir, manifest, puzzles, originals)
        write_programs(args.run_dir / "candidate.csv", args.puzzles, best)
        write_programs(args.run_dir / "variants.csv", args.puzzles, variants)
        baseline, total = sum(map(len, originals.values())), sum(map(len, best.values()))
        errors = [r for r in records if r["status"] == "error"]
        summary = {
            "baseline": baseline, "total": total, "saved": baseline - total,
            "improved_puzzles": sum(len(best[k]) < len(originals[k]) for k in originals),
            "puzzles": len(puzzles), "selected_puzzles": len(settings["ids"]),
            "completed_jobs": len(completed), "planned_jobs": total_jobs, "pending_jobs": total_jobs - len(completed),
            "completed_puzzles": sum(all((i, r) in completed for r in range(settings["rounds"])) for i in range(len(settings["ids"]))),
            "valid_returns": sum(r["status"] == "ok" for r in records),
            "equal_length_variants": sum(r["status"] == "ok" and r["output_length"] == r["input_length"]
                                         and program_hash(r["program"]) != r["input_sha256"] for r in records),
            "no_result": sum(r["status"] == "no_result" for r in records), "errors": len(errors),
            "interrupted_jobs": sum(r["status"] == "interrupted" for r in records), "interrupted": interrupted,
            "wall_seconds": time.monotonic() - started,
            "worker_wall_seconds": sum(r["elapsed_seconds"] for r in records),
            "controls": {"workers": args.workers, "budget": args.budget, "target_instructions": args.target_instructions, "collect": args.collect},
            "budget_note": "Budget bounds search wall time; one-time compilation and validation are excluded.",
            "candidate_sha256": digest((args.run_dir / "candidate.csv").read_bytes()),
            "variants_sha256": digest((args.run_dir / "variants.csv").read_bytes()),
            "run_sha256": manifest["fingerprint"],
            "error_details": [{k: r.get(k) for k in ("id", "round", "error", "returncode")} for r in errors],
        }
        atomic_json(args.run_dir / "summary.json", summary)
        return summary


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("puzzles", type=Path)
    result.add_argument("incumbent", type=Path)
    result.add_argument("run_dir", type=Path)
    result.add_argument("--seconds", type=float, help="seconds per engine job (new-run default: 10)")
    result.add_argument("--workers", type=int, default=2)
    result.add_argument("--rounds", type=int, help="rounds per selected puzzle (new-run default: 1)")
    result.add_argument("--seed", type=int, help="base seed (new-run default: 1)")
    result.add_argument("--ids", help="comma-separated IDs; full input CSVs are still required")
    result.add_argument("--profile", choices=["cycle", *PROFILES], help="author profile (new-run default: cycle)")
    result.add_argument("--budget", type=float, help="search wall seconds for this invocation; excludes compilation/validation")
    result.add_argument("--target-instructions", type=int, help="stop starting jobs once the merged total reaches this value")
    result.add_argument("--collect", action="store_true", help="validate and merge checkpoints without building or searching")
    return result


def main(argv=None):
    command = parser()
    try:
        summary = run(command.parse_args(argv))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        command.error(str(error))
    print(json.dumps(summary, sort_keys=True), flush=True)
    return 130 if summary["interrupted"] else int(summary["errors"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
