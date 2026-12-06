# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Snapshot panels and small value fits on bit-sliced states (contract version 1).

Promoted in 0.5 from the research driver ``retimed_restore``. A *panel* is one
bit-sliced replay over caller-chosen rows that stops at a set of cuts and hands
the live state to callbacks. :func:`affine_product_fit` asks whether a target
column equals an affine form of operand columns plus at most one (or, with
``paired``, two) products of operand pairs, on the panel rows only.

Contract: fits are exact on the supplied rows and nothing more. A fit is not a
proof on rows outside the panel; a refusal is exact for the panel.
"""
from __future__ import annotations

from itertools import combinations

from ssr.core.gf2 import tracked_remainder
from ssr.qhdl import bitsim as B


def packed(words):
    """Pack a uint64 word array (little-endian rows) into one Python integer."""
    return int.from_bytes(words.tobytes(), "little")


def _bit_ids(mask):
    while mask:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit


def affine_product_fit(target, operands, ones, width, paired=False):
    """Fit ``target`` as affine(operands) XOR one or two operand-pair products.

    ``operands`` is a list of ``(wire, packed column)``; ``ones`` is the packed
    all-rows column (the constant); ``width`` is a wire id larger than every
    operand wire, used as the constant's coordinate. Returns ``None`` or
    ``{"affine": [wires], "constant": bool, "products": [[q, r], ...]}``.
    """
    pivots, positions = {}, 0
    for wire, value in [(width, ones), *operands]:
        reduced, mask = tracked_remainder(value, pivots, positions)
        if reduced:
            pivot = reduced.bit_length() - 1
            pivots[pivot] = (reduced, mask ^ (1 << wire))
            positions |= 1 << pivot
    target_residual, affine = tracked_remainder(target, pivots, positions)
    products = []
    combined = None
    catalog = {}
    if target_residual:
        for (q, left), (r, right) in combinations(operands, 2):
            residual, correction = tracked_remainder(left & right, pivots, positions)
            if residual == target_residual:
                products = [[q, r]]
                affine ^= correction
                break
            if paired and residual and combined is None:
                partner = catalog.get(target_residual ^ residual)
                if partner is not None:
                    ports, earlier = partner
                    combined = ([ports, [q, r]], correction ^ earlier)
                catalog.setdefault(residual, ([q, r], correction))
        if not products:
            if combined is None:
                return None
            products, correction = combined
            affine ^= correction
    return {"affine": list(_bit_ids(affine & ((1 << width) - 1))),
            "constant": bool(affine >> width), "products": products}


def proof_panel(ops, width, ports, rows, jobs, branch, callbacks):
    """Replay ``ops`` once on ``rows`` and call ``callbacks(cut, sim, job)`` for every job.

    ``jobs`` maps a cut (operation index; the state is taken before that
    operation) to a list of caller job objects. ``branch`` is ``"zero"`` or an
    integer measurement seed, as in :class:`ssr.qhdl.bitsim.BitSim`.
    """
    sim = B.BitSim(ops, rows=rows, num_qubits=width, x_qubits=ports, outcome=branch)

    def snapshot(cut, state):
        for job in jobs[cut]:
            callbacks(cut, state, job)

    sim.run(stop=max(jobs) + 1, snaps=sorted(jobs), on_snap=snapshot)
