# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Scheduler adapters: where a stage evaluation runs.

``InProcess`` (default) calls the stage directly and returns its output.

``JobSpecWriter`` writes one job specification per (genome, stage) to
``RUN/jobs/specs/<id>.json`` in the shape of a Lucifer job (id, version, mode,
submitter, hypothesis, runner, params, budget, gate, tier) and reports the
stage as *pending*. The job's command is ``ssr-rat evolve work``, which runs the
stage outside the run's writer and leaves its output at
``RUN/jobs/results/<id>.json``; the next ``step`` collects that file and records
it. The adapter never launches anything itself: an operator or a job runner
decides whether and where the spec runs. It never submits, publishes or pushes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import sys
import time
import traceback

from .genome import canonical

SCHEDULERS = ("in-process", "job-spec")


@dataclass
class StageContext:
    """What a stage sees besides the genome."""

    run_dir: Path
    work_dir: Path
    stage: str
    prior: dict = field(default_factory=dict)
    config: dict = field(default_factory=dict)


def call_stage(stage, genome_view: dict, ctx: StageContext) -> dict:
    """Run one stage and normalise its outcome to ``{"status", "output"|"error", "seconds"}``."""
    start = time.monotonic()
    try:
        output = stage.run(genome_view, ctx)
        status = "returned"
        error = None
    except NotImplementedError as exc:
        output, status, error = None, "not_implemented", str(exc) or "stage not implemented"
    except Exception as exc:  # noqa: BLE001 - every failure is recorded as evidence
        output, status = None, "error"
        error = f"{type(exc).__name__}: {exc}"
        tail = traceback.format_exc().strip().splitlines()[-6:]
        error += " | " + " / ".join(line.strip() for line in tail)
    return {"status": status, "output": output, "error": error, "seconds": time.monotonic() - start}


class InProcess:
    name = "in-process"

    def run(self, stage, genome_view, ctx):
        return call_stage(stage, genome_view, ctx)


class JobSpecWriter:
    """Emit Lucifer-style job specifications instead of running a stage."""

    name = "job-spec"

    def __init__(self, run_dir, plugin, context_sha256, mode="A", submitter="rat-evolve", python=None):
        self.run_dir = Path(run_dir)
        self.specs = self.run_dir / "jobs" / "specs"
        self.results = self.run_dir / "jobs" / "results"
        self.plugin = plugin
        self.context_sha256 = context_sha256
        self.mode, self.submitter = mode, submitter
        self.python = python or sys.executable

    def job_id(self, stage, genome_sha):
        return f"evolve-{self.plugin.name}-{stage.name}-{genome_sha[:16]}"

    def spec(self, stage, genome_view):
        job = self.job_id(stage, genome_view["sha256"])
        result = self.results / f"{job}.json"
        command = [self.python, "-m", "ssr.rat", "evolve", "work", "--run", str(self.run_dir),
                   "--genome", genome_view["sha256"], "--stage", stage.name, "--out", str(result)]
        return {
            "id": job, "version": "1", "parent": None, "depth": 0, "mode": self.mode, "submitter": self.submitter,
            "priority": 50,
            "hypothesis": f"Does genome {genome_view['sha256'][:12]} pass {self.plugin.name} stage {stage.name}?",
            "runner": "rat_evolve",
            "params": {"run": str(self.run_dir), "genome_sha256": genome_view["sha256"], "stage": stage.name,
                       "context_sha256": self.context_sha256, "plugin_sha256": self.plugin.sha256,
                       "command": command, "result": str(result)},
            "targets": [{"genome_sha256": genome_view["sha256"]}],
            "budget": {"cpu_hours": stage.cost_seconds / 3600.0, "wall_hours": 2 * stage.cost_seconds / 3600.0,
                       "max_rss_gb": 1.5, "max_items": 1},
            "gate": {"promote": False},
            "forks": [],
            "tier": [stage.tier],
        }

    def run(self, stage, genome_view, ctx):
        job = self.job_id(stage, genome_view["sha256"])
        result = self.results / f"{job}.json"
        if result.exists():
            record = json.loads(result.read_text(encoding="utf-8"))
            if (record.get("genome_sha256") != genome_view["sha256"] or record.get("stage") != stage.name
                    or record.get("context_sha256") != self.context_sha256):
                return {"status": "error", "output": None, "seconds": 0.0,
                        "error": f"job result {result.name} does not match this genome, stage and run context"}
            outcome = dict(record["outcome"])
            outcome["job"] = job
            return outcome
        self.specs.mkdir(parents=True, exist_ok=True)
        self.results.mkdir(parents=True, exist_ok=True)
        path = self.specs / f"{job}.json"
        data = canonical(self.spec(stage, genome_view))
        try:
            with path.open("xb") as stream:
                stream.write(data)
        except FileExistsError:
            pass
        return {"status": "pending", "output": None, "error": None, "seconds": 0.0, "job": job,
                "spec": str(path)}


def make(name, run_dir, plugin, context_sha256):
    if name == "in-process":
        return InProcess()
    if name == "job-spec":
        return JobSpecWriter(run_dir, plugin, context_sha256)
    raise ValueError(f"unknown scheduler {name!r}; choose from {SCHEDULERS}")
