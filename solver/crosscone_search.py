"""Run bounded native cross-cone search and independently replay every proposal.

python solver/crosscone_search.py PUZZLES INCUMBENT OUTPUT \
    --seconds 5 --workers 4 --seed 124424 --d2 1

OUTPUT must be new. Inputs remain unchanged; candidate.csv preserves the input
on ties/failures. variants.csv and alternatives.jsonl retain validated equal-cost
alternatives. This tool never downloads, uploads, or submits anything.
"""
import argparse
import concurrent.futures as futures
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time

if __package__:
    from .value_set_search import (MAX_BYTES, MAX_STEPS, Processes, atomic_json, audit,
                                   digest, json_bytes, load_inputs, program_hash, replay,
                                   write_programs)
else:
    from value_set_search import (MAX_BYTES, MAX_STEPS, Processes, atomic_json, audit,
                                  digest, json_bytes, load_inputs, program_hash, replay,
                                  write_programs)

HERE = Path(__file__).resolve().parent
NATIVE_FILES = ("crosscone/crosscone.cpp", "crosscone/dag_kernel.hpp",
                "crosscone/global_closure.hpp", "crosscone/local_synth.hpp",
                "crosscone/hot_horner.hpp", "d2/d2_repair.hpp")
BUILD_FLAGS = ["-std=c++20", "-O3"]
SCORED_IDS = {f"scored_{i:04}" for i in range(1, 1001)}
MAX_TIES = 8
MAX_OUTPUT_BYTES = (MAX_TIES + 1) * (MAX_BYTES + 512)
MAX_STDERR_BYTES = 1024 * 1024
TIMEOUT_MULTIPLIER, TIMEOUT_GRACE = 2.0, 5.0


def read_native_sources():
    names = set(NATIVE_FILES)
    for directory in (HERE / "native/crosscone", HERE / "native/d2"):
        names.update(str(path.relative_to(HERE / "native")) for path in directory.glob("*.hpp"))
    return {name: (HERE / "native" / name).read_bytes() for name in sorted(names)}


def build_engine(root, sources):
    """Compile an immutable local source snapshot, never the live working files."""
    build = root / "build"
    snapshot = build / "source"
    for name, data in sources.items():
        path = snapshot / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    temporary, binary = build / "crosscone.tmp", build / "crosscone"
    try:
        command = ["g++", *BUILD_FLAGS, str(snapshot / "crosscone/crosscone.cpp"), "-o", str(temporary)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=120)
        (build / "compiler.log").write_text(result.stdout + result.stderr)
        if result.returncode:
            raise ValueError("native build failed; see build/compiler.log")
        version = subprocess.run(["g++", "--version"], check=True, capture_output=True,
                                 text=True, timeout=10).stdout.splitlines()
        if not version:
            raise ValueError("compiler did not report its version")
        metadata = {"sha256": digest(temporary.read_bytes()), "compiler": version[0],
                    "flags": BUILD_FLAGS, "source_sha256": {k: digest(v) for k, v in sources.items()}}
        os.replace(temporary, binary)
        return binary, metadata
    finally:
        temporary.unlink(missing_ok=True)


class NativeProcesses(Processes):
    """Bound native wall time and file-backed output; kill the process group."""
    def execute_job(self, command, data, directory, timeout):
        input_path, output_path, error_path = (directory / name for name in ("input.txt", "stdout.txt", "stderr.txt"))
        input_path.write_text(data)
        with input_path.open("rb") as source, output_path.open("wb") as output, error_path.open("wb") as error:
            with subprocess.Popen(command, stdin=source, stdout=output, stderr=error,
                                  start_new_session=True) as process:
                with self.lock:
                    self.active.add(process)
                    if self.stopped.is_set():
                        self.kill(process)
                deadline = time.monotonic() + timeout
                try:
                    while process.poll() is None:
                        if self.stopped.is_set():
                            raise InterruptedError("search interrupted")
                        if time.monotonic() >= deadline:
                            raise TimeoutError("native process exceeded its hard timeout")
                        if output_path.stat().st_size > MAX_OUTPUT_BYTES or error_path.stat().st_size > MAX_STDERR_BYTES:
                            raise ValueError("native output exceeded byte limit")
                        time.sleep(0.02)
                    if self.stopped.is_set():
                        raise InterruptedError("search interrupted")
                    code = process.returncode
                finally:
                    if process.poll() is None:
                        self.kill(process)
                    process.wait()
                    with self.lock:
                        self.active.discard(process)
        with output_path.open("rb") as source:
            stdout = source.read(MAX_OUTPUT_BYTES + 1)
        with error_path.open("rb") as source:
            stderr = source.read(MAX_STDERR_BYTES + 1)
        if len(stdout) > MAX_OUTPUT_BYTES or len(stderr) > MAX_STDERR_BYTES:
            raise ValueError("native output exceeded byte limit")
        return code, stdout, stderr


def value_hash(puzzle, program):
    """Fingerprint the historical numeric value set of an already replayed program."""
    registers = puzzle["starting_values"] + [0] * (48 - len(puzzle["starting_values"]))
    values = set(puzzle["starting_values"])
    for op, a, b, output in program:
        x, y = registers[a], registers[b]
        result = x + y if op == "+" else x - y if op == "-" else x * y if op == "*" else x // y
        registers[output] = result
        values.add(result)
    return digest(json_bytes(sorted(values)))


def parse_output(stdout, stderr, puzzle, original_length, d2):
    """Validate the entire native batch before returning ANY usable proposal.

    A winning batch has up to nine R blocks of the same strictly shorter length.
    Otherwise it has up to eight V blocks exactly matching the original length.
    All headers retain the original input length. Mixed/partial batches fail.
    """
    if len(stdout) > MAX_OUTPUT_BYTES or len(stderr) > MAX_STDERR_BYTES:
        raise ValueError("native output exceeded byte limit")
    text, errors = stdout.decode("utf-8"), stderr.decode("utf-8")
    lines = text.strip().splitlines() if text.strip() else []
    cursor, blocks, tag, final_length = 0, [], None, original_length
    while cursor < len(lines):
        fields = lines[cursor].split()
        cursor += 1
        if len(fields) != 4:
            raise ValueError("malformed native result header")
        kind, ident, old, count = fields
        old, count = int(old), int(count)
        if kind not in ("R", "V") or ident != puzzle["id"] or old != original_length:
            raise ValueError("native result identity/tag mismatch")
        if not 0 <= count <= MAX_STEPS or cursor + count > len(lines):
            raise ValueError("invalid or truncated native program")
        if (kind == "R" and count >= original_length) or (kind == "V" and count != original_length):
            raise ValueError("native tag does not match strict improvement or tie")
        if tag is not None and (kind != tag or count != final_length):
            raise ValueError("mixed native tags or inconsistent final-best lengths")
        tag, final_length = kind, count
        program = []
        for line in lines[cursor:cursor + count]:
            instruction = line.split()
            if len(instruction) != 4:
                raise ValueError("malformed native instruction")
            program.append([instruction[0], *(int(n) for n in instruction[1:])])
        cursor += count
        replay(puzzle, program)
        blocks.append(program)
        if len(blocks) > MAX_TIES + (kind == "R"):
            raise ValueError("too many native result blocks")
    records = [line[len("CROSSCONE_STATS "):] for line in errors.splitlines()
               if line.startswith("CROSSCONE_STATS ")]
    if len(records) != 1:
        raise ValueError("expected exactly one native statistics record")
    statistics = json.loads(records[0])
    expected = {"schema": 1, "id": puzzle["id"], "d2": d2,
                "seed_cost": original_length, "best_cost": final_length}
    if not isinstance(statistics, dict) or any(type(statistics.get(k)) is not type(v) or statistics.get(k) != v
                                             for k, v in expected.items()):
        raise ValueError("native statistics identity/cost mismatch")
    for key, value in statistics.items():
        if key in expected:
            continue
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("invalid native statistics counter")
    distinct, seen = [], set()
    for program in blocks:
        signature = value_hash(puzzle, program)
        if signature not in seen:
            seen.add(signature)
            distinct.append({"program": program, "program_sha256": program_hash(program), "values_sha256": signature})
    return tag, distinct, statistics


def native_input(puzzle, program):
    starts, targets = puzzle["starting_values"], puzzle["targets"]
    header = ["P", puzzle["id"], len(starts), *starts, len(targets), *targets,
              puzzle["value_limit"], 48, len(program)]
    return " ".join(map(str, header)) + "\n" + "".join(f"{op} {a} {b} {out}\n" for op, a, b, out in program)


def run_job(root, binary, manifest, index, puzzle, original, processes):
    ident, settings = puzzle["id"], manifest["identity"]["search"]
    seed = settings["seed"] + int(ident.removeprefix("scored_")) * 1009
    record = {"id": ident, "index": index, "seed": seed, "d2": settings["d2"],
              "input_sha256": program_hash(original), "input_length": len(original),
              "run_sha256": manifest["fingerprint"], "engine_sha256": manifest["engine"]["sha256"],
              "status": "error", "tag": None, "outputs": [], "statistics": None, "returncode": None}
    directory = root / "jobs" / f"{index:05d}"
    directory.mkdir(parents=True)
    started = time.monotonic()
    try:
        command = [str(binary), "--time", str(settings["seconds"]), "--seed", str(seed),
                   "--d2", str(settings["d2"]), "--max-ties", str(MAX_TIES),
                   "--min-cut", str(settings["min_cut"]), "--max-cut", str(settings["max_cut"])]
        timeout = settings["seconds"] * TIMEOUT_MULTIPLIER + TIMEOUT_GRACE
        code, stdout, stderr = processes.execute_job(command, native_input(puzzle, original), directory, timeout)
        record.update(returncode=code, stdout_sha256=digest(stdout), stderr_sha256=digest(stderr),
                      stderr_tail=stderr[-8192:].decode("utf-8", errors="replace"))
        if code:
            raise ValueError(f"native process exited with status {code}")
        tag, outputs, statistics = parse_output(stdout, stderr, puzzle, len(original), settings["d2"])
        record.update(status="ok" if outputs else "no_result", tag=tag, outputs=outputs, statistics=statistics)
    except InterruptedError as error:
        record.update(status="interrupted", error=str(error))
    except TimeoutError as error:
        record.update(status="timeout", error=str(error))
    except (OSError, ValueError, RecursionError, OverflowError) as error:
        record["error"] = str(error)
    record["elapsed_seconds"] = time.monotonic() - started
    atomic_json(root / "checkpoints" / f"{index:05d}.json", record, compact=True)
    return record


def search(root, binary, manifest, puzzles, originals, workers):
    processes, records, interrupted = NativeProcesses(), [], False
    pending = iter(enumerate(manifest["identity"]["search"]["ids"]))
    with futures.ThreadPoolExecutor(max_workers=workers) as pool:
        active = set()
        def fill():
            while len(active) < workers and not processes.stopped.is_set():
                try:
                    index, ident = next(pending)
                except StopIteration:
                    break
                active.add(pool.submit(run_job, root, binary, manifest, index, puzzles[ident], originals[ident], processes))
        try:
            fill()
            while active:
                done, active = futures.wait(active, return_when=futures.FIRST_COMPLETED)
                for future in done:
                    records.append(future.result())
                fill()
        except KeyboardInterrupt:
            interrupted = True
            processes.cancel()
            records.extend(future.result() for future in active)
        except BaseException:
            processes.cancel()
            raise
    return sorted(records, key=lambda r: r["index"]), interrupted


def write_alternatives(path, records):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".alternatives-", delete=False) as output:
            temporary = Path(output.name)
            for record in records:
                if record["status"] != "ok":
                    continue
                for alternative in record["outputs"]:
                    output.write(json.dumps({"id": record["id"], "tag": record["tag"], **alternative},
                                            separators=(",", ":")) + "\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run(args):
    started = time.monotonic()
    if not math.isfinite(args.seconds) or not 0 < args.seconds <= 86400:
        raise ValueError("--seconds must be finite and in (0, 86400]")
    if not 1 <= args.workers <= 64 or not 0 <= args.seed < 2**63 or args.d2 not in (0, 1):
        raise ValueError("invalid workers (1..64), seed (0..2^63-1), or D2 mode (0/1)")
    if not 1 <= args.min_cut <= args.max_cut <= 32:
        raise ValueError("cuts must satisfy 1 <= --min-cut <= --max-cut <= 32")
    root = args.output
    if root.exists() or root.is_symlink():
        raise ValueError("output directory must not already exist")
    puzzles_path, incumbent_path = args.puzzles.resolve(strict=True), args.incumbent.resolve(strict=True)
    input_hashes = {"puzzles_sha256": digest(puzzles_path.read_bytes()), "incumbent_sha256": digest(incumbent_path.read_bytes())}
    puzzles, originals = load_inputs(puzzles_path, incumbent_path)
    if set(puzzles) != SCORED_IDS:
        raise ValueError("expected exactly scored_0001 through scored_1000")
    selected = sorted(puzzles) if args.ids is None else args.ids.split(",")
    if not selected or len(set(selected)) != len(selected) or not set(selected) <= puzzles.keys():
        raise ValueError("--ids must contain distinct scored IDs present in the complete input")
    sources = read_native_sources()
    identity = {"schema": 1, "inputs": input_hashes, "native_source_sha256": {k: digest(v) for k, v in sources.items()},
                "wrapper_sha256": digest(Path(__file__).read_bytes()), "validator_sha256": digest((HERE / "value_set_search.py").read_bytes()),
                "audit_sha256": digest((HERE / "audit.py").read_bytes()), "build_flags": BUILD_FLAGS,
                "search": {"seconds": args.seconds, "seed": args.seed, "seed_formula": "base_seed + scored_numeric_id * 1009",
                           "d2": args.d2, "min_cut": args.min_cut, "max_cut": args.max_cut,
                           "ids": sorted(selected), "max_ties": MAX_TIES}}
    manifest = {"identity": identity, "fingerprint": digest(json_bytes(identity)), "workers": args.workers, "engine": None}
    root.parent.mkdir(parents=True, exist_ok=True)
    root.mkdir(exist_ok=False)
    (root / ".gitignore").write_text("*\n")
    atomic_json(root / "manifest.json", manifest)
    binary, metadata = build_engine(root, sources)
    manifest["engine"] = metadata
    atomic_json(root / "manifest.json", manifest)
    records, interrupted = search(root, binary, manifest, puzzles, originals, args.workers)
    best, variants = originals.copy(), originals.copy()
    for record in records:
        if record["status"] != "ok":
            continue
        ident, outputs = record["id"], record["outputs"]
        if record["tag"] == "R":
            proposal = outputs[0]["program"]
            if len(proposal) >= len(best[ident]):
                raise ValueError("internal strict-improvement merge failed")
            best[ident] = proposal
        variants[ident] = outputs[-1]["program"]
        if len(variants[ident]) != len(best[ident]):
            raise ValueError("internal variant-length mismatch")
    if input_hashes != {"puzzles_sha256": digest(puzzles_path.read_bytes()), "incumbent_sha256": digest(incumbent_path.read_bytes())}:
        raise ValueError("input files changed during search")
    if digest(binary.read_bytes()) != metadata["sha256"]:
        raise ValueError("native executable changed during search")
    write_programs(root / "candidate.csv", puzzles_path, best)
    write_programs(root / "variants.csv", puzzles_path, variants)
    write_alternatives(root / "alternatives.jsonl", records)
    count, total = audit(puzzles_path, root / "candidate.csv")
    variant_count, variant_total = audit(puzzles_path, root / "variants.csv")
    baseline = sum(map(len, originals.values()))
    if count != 1000 or variant_count != 1000 or variant_total != total or total > baseline:
        raise ValueError("internal complete-submission/nonregression check failed")
    counters = {}
    for record in records:
        for key, value in (record["statistics"] or {}).items():
            if key not in ("schema", "id", "d2", "seed_cost", "best_cost", "elapsed_seconds"):
                counters[key] = counters.get(key, 0) + value
    summary = {"baseline": baseline, "total": total, "saved": baseline - total, "puzzles": count,
               "selected_puzzles": len(selected), "completed_jobs": len(records), "pending_jobs": len(selected) - len(records),
               "improved_puzzles": sum(len(best[k]) < len(originals[k]) for k in originals),
               "valid_returns": sum(len(r["outputs"]) for r in records), "neutral_puzzles": sum(r["tag"] == "V" for r in records),
               "no_result": sum(r["status"] == "no_result" for r in records),
               "errors": sum(r["status"] in ("error", "timeout") for r in records),
               "error_details": [{"id": r["id"], "status": r["status"], "error": r.get("error", "")} for r in records if r["status"] in ("error", "timeout", "interrupted")],
               "interrupted": interrupted, "d2": args.d2, "workers": args.workers,
               "native_counters": counters, "wall_seconds": time.monotonic() - started,
               "worker_wall_seconds": sum(r["elapsed_seconds"] for r in records),
               "run_sha256": manifest["fingerprint"], "engine_sha256": metadata["sha256"],
               "candidate_sha256": digest((root / "candidate.csv").read_bytes()),
               "variants_sha256": digest((root / "variants.csv").read_bytes()),
               "alternatives_sha256": digest((root / "alternatives.jsonl").read_bytes())}
    atomic_json(root / "summary.json", summary)
    return summary


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("puzzles", type=Path)
    result.add_argument("incumbent", type=Path)
    result.add_argument("output", type=Path)
    result.add_argument("--seconds", type=float, default=5)
    result.add_argument("--workers", type=int, default=4)
    result.add_argument("--seed", type=int, default=124424)
    result.add_argument("--d2", type=int, choices=(0, 1), default=0)
    result.add_argument("--min-cut", type=int, default=3, help="minimum cone size (default: 3)")
    result.add_argument("--max-cut", type=int, default=8, help="maximum cone size (default: 8)")
    result.add_argument("--ids", help="comma-separated scored IDs; full valid inputs are still required")
    return result


def main(argv=None):
    command = parser()
    try:
        summary = run(command.parse_args(argv))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        command.error(str(error))
    print(json.dumps(summary, sort_keys=True))
    return int(summary["errors"] > 0 or summary["interrupted"])


if __name__ == "__main__":
    raise SystemExit(main())
