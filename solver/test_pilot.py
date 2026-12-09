import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pilot import allocation, main, run_followups


class PilotAccounting(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.puzzles = self.root / "puzzles.csv"
        with self.puzzles.open("w", newline="") as destination:
            csv.writer(destination).writerows([
                ["id", "starting_values", "targets", "value_limit", "registers"],
                ["toy", "[3]", "[6]", "100", "48"],
            ])
        self.input_hash = hashlib.sha256(self.puzzles.read_bytes()).hexdigest()

    def run_dir(self, name, operator, trials, incumbent=None):
        run = self.root / name
        run.mkdir()
        manifest = {"input": self.input_hash, "operator": operator}
        if incumbent is not None:
            manifest["incumbent"] = incumbent
        (run / "manifest.json").write_text(json.dumps(manifest))
        (run / "00000.json").write_text(json.dumps({
            "id": "toy", "program": [], "trials": trials,
        }))
        return run

    @staticmethod
    def trial(operator, saved=3, micros=2_000_000, **extra):
        return {"operator": operator, "saved": saved, "micros": micros, **extra}

    def test_closure_joint_and_recipe_first_trials_are_counted(self):
        for operator in ("closure", "closure-pair", "joint", "joint-guided", "recipes"):
            for marker in ({}, {"baseline": False}):
                with self.subTest(operator=operator, marker=marker):
                    run = self.run_dir(f"{operator}-{len(marker)}", operator, [self.trial(operator, **marker)])
                    plan = allocation(self.puzzles, [run])
                    self.assertEqual(plan["totals"]["saved"], 3)
                    self.assertEqual(plan["totals"]["baseline_trials_skipped"], 0)
                    row = plan["ranked"][0]
                    self.assertEqual(row["operator"], operator)
                    self.assertEqual(row["worker_elapsed_micros"], 2_000_000)
                    self.assertEqual(row["instructions_per_worker_hour"], 5400.0)
                    self.assertNotIn("instructions_per_core_hour", row)
                    self.assertEqual(row["followup_fraction"], 0.8)

    def test_single_legacy_closure_trial_regression(self):
        run = self.run_dir("single-closure", "closure", [
            {"operator": "closure", "saved": 1, "micros": 1000},
        ])
        plan = allocation(self.puzzles, [run])
        self.assertEqual(plan["totals"], {
            "saved": 1, "worker_elapsed_micros": 1000,
            "trials": 1, "baseline_trials_skipped": 0,
        })
        self.assertEqual(len(plan["ranked"]), 1)
        self.assertEqual(plan["ranked"][0]["operator"], "closure")
        self.assertEqual(plan["ranked"][0]["instructions_per_worker_hour"], 3_600_000.0)
        self.assertEqual(plan["ranked"][0]["followup_fraction"], 0.8)
        self.assertEqual(plan["exploration_fraction"], 0.2)

    def test_legacy_common_constructor_only_excludes_initial_unseeded_construct(self):
        for operator in ("mixed", "construct", "cone", "cross"):
            with self.subTest(operator=operator):
                run = self.run_dir(operator, operator, [
                    self.trial("construct", saved=900),
                    self.trial("construct", saved=2),
                    self.trial("cone", saved=1),
                ])
                plan = allocation(self.puzzles, [run])
                self.assertEqual(plan["totals"], {
                    "saved": 3, "worker_elapsed_micros": 4_000_000,
                    "trials": 2, "baseline_trials_skipped": 1,
                })

    def test_seeded_constructor_and_nonconstructor_initial_trials_are_counted(self):
        seeded = self.run_dir("seeded", "mixed", [self.trial("construct")], incumbent="csv-sha256")
        nonconstructor = self.run_dir("nonconstructor", "mixed", [self.trial("cone")])
        for run in (seeded, nonconstructor):
            with self.subTest(run=run.name):
                plan = allocation(self.puzzles, [run])
                self.assertEqual(plan["totals"]["saved"], 3)
                self.assertEqual(plan["totals"]["baseline_trials_skipped"], 0)

    def test_explicit_marker_overrides_legacy_inference(self):
        counted = self.run_dir("counted", "mixed", [self.trial("construct", baseline=False)])
        skipped = self.run_dir("skipped", "mixed", [
            self.trial("construct", baseline=True), self.trial("cone", saved=2, baseline=False),
        ], incumbent="csv-sha256")
        self.assertEqual(allocation(self.puzzles, [counted])["totals"]["saved"], 3)
        plan = allocation(self.puzzles, [skipped])
        self.assertEqual(plan["totals"]["saved"], 2)
        self.assertEqual(plan["totals"]["baseline_trials_skipped"], 1)

    def test_totals_describe_trial_accounting_and_are_deterministic(self):
        first = self.run_dir("one", "closure", [self.trial("closure", baseline=False)])
        second = self.run_dir("two", "joint", [self.trial("joint", baseline=False)])
        plan = allocation(self.puzzles, [first, second])
        self.assertEqual(plan, allocation(self.puzzles, [second, first]))
        self.assertEqual(plan["totals"]["saved"], 6)
        self.assertEqual(plan["totals"]["worker_elapsed_micros"], 4_000_000)
        self.assertIn("not the merged submission-score gain", plan["accounting_note"])
        self.assertIn("not measured CPU time", plan["accounting_note"])

    def test_zero_elapsed_time_does_not_claim_a_measured_rate(self):
        run = self.run_dir("zero", "closure", [self.trial("closure", micros=0)])
        plan = allocation(self.puzzles, [run])
        self.assertEqual(plan["totals"]["saved"], 3)
        self.assertIsNone(plan["ranked"][0]["instructions_per_worker_hour"])
        self.assertEqual(plan["ranked"][0]["followup_fraction"], 0)
        self.assertEqual(plan["exploration_fraction"], 1.0)

    def test_rejects_invalid_markers_and_counters(self):
        invalid_trials = [
            self.trial("construct", baseline="false"),
            self.trial("closure", saved=-1),
            self.trial("closure", micros=-1),
            self.trial("closure", saved=True),
            self.trial("unsupported"),
        ]
        for index, trial in enumerate(invalid_trials):
            with self.subTest(trial=trial):
                run = self.run_dir(f"invalid-{index}", "mixed", [trial])
                with self.assertRaises(ValueError):
                    allocation(self.puzzles, [run])

    def test_rejects_pilot_with_different_puzzle_hash(self):
        run = self.run_dir("hash", "closure", [self.trial("closure")])
        (run / "manifest.json").write_text(json.dumps({"input": "different", "operator": "closure"}))
        with self.assertRaisesRegex(ValueError, "different puzzle inputs"):
            allocation(self.puzzles, [run])


class FollowupLaunch(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.incumbent = self.root / "best.csv"
        self.incumbent.write_text("id,program\n")

    @staticmethod
    def plan(operator="closure"):
        return {
            "ranked": [
                {"family": "small", "operator": operator, "followup_fraction": 0.4},
                {"family": "large", "operator": "recipes", "followup_fraction": 0.4},
            ],
            "exploration_fraction": 0.2,
        }

    def launch(self, plan, **options):
        return run_followups(
            plan, Path("solver-binary"), Path("scored.csv"), self.root / "followups",
            options.pop("seconds", 10), options.pop("workers", 2), **options,
        )

    def test_incumbent_is_passed_to_every_job_including_exploration(self):
        for operator in ("closure", "closure-pair"):
            with self.subTest(operator=operator):
                destination = self.root / operator
                with patch("pilot.time.monotonic", return_value=0), patch(
                    "pilot.subprocess.run", side_effect=subprocess.TimeoutExpired("solver", 1),
                ) as run:
                    run_followups(self.plan(operator), Path("solver"), Path("scored.csv"),
                                  destination, 10, 2, self.incumbent)
                self.assertEqual(run.call_count, 3)
                for call, expected_operator, timeout in zip(run.call_args_list, (operator, "recipes", "mixed"), (4, 4, 2)):
                    command = call.args[0]
                    self.assertEqual(command[command.index("--operator") + 1], expected_operator)
                    self.assertEqual(command[command.index("--incumbent") + 1], str(self.incumbent))
                    self.assertEqual(command[command.index("--workers") + 1], "2")
                    self.assertEqual(call.kwargs["timeout"], timeout)
                    self.assertTrue(call.kwargs["check"])

    def test_closure_without_incumbent_is_rejected_before_any_launch_or_output(self):
        for operator in ("closure", "closure-pair"):
            with self.subTest(operator=operator), patch("pilot.subprocess.run") as run:
                with self.assertRaisesRegex(ValueError, "require --incumbent"):
                    self.launch(self.plan(operator))
                run.assert_not_called()
                self.assertFalse((self.root / "followups").exists())

    def test_successful_closure_stops_while_stochastic_jobs_keep_restarting(self):
        for operator in ("closure", "closure-pair"):
            with self.subTest(operator=operator):
                plan = {
                    "ranked": [{"family": "small", "operator": operator, "followup_fraction": 0.8}],
                    "exploration_fraction": 0.2,
                }
                with patch("pilot.time.monotonic", return_value=0), patch(
                    "pilot.subprocess.run",
                    side_effect=[None, None, subprocess.TimeoutExpired("solver", 1)],
                ) as run:
                    run_followups(plan, Path("solver"), Path("scored.csv"),
                                  self.root / f"success-{operator}", 10, 2, self.incumbent)
                commands = [call.args[0] for call in run.call_args_list]
                self.assertEqual([command[command.index("--operator") + 1] for command in commands],
                                 [operator, "mixed", "mixed"])
                self.assertNotEqual(commands[1][commands[1].index("--seed") + 1],
                                    commands[2][commands[2].index("--seed") + 1])

    def test_unseeded_nonclosure_followups_remain_supported(self):
        with patch("pilot.time.monotonic", return_value=0), patch(
            "pilot.subprocess.run", side_effect=subprocess.TimeoutExpired("solver", 1),
        ) as run:
            self.launch(self.plan("joint"))
        self.assertEqual(run.call_count, 3)
        for call in run.call_args_list:
            self.assertNotIn("--incumbent", call.args[0])

    def test_rejects_invalid_budgets_workers_and_incumbent(self):
        for options in ({"seconds": 0}, {"seconds": 4}, {"workers": 0}, {"workers": -1},
                        {"incumbent": self.root / "missing.csv"}):
            with self.subTest(options=options), patch("pilot.subprocess.run") as run:
                with self.assertRaises(ValueError):
                    self.launch(self.plan("joint"), **options)
                run.assert_not_called()
                self.assertFalse((self.root / "followups").exists())

    def test_rejects_unsupported_operators_and_invalid_fractions(self):
        plans = [self.plan("internal-unsupported-mode")]
        for value in (-0.1, float("nan"), 1.1, 0.3):
            plan = self.plan("joint")
            plan["exploration_fraction"] = value
            plans.append(plan)
        for plan in plans:
            with self.subTest(plan=plan), patch("pilot.subprocess.run") as run:
                with self.assertRaises(ValueError):
                    self.launch(plan)
                run.assert_not_called()
                self.assertFalse((self.root / "followups").exists())

    def test_cli_rejects_incomplete_rollout_and_nonpositive_workers(self):
        for flags in (["--incumbent", str(self.incumbent)], ["--seconds", "10"], ["--workers", "0"]):
            with self.subTest(flags=flags), patch("sys.stderr", new=io.StringIO()), patch("pilot.allocation") as allocate:
                with self.assertRaises(SystemExit) as error:
                    main(["puzzles.csv", "run", *flags])
                self.assertEqual(error.exception.code, 2)
                allocate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
