#!/usr/bin/env python3
"""Benchmark harness for Bug Hunter Agents (slice B).

Runs, over multiple seeds at a fixed execution budget per hunter per
target: each hunter alone (boundary, mutation, stateful), the swarm
(boundary+mutation+stateful), and the random baseline.

Metrics per configuration: unique signatures found / known,
executions to first find per signature, false positives on
independent recheck, and wall time.

Honesty rules (CONTRACT.md / SPEC.md section 11):
- Bugs are seeded and targets are toys; numbers measure strategy
  behaviour on planted bugs, not real-world fuzzing ability.
- results.json is written only when this harness actually runs
  against the real core. If the core (slice A) is absent, this fails
  loudly -- it never fabricates numbers.
- The swarm spends up to 3x the executions of a single hunter at the
  same per-hunter budget; read coverage alongside
  executions-to-first-find.

Usage: python3 benchmarks/bench.py [--seeds 1,2,3,4,5]
                                   [--budget 500] [--out PATH]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

# Allow `python3 benchmarks/bench.py` from the repo root (and anywhere).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

DEFAULT_SEEDS = (1, 2, 3, 4, 5)
DEFAULT_BUDGET = 500

# Configuration name -> hunter class attribute names on the core module.
CONFIGURATIONS = {
    "boundary": ("BoundaryHunter",),
    "mutation": ("MutationHunter",),
    "stateful": ("StatefulHunter",),
    "random": ("RandomHunter",),  # baseline
    "swarm": ("BoundaryHunter", "MutationHunter", "StatefulHunter"),
}


class CoreMissingError(RuntimeError):
    """Raised when the slice-A core is not present in this checkout."""


def _load_core():
    """Lazily import the core API (CONTRACT.md). Tests mock this seam."""
    try:
        from bughunters import core, targets
    except ImportError as exc:
        raise CoreMissingError(
            "bug hunter core is not available in this checkout "
            "(bughunters.core / bughunters.targets, slice A, not merged "
            f"yet); refusing to fabricate benchmark results: {exc}"
        ) from exc
    return SimpleNamespace(
        run_hunt=core.run_hunt,
        BoundaryHunter=core.BoundaryHunter,
        MutationHunter=core.MutationHunter,
        StatefulHunter=core.StatefulHunter,
        RandomHunter=core.RandomHunter,
        all_targets=targets.all_targets,
    )


def executions_to_first_find(findings) -> dict:
    """Per signature, the fewest executions at which it was found."""
    first = {}
    for finding in findings:
        current = first.get(finding.signature)
        if current is None or finding.executions < current:
            first[finding.signature] = finding.executions
    return first


def recheck_findings(findings, targets_by_id) -> int:
    """Count false positives: minimised inputs that no longer fail.

    A finding is a false positive if re-executing its minimised input
    succeeds AND the oracle judges the output correct. An exception
    still counts as failing (not a false positive). Findings whose
    target is unknown count as false positives: they cannot be
    re-verified, so they must not pass silently.
    """
    false_positives = 0
    for finding in findings:
        target = targets_by_id.get(finding.target_id)
        if target is None:
            false_positives += 1
            continue
        try:
            output = target.run(finding.minimised)
        except Exception:
            continue  # still crashes: a real failure
        if target.oracle(finding.minimised, output):
            false_positives += 1
    return false_positives


def summarise_run(report, wall_time_s: float, false_positives: int) -> dict:
    """Pure per-run summary of one HuntReport (fake-report friendly)."""
    first = executions_to_first_find(report.findings)
    known = report.known_signatures
    return {
        "seed": report.seed,
        "unique_found": report.found_signatures,
        "known": known,
        "coverage": (report.found_signatures / known) if known else 0.0,
        "findings": len(report.findings),
        "total_executions": report.total_executions,
        "executions_to_first_find": dict(sorted(first.items())),
        "false_positives": false_positives,
        "wall_time_s": wall_time_s,
    }


def aggregate_runs(runs) -> dict:
    """Aggregate per-run summaries into configuration metrics."""
    if not runs:
        raise ValueError("cannot aggregate zero runs")
    n = len(runs)
    first_values = [
        value
        for run in runs
        for value in run["executions_to_first_find"].values()
    ]
    per_signature = {}
    for run in runs:
        for signature, value in run["executions_to_first_find"].items():
            per_signature.setdefault(signature, []).append(value)
    return {
        "runs": n,
        "mean_unique_found": sum(r["unique_found"] for r in runs) / n,
        "mean_known": sum(r["known"] for r in runs) / n,
        "mean_coverage": sum(r["coverage"] for r in runs) / n,
        "mean_findings": sum(r["findings"] for r in runs) / n,
        "mean_total_executions":
            sum(r["total_executions"] for r in runs) / n,
        "mean_executions_to_first_find":
            (sum(first_values) / len(first_values)) if first_values else None,
        "executions_to_first_find_by_signature": {
            signature: sum(values) / len(values)
            for signature, values in sorted(per_signature.items())
        },
        "false_positives": sum(r["false_positives"] for r in runs),
        "mean_wall_time_s": sum(r["wall_time_s"] for r in runs) / n,
        "total_wall_time_s": sum(r["wall_time_s"] for r in runs),
        "per_seed": runs,
    }


def run_benchmark(seeds=DEFAULT_SEEDS, budget=DEFAULT_BUDGET, core=None,
                  clock=time.perf_counter) -> dict:
    """Run every configuration over `seeds` at `budget` per hunter/target.

    `core` may be injected (tests pass fakes); otherwise the real core
    is imported lazily and its absence raises CoreMissingError.
    """
    seeds = list(seeds)
    if not seeds:
        raise ValueError("at least one seed is required")
    if budget <= 0:
        raise ValueError("budget must be a positive integer")
    if core is None:
        core = _load_core()
    targets = core.all_targets()
    targets_by_id = {target.id: target for target in targets}

    configurations = {}
    for name, hunter_attrs in CONFIGURATIONS.items():
        runs = []
        for seed in seeds:
            hunters = [getattr(core, attr)() for attr in hunter_attrs]
            start = clock()
            report = core.run_hunt(
                targets=targets, hunters=hunters, budget=budget, seed=seed
            )
            wall = clock() - start
            false_positives = recheck_findings(report.findings, targets_by_id)
            runs.append(summarise_run(report, wall, false_positives))
        configurations[name] = aggregate_runs(runs)

    return {
        "benchmark": "bug-hunter-agents",
        "honesty": "Seeded bugs, toy targets. Numbers measure hunter "
                   "strategy behaviour on planted bugs at a fixed "
                   "per-hunter execution budget; the swarm spends up "
                   "to 3x a single hunter's executions. See SPEC.md.",
        "seeds": seeds,
        "budget_per_hunter_per_target": budget,
        "targets": [target.id for target in targets],
        "configurations": configurations,
    }


def write_results(results: dict, out_path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return out_path


def _parse_seeds(text: str):
    try:
        seeds = [int(part) for part in text.split(",") if part.strip()]
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"seeds must be comma-separated integers, got {text!r}"
        ) from None
    if not seeds:
        raise argparse.ArgumentTypeError("at least one seed is required")
    return seeds


def main(argv=None, out=None, err=None) -> int:
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    parser = argparse.ArgumentParser(
        prog="bench.py",
        description="Benchmark Bug Hunter Agents hunters, swarm, and "
        "random baseline over multiple seeds (seeded bugs, toy targets).",
    )
    parser.add_argument("--seeds", type=_parse_seeds,
                        default=list(DEFAULT_SEEDS),
                        help="comma-separated seeds (default 1,2,3,4,5)")
    parser.add_argument("--budget", type=int, default=DEFAULT_BUDGET,
                        help="executions per hunter per target "
                        f"(default {DEFAULT_BUDGET})")
    parser.add_argument("--out", default=str(Path(__file__).parent
                                             / "results.json"),
                        help="where to write results JSON "
                        "(default benchmarks/results.json)")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse: 0 for --help, 2 for usage errors
        return int(exc.code or 0)
    if args.budget <= 0:
        print("bench.py: --budget must be a positive integer", file=err)
        return 2
    try:
        results = run_benchmark(seeds=args.seeds, budget=args.budget)
    except CoreMissingError as exc:
        print(f"bench.py: {exc}", file=err)
        return 1
    except Exception as exc:
        print(f"bench.py: {type(exc).__name__}: {exc}", file=err)
        return 1
    path = write_results(results, args.out)
    for name, agg in results["configurations"].items():
        first = agg["mean_executions_to_first_find"]
        first_text = f"{first:.1f}" if first is not None else "-"
        print(
            f"{name:<12} found {agg['mean_unique_found']:.1f}/"
            f"{agg['mean_known']:.0f} "
            f"({agg['mean_coverage'] * 100:.1f}% coverage) "
            f"exec-to-first {first_text} "
            f"false-positives {agg['false_positives']} "
            f"wall {agg['mean_wall_time_s']:.3f}s/run",
            file=out,
        )
    print(f"wrote {path}", file=out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
