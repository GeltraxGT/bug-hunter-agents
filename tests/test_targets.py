import copy
import json
import random
import unittest

from bughunters import all_targets


def evaluate(target, inputs):
    """(failed, signature) via the public target API only."""
    try:
        output = target.run(inputs)
    except Exception as exc:
        return True, target.classify(inputs, None, exc)
    if target.oracle(inputs, output):
        return False, None
    return True, target.classify(inputs, output, None)


class TargetsTest(unittest.TestCase):
    def setUp(self):
        self.targets = all_targets()

    def test_at_least_five_targets_one_stateful(self):
        self.assertGreaterEqual(len(self.targets), 5)
        self.assertTrue(any(t.stateful for t in self.targets))
        ids = [t.id for t in self.targets]
        self.assertEqual(len(ids), len(set(ids)))

    def test_each_target_has_known_signatures(self):
        for target in self.targets:
            self.assertTrue(target.known_signatures, target.id)
            self.assertEqual(len(target.known_signatures),
                             len(set(target.known_signatures)))

    def test_boundary_corpus_triggers_every_known_signature(self):
        for target in self.targets:
            found = set()
            passes = 0
            for inputs in target.boundary_inputs():
                failed, signature = evaluate(target, inputs)
                if failed:
                    found.add(signature)
                else:
                    passes += 1
            self.assertEqual(found, set(target.known_signatures),
                             target.id)
            self.assertGreater(passes, 0, f"{target.id}: no control input")

    def test_inputs_are_json_able(self):
        rng = random.Random(7)
        for target in self.targets:
            samples = target.boundary_inputs()
            samples += [target.random_input(rng) for _ in range(20)]
            samples += [target.mutate(rng, s) for s in samples[:10]]
            for sample in samples:
                json.dumps(sample)  # must not raise

    def test_random_and_mutate_stay_in_domain(self):
        rng = random.Random(11)
        for target in self.targets:
            for _ in range(50):
                self.assertTrue(target.validate(target.random_input(rng)),
                                target.id)
            for inputs in target.boundary_inputs():
                for _ in range(10):
                    self.assertTrue(
                        target.validate(target.mutate(rng, inputs)),
                        target.id)

    def test_random_input_deterministic_given_rng(self):
        for target in self.targets:
            a = [target.random_input(random.Random(3)) for _ in range(5)]
            b = [target.random_input(random.Random(3)) for _ in range(5)]
            self.assertEqual(a, b, target.id)

    def test_mutate_does_not_mutate_original(self):
        rng = random.Random(5)
        for target in self.targets:
            for inputs in target.boundary_inputs():
                original = copy.deepcopy(inputs)
                target.mutate(rng, inputs)
                self.assertEqual(inputs, original, target.id)

    def test_boundary_inputs_are_fresh_copies(self):
        for target in self.targets:
            first = target.boundary_inputs()
            first.append("corrupted")
            self.assertNotIn("corrupted", target.boundary_inputs())


if __name__ == "__main__":
    unittest.main()
