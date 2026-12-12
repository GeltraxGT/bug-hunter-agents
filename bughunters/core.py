"""Hunter strategies, minimiser, novelty economics, and the swarm engine.

Budget semantics: a hunter's ``budget`` is the maximum number of target
executions it may spend, *including* the executions the minimiser uses
to shrink a finding. Hunters never exceed it and are deterministic
given their ``rng``. ``Finding.executions`` counts hunt executions only
(excluding minimisation), so it reads as executions-to-first-find;
``HunterStats.executions`` is the total including minimisation.
Findings are re-verified against the oracle in ``run_hunt`` before
inclusion, so false positives are 0 by construction.
"""

from __future__ import annotations

import copy
import random
from dataclasses import dataclass

from .targets import Target, all_targets


@dataclass
class Finding:
    target_id: str
    signature: str
    hunter: str
    inputs: object            # original failing input
    minimised: object         # minimised failing input (same signature)
    executions: int           # executions spent when found
    novelty: float            # 0..1 at award time
    bounty: int               # credits awarded


@dataclass
class HunterStats:
    hunter: str
    executions: int
    findings: int
    unique_signatures: int


@dataclass
class HuntReport:
    seed: int
    findings: list[Finding]
    stats: list[HunterStats]
    total_executions: int
    known_signatures: int     # total seeded across hunted targets
    found_signatures: int     # unique found


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------

def _evaluate(target: Target, inputs):
    """Return (failed, signature_or_None, output).

    An input the oracle itself rejects (raises on) is invalid, not a
    failure; an exception from the target is a failure.
    """
    try:
        output = target.run(inputs)
    except Exception as exc:  # seeded target crashed: that is a finding
        return True, target.classify(inputs, None, exc), None
    try:
        correct = target.oracle(inputs, output)
    except Exception:
        return False, None, output
    if correct:
        return False, None, output
    return True, target.classify(inputs, output, None), output


def _size(value) -> float:
    """Monotonic complexity measure for shrink acceptance."""
    if isinstance(value, bool) or value is None:
        return 1
    if isinstance(value, (int, float)):
        return 1 + min(abs(value), 10_000)
    if isinstance(value, str):
        return 1 + len(value) * 8 + sum(ord(c) % 64 for c in value) / 64
    if isinstance(value, (list, tuple)):
        return 1 + sum(_size(v) for v in value)
    if isinstance(value, dict):
        return 1 + sum(_size(k) + _size(v) for k, v in value.items())
    return 1


def _shrink_candidates(value):
    """Smaller variants of ``value``: chunk removal + value shrinking."""
    if isinstance(value, list):
        n = len(value)
        # Remove chunks (half, quarter, ...), then single elements.
        chunk = max(1, n // 2)
        while chunk >= 1:
            for i in range(0, n, chunk):
                yield value[:i] + value[i + chunk:]
            if chunk == 1:
                break
            chunk //= 2
        for i, item in enumerate(value):
            for smaller in _shrink_candidates(item):
                yield value[:i] + [smaller] + value[i + 1:]
    elif isinstance(value, dict):
        for key in list(value):
            yield {k: v for k, v in value.items() if k != key}
        for key, item in value.items():
            for smaller in _shrink_candidates(item):
                cand = dict(value)
                cand[key] = smaller
                yield cand
    elif isinstance(value, str):
        n = len(value)
        chunk = max(1, n // 2)
        while chunk >= 1 and n:
            for i in range(0, n, chunk):
                yield value[:i] + value[i + chunk:]
            if chunk == 1:
                break
            chunk //= 2
        for i, ch in enumerate(value):
            if ch > "a":
                yield value[:i] + "a" + value[i + 1:]
            if ch.isdigit() and ch > "0":
                yield value[:i] + "0" + value[i + 1:]
    elif isinstance(value, bool):
        yield False
    elif isinstance(value, int):
        for cand in (0, 1, -1, value // 2,
                     value - 1 if value > 0 else value + 1):
            if cand != value:
                yield cand
    elif isinstance(value, float):
        for cand in (0.0, value / 2, float(int(value))):
            if cand != value:
                yield cand


def _minimise_counted(target: Target, inputs, max_evaluations: int):
    """Greedy shrink preserving failure AND signature.

    Returns (minimised, evaluations_used). A non-failing input is
    returned unchanged.
    """
    if max_evaluations <= 0:
        return copy.deepcopy(inputs), 0
    failed, signature, _ = _evaluate(target, inputs)
    used = 1
    if not failed:
        return copy.deepcopy(inputs), used
    # Keep shrunk inputs in the target's domain when the original is.
    in_domain = target.validate(inputs)
    cache: dict[str, tuple[bool, object]] = {}
    current = copy.deepcopy(inputs)
    current_size = _size(current)
    improved = True
    while improved and used < max_evaluations:
        improved = False
        for cand in _shrink_candidates(current):
            if _size(cand) >= current_size:
                continue
            if in_domain and not target.validate(cand):
                continue
            key = repr(cand)
            if key not in cache:
                if used >= max_evaluations:
                    break
                used += 1
                cand_failed, cand_sig, _ = _evaluate(target, cand)
                cache[key] = (cand_failed, cand_sig)
            cand_failed, cand_sig = cache[key]
            if cand_failed and cand_sig == signature:
                current, current_size = cand, _size(cand)
                improved = True
                break  # restart from the smaller input
    return current, used


def minimise(target: Target, inputs, max_evaluations: int = 2000):
    """Greedy shrink (chunk removal + value shrinking toward 0/""/[])
    preserving failure AND signature. Result still fails the oracle
    (when the input did); a passing input is returned unchanged."""
    result, _ = _minimise_counted(target, inputs, max_evaluations)
    return result


# ---------------------------------------------------------------------------
# Novelty economics
# ---------------------------------------------------------------------------

def novelty_score(signature: str, seen_counts: dict[str, int]) -> float:
    """First sighting 1.0; duplicates decay as 1/(1+count)."""
    return 1.0 / (1 + seen_counts.get(signature, 0))


def bounty_for(novelty: float) -> int:
    """Credits for a finding; monotonic in novelty, novel pays more."""
    novelty = max(0.0, min(1.0, novelty))
    return max(1, round(100 * novelty))


# ---------------------------------------------------------------------------
# Hunters
# ---------------------------------------------------------------------------

class _Session:
    """Per-hunt accounting: budget, findings, minimisation allocation."""

    def __init__(self, hunter_name, target, budget, rng, seen):
        self.hunter_name = hunter_name
        self.target = target
        self.budget = max(0, budget)
        self.rng = rng
        self.seen = seen
        self.used = 0        # total executions incl. minimisation
        self.hunt_used = 0   # hunt executions only
        self.findings: list[Finding] = []
        self._reported: set[str] = set()

    @property
    def remaining(self) -> int:
        return self.budget - self.used

    def try_input(self, inputs):
        """Execute once; record a finding for a new signature.

        Returns (failed, signature, output). Caller must ensure
        ``remaining > 0``.
        """
        self.used += 1
        self.hunt_used += 1
        failed, signature, output = _evaluate(self.target, inputs)
        if failed and signature not in self._reported:
            self._reported.add(signature)
            found_at = self.hunt_used
            # Minimisation executions count against the same budget;
            # keep at least half of what is left for continued hunting.
            cap = min(150, max(0, self.remaining // 2))
            minimised, evals = _minimise_counted(self.target, inputs, cap)
            self.used += evals
            novelty = novelty_score(
                signature,
                {signature: 1} if signature in self.seen else {})
            self.seen.add(signature)
            self.findings.append(Finding(
                target_id=self.target.id,
                signature=signature,
                hunter=self.hunter_name,
                inputs=copy.deepcopy(inputs),
                minimised=minimised,
                executions=found_at,
                novelty=novelty,
                bounty=bounty_for(novelty),
            ))
        return failed, signature, output


class BoundaryHunter:
    """Replays the boundary corpus, then mutations of it."""
    name = "boundary"

    def hunt(self, target, budget, rng, seen):
        session = _Session(self.name, target, budget, rng, seen)
        corpus = target.boundary_inputs() or [target.random_input(rng)]
        for inputs in corpus:
            if session.remaining <= 0:
                break
            session.try_input(inputs)
        round_no = 0
        while session.remaining > 0:
            base = corpus[round_no % len(corpus)]
            inputs = base
            for _ in range(1 + (round_no // len(corpus)) % 3):
                inputs = target.mutate(rng, inputs)
            session.try_input(inputs)
            round_no += 1
        return session.findings, session.used


class MutationHunter:
    """Coverage/novelty-guided corpus evolution.

    Seeds are the boundary corpus plus random inputs (as parents);
    executed children whose behaviour fingerprint (failure signature
    or output shape) is novel join the corpus and are favoured as
    parents. Exact boundary inputs are never replayed.
    """
    name = "mutation"

    def hunt(self, target, budget, rng, seen):
        session = _Session(self.name, target, budget, rng, seen)
        corpus = target.boundary_inputs()
        corpus += [target.random_input(rng) for _ in range(8)]
        fingerprints: set[str] = set()
        while session.remaining > 0:
            if rng.random() < 0.7 and len(corpus) > 20:
                parent = rng.choice(corpus[-20:])
            else:
                parent = rng.choice(corpus)
            child = parent
            for _ in range(rng.choice([1, 1, 2, 3])):
                child = target.mutate(rng, child)
            failed, signature, output = session.try_input(child)
            fingerprint = signature if failed else f"ok:{output!r:.80}"
            if fingerprint not in fingerprints:
                fingerprints.add(fingerprint)
                corpus.append(child)
                if len(corpus) > 200:
                    corpus.pop(0)
        return session.findings, session.used


class StatefulHunter:
    """Op-sequence hunting.

    For stateful targets it splices and mutates op sequences; for
    non-stateful targets it walks repeated-call sequences, evolving
    the input step by step and executing every call.
    """
    name = "stateful"

    def hunt(self, target, budget, rng, seen):
        session = _Session(self.name, target, budget, rng, seen)
        corpus = target.boundary_inputs()
        while session.remaining > 0:
            if corpus and rng.random() < 0.7:
                current = copy.deepcopy(rng.choice(corpus))
            else:
                current = target.random_input(rng)
            if target.stateful and corpus and rng.random() < 0.4:
                current = self._splice(rng, current, rng.choice(corpus))
            for _ in range(rng.randrange(3, 9)):
                if session.remaining <= 0:
                    break
                session.try_input(current)
                current = target.mutate(rng, current)
        return session.findings, session.used

    @staticmethod
    def _splice(rng, a, b):
        """Splice the op sequence of ``b`` into ``a`` (dict-with-ops)."""
        if not (isinstance(a, dict) and isinstance(b, dict)
                and isinstance(a.get("ops"), list)
                and isinstance(b.get("ops"), list)):
            return a
        cut_a = rng.randrange(len(a["ops"]) + 1)
        cut_b = rng.randrange(len(b["ops"]) + 1)
        spliced = copy.deepcopy(a)
        spliced["ops"] = copy.deepcopy(a["ops"][:cut_a] + b["ops"][cut_b:])
        return spliced


class RandomHunter:
    """Baseline: uniform random inputs, no guidance."""
    name = "random"

    def hunt(self, target, budget, rng, seen):
        session = _Session(self.name, target, budget, rng, seen)
        while session.remaining > 0:
            session.try_input(target.random_input(rng))
        return session.findings, session.used


# ---------------------------------------------------------------------------
# Swarm engine
# ---------------------------------------------------------------------------

def run_hunt(targets=None, hunters=None, budget: int = 2000,
             seed: int = 42) -> HuntReport:
    """Run the swarm. Default: all targets, boundary+mutation+stateful.

    ``budget`` is executions per hunter per target. Findings are
    re-verified against the oracle before inclusion (false positives
    0 by construction), and novelty/bounty are awarded at inclusion
    time so duplicates across the swarm decay.
    """
    if targets is None:
        targets = all_targets()
    if hunters is None:
        hunters = [BoundaryHunter(), MutationHunter(), StatefulHunter()]
    hunters = [h() if isinstance(h, type) else h for h in hunters]

    findings: list[Finding] = []
    stats_by_hunter: dict[str, HunterStats] = {}
    seen_counts: dict[str, int] = {}
    seen_by_target: dict[str, set[str]] = {t.id: set() for t in targets}

    for target in targets:
        for hunter in hunters:
            rng = random.Random(f"{seed}:{target.id}:{hunter.name}")
            found, used = hunter.hunt(
                target, budget, rng, seen_by_target[target.id])
            stats = stats_by_hunter.setdefault(
                hunter.name, HunterStats(hunter.name, 0, 0, 0))
            stats.executions += used
            for finding in found:
                # Re-verify original and minimised against the oracle.
                ok = True
                for candidate in (finding.inputs, finding.minimised):
                    failed, signature, _ = _evaluate(target, candidate)
                    if not failed or signature != finding.signature:
                        ok = False
                        break
                if not ok:
                    continue
                key = f"{target.id}:{finding.signature}"
                finding.novelty = novelty_score(key, seen_counts)
                finding.bounty = bounty_for(finding.novelty)
                seen_counts[key] = seen_counts.get(key, 0) + 1
                findings.append(finding)
                stats.findings += 1

    stats_list = []
    for hunter in hunters:
        stats = stats_by_hunter[hunter.name]
        stats.unique_signatures = len({
            f"{f.target_id}:{f.signature}" for f in findings
            if f.hunter == hunter.name})
        stats_list.append(stats)

    return HuntReport(
        seed=seed,
        findings=findings,
        stats=stats_list,
        total_executions=sum(s.executions for s in stats_list),
        known_signatures=sum(len(t.known_signatures) for t in targets),
        found_signatures=len({f"{f.target_id}:{f.signature}"
                              for f in findings}),
    )
