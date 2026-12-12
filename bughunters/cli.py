"""Command-line interface for Bug Hunter Agents.

Usage: bughunt demo|bench|hunt [--seed N] [--budget N]
Exit codes: 0 ok, 2 usage error, 1 runtime failure.

The core (slice A: bughunters.core / bughunters.targets) is imported
lazily so this module imports, and --help works, in a checkout where
the core has not landed yet. If the core is absent, commands fail
with a clear message and exit 1 -- never fabricated output.
"""

from __future__ import annotations

import argparse
import json
import sys
from types import SimpleNamespace

DEFAULT_SEED = 42
DEMO_BUDGET = 300
HUNT_BUDGET = 2000
BENCH_BUDGET = 500
BENCH_SEEDS = (1, 2, 3, 4, 5)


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
            f"yet): {exc}"
        ) from exc
    return SimpleNamespace(
        run_hunt=core.run_hunt,
        BoundaryHunter=core.BoundaryHunter,
        MutationHunter=core.MutationHunter,
        StatefulHunter=core.StatefulHunter,
        RandomHunter=core.RandomHunter,
        all_targets=targets.all_targets,
    )


def _load_bench_runner():
    """Lazily import benchmarks.bench.run_benchmark. Tests mock this."""
    try:
        from benchmarks.bench import run_benchmark
    except ImportError as exc:
        raise CoreMissingError(
            f"benchmark harness is not available: {exc}"
        ) from exc
    return run_benchmark


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bughunt",
        description="Bug Hunter Agents: strategy-diverse hunters swarm "
        "seeded buggy modules; findings are minimised and paid novelty "
        "bounties. Bugs are seeded, targets are toys (see SPEC.md).",
    )
    sub = parser.add_subparsers(dest="command", metavar="command")
    for name, help_text in (
        ("demo", "short seeded hunt summary"),
        ("hunt", "full hunt: findings with minimised inputs and bounties"),
        ("bench", "benchmark each hunter, the swarm, and the random baseline"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--seed", type=int, default=None,
                       help=f"hunt seed (default {DEFAULT_SEED}; "
                       "bench: first of its seed series)")
        p.add_argument("--budget", type=int, default=None,
                       help="executions per hunter per target "
                       f"(default demo {DEMO_BUDGET}, hunt {HUNT_BUDGET}, "
                       f"bench {BENCH_BUDGET})")
    return parser


def _fmt_input(value) -> str:
    try:
        return json.dumps(value, sort_keys=True)
    except (TypeError, ValueError):
        return repr(value)


def _print_report_summary(report, out) -> None:
    print(
        f"seed={report.seed} executions={report.total_executions} "
        f"signatures found {report.found_signatures}/"
        f"{report.known_signatures} known, "
        f"findings={len(report.findings)}",
        file=out,
    )
    for stat in report.stats:
        print(
            f"  hunter {stat.hunter}: executions={stat.executions} "
            f"findings={stat.findings} "
            f"unique_signatures={stat.unique_signatures}",
            file=out,
        )


def _cmd_demo(seed: int, budget: int, out) -> int:
    core = _load_core()
    report = core.run_hunt(budget=budget, seed=seed)
    print("Bug Hunter Agents demo (seeded bugs, toy targets)", file=out)
    _print_report_summary(report, out)
    total_bounty = sum(f.bounty for f in report.findings)
    print(f"total bounty paid: {total_bounty} credits", file=out)
    for finding in report.findings[:5]:
        print(
            f"  [{finding.hunter}] {finding.signature} "
            f"bounty={finding.bounty} minimised={_fmt_input(finding.minimised)}",
            file=out,
        )
    if len(report.findings) > 5:
        print(f"  ... and {len(report.findings) - 5} more "
              "(run `bughunt hunt` for all)", file=out)
    return 0


def _cmd_hunt(seed: int, budget: int, out) -> int:
    core = _load_core()
    report = core.run_hunt(budget=budget, seed=seed)
    print("Bug Hunter Agents hunt (seeded bugs, toy targets)", file=out)
    _print_report_summary(report, out)
    if not report.findings:
        print("no findings within budget", file=out)
        return 0
    for finding in report.findings:
        print(
            f"[{finding.hunter}] {finding.target_id} {finding.signature} "
            f"novelty={finding.novelty:.2f} bounty={finding.bounty} "
            f"found after {finding.executions} executions",
            file=out,
        )
        print(f"    minimised: {_fmt_input(finding.minimised)}", file=out)
        print(f"    original:  {_fmt_input(finding.inputs)}", file=out)
    total_bounty = sum(f.bounty for f in report.findings)
    print(f"total bounty paid: {total_bounty} credits", file=out)
    return 0


def _cmd_bench(seed: int, budget: int, out) -> int:
    run_benchmark = _load_bench_runner()
    seeds = [seed + offset for offset in range(len(BENCH_SEEDS))]
    results = run_benchmark(seeds=seeds, budget=budget)
    print("Bug Hunter Agents benchmark (seeded bugs, toy targets)", file=out)
    print(f"seeds={seeds} budget/hunter/target={budget}", file=out)
    header = (f"{'config':<12} {'found/known':>12} {'coverage':>9} "
              f"{'exec-to-first':>14} {'false-pos':>10} {'wall-s':>8}")
    print(header, file=out)
    for name, agg in results["configurations"].items():
        first = agg["mean_executions_to_first_find"]
        first_text = f"{first:.1f}" if first is not None else "-"
        print(
            f"{name:<12} "
            f"{agg['mean_unique_found']:.1f}/{agg['mean_known']:.0f}"
            f"{'':>6} {agg['mean_coverage'] * 100:8.1f}% "
            f"{first_text:>14} {agg['false_positives']:>10} "
            f"{agg['mean_wall_time_s']:8.3f}",
            file=out,
        )
    print("full results: run `python3 benchmarks/bench.py` to write "
          "benchmarks/results.json", file=out)
    return 0


def main(argv=None, out=None, err=None) -> int:
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse: 0 for --help, 2 for usage errors
        return int(exc.code or 0)
    if args.command is None:
        parser.print_help(file=err)
        return 2
    seed = DEFAULT_SEED if args.seed is None else args.seed
    defaults = {"demo": DEMO_BUDGET, "hunt": HUNT_BUDGET, "bench": BENCH_BUDGET}
    budget = defaults[args.command] if args.budget is None else args.budget
    if budget <= 0:
        print("bughunt: --budget must be a positive integer", file=err)
        return 2
    handler = {"demo": _cmd_demo, "hunt": _cmd_hunt, "bench": _cmd_bench}[
        args.command
    ]
    try:
        return handler(seed, budget, out)
    except CoreMissingError as exc:
        print(f"bughunt: {exc}", file=err)
        return 1
    except Exception as exc:  # runtime failure, reported not traced
        print(f"bughunt: {type(exc).__name__}: {exc}", file=err)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
