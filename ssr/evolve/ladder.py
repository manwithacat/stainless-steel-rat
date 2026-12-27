# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""The evaluator ladder protocol: ordered stages, pass-to-advance, receipts cached by genome hash.

A candidate reaches stage k+1 only if it passed stage k. Each stage outcome is a
receipt (``ssr-evolve-stage-receipt/1``) with the stage's declared evidence tier
and cost. ``pass`` and ``fail`` receipts are cached in the store under
(genome SHA, run context, ``evolve-stage:<name>``), so a genome is never
evaluated twice by the same code; a changed plugin or Rat is a new context.
``error``, ``not_implemented`` and ``pending`` receipts go to the journal only,
so they can be retried (``step --retry-errors``) or collected (job results).
"""
from __future__ import annotations

import math

from .genome import canonical

RECEIPT_FORMAT = "ssr-evolve-stage-receipt/1"
STATUSES = ("pass", "fail", "error", "not_implemented", "pending")
CACHED = ("pass", "fail")
LEVEL_PREFIX = "evolve-stage:"


def level(stage_name: str) -> str:
    return LEVEL_PREFIX + stage_name


def _finite_json(value) -> bool:
    try:
        canonical(value)
        return True
    except ValueError:
        return False


def receipt(stage, objectives, raw: dict, genome_sha: str, plugin_sha: str, scheduler: str) -> dict:
    """Normalise a scheduler outcome into a stage receipt; malformed output becomes an ``error``."""
    record = {
        "format": RECEIPT_FORMAT, "genome_sha256": genome_sha, "stage": stage.name, "tier": stage.tier,
        "declared_cost_seconds": stage.cost_seconds, "plugin_sha256": plugin_sha, "scheduler": scheduler,
        "seconds": round(float(raw.get("seconds") or 0.0), 6), "objectives": {}, "metrics": {}, "reason": "",
    }
    if raw.get("job"):
        record["job"] = raw["job"]
    status = raw.get("status")
    if status in ("error", "not_implemented", "pending"):
        record.update(status=status, reason=str(raw.get("error") or ("scheduled: " + str(raw.get("spec", "")))))
        return record
    output = raw.get("output")
    problems = []
    if not isinstance(output, dict) or not isinstance(output.get("passed"), bool):
        problems.append("stage output must be a dict with a boolean 'passed'")
    else:
        objs = output.get("objectives", {})
        metrics = output.get("metrics", {})
        if not isinstance(objs, dict) or not isinstance(metrics, dict):
            problems.append("objectives and metrics must be dicts")
        else:
            clean = {}
            for name, _sense in objectives:
                value = objs.get(name)
                if value is None and not output["passed"]:
                    continue
                if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                    problems.append(f"objective {name!r} must be a finite number")
                else:
                    clean[name] = float(value)
            if not _finite_json(metrics):
                problems.append("metrics must be finite JSON data")
            record.update(objectives=clean, metrics=metrics if _finite_json(metrics) else {})
        record["reason"] = str(output.get("reason", ""))
    if problems:
        record.update(status="error", reason="invalid stage output: " + "; ".join(problems), objectives={})
        return record
    record["status"] = "pass" if output["passed"] else "fail"
    return record
