"""Package an offline CPU notebook with the original Rust binary embedded."""
import argparse
import base64
import gzip
import hashlib
import json
from pathlib import Path


def package(folder, kernel_id, binary, run_config):
    folder.mkdir(parents=True, exist_ok=False)
    payload = binary.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    encoded = base64.b64encode(gzip.compress(payload, mtime=0)).decode("ascii")
    launcher = Path(__file__).with_name("kaggle_worker.py").read_text().split(
        'if __name__ == "__main__":', 1
    )[0]
    source = launcher + f"""
import base64
import gzip
import tempfile

puzzles, = Path("/kaggle/input").rglob("puzzles.csv")
with tempfile.TemporaryDirectory() as scratch:
    binary = Path(scratch) / "solver"
    payload = gzip.decompress(base64.b64decode({encoded!r}))
    if hashlib.sha256(payload).hexdigest() != {digest!r}:
        raise ValueError("embedded Rust binary failed its integrity check")
    binary.write_bytes(payload)
    results = Path(scratch) / "results"
    main(binary, puzzles, results, {run_config!r})
    shutil.make_archive("/kaggle/working/run", "zip", results, "run")
"""
    script = "worker.py"
    (folder / script).write_text(source)
    (folder / "kernel-metadata.json").write_text(json.dumps({
        "id": kernel_id,
        "title": "Santa 2026 Independent Rust CPU Search",
        "code_file": script,
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": False,
        "enable_tpu": False,
        "enable_internet": False,
        "competition_sources": ["santa-2026"],
    }, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("kernel_id")
    parser.add_argument("binary", type=Path)
    parser.add_argument("config", type=json.loads)
    args = parser.parse_args()
    package(args.folder, args.kernel_id, args.binary, args.config)
