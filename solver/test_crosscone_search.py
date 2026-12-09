import csv
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import crosscone_search as search


class CrossconeSearch(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.puzzles, self.incumbent = self.root / "puzzles.csv", self.root / "incumbent.csv"
        self.ids = [f"scored_{i:04}" for i in range(1, 1001)]
        self.original = [["/", 0, 0, 1], ["/", 0, 0, 2], ["+", 0, 0, 3]]
        self.shorter = [["*", 0, 0, 1], ["-", 1, 0, 2]]
        self.other_shorter = [["+", 0, 0, 1], ["/", 1, 0, 2]]
        self.tie = [["*", 0, 0, 1], ["-", 1, 0, 2], ["+", 1, 0, 3]]
        self.sources = {name: ("// snapshot " + name + "\n").encode() for name in search.NATIVE_FILES}
        with self.puzzles.open("w", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(["id", "starting_values", "targets", "value_limit", "registers"])
            writer.writerows((ident, "[3]", "[6]", "100", 48) for ident in self.ids)
        self.write_incumbent(self.ids)

    def write_incumbent(self, ids):
        with self.incumbent.open("w", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(["id", "program"])
            writer.writerows((ident, json.dumps(self.original)) for ident in ids)

    def arguments(self, name, *flags):
        return search.parser().parse_args([str(self.puzzles), str(self.incumbent), str(self.root / name),
                                          "--seconds", "0.01", "--workers", "1", *map(str, flags)])

    def fake_engine(self, body):
        path = self.root / "fake-engine"
        path.write_text(f"#!{sys.executable}\n" + """
import json, pathlib, subprocess, sys, time
lines = sys.stdin.read().splitlines()
header = lines[0].split()
ident, old = header[1], int(header[-1])
d2 = int(sys.argv[sys.argv.index('--d2')+1])
outputs=[]
stats_update={}
NO_STATS=False
def emit(program, tag=None):
    tag=tag or ('R' if len(program)<old else 'V')
    outputs.append((tag,len(program)))
    print(f'{tag} {ident} {old} {len(program)}')
    for row in program: print(*row)
""" + body + """
if not NO_STATS:
    statistics={'schema':1,'id':ident,'d2':d2,'seed_cost':old,
                'best_cost':min([n for tag,n in outputs if tag=='R']+[old]),
                'trials':2,'d2_query_probes':int(d2)*3,'elapsed_seconds':0.001}
    statistics.update(stats_update)
    print('CROSSCONE_STATS '+json.dumps(statistics),file=sys.stderr)
""")
        path.chmod(0o755)
        return path, {"sha256": search.digest(path.read_bytes()), "compiler": "fake", "flags": [],
                      "source_sha256": {k: search.digest(v) for k, v in self.sources.items()}}

    def launch(self, name, body="pass", *flags):
        engine = self.fake_engine(body)
        with patch.object(search, "read_native_sources", return_value=self.sources), \
                patch.object(search, "build_engine", return_value=engine):
            return search.run(self.arguments(name, "--ids", self.ids[0], *flags))

    def programs(self, name, file="candidate.csv"):
        with (self.root / name / file).open(newline="") as source:
            return {r["id"]: json.loads(r["program"]) for r in csv.DictReader(source)}

    def checkpoint(self, name):
        return json.loads((self.root / name / "checkpoints/00000.json").read_bytes())

    def test_multiple_improvements_keep_all_valid_alternatives_and_complete_fallback(self):
        original_bytes = self.incumbent.read_bytes()
        summary = self.launch("wins", f"emit({self.shorter!r}); emit({self.other_shorter!r})", "--d2", 1)
        self.assertEqual((summary["baseline"], summary["total"], summary["saved"]), (3000, 2999, 1))
        self.assertEqual((summary["puzzles"], summary["valid_returns"], summary["errors"]), (1000, 2, 0))
        best = self.programs("wins")
        self.assertEqual(best[self.ids[0]], self.shorter)
        self.assertTrue(all(best[x] == self.original for x in self.ids[1:]))
        self.assertEqual(self.programs("wins", "variants.csv")[self.ids[0]], self.other_shorter)
        self.assertEqual(len((self.root / "wins/alternatives.jsonl").read_text().splitlines()), 2)
        self.assertEqual(self.incumbent.read_bytes(), original_bytes)
        manifest = json.loads((self.root / "wins/manifest.json").read_bytes())
        self.assertEqual(manifest["identity"]["native_source_sha256"], {k: search.digest(v) for k, v in self.sources.items()})
        self.assertEqual(summary["native_counters"]["d2_query_probes"], 3)
        self.assertEqual(summary["candidate_sha256"], search.digest((self.root / "wins/candidate.csv").read_bytes()))

    def test_ties_never_replace_incumbent_and_duplicate_value_sets_are_deduplicated(self):
        other_allocation = [["*", 0, 0, 4], ["-", 4, 0, 5], ["+", 4, 0, 6]]
        summary = self.launch("ties", f"emit({self.tie!r}); emit({other_allocation!r})")
        self.assertEqual((summary["saved"], summary["neutral_puzzles"], summary["valid_returns"]), (0, 1, 1))
        self.assertTrue(all(p == self.original for p in self.programs("ties").values()))
        self.assertEqual(self.programs("ties", "variants.csv")[self.ids[0]], self.tie)

    def test_any_malformed_block_rejects_the_entire_job_including_valid_prefix(self):
        valid = f"emit({self.shorter!r}); "
        bodies = [
            valid + "print(f'R {ident} {old} 2\\n+ 0 0 1')",
            valid + "print(f'R wrong {old} 2\\n* 0 0 1\\n- 1 0 2')",
            valid + f"emit({self.tie!r}, 'V')",
            valid + "emit([['+',0,0,1]], 'R')",
            valid + "emit([['+',0,47,1], ['/',0,0,2]], 'R')",
            valid + "print('unexpected trailing output')",
            valid + "sys.exit(7)",
        ]
        for index, body in enumerate(bodies):
            with self.subTest(index=index):
                summary = self.launch(f"bad-{index}", body)
                self.assertEqual((summary["saved"], summary["errors"], summary["valid_returns"]), (0, 1, 0))
                self.assertEqual(self.checkpoint(f"bad-{index}")["outputs"], [])
                self.assertTrue(all(p == self.original for p in self.programs(f"bad-{index}").values()))

    def test_invalid_arithmetic_even_after_target_coverage_is_rejected(self):
        bodies = ["emit([['+',0,0,1], ['/',0,1,2]], 'R')",
                  "emit([['+',0,0,1], ['-',1,1,2]], 'R')",
                  "emit([['*',0,0,1], ['*',1,1,2]], 'R')"]  # misses 6
        for index, body in enumerate(bodies):
            with self.subTest(index=index):
                summary = self.launch(f"arithmetic-{index}", body)
                self.assertEqual((summary["errors"], summary["saved"]), (1, 0))

    def test_statistics_must_match_puzzle_arm_and_verified_cost(self):
        for index, body in enumerate(["NO_STATS=True", "stats_update={'id':'wrong'}",
                                     "stats_update={'d2':1-d2}", "stats_update={'best_cost':0}",
                                     "stats_update={'trials':True}"]):
            with self.subTest(index=index):
                summary = self.launch(f"stats-{index}", f"emit({self.shorter!r}); " + body)
                self.assertEqual((summary["errors"], summary["saved"], summary["valid_returns"]), (1, 0, 0))

    def test_no_result_keeps_full_original_and_matched_arms_share_job_seed(self):
        a = self.launch("empty-a", "pass", "--seed", 123, "--d2", 0)
        b = self.launch("empty-b", "pass", "--seed", 123, "--d2", 1)
        self.assertEqual((a["no_result"], b["no_result"], a["saved"], b["saved"]), (1, 1, 0, 0))
        self.assertEqual(self.checkpoint("empty-a")["seed"], self.checkpoint("empty-b")["seed"])
        self.assertEqual(self.checkpoint("empty-a")["seed"], 123 + 1009)
        self.assertNotEqual(a["run_sha256"], b["run_sha256"])

    def test_duplicate_missing_or_invalid_baseline_rejected_before_output_creation(self):
        for index, ids in enumerate([self.ids + [self.ids[0]], self.ids[:-1]]):
            self.write_incumbent(ids)
            with self.subTest(index=index), self.assertRaises(ValueError):
                self.launch(f"input-{index}")
            self.assertFalse((self.root / f"input-{index}").exists())
        self.write_incumbent(self.ids)
        text = self.incumbent.read_text().replace(json.dumps(self.original).replace('"', '""'),
                                                json.dumps([]).replace('"', '""'), 1)
        self.incumbent.write_text(text)
        with self.assertRaises(ValueError):
            self.launch("invalid-baseline")
        self.assertFalse((self.root / "invalid-baseline").exists())

    def test_invalid_selection_and_limits_are_rejected_before_output_creation(self):
        flags = [("--ids", self.ids[0] + "," + self.ids[0]), ("--ids", "scored_1001"),
                 ("--workers", 0), ("--seconds", "nan"), ("--seconds", 0), ("--seed", -1),
                 ("--min-cut", 0), ("--min-cut", 9, "--max-cut", 8), ("--max-cut", 33)]
        for index, options in enumerate(flags):
            with self.subTest(index=index), self.assertRaises(ValueError):
                self.launch(f"limits-{index}", "pass", *options)
            self.assertFalse((self.root / f"limits-{index}").exists())

    def test_existing_output_or_input_path_is_never_overwritten(self):
        (self.root / "existing").mkdir()
        marker = self.root / "existing/marker"
        marker.write_text("keep")
        with self.assertRaisesRegex(ValueError, "must not already exist"):
            self.launch("existing")
        self.assertEqual(marker.read_text(), "keep")
        original_bytes = self.incumbent.read_bytes()
        args = self.arguments("unused")
        args.output = self.incumbent
        with self.assertRaisesRegex(ValueError, "must not already exist"):
            search.run(args)
        self.assertEqual(self.incumbent.read_bytes(), original_bytes)

    def test_hard_timeout_kills_descendants_and_keeps_original(self):
        marker = self.root / "child-survived"
        child = f"import pathlib,time;time.sleep(0.25);pathlib.Path({str(marker)!r}).write_text('bad')"
        body = f"subprocess.Popen([sys.executable,'-c',{child!r}]);time.sleep(30)"
        with patch.object(search, "TIMEOUT_MULTIPLIER", 1), patch.object(search, "TIMEOUT_GRACE", 0.06):
            summary = self.launch("timeout", body)
        self.assertEqual((summary["errors"], summary["saved"]), (1, 0))
        self.assertEqual(self.checkpoint("timeout")["status"], "timeout")
        time.sleep(0.3)
        self.assertFalse(marker.exists())

    def test_oversized_native_output_is_rejected(self):
        with patch.object(search, "MAX_OUTPUT_BYTES", 2000):
            summary = self.launch("oversized", "print('x'*10000)")
        self.assertEqual((summary["errors"], summary["saved"]), (1, 0))

    def test_input_hash_change_prevents_candidate_publication(self):
        body = f"path=pathlib.Path({str(self.incumbent)!r});path.write_bytes(path.read_bytes()+b'\\n')"
        with self.assertRaisesRegex(ValueError, "input files changed"):
            self.launch("changed-input", body)
        self.assertFalse((self.root / "changed-input/candidate.csv").exists())

    def test_build_uses_exact_source_snapshot_and_records_binary_hash(self):
        run = self.root / "build-test"
        run.mkdir()
        calls = []
        def compiler(command, **kwargs):
            calls.append(command)
            if command[1] == "--version":
                return subprocess.CompletedProcess(command, 0, "test g++ version\n", "")
            source = Path(command[command.index("-o") - 1])
            self.assertEqual(source.read_bytes(), self.sources["crosscone/crosscone.cpp"])
            self.assertEqual((source.parent.parent / "d2/d2_repair.hpp").read_bytes(), self.sources["d2/d2_repair.hpp"])
            Path(command[-1]).write_bytes(b"test-binary")
            return subprocess.CompletedProcess(command, 0, "", "")
        with patch.object(search.subprocess, "run", side_effect=compiler):
            binary, metadata = search.build_engine(run, self.sources)
        self.assertEqual(binary.read_bytes(), b"test-binary")
        self.assertEqual(metadata["sha256"], search.digest(b"test-binary"))
        self.assertEqual(metadata["source_sha256"], {k: search.digest(v) for k, v in self.sources.items()})
        self.assertIn("-std=c++20", calls[0])
        self.assertIn("-O3", calls[0])


if __name__ == "__main__":
    unittest.main()
