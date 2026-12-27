# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""``ssr-rat evolve`` subcommands.

::

    ssr-rat evolve init    --task-plugin PATH --out RUN [--seed N] [--config CONFIG.json]
    ssr-rat evolve step    --run RUN [--budget N] [--max-stage NAME] [--scheduler in-process|job-spec] [--retry-errors]
    ssr-rat evolve propose --run RUN --emit K
    ssr-rat evolve ingest  --run RUN
    ssr-rat evolve report  --run RUN [--text]
    ssr-rat evolve work    --run RUN --genome SHA --stage NAME --out RESULT.json   # job-spec worker

Each command prints one JSON object (``report --text`` prints a short table) and
exits 0, or prints ``{"status": "error", ...}`` and exits 2.
"""
from __future__ import annotations

import json
from pathlib import Path

from .scheduler import SCHEDULERS

COMMANDS = ("init", "step", "propose", "ingest", "report", "work")


def add_commands(sub):
    evolve = sub.add_parser("evolve", help="generator-level search: genomes, evaluator ladder, proposer queue")
    modes = evolve.add_subparsers(dest="evolve_command", required=True)

    def run_arg(parser):
        parser.add_argument("--run", dest="evolve_run", metavar="RUN", help="evolve run directory")
        parser.add_argument("--task-plugin", dest="task_plugin", metavar="PATH",
                            help="plugin path when it has moved (its SHA-256 must match the run)")

    init = modes.add_parser("init", help="create a fresh run from a task plugin and add its seed genomes")
    init.add_argument("--task-plugin", dest="task_plugin", required=True, metavar="PATH")
    init.add_argument("--out", required=True, help="fresh run directory")
    init.add_argument("--seed", type=int, default=0)
    init.add_argument("--config", help="JSON object merged over the default run configuration")
    step = modes.add_parser("step", help="evaluate pending genomes, breed children and climb the ladder")
    run_arg(step)
    step.add_argument("--budget", type=int, help="children to breed this round (default: run config)")
    step.add_argument("--max-stage", help="highest ladder stage to run (default: the plugin's)")
    step.add_argument("--scheduler", choices=SCHEDULERS, default="in-process")
    step.add_argument("--retry-errors", action="store_true", help="retry stages that errored or were stubs")
    propose = modes.add_parser("propose", help="write proposal requests for a model agent")
    run_arg(propose)
    propose.add_argument("--emit", type=int, required=True, metavar="K")
    ingest = modes.add_parser("ingest", help="validate answered proposals and add them to the population")
    run_arg(ingest)
    report = modes.add_parser("report", help="Pareto fronts, best per island, proposals and spend")
    run_arg(report)
    report.add_argument("--text", action="store_true", help="print a short table instead of JSON")
    work = modes.add_parser("work", help="run one stage for a job spec, writing only RESULT.json")
    run_arg(work)
    work.add_argument("--genome", required=True)
    work.add_argument("--stage", required=True)
    work.add_argument("--out", required=True)


def _run_dir(args):
    run = getattr(args, "evolve_run", None) or getattr(args, "run", None)
    if not run:
        raise ValueError("--run is required")
    return run


def dispatch(args):
    from .run import EvolveRun, report_text

    command = args.evolve_command
    if command == "init":
        config = None
        if args.config:
            config = json.loads(Path(args.config).read_text(encoding="utf-8"))
            if not isinstance(config, dict):
                raise ValueError("--config must hold a JSON object")
        run = EvolveRun.create(args.out, args.task_plugin, seed=args.seed, config=config)
        members = run.members()
        return {"status": "initialised", "run": str(run.root), "context_sha256": run.context_sha256,
                "plugin": {"name": run.plugin.name, "sha256": run.plugin.sha256},
                "stages": [s.declared() for s in run.plugin.stages], "seeds": [m.sha for m in members]}
    run = EvolveRun.open(_run_dir(args), getattr(args, "task_plugin", None))
    if command == "step":
        return run.step(args.budget, args.max_stage, args.scheduler, args.retry_errors)
    if command == "propose":
        return run.propose(args.emit)
    if command == "ingest":
        return run.ingest()
    if command == "work":
        return run.work(args.genome, args.stage, args.out)
    report = run.report()
    if args.text:
        return report_text(report)
    return report


def main(args) -> int:
    try:
        result = dispatch(args)
    except (ValueError, KeyError, TypeError, OSError, ImportError, RuntimeError) as exc:
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
        return 2
    print(result if isinstance(result, str) else json.dumps(result, indent=2, allow_nan=False))
    return 0
