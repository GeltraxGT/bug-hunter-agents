# Bug Hunter Agents — CONTRACT

Binding interface contract for parallel slices. Workers implement against
this; integration reconciles. Python 3.10+ stdlib only. No network in core.
Sandboxed execution of the repo's own seeded target modules only — hunters
never execute arbitrary/external code.

## Package layout

```
bughunters/
  __init__.py      # re-exports public API below
  core.py          # Slice A: types, hunters, minimiser, novelty, engine
  targets.py       # Slice A: seeded buggy target modules + oracles
  cli.py           # Slice B: demo|bench|hunt, exit codes 0/2/1
benchmarks/bench.py        # Slice B (results.json generated at integration)
bin/bughunt                # Slice B, executable
SPEC.md                    # Slice B, RFC-style
web/index.html, web/hunt.js, web/hunt.css   # Slice C demo
tests/test_*.py            # each slice owns its tests
index.html                 # root redirect to web/ (Slice C or integration)
```

## Core API (Slice A owns; B/C code against it)

Inputs are JSON-able values (list/dict/str/int/float/bool/None).

```python
# targets.py
@dataclass(frozen=True)
class Target:
    id: str
    description: str
    stateful: bool
    known_signatures: tuple[str, ...]   # seeded bug signatures, for scoring only

    def run(self, inputs): ...          # execute seeded implementation
    def oracle(self, inputs, output) -> bool: ...   # True = correct
    def classify(self, inputs, output, exc) -> str: ...  # failure signature
    def random_input(self, rng: random.Random): ...
    def boundary_inputs(self) -> list: ...   # boundary corpus
    def mutate(self, rng, inputs): ...       # one mutation step

def all_targets() -> list[Target]: ...
# At least 5 seeded targets, incl. >=1 stateful (op-sequence inputs),
# each with >=1 real seeded bug reachable by its hunters/oracle:
# interval merge, CSV line parsing, LRU cache (stateful),
# date arithmetic, run-length codec (or equivalents of equal depth).

# core.py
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

class BoundaryHunter:  name = "boundary"
class MutationHunter:  name = "mutation"
class StatefulHunter:  name = "stateful"
class RandomHunter:    name = "random"    # baseline
# Each: hunt(target, budget: int, rng, seen: set[str]) -> tuple[list[Finding], int]
#   budget = max target executions; returns findings + executions used.
#   Deterministic given rng. Never exceeds budget.

def minimise(target, inputs) -> object:
    # Greedy shrink (chunk removal + value shrinking toward 0/""/[])
    # preserving failure AND signature. Result still fails oracle.

def novelty_score(signature: str, seen_counts: dict[str, int]) -> float:
    # First sighting 1.0; duplicates decay (e.g. 1/(1+count)).

def bounty_for(novelty: float) -> int:
    # Monotonic in novelty; novel bug pays strictly more than duplicate.

def run_hunt(targets=None, hunters=None, budget=2000, seed=42) -> HuntReport:
    # Default: all targets, boundary+mutation+stateful swarm.
    # budget = executions per hunter per target.
    # Findings re-verified against oracle before inclusion
    # (false positives must be 0 by construction).
```

## Benchmark (Slice B)

`benchmarks/bench.py` runs, over multiple seeds and a fixed execution
budget per hunter per target: each hunter alone, the swarm
(boundary+mutation+stateful), and the random baseline. Metrics: unique
signatures found / known, executions to first find per signature,
false positives (recheck), wall time. Writes `benchmarks/results.json`
only when run; numbers in README come from a real integration run.
Seeded-bug honesty: bugs are planted, targets are toys — stated in
README/SPEC. `python3 benchmarks/bench.py` must work standalone once
core is merged; before that it may fail loudly, never fabricate.

## CLI (Slice B)

`bin/bughunt demo|bench|hunt [--seed N] [--budget N]`, exit 0 ok,
2 usage error, 1 runtime failure. `demo` prints a short seeded hunt;
`hunt` prints findings with minimised inputs and bounties.

## Demo (Slice C)

Self-contained `web/` page, zero external resources: hunters swarming a
code grid, findings popping with signature + bounty, a minimisation
shrink animation, bounty leaderboard, loading state first,
reduced-motion + keyboard support, status in words not colour alone.
Honestly labelled in-browser simulation (seeded bugs, toy targets).

## Rules for every slice

- Owner confirmation (2026-12-12): "I confirm you may go ahead in all
  ten crazy-slate-3 clones despite the execution-risk check: write and
  run code, PRs, merge, benchmarks, deploy Pages."
- GeltraxGT only. Never touch Geltrax69. No backdating. No credentials
  read/printed/committed. MIT. Real PRs/issues only.
- Branch per slice; PR merged only after green CI (Python 3.10 + 3.12,
  `python -m unittest discover -s tests`).
- Plain `git push` cannot work for GeltraxGT; publish branches with
  `python3 ~/workspace/ci-healer-tools/api_push.py <clone> <branch> bug-hunter-agents`.
- Commit identity: GeltraxGT <88043201+GeltraxGT@users.noreply.github.com>.
