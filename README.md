# Bug Hunter Agents

Agents hunt bugs. Three property-based fuzzing hunters with different
strategies — **boundary** (edge-value corpus), **mutation**
(fingerprint-guided corpus evolution), **stateful** (op-sequence
splicing) — swarm seeded buggy modules. Every finding is minimised
automatically to a small reproducing case, and novel bug signatures
earn bounties while duplicates pay decayed rates, so hunters are
rewarded for finding *new* bugs, not the same one again.

**Live demo:** https://geltraxgt.github.io/bug-hunter-agents/
**Spec:** [SPEC.md](SPEC.md) — hunt protocol, minimisation invariants,
novelty/bounty economics, security considerations.

![Hunters swarming the code grid](docs/screenshots/demo.png)
![Hunt in motion](docs/screenshots/hunt.gif)

The demo is an honestly labelled in-browser simulation (8 toy
signatures); the real hunt runs in Python against 10 seeded signatures.

## Quickstart

```bash
git clone https://github.com/GeltraxGT/bug-hunter-agents.git
cd bug-hunter-agents
./bin/bughunt demo --seed 42 --budget 300
./bin/bughunt hunt --seed 42 --budget 300   # all findings, minimised
python3 benchmarks/bench.py                 # hunters vs random baseline
python3 -m unittest discover -s tests -v    # 60 tests
```

```python
from bughunters import run_hunt

report = run_hunt(budget=300, seed=42)
print(report.found_signatures, '/', report.known_signatures, 'signatures,',
      report.total_executions, 'executions')
for f in report.findings[:3]:
    print(f.hunter, f.signature, 'bounty', f.bounty, 'minimised', f.minimised)
# 10 / 10 signatures, 4500 executions
# boundary touching-not-merged bounty 100 minimised [[0, 1], [1, 1]]
# ...
```

Python 3.10+ standard library only. No dependencies, no network.

## Targets

Five seeded buggy modules, two planted bug signatures each (10 known),
each checked by an independent oracle:

| Target | Oracle | Seeded bugs |
|---|---|---|
| interval-merge | correct merge | touching intervals not merged; nested interval shrinks end |
| csv-line | stdlib `csv` | escaped quote mishandled; empty field dropped |
| lru-cache (stateful) | OrderedDict model | `get` doesn't promote; `put` update leaves stale order |
| date-arithmetic | stdlib `datetime` | century leap year; year rollover |
| rle-codec | round-trip identity | long run truncated; trailing singleton dropped |

## Benchmark (real run, `benchmarks/results.json`)

Seeds 1–5, budget 500 executions per hunter per target. Every
configuration finds **10/10** at that budget — the seeded bugs are
reachable and the budget is generous, so coverage doesn't separate
strategies here. Executions-to-first-find does:

| Configuration | Found | Mean executions to first find | False positives | Wall s/run |
|---|---:|---:|---:|---:|
| swarm (boundary+mutation+stateful) | 10/10 | **2.1** | 0 | 0.370 |
| boundary | 10/10 | 3.7 | 0 | 0.118 |
| stateful | 10/10 | 10.0 | 0 | 0.139 |
| mutation | 10/10 | 12.6 | 0 | 0.202 |
| random (baseline) | 10/10 | 30.2 | 0 | 0.131 |

At a tight budget of 25/hunter/target, coverage separates:
boundary and swarm still 10/10, mutation 8.6/10, stateful 8.4/10,
random 7.6/10 (`python3 benchmarks/bench.py --budget 25`).

Honest reading: the boundary hunter is fastest largely because its
corpus contains trigger-shaped edge values by design — that is the
strategy working as intended, not a fair fight against random. The
swarm's edge is real but modest here, and it spends up to 3× a single
hunter's executions. Random's worst case is the stateful
`get-no-promote` bug (mean 225.6 executions to first find vs
boundary's 2) — sequence bugs are where strategy matters most.
False positives are 0 by construction: findings are re-verified
against the oracle before inclusion, and the benchmark rechecks
minimised inputs independently.

## How it works

- **Hunt protocol** — seed corpus → hunt → finding → minimisation →
  novelty/bounty award. See [SPEC.md](SPEC.md).
- **Minimisation** — greedy chunk removal + value shrinking toward
  0/`""`/`[]`, preserving failure *and* signature, staying inside the
  target's input domain. `[[0, 1], [1, 1]]` is a complete bug report.
- **Novelty economics** — first sighting of a signature: novelty 1.0,
  bounty 100. Duplicates decay (0.5 → 50, 0.33 → 33), so a swarm
  spreads out instead of piling onto the easiest bug.
- **Determinism** — same seed, same hunt, same findings.

## Honest limits

- **Seeded bugs, toy targets.** Numbers measure strategy behaviour on
  planted bugs, not real-world fuzzing power. No coverage guidance
  from instrumentation (mutation uses output-fingerprint novelty), no
  grammar awareness beyond per-target mutators.
- **Sandboxed by construction:** hunters only execute this repo's own
  target modules. There is no mode that runs external code, and adding
  one would need real isolation (see SPEC security section).
- **Oracle trust:** a wrong oracle manufactures false bugs; signatures
  can be gamed by splitting failure classes. Discussed in SPEC, not
  solved.
- Simulated bounty credits only — no real payments.

## Future work

Coverage-guided mutation via `sys.settrace`, grammar-aware generators,
cross-target signature clustering, hunter strategy evolution across
seasons, a second implementation against SPEC.md.

MIT licensed. Part of the GeltraxGT crazy-concepts series.
