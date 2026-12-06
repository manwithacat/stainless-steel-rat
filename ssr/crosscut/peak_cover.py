# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Minimum static park cover of a circuit's width peaks (contract version 1).

Promoted in 0.5 from the research driver ``complete_peak_cover`` (``collect``,
``scan``). For any KMB within the size caps it

1. builds the lifetime-allocator intervals and the live-width profile,
2. lists every op at the maximum width (the *peak ops*),
3. lists idle gaps of nonregister wires spanning peak ops (park candidates),
4. chooses a minimum set of gaps covering the peak ops (greedy interval cover,
   optimal for intervals), and
5. explains each uncovered peak op by its nearest idle lifetime gap.

Contract: the cover is static. A gap is a place where a wire *could* be parked
and rebuilt; whether its value can be recovered there, and whether the edits
interact, are separate questions (see ``ssr.crosscut.information_boundary``).
An empty cover means no single-wire park exists in this static model; it does
not bound other encodings.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
import time

import numpy as np

from ssr.crosscut import rule
from ssr.crosscut.interval_cover import minimum_interval_cover

SCHEMA = "rat-complete-peak-cover/1"
MAX_GAPS = 20_000
MAX_OPS = 100_000
MAX_WIDTH = 128


def collect(source, *, register_gaps=False, max_ops=MAX_OPS, max_width=MAX_WIDTH):
    """Return ``(kmb, ops, ports, depths, registers, intervals, profile, peak_ops)``."""
    k, ops, ports = rule.source_ops(source)
    n, width = len(ops), int(k.num_qubits)
    if not 0 < n <= max_ops or not 2 <= width <= max_width:
        raise ValueError("source exceeds coverage budget")
    reset, depths = rule.A.reset_ops(k)
    refs, qs, order, _ = rule.A.references(k)
    regs = rule.A.register_qubits(k)
    iv = rule.A.build_intervals(k, refs, qs, order, reset, depths, regs)
    profile = rule.A.live_profile(iv, n, regs, register_gaps=register_gaps)
    peaks = list(map(int, np.flatnonzero(profile == profile.max())))
    return k, ops, ports, depths, regs, iv, profile, peaks


def nearest_lifetimes(uncovered, interval_data, depths, regs, ops):
    """For each uncovered peak op, the shortest nonregister idle gap around it (any scope)."""
    last = {}
    remaining = sorted(uncovered)
    counts = Counter()
    for life, touches in rule.G._touches_by_lifetime(interval_data).items():
        wire = int(interval_data["logical"][life])
        if wire in regs:
            continue
        for left, right in zip(touches, touches[1:]):
            first = bisect_right(remaining, left)
            last_index = bisect_left(remaining, right)
            if last_index <= first:
                continue
            span = right - left
            detail = {"wire": wire, "after": left, "before": right, "span": span,
                      "erase_depth": int(depths[left + 1]), "restore_depth": int(depths[right])}
            for op in remaining[first:last_index]:
                counts[op] += 1
                if op not in last or (span, wire) < (last[op]["span"], last[op]["wire"]):
                    last[op] = detail
    return [{"op": op, "syntax": ops[op].text, "candidate_idle_gaps_with_any_scope": counts[op],
             "shortest_gap": last.get(op)} for op in remaining]


def scan(source, *, register_gaps=False, max_gaps=MAX_GAPS):
    """Return the complete static peak-cover receipt for ``source`` (schema ``rat-complete-peak-cover/1``)."""
    started = time.monotonic()
    source_sha = rule.sha(source)
    k, ops, _, depths, regs, iv, profile, peaks = collect(source, register_gaps=register_gaps)
    runs = rule.G._runs(set(peaks))
    raw = rule.G._gap_candidates(k, iv, regs, set(peaks), runs)
    if len(raw) > max_gaps:
        raise ValueError("source exceeds gap census cap")
    gaps, spans = [], []
    for row in raw:
        a, b = row["after_op"], row["before_op"]
        begin, end = bisect_right(peaks, a), bisect_left(peaks, b)
        spans.append((begin, end))
        gaps.append({"wire": row["target_wire"], "after": a, "before": b, "peak_ops": end - begin,
                     "first_peak": peaks[begin], "last_peak": peaks[end - 1]})
    cover, missing = minimum_interval_cover(len(peaks), spans)
    uncovered = [peaks[position] for position in missing]
    diagnosis = nearest_lifetimes(uncovered, iv, depths, regs, ops)
    if rule.sha(source) != source_sha:
        raise ValueError("source changed during scan")
    return {"schema": SCHEMA, "source_sha256": source_sha,
            "width": int(k.num_qubits), "peak": int(profile.max()), "peak_ops": len(peaks),
            "register_gaps": register_gaps,
            "gap_count": len(gaps), "uncovered_count": len(uncovered),
            "uncovered_runs": rule.G._runs(set(uncovered)),
            "uncovered_opcode_counts": dict(Counter(ops[op].text.split()[0] for op in uncovered)),
            "minimum_cover_count": len(cover), "cover": [gaps[i] for i in cover],
            "uncovered": diagnosis, "gaps": gaps, "wall_seconds": time.monotonic() - started}
