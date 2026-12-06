# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Exact quadratic phase-payment rule for a network laid out at a circuit cut (contract version 1).

Promoted in 0.5 from the OB-I7 research rule ``quadgen.QuadRule`` (itself a
generalisation of OB-I6 ``fastq``), Claude/P pathway. It answers the question
the span search asks when a scratch vector is measured or a pending phase is
paid: is the phase function ``XOR_{gates in c} g`` (evaluated on every live
row at the cut) in

    Quad(fixed wires) + span{w * l : w in span contents, l in (1, fixed wires)}
                      + span{w_i * w_j : w_i, w_j in span contents}?

If so, it can be paid with Clifford operations (Z, CZ) and needs no arm.

Inputs are the *distinct* live rows of the circuit state at the cut. ``state``
is a boolean or 0/1 array of shape ``(wires, rows)``; rows are deduplicated
here. Fixed wires are the non-scratch wires that are not constant.

Contract: negatives are exact on a random row sketch (a sketch refusal is a
refusal on a subset of rows, hence exact); positives are re-verified on all
distinct rows before being returned. Exactness is relative to the supplied
rows: they must be the complete set of states reachable at the cut.
"""
from __future__ import annotations

import itertools

import numpy as np


class QuadraticPhaseRule:
    """Phase rule object for :func:`ssr.schedule.span_pebble.plan` (``test(mask, span)``)."""

    by_mask = True

    def __init__(self, state, net, scratch, wire_map=None, borrowed_wire=None, sketch_rows=40000, seed=1):
        state = np.asarray(state).astype(np.uint8) & 1
        if state.ndim != 2:
            raise ValueError("state must be (wires, rows)")
        wires = state.shape[0]
        wire_map = wire_map or {}
        lookup = lambda label: wire_map.get(label, label)
        unique = np.unique(np.packbits(state, axis=0).T, axis=0)
        bits = np.unpackbits(unique.T, axis=0)[:wires]
        self.R = bits.shape[1]
        b = {q: bits[q].astype(np.uint8) for q in range(wires)}
        scratch = set(scratch)
        self.fixed = [q for q in range(wires) if q not in scratch and b[q].any() and not b[q].all()]
        gates = [None] * len(net["gates"])

        def form(f):
            v = np.ones(self.R, np.uint8) if f["c"] else np.zeros(self.R, np.uint8)
            for w in f["x"]:
                v = v ^ b[lookup(w)]
            for g in f["g"]:
                v = v ^ gates[g]
            return v

        def virtual(a, c):
            return borrowed_wire is not None and not a["x"] and not a["g"] and not c["x"] and not c["g"]

        for j, (a, c) in enumerate(net["gates"]):
            if virtual(a, c):
                gates[j] = b[borrowed_wire].copy()
        for j, (a, c) in enumerate(net["gates"]):
            if not virtual(a, c):
                gates[j] = form(a) & form(c)
        self.G = gates
        rng = np.random.RandomState(seed)
        self.sub = np.unique(rng.choice(self.R, min(sketch_rows, self.R), replace=False))
        self.L = [np.ones(self.R, np.uint8)] + [b[q] for q in self.fixed]
        self.quad = self.L + [b[a] & b[c] for a, c in itertools.combinations(self.fixed, 2)]
        self.base_s = {}
        for column in self.quad:
            self._insert(self.base_s, self._pack(column, self.sub))
        self.base_f = None
        self.cache = {}
        self.nfull = 0

    @staticmethod
    def _pack(v, idx):
        return int.from_bytes(np.packbits(v[idx]).tobytes(), "big")

    @staticmethod
    def _reduce(basis, v):
        for p in sorted(basis, reverse=True):
            if v >> p & 1:
                v ^= basis[p]
        return v

    def _insert(self, basis, v):
        v = self._reduce(basis, v)
        if v:
            basis[v.bit_length() - 1] = v
        return v

    def vec(self, mask):
        """Row values of the XOR of the gates in ``mask``."""
        v = np.zeros(self.R, np.uint8)
        for j in range(len(self.G)):
            if mask >> j & 1:
                v ^= self.G[j]
        return v

    def _test(self, c, span, idx, base):
        local = dict(base)
        contents = [self.vec(w) for w in span if w]
        cols = [w & l for w in contents for l in self.L] + [a & d for a, d in itertools.combinations(contents, 2)]
        for col in cols:
            self._insert(local, self._pack(col, idx))
        return self._reduce(local, self._pack(self.vec(c), idx)) == 0

    def test(self, c, span):
        key = (c, tuple(sorted(set(span))))
        if key in self.cache:
            return self.cache[key]
        ok = self._test(c, span, self.sub, self.base_s)
        if ok:
            if self.base_f is None:
                every = np.arange(self.R)
                self.base_f = {}
                for column in self.quad:
                    self._insert(self.base_f, self._pack(column, every))
            ok = self._test(c, span, np.arange(self.R), self.base_f)
            self.nfull += 1
        self.cache[key] = ok
        return ok
