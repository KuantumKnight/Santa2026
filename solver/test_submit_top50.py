import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from audit import audit

from submit_top50 import leaderboard_cutoff, can_submit


class SubmissionGate(unittest.TestCase):
    def test_rejects_ties_and_expired_checks(self):
        self.assertTrue(can_submit(124509, 124510, 100, 101))
        self.assertFalse(can_submit(124510, 124510, 100, 101))
        self.assertFalse(can_submit(124509, 124510, 100, 161))

    def test_requires_complete_ordered_distinct_teams(self):
        rows = [{"teamId": n, "score": str(n)} for n in range(1, 50)]
        self.assertEqual(leaderboard_cutoff(json.dumps(rows)), 49)
        for invalid in (rows[:-1], rows[::-1], rows[:-1] + [rows[-2]]):
            with self.assertRaises(ValueError):
                leaderboard_cutoff(json.dumps(invalid))


    def test_independent_audit_rejects_undefined_operands(self):
        with TemporaryDirectory() as scratch:
            puzzles = Path(scratch) / "puzzles.csv"
            candidate = Path(scratch) / "candidate.csv"
            puzzles.write_text('id,starting_values,targets,value_limit\ntoy,[3],[6],100\n')
            with candidate.open("w", newline="") as destination:
                csv.writer(destination).writerows([["id", "program"], ["toy", json.dumps([["+", 0, 1, 2]])]])
            with self.assertRaisesRegex(ValueError, "undefined operand"):
                audit(puzzles, candidate)
