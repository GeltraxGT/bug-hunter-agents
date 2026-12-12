"""Benchmark + SPEC tests (slice B). Must pass WITHOUT slice A core:
the core is faked, aggregation math runs on fake reports."""

import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_bench():
    spec = importlib.util.spec_from_file_location(
        "bench_under_test", REPO_ROOT / "benchmarks" / "bench.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bench = load_bench()


def finding(signature, executions, target_id="t1", minimised=None):
    return SimpleNamespace(
        target_id=target_id, signature=signature, hunter="boundary",
        inputs=minimised, minimised=minimised, executions=executions,
        novelty=1.0, bounty=100,
    )


def report(seed, findings, known=4, found=None, total=100):
    return SimpleNamespace(
        seed=seed, findings=findings, stats=[], total_executions=total,
        known_signatures=known,
        found_signatures=(len({f.signature for f in findings})
                          if found is None else found),
    )


class AggregationTest(unittest.TestCase):
    def test_executions_to_first_find_takes_minimum(self):
        findings = [finding("a", 50), finding("a", 20), finding("b", 5)]
        self.assertEqual(bench.executions_to_first_find(findings),
                         {"a": 20, "b": 5})

    def test_summarise_run_coverage(self):
        run = bench.summarise_run(
            report(1, [finding("a", 10), finding("b", 30)], known=4),
            wall_time_s=0.5, false_positives=0)
        self.assertEqual(run["unique_found"], 2)
        self.assertEqual(run["coverage"], 0.5)
        self.assertEqual(run["executions_to_first_find"],
                         {"a": 10, "b": 30})

    def test_summarise_run_zero_known(self):
        run = bench.summarise_run(report(1, [], known=0), 0.1, 0)
        self.assertEqual(run["coverage"], 0.0)

    def test_aggregate_runs_math(self):
        runs = [
            bench.summarise_run(
                report(1, [finding("a", 10), finding("b", 30)], known=4,
                       total=100), wall_time_s=1.0, false_positives=0),
            bench.summarise_run(
                report(2, [finding("a", 20)], known=4, total=200),
                wall_time_s=3.0, false_positives=1),
        ]
        agg = bench.aggregate_runs(runs)
        self.assertEqual(agg["runs"], 2)
        self.assertEqual(agg["mean_unique_found"], 1.5)
        self.assertEqual(agg["mean_known"], 4.0)
        self.assertAlmostEqual(agg["mean_coverage"], (0.5 + 0.25) / 2)
        self.assertEqual(agg["mean_total_executions"], 150.0)
        # First-find values across runs: 10, 30, 20 -> mean 20.
        self.assertEqual(agg["mean_executions_to_first_find"], 20.0)
        self.assertEqual(
            agg["executions_to_first_find_by_signature"],
            {"a": 15.0, "b": 30.0})
        self.assertEqual(agg["false_positives"], 1)
        self.assertEqual(agg["mean_wall_time_s"], 2.0)
        self.assertEqual(agg["total_wall_time_s"], 4.0)

    def test_aggregate_no_findings_first_find_is_none(self):
        agg = bench.aggregate_runs(
            [bench.summarise_run(report(1, []), 0.1, 0)])
        self.assertIsNone(agg["mean_executions_to_first_find"])

    def test_aggregate_zero_runs_raises(self):
        with self.assertRaises(ValueError):
            bench.aggregate_runs([])


class RecheckTest(unittest.TestCase):
    def target(self, oracle_result, raises=False):
        def run(inputs):
            if raises:
                raise ValueError("crash")
            return "output"
        return SimpleNamespace(
            id="t1", run=run, oracle=lambda inputs, output: oracle_result)

    def test_passing_minimised_is_false_positive(self):
        targets = {"t1": self.target(oracle_result=True)}
        self.assertEqual(
            bench.recheck_findings([finding("a", 1)], targets), 1)

    def test_still_failing_is_not_false_positive(self):
        targets = {"t1": self.target(oracle_result=False)}
        self.assertEqual(
            bench.recheck_findings([finding("a", 1)], targets), 0)

    def test_still_crashing_is_not_false_positive(self):
        targets = {"t1": self.target(oracle_result=True, raises=True)}
        self.assertEqual(
            bench.recheck_findings([finding("a", 1)], targets), 0)

    def test_unknown_target_counts_as_false_positive(self):
        self.assertEqual(
            bench.recheck_findings(
                [finding("a", 1, target_id="nope")], {}), 1)


class FakeHunter:
    name = "fake"


def fake_core():
    """Core stub: records calls, returns a canned report per config."""
    calls = []

    def run_hunt(targets=None, hunters=None, budget=2000, seed=42):
        calls.append({"hunters": [type(h).__name__ for h in hunters],
                      "budget": budget, "seed": seed,
                      "targets": [t.id for t in targets]})
        # Swarm finds 2 signatures, everyone else 1 (fake but shaped
        # like the real contract, to exercise aggregation only).
        if len(hunters) == 3:
            findings = [finding("a", 10), finding("b", 40)]
        else:
            findings = [finding("a", 25)]
        return report(seed, findings, known=4, total=budget * len(hunters))

    target = SimpleNamespace(
        id="t1", run=lambda inputs: "bad",
        oracle=lambda inputs, output: False)
    core = SimpleNamespace(
        run_hunt=run_hunt,
        BoundaryHunter=type("BoundaryHunter", (FakeHunter,), {}),
        MutationHunter=type("MutationHunter", (FakeHunter,), {}),
        StatefulHunter=type("StatefulHunter", (FakeHunter,), {}),
        RandomHunter=type("RandomHunter", (FakeHunter,), {}),
        all_targets=lambda: [target],
    )
    return core, calls


class RunBenchmarkTest(unittest.TestCase):
    def test_runs_each_hunter_swarm_and_random_over_seeds(self):
        core, calls = fake_core()
        ticks = iter([0.0, 0.5] * 20)
        results = bench.run_benchmark(
            seeds=[1, 2], budget=100, core=core,
            clock=lambda: next(ticks))
        self.assertEqual(
            list(results["configurations"]),
            ["boundary", "mutation", "stateful", "random", "swarm"])
        # 5 configurations x 2 seeds, fixed budget throughout.
        self.assertEqual(len(calls), 10)
        self.assertTrue(all(c["budget"] == 100 for c in calls))
        self.assertEqual(sorted({c["seed"] for c in calls}), [1, 2])
        swarm_calls = [c for c in calls if len(c["hunters"]) == 3]
        self.assertEqual(len(swarm_calls), 2)
        self.assertEqual(
            swarm_calls[0]["hunters"],
            ["BoundaryHunter", "MutationHunter", "StatefulHunter"])
        random_calls = [c for c in calls if c["hunters"] == ["RandomHunter"]]
        self.assertEqual(len(random_calls), 2)

        swarm = results["configurations"]["swarm"]
        self.assertEqual(swarm["mean_unique_found"], 2.0)
        self.assertEqual(swarm["mean_coverage"], 0.5)
        self.assertEqual(swarm["false_positives"], 0)
        self.assertEqual(swarm["mean_wall_time_s"], 0.5)
        self.assertEqual(results["seeds"], [1, 2])
        self.assertEqual(results["budget_per_hunter_per_target"], 100)
        self.assertIn("Seeded bugs", results["honesty"])

    def test_rejects_empty_seeds_and_bad_budget(self):
        core, _ = fake_core()
        with self.assertRaises(ValueError):
            bench.run_benchmark(seeds=[], core=core)
        with self.assertRaises(ValueError):
            bench.run_benchmark(seeds=[1], budget=0, core=core)

    def test_missing_core_fails_loudly(self):
        with mock.patch.object(
                bench, "_load_core",
                side_effect=bench.CoreMissingError("no core; refusing")):
            with self.assertRaises(bench.CoreMissingError):
                bench.run_benchmark(seeds=[1], budget=10)
            out, err = io.StringIO(), io.StringIO()
            code = bench.main(["--seeds", "1"], out=out, err=err)
        self.assertEqual(code, 1)
        self.assertIn("refusing", err.getvalue())

    def test_write_results_round_trip(self):
        core, _ = fake_core()
        results = bench.run_benchmark(seeds=[1], budget=10, core=core)
        with tempfile.TemporaryDirectory() as tmp:
            path = bench.write_results(results, Path(tmp) / "results.json")
            loaded = json.loads(path.read_text())
        self.assertEqual(loaded["configurations"].keys(),
                         results["configurations"].keys())

    def test_main_usage_errors_exit_2(self):
        with mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(bench.main(["--seeds", "x,y"]), 2)
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(
            bench.main(["--budget", "0"], out=out, err=err), 2)

    def test_parse_seeds(self):
        self.assertEqual(bench._parse_seeds("1,2, 3"), [1, 2, 3])
        with self.assertRaises(Exception):
            bench._parse_seeds("")


class SpecTest(unittest.TestCase):
    def test_spec_exists_with_required_sections(self):
        spec = (REPO_ROOT / "SPEC.md").read_text(encoding="utf-8")
        self.assertIn("not** an IETF document", spec)
        for heading in (
            "## Abstract",
            "## 3. Roles",
            "## 4. Hunt Protocol",
            "Seed corpus",
            "Minimisation",
            "Novelty and bounty award",
            "## 5. Hunter Strategies",
            "Boundary hunter",
            "Mutation hunter",
            "Stateful hunter",
            "Random hunter",
            "## 6. Minimisation",
            "Invariants",
            "## 7. Novelty Scoring and Bounty Economics",
            "## 8. Signature Taxonomy",
            "## 9. Security Considerations",
            "Sandboxed own-targets only",
            "Oracle trust",
            "Signature gaming",
            "## 10. Honest Limits",
            "Seeded bugs",
            "Toy targets",
        ):
            self.assertIn(heading, spec)


if __name__ == "__main__":
    unittest.main()
