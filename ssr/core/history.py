# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Measured-history replay of an edited operation tape (contract version 1).

Promoted in 0.5 from the research driver ``phase_history_witness`` (Claude/P and
R pathways). The site-specific patch files, input domains and seeds stay with
the caller; this module holds the general mechanism:

* :func:`payment_lines` renders a classical-record-conditioned phase payment
  (``NEG``, ``Z``, ``CZ`` or ``CCZ``) as kickmix text, with negated conditions
  realised by ``BIT_INVERT`` brackets.
* :func:`edited_tape` deletes operations and inserts payments at cut slots,
  returning the child tape and, per child operation, its parent index (``None``
  for an inserted operation). Inserted operations never contain ``HMR``.
* :func:`replay` runs a tape on the bit-sliced simulator with an explicit
  measurement draw per parent ``HMR`` index, so parent and child share outcomes
  for the measurements they have in common.
* :func:`changed` compares two finished simulations row by row (data, sign,
  rotation accumulator, named records).
* :func:`reduce_draws` shrinks a set of one-valued draws while a predicate
  still holds (bounded delta debugging).

Contract: the replay is exact for the rows and draws supplied. A sample over
histories is not an all-history proof, and a row mismatch is a concrete
counterexample only for the stated draw function.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from ssr.qhdl import bitsim as B

PAYMENT_KINDS = {"c", "l", "q", "t"}


def payment_lines(kind, conditions, a=None, b=None, third=None):
    """Return kickmix lines paying one phase term under classical conditions.

    ``kind``: ``c`` constant (NEG), ``l`` linear (Z qa), ``q`` quadratic
    (CZ qa qb), ``t`` cubic (CCZ qa qb qthird). ``conditions`` lists record ids;
    a negative entry ``-r-1`` conditions on the complement of record ``r``.
    """
    if kind == "t":
        if third is None or len({a, b, third}) != 3 or min(a, b, third) < 0:
            raise ValueError("CCZ payment needs three distinct wires")
        text = f"CCZ q{a} q{b} q{third}"
    else:
        if third is not None:
            raise ValueError("unexpected third wire in Clifford payment")
        if kind not in ("c", "l", "q"):
            raise ValueError("unknown phase payment")
        text = {"c": "NEG", "l": f"Z q{a}", "q": f"CZ q{a} q{b}"}[kind]
    records = [record if record >= 0 else -record - 1 for record in conditions]
    if not records or len(set(records)) != len(records):
        raise ValueError("payment requires distinct record conditions")
    inverted = [f"BIT_INVERT b{r}" for g, r in zip(conditions, records) if g < 0]
    lines = inverted.copy()
    lines += [f"PUSH_CONDITION if b{record}" for record in records[1:]]
    lines += [f"{text} if b{records[0]}"]
    lines += ["POP_CONDITION"] * (len(records) - 1)
    lines += reversed(inverted)
    return lines


def edited_tape(ops, patch):
    """Apply ``patch`` = {"deleted": [i, ...], "terms": [[kind, slot, conditions, *wires], ...]}.

    A term at slot ``s`` is inserted before parent operation ``s`` (``s == len(ops)``
    appends). Returns ``(child_ops, identity)`` where ``identity[j]`` is the parent
    index of child operation ``j`` or ``None`` for an inserted payment.
    """
    deleted = set(patch.get("deleted", ()))
    if len(deleted) != len(patch.get("deleted", ())) or any(not 0 <= i < len(ops) for i in deleted):
        raise ValueError("invalid deletion indices")
    inserted = defaultdict(list)
    for kind, slot, conditions, *wires in patch.get("terms", ()):
        if not 0 <= slot <= len(ops) or not conditions or len(set(conditions)) != len(conditions):
            raise ValueError("invalid repayment cut or record condition")
        if kind not in PAYMENT_KINDS:
            raise ValueError("unknown phase payment")
        inserted[slot].extend(map(B.parse_line, payment_lines(kind, conditions, *wires)))
    child, identity = [], []
    for i in range(len(ops) + 1):
        child.extend(inserted[i])
        identity.extend([None] * len(inserted[i]))
        if i < len(ops) and i not in deleted:
            child.append(ops[i])
            identity.append(i)
    if any(op.code == B.C_HMR and src is None for op, src in zip(child, identity, strict=True)):
        raise AssertionError("an inserted payment contains a measurement")
    return child, identity


def replay(ops, identity, width, ports, xs, draw, snapshots=None, count=False, initial=None):
    """Run ``ops`` on rows ``xs`` with measurement outcomes from ``draw``.

    ``draw(parent_index, words)`` returns ``words`` uint64 outcome words for the
    measurement whose parent index is ``identity[i]``. ``snapshots`` maps cut
    indices to callbacks ``f(sim)`` invoked before the operation at that cut.
    ``initial`` is an optional ``(q, bits)`` state to start from.
    Raises ``ValueError`` if the tape leaves a condition open.
    """
    sim = B.BitSim(ops, rows=xs, num_qubits=width, x_qubits=ports, outcome="zero", count_toffoli=count)
    pending = iter(sorted(snapshots or ()))
    if initial is not None:
        q, bits = initial
        sim.q[:] = q
        sim.bits = {i: value.copy() for i, value in bits.items()}
    next_cut = next(pending, None)

    def run_to(stop):
        nonlocal next_cut
        while next_cut is not None and next_cut <= stop:
            sim.run(stop=next_cut)
            snapshots[next_cut](sim)
            next_cut = next(pending, None)
        sim.run(stop=stop)

    for i, op in enumerate(ops):
        if op.code == B.C_HMR:
            run_to(i)
            draw_value = np.asarray(draw(identity[i], sim.W)) & sim.valid
            sim._outcome = lambda: draw_value
            run_to(i + 1)
    run_to(len(ops))
    if sim.stack:
        raise ValueError("changed tape has an outgoing condition")
    return sim


def changed(a, b, records):
    """Per-row change flags between two finished simulations on the same rows."""
    n = a.n
    signs = B.unpack_bits(a.sign ^ b.sign, n)
    rotations = a.rot != b.rot
    values = B.unpack_bits(np.bitwise_or.reduce(a.q ^ b.q, axis=0), n)
    record_diff = np.zeros_like(a.valid)
    for record in records:
        record_diff |= a._bit(record) ^ b._bit(record)
    changed_records = B.unpack_bits(record_diff, n)
    return dict(data=values, sign=signs, rotation=rotations, record=changed_records)


def reduce_draws(ones, matches, budget=32):
    """Shrink the set ``ones`` while ``matches(smaller)`` holds; at most ``budget`` checks.

    Returns ``(sorted remaining, checks used)``. The result is 1-minimal only if
    the budget was not exhausted.
    """
    remaining, trials, parts = set(ones), 0, 1
    while remaining and parts <= len(remaining) and trials < budget:
        first = sorted(remaining)
        block = (len(first) + parts - 1) // parts
        for start in range(0, len(first), block):
            smaller = remaining.difference(first[start:start + block])
            if smaller == remaining:
                continue
            trials += 1
            if matches(smaller):
                remaining = smaller
            if trials >= budget:
                break
        parts *= 2
    return sorted(remaining), trials


def seeded_draw(seed):
    """A reproducible draw function: independent words per (seed, parent index)."""
    def draw(identity, words):
        return np.random.default_rng([seed, identity]).integers(0, 1 << 64, words, dtype=np.uint64, endpoint=False)
    return draw
