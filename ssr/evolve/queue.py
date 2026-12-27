# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""The proposer queue: structural mutations written by a model agent, validated before they join the population.

The harness never calls a model. ``propose`` writes request files to
``RUN/queue/requests/<id>.json`` with the context an agent needs (task text,
schema, the parent genome and its receipts, the current Pareto front, island
elites and recent failures). An agent answers by writing
``RUN/queue/answers/<id>.json``::

    {"format": "ssr-evolve-proposal-answer/1", "request_id": "<id>",
     "proposer": "who wrote it", "rationale": "why this should help",
     "params": {...full parameter set...}          # or
     "params_delta": {...changed parameters...},   # merged onto the parent's
     "patch": {"format": "unified-diff", "text": "..."} | null}   # optional; null drops the parent's patch

``ingest`` validates every new answer against the request, the schema, the
plugin's constraints and the patch rules, then adds the genome (lineage
``proposal``) or writes a rejection. Receipts go to ``queue/ingested/`` or
``queue/rejected/``; answers and requests are never moved or deleted.
"""
from __future__ import annotations

import json
import re

from . import patch as P
from .genome import Genome, check_params, sha256_bytes

REQUEST_FORMAT = "ssr-evolve-proposal-request/1"
ANSWER_FORMAT = "ssr-evolve-proposal-answer/1"
RECEIPT_FORMAT = "ssr-evolve-proposal-receipt/1"
REQUEST_ID = re.compile(r"^req-\d{5}-[0-9a-f]{12}$")
ANSWER_KEYS = {"format", "request_id", "proposer", "rationale", "params", "params_delta", "patch", "notes"}
MAX_RATIONALE = 20000


def answer_spec(request_id: str) -> dict:
    return {
        "path": f"queue/answers/{request_id}.json",
        "format": ANSWER_FORMAT,
        "required": ["format", "request_id", "proposer", "rationale"],
        "change": "give exactly one of params (full set) or params_delta (changed keys), and/or patch",
        "patch": {"format": P.FORMAT, "text": "unified diff with relative paths (a/... b/...)",
                  "null": "drops the parent's patch"},
        "rules": [
            "the child must differ from the parent",
            "parameters must satisfy the schema and the task's constraints",
            "a patch may touch only the task's patchable prefixes when it declares any",
            "write a new file; do not edit the request",
        ],
    }


def validate_answer(raw: bytes, request_id: str, request: dict | None, parent: Genome | None, plugin):
    """Return ``(errors, child genome or None, answer dict or None)``."""
    try:
        answer = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        return [f"answer is not JSON: {exc}"], None, None
    if not isinstance(answer, dict):
        return ["answer must be a JSON object"], None, None
    errors = []
    if not REQUEST_ID.fullmatch(request_id):
        errors.append(f"answer file name {request_id!r} is not a request id")
    if request is None or parent is None:
        errors.append(f"no request {request_id!r} in this run")
    if answer.get("format") != ANSWER_FORMAT:
        errors.append(f"format must be {ANSWER_FORMAT!r}")
    if answer.get("request_id") != request_id:
        errors.append("request_id does not match the answer's file name")
    extra = sorted(set(answer) - ANSWER_KEYS)
    if extra:
        errors.append(f"unknown answer fields: {extra}")
    proposer, rationale = answer.get("proposer"), answer.get("rationale")
    if not isinstance(proposer, str) or not proposer.strip() or len(proposer) > 200:
        errors.append("proposer must be a non-empty string (at most 200 characters)")
    if not isinstance(rationale, str) or not rationale.strip() or len(rationale) > MAX_RATIONALE:
        errors.append(f"rationale must be a non-empty string (at most {MAX_RATIONALE} characters)")
    if "params" in answer and "params_delta" in answer:
        errors.append("give params or params_delta, not both")
    if not any(k in answer for k in ("params", "params_delta", "patch")):
        errors.append("the answer proposes no change (no params, params_delta or patch)")
    if errors:
        return errors, None, answer
    params = dict(parent.params)
    if "params" in answer:
        if not isinstance(answer["params"], dict):
            return ["params must be an object"], None, answer
        params = dict(answer["params"])
    elif "params_delta" in answer:
        if not isinstance(answer["params_delta"], dict) or not answer["params_delta"]:
            return ["params_delta must be a non-empty object"], None, answer
        params.update(answer["params_delta"])
    child_patch = answer["patch"] if "patch" in answer else parent.patch
    errors += check_params(plugin.schema, params)
    if not errors:
        errors += [f"constraint: {e}" for e in plugin.validate(params)]
    errors += [f"patch: {e}" for e in P.validate(child_patch, allowed_prefixes=plugin.patch_prefixes)]
    if child_patch is not None and not errors:
        errors += [f"patch: {e}" for e in plugin.check_patch(child_patch)]
    if errors:
        return errors, None, answer
    child = Genome(params=params, patch=child_patch)
    try:
        child.to_bytes()
    except ValueError as exc:
        return [f"child genome is not finite JSON: {exc}"], None, answer
    if child.sha256 == parent.sha256:
        return ["the child is identical to its parent"], None, answer
    return [], child, answer


def receipt(request_id: str, status: str, answer_sha256: str, **fields) -> dict:
    out = {"format": RECEIPT_FORMAT, "request_id": request_id, "status": status, "answer_sha256": answer_sha256}
    out.update(fields)
    return out


def answer_sha(raw: bytes) -> str:
    return sha256_bytes(raw)
