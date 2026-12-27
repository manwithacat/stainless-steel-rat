# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""``ssr-decision/1`` rows for evolve evaluations (through :mod:`ssr.core.decisions`).

One row per stage receipt, appended to ``RUN/decisions.jsonl``:

``problem``    ``problem_hash`` of (genome SHA, stage, run context)
``grammar``    ``ssr-evolve/<plugin>/<stage>``
``cut``        ``{"stage": ..., "tier": ...}``
``status``     ``pass`` -> SAT, ``fail`` -> UNSAT (qualifier ``scoped``: it closes only this
               genome at this stage under this evaluator), otherwise UNKNOWN
``receipt``    the journal event holding the receipt (path relative to the run), with its SHA-256

The rows carry no budget, so :func:`ssr.core.decisions.closed` never treats one
as closing a budgeted search. ``ssr-rat decisions --records RUN/decisions.jsonl
--summary`` reads them.
"""
from __future__ import annotations

from ssr.core import decisions as D

STATUS = {"pass": ("SAT", "scoped"), "fail": ("UNSAT", "scoped"), "error": ("UNKNOWN", "scoped"),
          "not_implemented": ("UNKNOWN", "scoped"), "pending": ("UNKNOWN", "scoped")}


def decision(receipt: dict, plugin_name: str, context_sha256: str, event_relpath: str, event_sha256: str):
    status, qualifier = STATUS[receipt["status"]]
    problem = D.problem_hash({"genome": receipt["genome_sha256"], "stage": receipt["stage"],
                              "context": context_sha256})
    return D.Decision(
        problem=problem, grammar=f"ssr-evolve/{plugin_name}/{receipt['stage']}", status=status,
        qualifier=qualifier, cut={"stage": receipt["stage"], "tier": receipt["tier"]},
        receipt=event_relpath, receipt_sha256=event_sha256, solver=f"{plugin_name}:{receipt['stage']}",
        seconds=receipt.get("seconds"),
        extra={"evidence_tier": receipt["tier"], "genome_sha256": receipt["genome_sha256"],
               "evolve_status": receipt["status"], "objectives": receipt.get("objectives", {}),
               "reason": receipt.get("reason", ""), "context_sha256": context_sha256,
               "scheduler": receipt.get("scheduler")})


def append(path, receipt, plugin_name, context_sha256, event_relpath, event_sha256):
    return D.append(path, decision(receipt, plugin_name, context_sha256, event_relpath, event_sha256))
