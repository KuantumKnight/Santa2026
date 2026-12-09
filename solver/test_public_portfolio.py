import csv
import io
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import public_portfolio as portfolio


class PublicPortfolio(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.puzzles = self.root / "puzzles.csv"
        self.incumbent = self.root / "incumbent.csv"
        self.identity = "example/public-programs@822"
        self.original = [["/", 0, 0, 1], ["+", 0, 0, 2]]
        self.shorter = [["+", 0, 0, 3]]
        self.ids = [f"scored_{i:04}" for i in range(1, 1001)]
        self.puzzles.write_bytes(portfolio.csv_data(
            ["id", "starting_values", "targets", "value_limit", "registers"],
            ([ident, "[1]", "[2]", "10", "48"] for ident in self.ids)))
        self.incumbent.write_bytes(portfolio.csv_data(
            ["id", "program"], ([ident, json.dumps(self.original)] for ident in self.ids)))

    def archive(self, name, members):
        result = self.root / name
        with zipfile.ZipFile(result, "w", compression=zipfile.ZIP_DEFLATED) as output:
            for member, data in members:
                output.writestr(member, data)
        return result

    def program_csv(self, rows):
        return portfolio.csv_data(["id", "program"],
                                  ((ident, json.dumps(program)) for ident, program in rows))

    def arguments(self, name, *flags):
        return portfolio.parser().parse_args([
            str(self.puzzles), str(self.incumbent), str(self.root / name), *map(str, flags)])

    def run_archive(self, name, archive):
        with patch.object(portfolio.urllib.request, "urlopen", side_effect=AssertionError("unexpected network")):
            return portfolio.run(self.arguments(name, "--archive", self.identity, archive))

    def programs(self, name):
        with (self.root / name / "candidate.csv").open(newline="") as source:
            return {row["id"]: json.loads(row["program"]) for row in csv.DictReader(source)}

    def provenance(self, name):
        return json.loads((self.root / name / "provenance.json").read_bytes())

    def test_positive_import_preserves_ties_and_records_exact_provenance(self):
        tie = [["+", 0, 0, 4], ["/", 0, 0, 5]]
        raw = self.program_csv([(self.ids[0], self.shorter), (self.ids[1], tie)])
        archive = self.archive("positive.zip", [("nested/programs.csv", raw)])
        original_bytes = self.incumbent.read_bytes()
        summary = self.run_archive("positive", archive)
        self.assertEqual((summary["baseline"], summary["total"], summary["saved"]), (2000, 1999, 1))
        self.assertEqual(summary["puzzles"], 1000)
        self.assertEqual(summary["improved_puzzles"], 1)
        programs = self.programs("positive")
        self.assertEqual(programs[self.ids[0]], self.shorter)
        self.assertTrue(all(programs[ident] == self.original for ident in self.ids[1:]))
        self.assertEqual(self.incumbent.read_bytes(), original_bytes)
        provenance = self.provenance("positive")
        source = provenance["sources"][0]
        self.assertEqual(source["sha256"], portfolio.sha256(archive.read_bytes()))
        self.assertEqual(source["requested_version"], 822)
        self.assertFalse(source["upstream_version_independently_verified"])
        self.assertIn("datasetVersionNumber=822", source["requested_url"])
        self.assertEqual(source["members"][0]["sha256"], portfolio.sha256(raw))
        self.assertEqual(summary["candidate_sha256"], portfolio.sha256((self.root / "positive/candidate.csv").read_bytes()))
        with (self.root / "positive/comparison.csv").open(newline="") as handle:
            comparison = list(csv.DictReader(handle))
        self.assertEqual(len(comparison), 1000)
        self.assertEqual(comparison[0]["source"], self.identity)
        self.assertEqual(comparison[0]["data_row"], "1")
        self.assertEqual(comparison[1]["source"], "")

    def test_invalid_shorter_programs_are_rejected_with_complete_fallback(self):
        invalid = [[], [["/", 0, 0, 1]], [["+", 0, 47, 1]], [["+", False, 0, 1]],
                   [["-", 0, 0, 1]], [["+", 0, 0, 48]]]
        archive = self.archive("invalid.zip", [("programs.csv", self.program_csv(zip(self.ids, invalid)))])
        summary = self.run_archive("invalid", archive)
        self.assertEqual(summary["invalid_shorter_rows"], len(invalid))
        self.assertEqual(summary["total"], 2000)
        self.assertTrue(all(program == self.original for program in self.programs("invalid").values()))

    def test_historical_duplicates_are_independent_rows_and_first_best_wins_ties(self):
        rows = [(self.ids[0], [["/", 0, 0, 1]]), (self.ids[0], self.shorter),
                (self.ids[0], [["+", 0, 0, 9]]), (self.ids[0], self.original)]
        archive = self.archive("history.zip", [("history.csv", self.program_csv(rows))])
        summary = self.run_archive("history", archive)
        member = self.provenance("history")["sources"][0]["members"][0]
        self.assertEqual((member["rows"], member["duplicate_id_rows"], member["accepted_rows"]), (4, 3, 1))
        self.assertEqual(summary["saved"], 1)
        self.assertEqual(self.programs("history")[self.ids[0]], self.shorter)

    def test_incomplete_or_unexpected_scored_inputs_are_rejected_before_creating_output(self):
        archive = self.archive("empty.zip", [])
        original = self.incumbent.read_bytes()
        self.incumbent.write_bytes(self.program_csv([(ident, self.original) for ident in self.ids[:-1]]))
        with self.assertRaisesRegex(ValueError, "IDs differ"):
            self.run_archive("incomplete-baseline", archive)
        self.assertFalse((self.root / "incomplete-baseline").exists())
        self.incumbent.write_bytes(original)
        data = self.puzzles.read_text().replace("scored_1000", "scored_1001")
        self.puzzles.write_text(data)
        with self.assertRaisesRegex(ValueError, "exactly scored_0001 through scored_1000"):
            self.run_archive("unexpected-id", archive)
        self.assertFalse((self.root / "unexpected-id").exists())

    def test_source_selection_requires_explicit_positive_numeric_versions(self):
        with self.assertRaisesRegex(ValueError, "explicit --source or --archive"):
            portfolio.run(self.arguments("no-source"))
        for identity in ("owner/slug", "owner/slug@latest", "owner/slug@0", "../slug@1", "owner/slug@-2"):
            with self.subTest(identity=identity), self.assertRaisesRegex(ValueError, "positive numeric version"):
                portfolio.run(self.arguments("bad-source", "--source", identity))
        self.assertFalse((self.root / "bad-source").exists())

    def test_traversal_absolute_backslash_and_symlink_members_are_never_extracted(self):
        raw = self.program_csv([(self.ids[0], self.shorter)])
        link = zipfile.ZipInfo("link.csv")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive = self.archive("unsafe.zip", [("../escaped.csv", raw), ("/absolute.csv", raw),
                               ("nested\\backslash.csv", raw), (link, raw),
                               ("code.py", "raise AssertionError('must never execute')"),
                               ("safe/programs.csv", self.program_csv([(self.ids[1], self.shorter)]))])
        with patch.object(zipfile.ZipFile, "extract", side_effect=AssertionError("extracted")), \
                patch.object(zipfile.ZipFile, "extractall", side_effect=AssertionError("extracted")):
            summary = self.run_archive("safe", archive)
        self.assertEqual(summary["saved"], 1)
        self.assertEqual(self.programs("safe")[self.ids[0]], self.original)
        members = self.provenance("safe")["sources"][0]["members"]
        self.assertEqual(sum(member["status"] == "skipped_unsafe_member" for member in members), 4)
        self.assertFalse((self.root / "escaped.csv").exists())
        self.assertFalse((self.root / "safe/safe").exists())

    def test_existing_output_directory_is_never_overwritten(self):
        archive = self.archive("empty.zip", [])
        (self.root / "exists").mkdir()
        marker = self.root / "exists/marker"
        marker.write_text("keep")
        with self.assertRaisesRegex(ValueError, "must not already exist"):
            self.run_archive("exists", archive)
        self.assertEqual(marker.read_text(), "keep")

    def test_source_size_limit_or_corrupt_zip_keeps_audited_incumbent(self):
        archive = self.archive("too-large.zip", [("programs.csv", self.program_csv([(self.ids[0], self.shorter)]))])
        with patch.object(portfolio, "MAX_ARCHIVE_BYTES", 20):
            summary = self.run_archive("oversized", archive)
        self.assertEqual((summary["source_errors"], summary["saved"]), (1, 0))
        self.assertEqual(list((self.root / "oversized/archives").iterdir()), [])
        corrupt = self.root / "corrupt.zip"
        corrupt.write_bytes(b"not a ZIP")
        summary = self.run_archive("corrupt", corrupt)
        self.assertEqual((summary["source_errors"], summary["puzzles"], summary["total"]), (1, 1000, 2000))

    def test_public_download_is_get_for_the_explicit_version_and_bounded(self):
        archive = self.archive("network.zip", [("programs.csv", self.program_csv([(self.ids[0], self.shorter)]))])
        received = []
        def download(request, timeout):
            received.append((request.full_url, request.get_method(), request.data, timeout))
            return io.BytesIO(archive.read_bytes())
        with patch.object(portfolio.urllib.request, "urlopen", side_effect=download):
            summary = portfolio.run(self.arguments("network", "--source", self.identity, "--timeout", "7"))
        self.assertEqual(summary["saved"], 1)
        self.assertEqual(received, [(portfolio.source_identity(self.identity)["requested_url"], "GET", None, 7.0)])
        with patch.object(portfolio, "MAX_ARCHIVE_BYTES", 20), \
                patch.object(portfolio.urllib.request, "urlopen", side_effect=download):
            limited = portfolio.run(self.arguments("network-limit", "--source", self.identity))
        self.assertEqual((limited["source_errors"], limited["saved"]), (1, 0))
        self.assertEqual(list((self.root / "network-limit/archives").iterdir()), [])

    def test_malformed_member_does_not_discard_an_independent_valid_member(self):
        archive = self.archive("partial.zip", [("bad.csv", b'id,program\nscored_0001,"unterminated'),
                               ("good.csv", self.program_csv([(self.ids[1], self.shorter)]))])
        summary = self.run_archive("partial", archive)
        self.assertEqual((summary["member_errors"], summary["saved"], summary["puzzles"]), (1, 1, 1000))
        self.assertEqual(self.programs("partial")[self.ids[0]], self.original)

    def test_input_change_during_acquisition_is_not_published_with_a_misleading_hash(self):
        archive = self.archive("race.zip", [("programs.csv", self.program_csv([(self.ids[0], self.shorter)]))])
        acquire = portfolio.acquire_archive
        def changed_input(*args):
            self.incumbent.write_bytes(self.incumbent.read_bytes() + b"\n")
            return acquire(*args)
        with patch.object(portfolio, "acquire_archive", side_effect=changed_input), \
                self.assertRaisesRegex(ValueError, "input files changed"):
            self.run_archive("input-change", archive)
        self.assertFalse((self.root / "input-change/candidate.csv").exists())
        self.assertFalse((self.root / "input-change/summary.json").exists())


if __name__ == "__main__":
    unittest.main()
