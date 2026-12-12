"""CLI tests (slice B). Must pass WITHOUT slice A core: run_hunt and
the benchmark runner are mocked at the cli module's lazy-load seams."""

import io
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bughunters import cli

REPO_ROOT = Path(__file__).resolve().parent.parent


def fake_report():
    finding = SimpleNamespace(
        target_id="interval-merge",
        signature="interval-merge:adjacent-not-merged",
        hunter="boundary",
        inputs=[[0, 1], [1, 2], [5, 9]],
        minimised=[[0, 1], [1, 2]],
        executions=7,
        novelty=1.0,
        bounty=100,
    )
    stat = SimpleNamespace(
        hunter="boundary", executions=300, findings=1, unique_signatures=1
    )
    return SimpleNamespace(
        seed=42, findings=[finding], stats=[stat],
        total_executions=300, known_signatures=5, found_signatures=1,
    )


def fake_core(run_hunt):
    return SimpleNamespace(run_hunt=run_hunt)


class CliTest(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(argv, out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def test_help_exits_zero(self):
        # argparse prints help to stdout itself; exit code is the contract.
        with mock.patch("sys.stdout", new=io.StringIO()):
            code, _, _ = self.run_cli(["--help"])
        self.assertEqual(code, 0)

    def test_no_command_is_usage_error(self):
        code, _, err = self.run_cli([])
        self.assertEqual(code, 2)
        self.assertIn("usage", err.lower())

    def test_unknown_command_is_usage_error(self):
        with mock.patch("sys.stderr", new=io.StringIO()):
            code, _, _ = self.run_cli(["frobnicate"])
        self.assertEqual(code, 2)

    def test_unknown_flag_is_usage_error(self):
        with mock.patch("sys.stderr", new=io.StringIO()):
            code, _, _ = self.run_cli(["demo", "--nope"])
        self.assertEqual(code, 2)

    def test_non_integer_seed_is_usage_error(self):
        with mock.patch("sys.stderr", new=io.StringIO()):
            code, _, _ = self.run_cli(["demo", "--seed", "abc"])
        self.assertEqual(code, 2)

    def test_non_positive_budget_is_usage_error(self):
        code, _, err = self.run_cli(["hunt", "--budget", "0"])
        self.assertEqual(code, 2)
        self.assertIn("budget", err)

    def test_demo_prints_summary(self):
        run_hunt = mock.Mock(return_value=fake_report())
        with mock.patch.object(cli, "_load_core",
                               return_value=fake_core(run_hunt)):
            code, out, _ = self.run_cli(["demo"])
        self.assertEqual(code, 0)
        run_hunt.assert_called_once_with(budget=cli.DEMO_BUDGET,
                                         seed=cli.DEFAULT_SEED)
        self.assertIn("1/5", out)
        self.assertIn("interval-merge:adjacent-not-merged", out)
        self.assertIn("100", out)

    def test_hunt_prints_minimised_and_bounty(self):
        run_hunt = mock.Mock(return_value=fake_report())
        with mock.patch.object(cli, "_load_core",
                               return_value=fake_core(run_hunt)):
            code, out, _ = self.run_cli(
                ["hunt", "--seed", "9", "--budget", "123"])
        self.assertEqual(code, 0)
        run_hunt.assert_called_once_with(budget=123, seed=9)
        self.assertIn("minimised: [[0, 1], [1, 2]]", out)
        self.assertIn("bounty=100", out)
        self.assertIn("novelty=1.00", out)

    def test_hunt_with_no_findings(self):
        report = fake_report()
        report.findings = []
        report.found_signatures = 0
        run_hunt = mock.Mock(return_value=report)
        with mock.patch.object(cli, "_load_core",
                               return_value=fake_core(run_hunt)):
            code, out, _ = self.run_cli(["hunt"])
        self.assertEqual(code, 0)
        self.assertIn("no findings", out)

    def test_bench_prints_configuration_table(self):
        agg = {
            "mean_unique_found": 4.0, "mean_known": 5.0,
            "mean_coverage": 0.8, "mean_executions_to_first_find": 12.5,
            "false_positives": 0, "mean_wall_time_s": 0.25,
        }
        runner = mock.Mock(return_value={
            "configurations": {"swarm": agg, "random": dict(
                agg, mean_unique_found=1.0, mean_coverage=0.2,
                mean_executions_to_first_find=None)},
        })
        with mock.patch.object(cli, "_load_bench_runner",
                               return_value=runner):
            code, out, _ = self.run_cli(
                ["bench", "--seed", "10", "--budget", "50"])
        self.assertEqual(code, 0)
        runner.assert_called_once_with(seeds=[10, 11, 12, 13, 14], budget=50)
        self.assertIn("swarm", out)
        self.assertIn("80.0%", out)
        self.assertIn("random", out)

    def test_missing_core_is_runtime_failure_not_traceback(self):
        with mock.patch.object(
                cli, "_load_core",
                side_effect=cli.CoreMissingError("core not merged yet")):
            code, _, err = self.run_cli(["demo"])
        self.assertEqual(code, 1)
        self.assertIn("core not merged yet", err)
        self.assertNotIn("Traceback", err)

    def test_core_exception_is_runtime_failure(self):
        run_hunt = mock.Mock(side_effect=RuntimeError("boom"))
        with mock.patch.object(cli, "_load_core",
                               return_value=fake_core(run_hunt)):
            code, _, err = self.run_cli(["hunt"])
        self.assertEqual(code, 1)
        self.assertIn("boom", err)

    def test_bin_entry_point_exists_with_shebang(self):
        # Note: exec bit is set locally; API publish may drop it and
        # integration restores it, so tests assert presence + shebang
        # rather than the mode bit (which CI may not preserve).
        entry = REPO_ROOT / "bin" / "bughunt"
        self.assertTrue(entry.is_file())
        self.assertTrue(entry.read_text().startswith("#!/usr/bin/env python3"))


if __name__ == "__main__":
    unittest.main()
