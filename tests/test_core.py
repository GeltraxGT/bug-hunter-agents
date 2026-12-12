import json
import random
import unittest

from bughunters import (
    BoundaryHunter,
    MutationHunter,
    RandomHunter,
    StatefulHunter,
    all_targets,
    bounty_for,
    minimise,
    novelty_score,
    run_hunt,
)

ALL_HUNTERS = [BoundaryHunter, MutationHunter, StatefulHunter, RandomHunter]
SWARM_BUDGET = 300  # executions per hunter per target; swarm finds all


def evaluate(target, inputs):
    try:
        output = target.run(inputs)
    except Exception as exc:
        return True, target.classify(inputs, None, exc)
    if target.oracle(inputs, output):
        return False, None
    return True, target.classify(inputs, output, None)


def size(value):
    return len(json.dumps(value, sort_keys=True))


class NoveltyBountyTest(unittest.TestCase):
    def test_novelty_first_sighting_and_decay(self):
        self.assertEqual(novelty_score("sig", {}), 1.0)
        counts = {}
        scores = []
        for _ in range(4):
            scores.append(novelty_score("sig", counts))
            counts["sig"] = counts.get("sig", 0) + 1
        self.assertEqual(scores, [1.0, 0.5, 1 / 3, 0.25])

    def test_bounty_monotonic_and_novel_pays_more(self):
        novelties = [0.0, 0.1, 0.25, 0.5, 1 / 3, 0.9, 1.0]
        bounties = [bounty_for(n) for n in sorted(novelties)]
        self.assertEqual(bounties, sorted(bounties))
        self.assertGreater(bounty_for(1.0), bounty_for(0.5))
        self.assertGreater(bounty_for(0.5), bounty_for(0.25))


class MinimiseTest(unittest.TestCase):
    def test_minimised_still_fails_same_signature_no_larger(self):
        for target in all_targets():
            for inputs in target.boundary_inputs():
                failed, signature = evaluate(target, inputs)
                if not failed:
                    continue
                minimised = minimise(target, inputs)
                m_failed, m_signature = evaluate(target, minimised)
                self.assertTrue(m_failed, (target.id, inputs, minimised))
                self.assertEqual(m_signature, signature, target.id)
                self.assertLessEqual(size(minimised), size(inputs),
                                     target.id)
                self.assertTrue(target.validate(minimised), target.id)

    def test_minimise_actually_shrinks_bloated_inputs(self):
        bloated = {
            "interval-merge": [[0, 1], [1, 2], [50, 60], [70, 80]],
            "csv-line": '"say ""hi""",ok,extra,fields,here',
            "lru-cache": {"capacity": 2, "ops": [
                ["put", "x", 9], ["get", "x"], ["put", "a", 1],
                ["put", "b", 2], ["get", "a"], ["put", "c", 3],
                ["get", "a"], ["get", "b"], ["get", "c"]]},
            "rle-codec": "aaabbb" + "c" * 15 + "aabb",
        }
        for target in all_targets():
            if target.id not in bloated:
                continue
            inputs = bloated[target.id]
            failed, signature = evaluate(target, inputs)
            self.assertTrue(failed, target.id)
            minimised = minimise(target, inputs)
            self.assertLess(size(minimised), size(inputs), target.id)
            self.assertEqual(evaluate(target, minimised),
                             (True, signature), target.id)

    def test_minimise_passing_input_unchanged(self):
        for target in all_targets():
            for inputs in target.boundary_inputs():
                if not evaluate(target, inputs)[0]:
                    self.assertEqual(minimise(target, inputs), inputs)
                    break


class HunterTest(unittest.TestCase):
    def test_budget_never_exceeded(self):
        for hunter_cls in ALL_HUNTERS:
            for target in all_targets():
                for budget in (0, 1, 7, 50):
                    findings, used = hunter_cls().hunt(
                        target, budget, random.Random(1), set())
                    self.assertLessEqual(used, budget,
                                         (hunter_cls.name, target.id))
                    if budget == 0:
                        self.assertEqual((findings, used), ([], 0))

    def test_hunters_deterministic(self):
        for hunter_cls in ALL_HUNTERS:
            for target in all_targets():
                runs = []
                for _ in range(2):
                    findings, used = hunter_cls().hunt(
                        target, 200, random.Random(99), set())
                    runs.append((used, [
                        (f.signature, f.executions,
                         json.dumps(f.minimised, sort_keys=True))
                        for f in findings]))
                self.assertEqual(runs[0], runs[1],
                                 (hunter_cls.name, target.id))

    def test_findings_minimised_no_larger_and_valid(self):
        for hunter_cls in ALL_HUNTERS:
            for target in all_targets():
                findings, _ = hunter_cls().hunt(
                    target, 300, random.Random(42), set())
                for finding in findings:
                    self.assertLessEqual(size(finding.minimised),
                                         size(finding.inputs))
                    self.assertEqual(
                        evaluate(target, finding.minimised),
                        (True, finding.signature))


class RunHuntTest(unittest.TestCase):
    def test_swarm_finds_every_known_signature_within_budget(self):
        report = run_hunt(budget=SWARM_BUDGET, seed=42)
        self.assertEqual(report.found_signatures, report.known_signatures)
        self.assertGreater(report.known_signatures, 0)

    def test_zero_false_positives(self):
        report = run_hunt(budget=SWARM_BUDGET, seed=42)
        targets = {t.id: t for t in all_targets()}
        for finding in report.findings:
            target = targets[finding.target_id]
            self.assertEqual(evaluate(target, finding.inputs),
                             (True, finding.signature))
            self.assertEqual(evaluate(target, finding.minimised),
                             (True, finding.signature))

    def test_determinism_given_seed(self):
        def snapshot(report):
            return [(f.target_id, f.signature, f.hunter, f.executions,
                     f.novelty, f.bounty,
                     json.dumps(f.minimised, sort_keys=True))
                    for f in report.findings]
        a = run_hunt(budget=200, seed=123)
        b = run_hunt(budget=200, seed=123)
        self.assertEqual(snapshot(a), snapshot(b))
        self.assertEqual(a.total_executions, b.total_executions)

    def test_budget_and_stats_accounting(self):
        budget = 200
        report = run_hunt(budget=budget, seed=42)
        targets = all_targets()
        self.assertEqual(report.total_executions,
                         sum(s.executions for s in report.stats))
        for stats in report.stats:
            self.assertLessEqual(stats.executions, budget * len(targets))
            self.assertEqual(
                stats.findings,
                sum(1 for f in report.findings if f.hunter == stats.hunter))
        self.assertEqual({s.hunter for s in report.stats},
                         {"boundary", "mutation", "stateful"})

    def test_duplicate_signatures_decay_across_swarm(self):
        report = run_hunt(budget=SWARM_BUDGET, seed=42)
        by_signature = {}
        for finding in report.findings:
            by_signature.setdefault(
                (finding.target_id, finding.signature), []).append(finding)
        for findings in by_signature.values():
            novelties = [f.novelty for f in findings]
            self.assertEqual(novelties, sorted(novelties, reverse=True))
            if len(findings) > 1:
                self.assertGreater(findings[0].bounty, findings[1].bounty)

    def test_random_baseline_finds_something(self):
        report = run_hunt(hunters=[RandomHunter()], budget=500, seed=42)
        self.assertGreater(report.found_signatures, 0)


if __name__ == "__main__":
    unittest.main()
