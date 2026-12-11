# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Source-bound decisions assembled from the Rat's existing portable task tools."""
from argparse import Namespace
import json
from pathlib import Path
import shutil

import numpy as np

from ssr.components import materialize
from ssr.rules import zero_control_cx
from ssr.tasks import cli
from ssr.tasks.source import sha


def coverage(peak_runs, handles):
    """Intersect sorted, disjoint peak runs with the union of half-open loan intervals."""
    spans = []
    for a, b in sorted((h["start"], h["stop"]) for h in handles):
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(b, spans[-1][1])
        else:
            spans.append([a, b])

    covered = total = i = 0
    first_missing = None
    for start, stop in peak_runs:
        start, stop = int(start), int(stop)
        total += stop - start
        cursor = start
        while i < len(spans) and spans[i][0] < stop:
            a, b = spans[i]
            if first_missing is None and cursor < a:
                first_missing = cursor
            covered += max(0, min(b, stop) - max(a, start))
            cursor = max(cursor, b)
            if b > stop:
                break
            i += 1
        if first_missing is None and cursor < stop:
            first_missing = cursor
    return dict(peak_ops=total, covered_ops=covered, uncovered_ops=total - covered,
                first_uncovered_op=first_missing)


def width(source, out, invoice_only, previous):
    width_dir = out/"width"
    if previous:
        # Keep the new run self-contained. The loan tool checks the source SHA,
        # schema and interval-file SHA before it uses either copied artifact.
        width_dir.mkdir()
        previous = Path(previous)
        shutil.copyfile(previous, width_dir/"result.json")
        shutil.copyfile(previous.parent/"intervals.npz", width_dir/"intervals.npz")
        invoice = json.loads((width_dir/"result.json").read_text())
    else:
        invoice = cli.width(Namespace(source=source, out=width_dir, chunk_ops=65536, max_intervals=2000000))
    if invoice_only:
        return dict(status="width_only", header_qubits=invoice["num_qubits"], peak=invoice["peak"],
                    peak_ops=invoice["peak_operations"], peak_runs=invoice["peak_run_count"],
                    source_ops=invoice["num_ops"], covered_ops=None, model=invoice["model"],
                    next_action="Resume with --width-invoice pointing to width/result.json in this run.",
                    evidence_tier="static model", task_admission="NOT_RUN", receipts=["width/result.json"])
    loans = cli.loans(Namespace(source=source, width_invoice=width_dir/"result.json",
                                out=out/"loans", max_handles=100000))
    with np.load(out/"width/intervals.npz", allow_pickle=False) as data:
        peak_runs = data["peak_runs"]
    handles = json.loads((out/"loans/handles.json").read_text())["handles"]
    cover = coverage(peak_runs, handles)
    if not cover["peak_ops"]:
        status, action = "empty", "Inspect the register interface of this empty circuit."
    elif invoice["peak"] < invoice["num_qubits"]:
        status, action = "header_slack", "Test direct recolouring against the existing interval invoice."
    elif cover["uncovered_ops"]:
        status, action = "incomplete_cover", "Inspect the first uncovered peak operation for a different retirement."
    else:
        status, action = "covers_peaks", "Check joint compatibility and repayment before constructing a narrower child."
    return dict(status=status, next_action=action, header_qubits=invoice["num_qubits"], peak=invoice["peak"],
                handles=loans["handle_count"], **cover, model=invoice["model"], assumptions=loans["assumptions"],
                scope=loans["scope"], evidence_tier="static model", task_admission="NOT_RUN",
                receipts=["width/result.json", "loans/result.json"])


def quick(source, out, task, build_first):
    scan = cli.scan(Namespace(source=source, out=out/"scan", task=task, rule="quick",
                              words=None, slot=None, max_events=64))
    n = scan["handles"]
    result = dict(status="handles" if n else "scoped_miss", handles=n, task=task,
                  next_action=("Inspect scan/handle-0.json and its assumptions." if n else
                               "Choose a mechanism outside the two quick rules."),
                  scope="Initialized-zero and disjoint-involution rules on this single KMB.",
                  task_admission="NOT_RUN", receipts=["scan/result.json"])
    if build_first and n:
        handle = out/"scan/handle-0.json"
        proof = cli.construct(Namespace(source=source, out=out/"build", handle=handle,
                                        emit_child=out/"child.kmb", words=None))
        result.update(status="candidate", task_admission=proof["task_admission"], rule=proof["rule"],
                      assumptions=json.loads(handle.read_text())["assumptions"], handle=proof["handle_id"],
                      candidate="child.kmb", candidate_sha256=proof["materialization"]["child_sha256"],
                      next_action=f"Run the {task} whole-task gate on the assembled candidate.")
        result["receipts"] += ["scan/handle-0.json", "build/proof.json"]
    return result


def zero_batch(source, out, task, limit, digest):
    """Generalize the competition's rat_historical/zero_batch CCX-only replay."""
    if not 1 <= limit <= 1024:
        raise ValueError("limit must be in 1..1024")
    census = zero_control_cx.scan_charged(source, limit)
    if census["source_sha256"] != digest:
        raise ValueError("source changed during initialized-zero census")
    cli.write(out/"census.json", census)
    events = census["events"]
    total = sum(census["counts"].get(kind, 0) for kind in zero_control_cx.CHARGED)
    result = dict(status="scoped_miss", task=task, task_admission="NOT_RUN", matched=total,
                  selected=len(events), truncated=census["events_truncated"], limit=limit,
                  assumptions="Unnamed quantum workspace initially zero; named inputs arbitrary.",
                  scope="Charged operations individually neutral at their original source addresses.",
                  rule_sha256=sha(zero_control_cx.__file__), materializer_sha256=sha(materialize.__file__),
                  receipts=["census.json"], next_action="Choose a mechanism outside initialized-zero deletion.")
    if events:
        script = "".join(f"delete {event['op']}:{event['op'] + 1}\n" for event in events)
        with (out/"edit.qed").open("x") as f:
            f.write(script)
        proof = materialize.materialize(source, script, out/"child.kmb")
        cli.write(out/"materialization.json", proof)
        result.update(status="candidate", task_admission="PENDING", candidate="child.kmb",
                      candidate_sha256=proof["child_sha256"],
                      next_action=f"Run the {task} whole-task gate on the assembled candidate.")
        result["receipts"] += ["edit.qed", "materialization.json"]
    return result


def proven_rewrite(args, source, out, digest):
    from ssr.proofs.runner import certify
    from ssr.rules import address_cache, dirty_conjunction, measured_uncompute, product_value

    if args.expected_sha256 and args.expected_sha256 != digest:
        raise ValueError("source SHA mismatch")
    build = out / "build"
    child = build / "child.kmb"
    receipt = build / "decision.json"
    if args.workflow == "product-value":
        record = product_value.build(source, build, args.limit, args.rule, digest)
    elif args.workflow == "address-cache":
        record = address_cache.build(source, build, args.limit, args.qubit_cap, args.census_only, getattr(args, "borrow", False))
        cli.write(receipt, record)
    elif args.workflow == "measured-uncompute":
        record = measured_uncompute.build(source, build, args.limit, digest, args.mode, args.census_only, args.max_toggles)
    else:
        build.mkdir()
        match = dirty_conjunction.first_match(source)
        record = dict(schema="ssr-dirty-conjunction/1", status="scoped_miss", source_sha256=digest)
        if match:
            start, wires = match
            edit = dirty_conjunction.replacement(start, wires)
            record.update(start=start, status="constructed", static_ccx_removed=1,
                          materialization=materialize.materialize(source, edit, child))
        cli.write(receipt, record)
    result = dict(status=record["status"], receipts=["build/decision.json"], task_admission="NOT_RUN")
    if args.workflow == "measured-uncompute":
        result.update(mode=record["mode"], eligible_sites=record["eligible_sites"], scratch=record["scratch"])
    if args.workflow == "address-cache":
        result.update(source_qubits=record["source_qubits"], selected_pairs=len(record.get("pairs", [])))
        if record["status"] == "width_cap":
            return dict(result, next_action="The proposed circuit exceeds the supplied qubit cap.")
    if "over_budget" in record:
        result.update(over_budget=record["over_budget"], max_toggles=record["max_toggles"])
    if record["status"] == "eligible":
        return dict(result, next_action="Omit --census-only in a fresh run to build and check the selected sites.")
    if record["status"] == "scoped_miss":
        return dict(result, next_action="Choose another rule or source.")
    proof = certify(source, child, receipt, out / "proof")
    result.update(status="certified", candidate="build/child.kmb", candidate_sha256=proof["child_sha256"],
                  scope=proof["scope"], task_admission="PENDING", next_action="Run the target task verifier.")
    result["static_ccx_removed"] = len(proof["sites"]) if "sites" in proof else 1
    result["receipts"].append("proof/verified.json")
    return result


def run(args):
    source, out = Path(args.source).resolve(), Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    digest = None
    try:
        digest = sha(source)
        if args.workflow in ("dirty-conjunction", "product-value", "measured-uncompute", "address-cache"):
            result = proven_rewrite(args, source, out, digest)
        elif args.workflow == "measured-sweep":
            from .measured_sweep import sweep
            result = sweep(args, source, out, digest)
        elif args.workflow == "width":
            result = width(source, out, args.invoice_only, args.width_invoice)
        elif args.workflow == "zero-batch":
            result = zero_batch(source, out, args.task, args.limit, digest)
        else:
            result = quick(source, out, args.task, args.build_first)
        if digest != sha(source):
            raise ValueError("source changed during investigation")
        result.update(schema="ssr-investigation/1", workflow=args.workflow,
                      source=str(source), source_sha256=digest, workflow_sha256=sha(__file__),
                      receipts={name: sha(out/name) for name in result["receipts"]})
        cli.write(out/"decision.json", result)
        return result
    except Exception as exc:
        cli.write(out/"failure.json", dict(schema="ssr-investigation/1", workflow=args.workflow,
                                          source=str(source), source_sha256=digest, status="error",
                                          error=str(exc), task_admission="NOT_RUN"))
        raise ValueError(f"{args.workflow} investigation failed: {exc}") from exc
