import csv
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import value_set_search as search


class ValueSetSearch(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.puzzles = self.root / "puzzles.csv"
        self.incumbent = self.root / "incumbent.csv"
        self.puzzle_rows = [
            ["alpha", "[3]", "[6]", "100", "48"],
            ["beta", "[4]", "[8]", "100", "48"],
        ]
        self.originals = {
            "alpha": [["/", 0, 0, 1], ["+", 0, 0, 2]],
            "beta": [["+", 0, 0, 1]],
        }
        self.write_puzzles(self.puzzle_rows)
        self.write_incumbent(list(self.originals.items()))

    def write_puzzles(self, rows):
        with self.puzzles.open("w", newline="") as output:
            csv.writer(output).writerows([
                ["id", "starting_values", "targets", "value_limit", "registers"], *rows,
            ])

    def write_incumbent(self, rows):
        with self.incumbent.open("w", newline="") as output:
            writer = csv.writer(output)
            writer.writerow(["id", "program"])
            writer.writerows((ident, json.dumps(program)) for ident, program in rows)

    def arguments(self, name, *flags):
        return search.parser().parse_args([
            str(self.puzzles), str(self.incumbent), str(self.root / name), *flags,
        ])

    def fake_engine(self, body):
        executable = self.root / "fake-engine"
        executable.write_text(f"#!{sys.executable}\n" + """
import json, pathlib, subprocess, sys, time
lines = sys.stdin.read().splitlines()
header = lines[0].split()
ident, old = header[1], int(header[-1])
program = [[row[0], *(int(v) for v in row[1:])] for row in (line.split() for line in lines[1:])]
def emit(result, tag=None):
    tag = tag or ('R' if len(result) < old else 'V')
    print(f'{tag} {ident} {old} {len(result)}')
    for row in result:
        print(*row)
""" + body + "\n")
        executable.chmod(0o755)
        return executable, {"sha256": search.digest(executable.read_bytes()), "compiler": "test", "flags": []}

    def launch(self, name, body, *flags):
        engine = self.fake_engine(body)
        with patch.object(search, "ensure_engine", return_value=engine), redirect_stdout(io.StringIO()):
            return search.run(self.arguments(name, "--seconds", "0.01", "--workers", "1", *flags))

    def programs(self, name, filename="candidate.csv"):
        with (self.root / name / filename).open(newline="") as source:
            return {row["id"]: json.loads(row["program"]) for row in csv.DictReader(source)}

    def test_input_ids_are_complete_and_duplicates_are_rejected(self):
        self.write_puzzles(self.puzzle_rows + [self.puzzle_rows[0]])
        with self.assertRaisesRegex(ValueError, "duplicate ID"):
            search.load_inputs(self.puzzles, self.incumbent)
        self.write_puzzles(self.puzzle_rows)
        self.write_incumbent(list(self.originals.items()) + [("alpha", self.originals["alpha"])])
        with self.assertRaisesRegex(ValueError, "duplicate ID"):
            search.load_inputs(self.puzzles, self.incumbent)
        self.write_incumbent([("alpha", self.originals["alpha"])])
        with self.assertRaisesRegex(ValueError, "IDs differ"):
            search.load_inputs(self.puzzles, self.incumbent)
        self.write_puzzles([["scored_0001", "[3]", "[6]", "100", "48"]])
        with self.assertRaisesRegex(ValueError, "exactly scored_0001 through scored_1000"):
            search.load_inputs(self.puzzles, self.incumbent)

    def test_strict_input_schema_and_trailing_arithmetic(self):
        for values in ("[true]", "[0]", "[101]", "[]"):
            with self.subTest(values=values):
                self.write_puzzles([["alpha", values, "[6]", "100", "48"]])
                with self.assertRaises(ValueError):
                    search.load_inputs(self.puzzles, self.incumbent)
        puzzle = {"starting_values": [3], "targets": [6], "value_limit": 100}
        for program in (
            [["+", 0, 0, 1], ["/", 0, 1, 2]],
            [["+", 0, 0, 1], ["-", 1, 1, 2]],
            [["+", False, 0, 1]], [["+", 0, 47, 1]], [["+", 0, 0, 48]],
        ):
            with self.subTest(program=program), self.assertRaises(ValueError):
                search.replay(puzzle, program)

    def test_invalid_partial_or_regressing_output_preserves_incumbent(self):
        original_bytes = self.incumbent.read_bytes()
        bodies = [
            "print(f'R {ident} {old} 1\\n/ 0 0 1')",  # misses target
            "print(f'R wrong {old} 1\\n+ 0 0 1')",
            "print(f'V {ident} {old} 2\\n+ 0 0 1')",  # truncated
            "emit([['+',0,0,1], ['/',0,0,2], ['+',0,0,3]])",  # regression
            "emit([['+',0,0,1]]); sys.exit(7)",
            "print('unexpected output')",
        ]
        for index, body in enumerate(bodies):
            with self.subTest(index=index):
                summary = self.launch(f"invalid-{index}", body, "--ids", "alpha")
                self.assertEqual(summary["errors"], 1)
                self.assertEqual(summary["saved"], 0)
                self.assertEqual(self.programs(f"invalid-{index}"), self.originals)
                self.assertEqual(self.incumbent.read_bytes(), original_bytes)

    def test_empty_output_is_a_completed_no_result_with_full_fallback(self):
        summary = self.launch("empty", "pass", "--ids", "alpha")
        self.assertEqual(summary["completed_jobs"], 1)
        self.assertEqual(summary["no_result"], 1)
        self.assertEqual(summary["errors"], 0)
        self.assertEqual(self.programs("empty"), self.originals)

    def test_equal_length_variant_is_used_in_next_round_but_does_not_replace_best(self):
        body = """
if program[0][0] == '/':
    emit([['+',0,0,3], ['/',0,0,4]])
else:
    emit([['+',0,0,5]])
"""
        once = self.launch("one-round", body, "--ids", "alpha")
        self.assertEqual(once["saved"], 0)
        self.assertEqual(once["equal_length_variants"], 1)
        self.assertEqual(self.programs("one-round"), self.originals)
        self.assertEqual(self.programs("one-round", "variants.csv")["alpha"][0], ["+", 0, 0, 3])
        twice = self.launch("two-rounds", body, "--ids", "alpha", "--rounds", "2")
        self.assertEqual(twice["saved"], 1)
        self.assertEqual(twice["completed_jobs"], 2)
        self.assertEqual(self.programs("two-rounds")["alpha"], [["+", 0, 0, 5]])
        self.assertEqual(self.programs("two-rounds")["beta"], self.originals["beta"])

    def test_collect_rebuilds_from_completed_checkpoints_without_an_engine(self):
        self.launch("collect", "emit([['+',0,0,7]])", "--ids", "alpha", "--seed", "23")
        (self.root / "collect" / "candidate.csv").write_text("discard this stale output")
        with patch.object(search, "ensure_engine", side_effect=AssertionError("collect built engine")), \
                patch.object(search, "search", side_effect=AssertionError("collect launched search")):
            summary = search.run(self.arguments("collect", "--collect", "--workers", "3", "--budget", "0",
                                                "--target-instructions", "2"))
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["saved"], 1)
        self.assertEqual(summary["pending_jobs"], 0)
        self.assertEqual(set(self.programs("collect")), {"alpha", "beta"})

    def test_resume_rejects_changed_input_source_or_search_configuration(self):
        self.launch("resume", "emit(program)", "--ids", "alpha")
        with self.assertRaisesRegex(ValueError, "resume mismatch"):
            search.run(self.arguments("resume", "--seconds", "2"))
        original_bytes = self.incumbent.read_bytes()
        self.incumbent.write_bytes(original_bytes + b"\n")
        with self.assertRaisesRegex(ValueError, "resume mismatch"):
            search.run(self.arguments("resume", "--collect"))
        self.incumbent.write_bytes(original_bytes)
        changed = self.root / "changed.cpp"
        changed.write_text("// different engine source\n")
        with patch.object(search, "SOURCE", changed), self.assertRaisesRegex(ValueError, "resume mismatch"):
            search.run(self.arguments("resume", "--collect"))

    def test_collect_rejects_modified_checkpoint_program_or_lineage(self):
        self.launch("tamper", "emit([['+',0,0,1]])", "--ids", "alpha")
        path = search.checkpoint_path(self.root / "tamper", 0, 0)
        record = json.loads(path.read_text())
        bad = dict(record, input_sha256="wrong")
        path.write_text(json.dumps(bad))
        with self.assertRaisesRegex(ValueError, "identity or input-program mismatch"):
            search.run(self.arguments("tamper", "--collect"))
        bad = dict(record, program=[["/", 0, 0, 1]])
        path.write_text(json.dumps(bad))
        with self.assertRaisesRegex(ValueError, "missing targets"):
            search.run(self.arguments("tamper", "--collect"))

    def test_budget_kills_process_group_and_leaves_a_resumable_job(self):
        body = "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(5)']); time.sleep(5)"
        started = time.monotonic()
        summary = self.launch("timeout", body, "--ids", "alpha", "--budget", "0.15")
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(summary["interrupted_jobs"], 1)
        self.assertEqual(summary["completed_jobs"], 0)
        self.assertEqual(summary["pending_jobs"], 1)
        self.assertEqual(self.programs("timeout"), self.originals)
        with patch.object(search, "ensure_engine", side_effect=AssertionError("collect built engine")):
            collected = search.run(self.arguments("timeout", "--collect"))
        self.assertEqual(collected["pending_jobs"], 1)

    def test_budget_and_target_can_stop_before_building(self):
        for name, flags in (("zero-budget", ["--budget", "0"]), ("already-target", ["--target-instructions", "3"])):
            with self.subTest(name=name), patch.object(search, "ensure_engine", side_effect=AssertionError("unexpected build")):
                summary = search.run(self.arguments(name, *flags))
                self.assertEqual(summary["saved"], 0)
                self.assertEqual(summary["completed_jobs"], 0)
                self.assertEqual(self.programs(name), self.originals)

    def test_budget_interrupted_job_resumes_with_changed_workers_and_budget(self):
        engine = self.fake_engine("time.sleep(0.15); emit(program)")
        with patch.object(search, "ensure_engine", return_value=engine):
            first = search.run(self.arguments("continue", "--seconds", "0.01", "--workers", "1",
                                               "--ids", "alpha", "--budget", "0.03"))
            self.assertEqual(first["pending_jobs"], 1)
            second = search.run(self.arguments("continue", "--workers", "2", "--budget", "2"))
        self.assertEqual(second["completed_jobs"], 1)
        self.assertEqual(second["pending_jobs"], 0)
        self.assertEqual(second["interrupted_jobs"], 0)
        self.assertEqual(self.programs("continue"), self.originals)

    def test_maximum_length_program_survives_checkpoint_and_collect(self):
        self.originals["alpha"] = [["+", 0, 0, 1]] * search.MAX_STEPS
        self.write_incumbent(list(self.originals.items()))
        first = self.launch("large", "emit(program)", "--ids", "alpha")
        second = search.run(self.arguments("large", "--collect"))
        self.assertEqual(first["completed_jobs"], 1)
        self.assertEqual(second["total"], search.MAX_STEPS + 1)
        self.assertEqual(self.programs("large"), self.originals)

    def test_unrecorded_binary_is_rebuilt_after_interrupted_publication(self):
        root = self.root / "interrupted-build"
        (root / "build").mkdir(parents=True)
        binary = root / "build" / "triwalk"
        binary.write_bytes(b"unrecorded binary must not be trusted")

        def compile_source(command, **_):
            if "--version" in command:
                return subprocess.CompletedProcess(command, 0, stdout="test compiler\n", stderr="")
            self.assertEqual(command, ["g++", *search.BUILD_FLAGS, str(search.SOURCE), "-o", str(root / "build" / "triwalk.tmp")])
            Path(command[-1]).write_bytes(b"fresh compilation of pinned source")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with patch.object(search.subprocess, "run", side_effect=compile_source) as compiler:
            result, metadata = search.ensure_engine(root, {"engine": None})
        self.assertEqual(compiler.call_count, 2)
        self.assertEqual(result, binary)
        self.assertEqual(binary.read_bytes(), b"fresh compilation of pinned source")
        self.assertEqual(metadata["sha256"], search.digest(binary.read_bytes()))


if __name__ == "__main__":
    unittest.main()
