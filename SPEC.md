# Bug Hunter Agents — Hunt Protocol Specification

```
Independent submission                                  GeltraxGT
Category: Informational (experimental)                  December 2026
```

> **Status of this memo.** This document is written in the style of an
> RFC for readability. It is **not** an IETF document, has not been
> reviewed by the IETF, and carries no standards status. It specifies
> the protocol implemented by this repository (see `CONTRACT.md` for
> the binding code-level interface).

## Abstract

Bug Hunter Agents is a small, self-contained experiment in
strategy-diverse property-based fuzzing. Several hunter agents, each
with a different input-generation strategy, swarm a set of seeded
buggy target modules. A target pairs an implementation with an oracle
that decides correctness. When a hunter produces an input the oracle
rejects, the finding is automatically minimised to a small
reproducer, classified by a failure signature, scored for novelty
against everything the swarm has already seen, and paid a bounty in
credits that decays for duplicates. This specification defines the
roles, messages, phases, hunter strategies, minimisation algorithm,
novelty and bounty economics, signature taxonomy, security
considerations, and honest limits of the system.

## 1. Introduction

Single-strategy fuzzers have blind spots: uniform random inputs rarely
hit boundary conditions, boundary corpora rarely explore deep state,
and neither adapts from near-misses. This system tests a simple
hypothesis — that a *swarm* of cheap, specialised hunters finds more
distinct bugs per execution than any one strategy (including a random
baseline) — and makes the economics of discovery explicit by paying
for novelty rather than volume.

The key words **MUST**, **MUST NOT**, **SHOULD**, and **MAY** in this
document are to be interpreted as in RFC 2119, by courtesy only.

### 1.1 Honest scope, up front

The bugs are **seeded** (planted deliberately), the targets are
**toys** (small pure functions and one stateful cache), and hunters
only ever execute this repository's own target modules. Nothing here
is a production fuzzer, and benchmark numbers measure strategy
behaviour on planted bugs, not real-world bug-finding ability. See
Section 10.

## 2. Terminology

- **Target** — a seeded module under test: an implementation, an
  oracle, a failure classifier, and input-generation helpers
  (`random_input`, `boundary_inputs`, `mutate`).
- **Oracle** — a predicate `oracle(inputs, output) -> bool`; `True`
  means the output is correct for the inputs. An exception raised by
  the implementation is also a failure.
- **Hunter** — an agent implementing one input-generation strategy.
- **Finding** — a verified failing input, with its minimised form,
  signature, novelty score, and bounty.
- **Signature** — a short string classifying a failure (Section 8).
  Two findings with the same signature are treated as the same bug.
- **Budget** — the maximum number of target executions granted to one
  hunter against one target. Budgets are counted in executions, not
  wall time, so results are comparable across machines.
- **Seen set** — the set of signatures already found in a hunt; the
  basis for novelty scoring.
- **Bounty** — credits awarded for a finding, monotonic in novelty.

Inputs are JSON-able values (`list`/`dict`/`str`/`int`/`float`/
`bool`/`None`) so findings can be printed, stored, and replayed
verbatim. Stateful targets take an operation sequence (a list of
operations) as their input.

## 3. Roles

| Role | Responsibility |
|---|---|
| Coordinator (`run_hunt`) | Selects targets and hunters, allocates budgets, threads the shared seen set through hunters, re-verifies findings, assembles the report. |
| Hunter | Generates inputs by its strategy, executes the target, checks the oracle, reports candidate findings. MUST NOT exceed its budget. |
| Target | Executes its seeded implementation; supplies oracle, classifier, and generation helpers. |
| Minimiser | Shrinks a failing input while preserving failure and signature (Section 6). |
| Novelty/bounty scorer | Scores a signature against the seen set and converts novelty to credits (Section 7). |
| Benchmark harness | Runs hunters alone, the swarm, and the random baseline over multiple seeds at a fixed budget (`benchmarks/bench.py`). |

Hunters are stateless across hunts: all cross-hunter communication
flows through the coordinator via the seen set and the findings list.
There is no direct hunter-to-hunter messaging; "swarm" means shared
novelty state plus complementary strategies, not negotiation.

## 4. Hunt Protocol

A hunt proceeds in five phases. Messages below are shown as JSON for
clarity; in-process they are the dataclasses named in `CONTRACT.md`
(`Finding`, `HunterStats`, `HuntReport`).

### 4.1 Phase 1 — Seed corpus

The coordinator enumerates targets (default: all seeded targets) and
hunters (default: the boundary + mutation + stateful swarm; the
random hunter is a baseline, not part of the default swarm). Each
target exposes a boundary corpus (`boundary_inputs()`) and a random
input generator; these form the seed corpus from which hunters start.

```json
{"phase": "seed", "seed": 42, "budget_per_hunter_per_target": 2000,
 "targets": ["interval-merge", "csv-line", "lru-cache",
             "date-arith", "rle-codec"],
 "hunters": ["boundary", "mutation", "stateful"]}
```

(Target ids are illustrative; the authoritative list is whatever
`all_targets()` returns.)

Determinism: a hunt MUST be deterministic given its seed. Each hunter
receives a `random.Random` derived from the hunt seed, so the same
seed reproduces the same findings, minimisations, and bounties.

### 4.2 Phase 2 — Hunt

For each (target, hunter) pair, the coordinator grants a budget and
the current seen set:

```
hunter.hunt(target, budget, rng, seen) -> (findings, executions_used)
```

The hunter loops: generate an input, execute `target.run(inputs)`,
check `target.oracle(inputs, output)` (or catch an exception). Every
target execution — including executions spent minimising — SHOULD be
accounted against the budget where the implementation can do so, and
the hunter MUST NOT exceed the budget. `executions_used` is reported
back so the coordinator can total the hunt's cost.

### 4.3 Phase 3 — Finding

On oracle rejection or exception, the hunter classifies the failure
(`target.classify(inputs, output, exc)`) into a signature and emits a
candidate finding:

```json
{"phase": "finding", "target_id": "interval-merge",
 "signature": "interval-merge:adjacent-not-merged",
 "hunter": "boundary", "inputs": [[0, 1], [1, 2]],
 "executions": 7}
```

Before a finding is admitted to the report, the coordinator (or the
hunter, by construction) MUST re-verify it: re-executing the
minimised input must still fail the oracle with the same signature.
False positives in a `HuntReport` are therefore zero by construction;
the benchmark independently rechecks this (Section 9).

### 4.4 Phase 4 — Minimisation

Each admitted finding is minimised (Section 6) before scoring, so the
report carries a small reproducer rather than the raw generated
input:

```json
{"phase": "minimised", "signature": "interval-merge:adjacent-not-merged",
 "minimised": [[0, 1], [1, 2]]}
```

### 4.5 Phase 5 — Novelty and bounty award

The coordinator scores the signature against the seen set *at award
time*, pays the bounty, then records the signature as seen:

```json
{"phase": "award", "signature": "interval-merge:adjacent-not-merged",
 "novelty": 1.0, "bounty": 100}
```

Award order matters: the first hunter to surface a signature earns
the full novelty bounty; later duplicates earn the decayed rate. The
final `HuntReport` aggregates findings, per-hunter statistics
(executions, findings, unique signatures), total executions, and
`found_signatures / known_signatures` coverage against the seeded
bug count (known signatures are used for scoring only and MUST NOT be
consulted by hunters while hunting).

## 5. Hunter Strategies

### 5.1 Boundary hunter (`boundary`)

Walks the target's boundary corpus and systematic perturbations of it:
empty inputs, singletons, zero/negative/extreme values, adjacent and
touching intervals, leap dates, capacity-edge operation counts, and
similar edge cases. Rationale: seeded (and real) bugs cluster at
boundaries that uniform sampling almost never generates. This hunter
is largely deterministic and front-loads its finds; its weakness is
that it cannot discover failures needing long or specific input
combinations outside its corpus.

### 5.2 Mutation hunter (`mutation`)

Starts from seed inputs (boundary corpus plus random inputs) and
applies repeated single-step mutations via `target.mutate(rng,
inputs)` — tweaking numbers, inserting/deleting elements, splicing
strings, duplicating operations. Inputs that fail are findings;
inputs that pass MAY be retained as parents for further mutation.
Rationale: mutation explores the neighbourhood of interesting inputs
and can chain small changes into failures no corpus contains. Its
weakness is wasted executions wandering uninteresting regions.

### 5.3 Stateful hunter (`stateful`)

Generates operation sequences for stateful targets (e.g. put/get/
evict sequences against an LRU cache), biased toward sequences that
stress capacity limits, re-access after eviction, and update-in-place.
For stateless targets it MAY fall back to sequence-like list inputs or
defer to random generation. Rationale: stateful bugs (stale entries,
wrong eviction order) are unreachable by single-call inputs; only the
sequence is the input. Its weakness is a huge search space per
execution.

### 5.4 Random hunter (`random`, baseline)

Draws inputs uniformly from `target.random_input(rng)`. It exists as
the honest baseline: any claim that strategy diversity helps must
beat this hunter at equal budget in the benchmark. It is not part of
the default swarm.

All hunters share the same contract: deterministic given `rng`,
budget-respecting, and signature-agnostic (they report whatever the
classifier returns; they do not target specific known signatures).

## 6. Minimisation

### 6.1 Algorithm

`minimise(target, inputs)` performs greedy delta-style shrinking:

1. Record the original failure signature `S`.
2. Repeatedly attempt, in order:
   - **Chunk removal** — delete contiguous chunks of list/string
     inputs (halving chunk size down to single elements), and delete
     dict entries.
   - **Value shrinking** — move numbers toward 0, strings toward
     `""`, nested structures toward `[]`/`{}`, booleans toward
     `False`.
3. Accept a candidate shrink only if the candidate still fails the
   oracle (or raises) **and** classifies to the same signature `S`.
4. Stop when a full pass makes no accepted shrink (a local minimum)
   or an internal execution cap is reached.

### 6.2 Invariants

- **Failure preservation:** the result still fails the oracle (or
  raises). A minimiser that returns a passing input is broken.
- **Signature preservation:** the result classifies to the original
  signature `S` — shrinking must not morph one bug into another.
- **Monotonicity:** every accepted step strictly reduces a size
  measure (element count, then magnitude/length), so the algorithm
  terminates.
- **Idempotence (expected):** minimising an already-minimised input
  returns an equivalent input.
- **No invention:** the result is derived from the original input by
  removal/shrinking only; the minimiser never synthesises new values
  beyond shrink targets (0, `""`, `[]`).

The result is a *local* minimum, not a guaranteed globally smallest
reproducer — greedy shrinking can get stuck, and that is acceptable:
the goal is a readable reproducer, not a proof of minimality.

## 7. Novelty Scoring and Bounty Economics

### 7.1 Novelty

`novelty_score(signature, seen_counts)` returns a float in `[0, 1]`:

- First sighting of a signature: novelty **1.0**.
- Duplicates decay, e.g. `1 / (1 + count)` where `count` is the
  number of previous sightings: second sighting 0.5, third ≈0.33,
  and so on. The exact curve is an implementation choice; it MUST be
  strictly decreasing in `count` and bounded in `[0, 1]`.

### 7.2 Bounty

`bounty_for(novelty)` converts novelty to integer credits. It MUST be
monotonic non-decreasing in novelty, and a novel bug MUST pay
strictly more than a duplicate (e.g. `round(100 * novelty)`, so a
first find pays 100 and a second sighting 50).

### 7.3 Economic rationale

Paying for novelty rather than volume aligns hunter incentives with
coverage: re-finding the same bug is worth something (it confirms
reachability and may yield a smaller reproducer) but far less than
finding a new one. In a swarm this rewards strategy diversity — a
hunter whose strategy reaches signatures the others miss earns more
per execution. The leaderboard metric that matters is bounty (or
unique signatures) per thousand executions, not raw finding count,
which is trivially gameable by re-reporting duplicates (Section 9.3).

Credits are fictional. There is no payout, no market, and no
adversarial hunter in this codebase; the economics are a scoring
device, not a security mechanism.

## 8. Signature Taxonomy

A signature is a string of the form:

```
<target-id>:<failure-class>
```

Examples (illustrative): `interval-merge:adjacent-not-merged`,
`csv-line:quoted-comma-split`, `lru-cache:stale-after-evict`,
`date-arith:leap-day-off-by-one`, `rle-codec:roundtrip-mismatch`,
plus generic classes such as `<target-id>:exception:<ExcType>` for
crashes and `<target-id>:oracle-mismatch` for unclassified wrong
answers.

Rules:

- Signatures are assigned by the target's `classify`, never invented
  by hunters — classification is part of the target's ground truth.
- One seeded bug SHOULD map to one signature, so
  `found / known` coverage is meaningful. If two distinct bugs share
  a signature, coverage undercounts; if one bug splits across
  signatures, novelty overpays. Both are target-authoring errors.
- Signatures MUST be stable across runs and seeds (no memory
  addresses, timestamps, or input echoes), or novelty scoring and
  benchmark aggregation break.

## 9. Security Considerations

### 9.1 Sandboxed own-targets only

Hunters execute **only this repository's own seeded target modules**,
in-process, with JSON-able inputs. There is no facility to load,
import, or execute arbitrary or external code, no network access in
the core, and no filesystem access from hunters. This is a hard
design boundary, not a configuration option: pointing these hunters
at untrusted code would require a real sandbox (separate process,
resource limits, syscall filtering) that this project deliberately
does not build. Do not remove the boundary casually.

Even own-target execution deserves care: a seeded bug could in
principle loop forever on some input. Budgets count executions, not
time, so a single hanging execution is not bounded by the budget;
targets are therefore kept small, total, and obviously terminating,
and the benchmark records wall time so pathological slowdowns are
visible.

### 9.2 Oracle trust

The oracle is ground truth by definition: if the oracle is wrong, the
hunt finds "bugs" that are oracle errors and misses real ones the
oracle blesses. Oracles here are simple, independently-written
reference checks (e.g. a naive correct implementation or a roundtrip
property). Anyone adding a target MUST write the oracle independently
of the seeded implementation — sharing code between them lets the
same bug hide in both. Re-verification (Section 4.3) protects against
flaky findings, not against a wrong oracle.

### 9.3 Signature gaming

Because bounties pay for novel signatures, a hypothetical adversarial
hunter could game the system by: re-reporting duplicates under
trivially varied inputs (defeated by signature-based novelty decay),
splitting one bug into many signatures (defeated by target-owned
classification, Section 8), or minimising toward a different,
easier signature (defeated by signature preservation, Section 6.2).
In this codebase hunters are trusted, first-party code, so these are
design notes rather than active defences — but the mitigations above
are why classification and minimisation invariants are specified as
MUSTs.

### 9.4 Resource use

Budgets bound executions per hunter per target; a hunt's total cost is
`hunters × targets × budget` plus minimisation. The CLI defaults are
sized to finish in seconds. There are no credentials, no network, and
no persisted state beyond `benchmarks/results.json` when the
benchmark is explicitly run.

## 10. Honest Limits

- **Seeded bugs.** Every bug was planted to be findable. Coverage
  (`found / known`) measures rediscovery of known plants, not
  discovery ability on unknown code. A hunter tuned to these plants
  would look good here and mean nothing elsewhere.
- **Toy targets.** Interval merging, CSV lines, an LRU cache, date
  arithmetic, and a run-length codec are textbook-sized. Real
  software has larger state, I/O, concurrency, and specification
  ambiguity that this protocol does not address.
- **Oracle availability.** The whole approach presumes a cheap,
  trustworthy correctness oracle. Most real code does not have one;
  crash-only fuzzing is the usual fallback and finds a narrower class
  of bugs.
- **No coverage guidance.** Hunters do not instrument target code or
  retain inputs by coverage novelty (as AFL/libFuzzer do); strategies
  are black-box. This keeps the experiment legible and caps its
  power.
- **Local minimisation.** Greedy shrinking reaches a local minimum
  (Section 6.2); reproducers may not be globally minimal.
- **Fictional economics.** Bounties are a scoring device (Section
  7.3). Nothing here validates incentive design against real
  adversaries.
- **Benchmark variance.** Multiple seeds and fixed budgets reduce,
  but do not eliminate, variance; small seed counts should be read as
  indicative. Wall time is machine-dependent and reported for sanity,
  not comparison.

## 11. Benchmark Methodology

`benchmarks/bench.py` runs, over multiple seeds at a fixed execution
budget per hunter per target: each hunter alone (boundary, mutation,
stateful), the swarm (all three), and the random baseline. For each
configuration it reports unique signatures found / known, executions
to first find per signature, false positives on independent recheck
(re-executing each finding's minimised input against its target and
oracle), and wall time. Results are written to
`benchmarks/results.json` only when the benchmark is actually run
against the real core; the harness MUST fail loudly rather than
fabricate numbers if the core is absent. README numbers, if any, come
from a real run of this harness.

Note the swarm spends up to 3× the executions of a single hunter at
the same per-hunter budget; comparisons SHOULD therefore look at both
coverage and executions-to-first-find, not coverage alone.

## 12. CLI

```
bin/bughunt demo|bench|hunt [--seed N] [--budget N]
```

- `demo` — a short seeded hunt summary (small default budget).
- `hunt` — findings with minimised inputs and bounties.
- `bench` — run the benchmark and print a summary table.

Exit codes: `0` success, `2` usage error, `1` runtime failure
(including "core not present" in a partial checkout, reported
clearly rather than as a traceback).

## 13. IANA Considerations

None. No registries, ports, or media types are defined. (This section
exists because RFC-style documents have one; honesty includes
admitting when it is empty.)

## 14. References

- RFC 2119, "Key words for use in RFCs to Indicate Requirement
  Levels" (style reference only).
- Claessen & Hughes, "QuickCheck: A Lightweight Tool for Random
  Testing of Haskell Programs", ICFP 2000 — property-based testing
  and shrinking.
- Zeller & Hildebrandt, "Simplifying and Isolating Failure-Inducing
  Input", IEEE TSE 2002 — delta debugging, the ancestor of the
  minimiser in Section 6.
- `CONTRACT.md` in this repository — the binding code interface this
  specification describes.
