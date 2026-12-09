"""Merge exactly replayed improvements from explicitly versioned public ZIPs.

python solver/public_portfolio.py PUZZLES INCUMBENT RUN_DIR \
    --source owner/dataset-slug@822
python solver/public_portfolio.py PUZZLES INCUMBENT RUN_DIR \
    --archive owner/dataset-slug@822 downloaded.zip

Archive members are read as data, never extracted or executed. The requested
version and archive hash are recorded; the server's version tag is not certified.
"""
import argparse
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
import zlib

if __package__:
    from .audit import audit
    from .value_set_search import load_inputs, replay
else:
    from audit import audit
    from value_set_search import load_inputs, replay

HERE = Path(__file__).resolve().parent
MAX_PROGRAM_BYTES = 131072
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_MEMBER_BYTES = 32 * 1024 * 1024
MAX_EXPANDED_CSV_BYTES = 256 * 1024 * 1024
MAX_MEMBERS = 10000
MAX_ROWS_PER_MEMBER = 200000
MAX_SOURCES = 32
CHUNK = 1024 * 1024
SCORED_IDS = {f"scored_{i:04}" for i in range(1, 1001)}
SOURCE_PATTERN = re.compile(r"([A-Za-z0-9][A-Za-z0-9_-]{0,127})/([A-Za-z0-9][A-Za-z0-9_-]{0,127})@([1-9][0-9]{0,8})\Z")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def canonical_program(program):
    return json.dumps(program, separators=(",", ":"), allow_nan=False)


def source_identity(text):
    match = SOURCE_PATTERN.fullmatch(text)
    if not match:
        raise ValueError("source must be owner/dataset-slug@VERSION with an explicit positive numeric version")
    owner, slug, version = match.groups()
    return {"identity": text, "owner": owner, "slug": slug, "requested_version": int(version),
            "requested_url": f"https://www.kaggle.com/api/v1/datasets/download/{owner}/{slug}?datasetVersionNumber={version}",
            "upstream_version_independently_verified": False}


def atomic_bytes(path, data):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, prefix=".tmp-", delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def json_data(value):
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def limited_copy(source, destination, maximum):
    """Copy at most maximum bytes; discard the temporary on any failure."""
    temporary = None
    count = 0
    digest = hashlib.sha256()
    try:
        with tempfile.NamedTemporaryFile("wb", dir=destination.parent, prefix=".download-", delete=False) as output:
            temporary = Path(output.name)
            while True:
                data = source.read(min(CHUNK, maximum - count + 1))
                if not data:
                    break
                count += len(data)
                if count > maximum:
                    raise ValueError(f"archive exceeds {maximum} byte limit")
                digest.update(data)
                output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, destination)
        return count, digest.hexdigest()
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def acquire_archive(spec, local_path, destination, timeout):
    if local_path is not None:
        path = Path(local_path).resolve(strict=True)
        if path.stat().st_size > MAX_ARCHIVE_BYTES:
            raise ValueError(f"archive exceeds {MAX_ARCHIVE_BYTES} byte limit")
        with path.open("rb") as source:
            size, digest = limited_copy(source, destination, MAX_ARCHIVE_BYTES)
        return {"acquisition": "local_archive", "local_path": str(path), "bytes": size, "sha256": digest}
    request = urllib.request.Request(spec["requested_url"], method="GET",
                                     headers={"User-Agent": "Santa2026-public-portfolio/1", "Accept": "application/zip"})
    with urllib.request.urlopen(request, timeout=timeout) as source:
        size, digest = limited_copy(source, destination, MAX_ARCHIVE_BYTES)
    return {"acquisition": "public_download", "bytes": size, "sha256": digest}


def safe_member(info):
    name = info.filename
    parts = name.split("/")
    mode = (info.external_attr >> 16) & 0xFFFF
    kind = stat.S_IFMT(mode)
    return (bool(name) and not PurePosixPath(name).is_absolute() and "\\" not in name
            and ":" not in name and not any(part in ("", ".", "..") for part in parts)
            and not any(ord(char) < 32 or ord(char) == 127 for char in name)
            and kind in (0, stat.S_IFREG))


def scan_csv(raw, member, spec, puzzles, best, winners):
    text = raw.decode("utf-8-sig")
    csv.field_size_limit(MAX_PROGRAM_BYTES)
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    header = reader.fieldnames or []
    if not {"id", "program"} <= set(header):
        member["status"] = "not_program_csv"
        return
    if len(header) != len(set(header)):
        raise ValueError("duplicate CSV column names")
    member.update(status="scanned", rows=0, duplicate_id_rows=0, unknown_id_rows=0,
                  invalid_rows=0, invalid_shorter_rows=0, non_shorter_rows=0, accepted_rows=0)
    seen = set()
    samples = []
    for number, row in enumerate(reader, 1):
        if number > MAX_ROWS_PER_MEMBER:
            raise ValueError(f"CSV exceeds {MAX_ROWS_PER_MEMBER} data-row limit")
        member["rows"] += 1
        ident = row.get("id")
        if ident in seen:
            member["duplicate_id_rows"] += 1
        seen.add(ident)
        if None in row or row.get("program") is None or ident is None:
            member["invalid_rows"] += 1
            continue
        if ident not in puzzles:
            member["unknown_id_rows"] += 1
            continue
        try:
            if len(row["program"].encode()) > MAX_PROGRAM_BYTES:
                raise ValueError("program cell exceeds byte limit")
            program = json.loads(row["program"])
            if not isinstance(program, list):
                raise ValueError("program must be a JSON list")
        except (ValueError, RecursionError) as error:
            member["invalid_rows"] += 1
            if len(samples) < 8:
                samples.append({"data_row": number, "id": ident, "error": str(error)[:300]})
            continue
        if len(program) >= len(best[ident]):
            member["non_shorter_rows"] += 1
            continue
        try:
            replay(puzzles[ident], program)
        except (ValueError, TypeError, RecursionError) as error:
            member["invalid_shorter_rows"] += 1
            if len(samples) < 8:
                samples.append({"data_row": number, "id": ident, "error": str(error)[:300]})
            continue
        best[ident] = program
        winners[ident] = {"source": spec["identity"], "archive_sha256": spec["sha256"],
                          "member": member["name"], "member_index": member["index"],
                          "member_sha256": member["sha256"], "data_row": number,
                          "program_sha256": sha256(canonical_program(program).encode())}
        member["accepted_rows"] += 1
    if samples:
        member["rejection_samples"] = samples


def scan_archive(path, spec, puzzles, best, winners):
    members = []
    spec["members"] = members
    expanded = 0
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_MEMBERS:
            raise ValueError(f"ZIP exceeds {MAX_MEMBERS} member limit")
        spec["archive_members"] = len(entries)
        for index, info in enumerate(entries):
            if info.is_dir() or not info.filename.lower().endswith(".csv"):
                continue
            member = {"index": index, "name": info.filename, "declared_bytes": info.file_size}
            members.append(member)
            if not safe_member(info):
                member["status"] = "skipped_unsafe_member"
                continue
            if info.flag_bits & 1:
                member["status"] = "skipped_encrypted_member"
                continue
            if info.file_size > MAX_MEMBER_BYTES:
                member["status"] = "skipped_member_size_limit"
                continue
            if expanded + info.file_size > MAX_EXPANDED_CSV_BYTES:
                member["status"] = "skipped_expanded_csv_limit"
                continue
            try:
                with archive.open(info) as source:
                    raw = source.read(MAX_MEMBER_BYTES + 1)
                if len(raw) != info.file_size or len(raw) > MAX_MEMBER_BYTES:
                    raise ValueError("invalid or oversized decompressed member")
                expanded += len(raw)
                member.update(bytes=len(raw), sha256=sha256(raw))
                scan_csv(raw, member, spec, puzzles, best, winners)
            except (ValueError, UnicodeError, csv.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError,
                    EOFError, zlib.error) as error:
                member.update(status="member_error", error=str(error)[:500])
        spec["expanded_csv_bytes"] = expanded


def csv_data(header, rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue().encode()


def run(args):
    started = time.monotonic()
    requested = [(value, None) for value in args.source] + [(value, path) for value, path in args.archive]
    if not requested:
        raise ValueError("at least one explicit --source or --archive is required")
    if len(requested) > MAX_SOURCES:
        raise ValueError(f"at most {MAX_SOURCES} sources may be requested")
    specifications = [(source_identity(value), path) for value, path in requested]
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError("--timeout must be positive and finite")
    root = args.run_dir
    if root.exists() or root.is_symlink():
        raise ValueError("run directory must not already exist")
    puzzles_path, incumbent_path = args.puzzles.resolve(strict=True), args.incumbent.resolve(strict=True)
    input_hashes = {"puzzles_sha256": sha256(puzzles_path.read_bytes()),
                    "incumbent_sha256": sha256(incumbent_path.read_bytes())}
    puzzles, originals = load_inputs(puzzles_path, incumbent_path)
    if set(puzzles) != SCORED_IDS:
        raise ValueError("expected exactly scored_0001 through scored_1000")
    baseline = sum(map(len, originals.values()))
    root.parent.mkdir(parents=True, exist_ok=True)
    root.mkdir(exist_ok=False)
    (root / ".gitignore").write_text("*\n")
    (root / "archives").mkdir()
    best, winners, sources = originals.copy(), {}, []
    for index, (spec, local_path) in enumerate(specifications):
        spec = dict(spec)
        sources.append(spec)
        destination = root / "archives" / f"{index:03d}-v{spec['requested_version']}.zip"
        before = sum(map(len, best.values()))
        try:
            spec.update(acquire_archive(spec, local_path, destination, args.timeout))
            spec["saved_archive"] = str(destination.relative_to(root))
            scan_archive(destination, spec, puzzles, best, winners)
            spec["status"] = "scanned"
        except (OSError, ValueError, urllib.error.URLError, zipfile.BadZipFile) as error:
            spec.update(status="source_error", error=str(error)[:500])
        spec["incremental_saved"] = before - sum(map(len, best.values()))

    candidate_data = csv_data(["id", "program"], ((ident, canonical_program(best[ident])) for ident in sorted(best)))
    # Check the complete proposed CSV before publishing any candidate file.
    with tempfile.NamedTemporaryFile("wb", dir=root, prefix=".audit-", delete=False) as temporary:
        audit_path = Path(temporary.name)
        temporary.write(candidate_data)
    try:
        count, total = audit(puzzles_path, audit_path)
    finally:
        audit_path.unlink(missing_ok=True)
    if input_hashes != {"puzzles_sha256": sha256(puzzles_path.read_bytes()),
                        "incumbent_sha256": sha256(incumbent_path.read_bytes())}:
        raise ValueError("input files changed during the run")
    if count != 1000 or total > baseline or any(len(best[k]) > len(originals[k]) for k in originals):
        raise ValueError("internal complete-submission/nonregression check failed")
    comparison_header = ["id", "before", "after", "saved", "source", "member", "member_index", "data_row", "archive_sha256", "member_sha256", "program_sha256"]
    comparison_rows = []
    for ident in sorted(best):
        winner = winners.get(ident, {})
        comparison_rows.append([ident, len(originals[ident]), len(best[ident]), len(originals[ident]) - len(best[ident]),
                                *(winner.get(key, "") for key in comparison_header[4:-1]),
                                sha256(canonical_program(best[ident]).encode())])
    comparison_data = csv_data(comparison_header, comparison_rows)
    provenance = {"schema": 1, "inputs": input_hashes,
                  "importer_sha256": sha256(Path(__file__).read_bytes()),
                  "validator_sha256": sha256((HERE / "value_set_search.py").read_bytes()),
                  "audit_sha256": sha256((HERE / "audit.py").read_bytes()),
                  "version_note": "Version numbers and URLs record the explicit request or local-archive label. Archive bytes are hashed; the upstream version tag is not independently verified.",
                  "sources": sources}
    provenance_data = json_data(provenance)
    members = [member for source in sources for member in source.get("members", [])]
    summary = {"baseline": baseline, "total": total, "saved": baseline - total, "puzzles": count,
               "improved_puzzles": len(winners), "requested_sources": len(sources),
               "source_errors": sum(source["status"] == "source_error" for source in sources),
               "member_errors": sum(member["status"] == "member_error" for member in members),
               "scanned_program_csvs": sum(member["status"] == "scanned" for member in members),
               "rows": sum(member.get("rows", 0) for member in members),
               "invalid_shorter_rows": sum(member.get("invalid_shorter_rows", 0) for member in members),
               "candidate_sha256": sha256(candidate_data), "comparison_sha256": sha256(comparison_data),
               "provenance_sha256": sha256(provenance_data), "wall_seconds": time.monotonic() - started,
               "limits": {"archive_bytes": MAX_ARCHIVE_BYTES, "member_bytes": MAX_MEMBER_BYTES,
                          "expanded_csv_bytes_per_archive": MAX_EXPANDED_CSV_BYTES, "members_per_archive": MAX_MEMBERS,
                          "rows_per_member": MAX_ROWS_PER_MEMBER, "sources": MAX_SOURCES},
               "upstream_version_independently_verified": False}
    atomic_bytes(root / "candidate.csv", candidate_data)
    atomic_bytes(root / "comparison.csv", comparison_data)
    atomic_bytes(root / "provenance.json", provenance_data)
    atomic_bytes(root / "summary.json", json_data(summary))
    return summary


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("puzzles", type=Path)
    result.add_argument("incumbent", type=Path)
    result.add_argument("run_dir", type=Path)
    result.add_argument("--source", action="append", default=[], metavar="OWNER/SLUG@VERSION")
    result.add_argument("--archive", action="append", nargs=2, default=[], metavar=("OWNER/SLUG@VERSION", "ZIP"))
    result.add_argument("--timeout", type=float, default=30, help="public-download socket timeout in seconds")
    return result


def main(argv=None):
    command = parser()
    try:
        summary = run(command.parse_args(argv))
    except (OSError, ValueError, csv.Error) as error:
        command.error(str(error))
    print(json.dumps(summary, sort_keys=True))
    return int(summary["source_errors"] > 0 or summary["member_errors"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
