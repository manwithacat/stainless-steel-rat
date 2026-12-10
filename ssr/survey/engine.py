# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Streaming bitset replay of a KMB with per-region accounting (contract version 1).

Every qubit and classical bit is a Python integer whose bit ``r`` is its value
in row ``r`` (one row = one input assignment plus one measurement history).
Operations are decoded directly from the KMB streams in chunks, so memory is
independent of the operation count. Semantics follow
:class:`ssr.qhdl.bitsim.BitSim` (validated against kickmix): an operation runs
where every bit on the condition stack and its own ``if b`` are 1;
``PUSH_CONDITION`` pushes the bit's current value; an inactive ``HMR`` does not
write its record; ``R`` and ``HMR`` clear the qubit on active rows.

Phase is not tracked: the replay answers cost and value-structure questions,
not equivalence. Measurement models: ``"zero"`` (every outcome 0, the
deterministic branch) or an integer seed (an independent fair outcome per row
and per measurement, from one seeded stream in operation order).

Per region the engine records executed Toffoli-like row counts (CCX, CCZ,
CSWAP), executed Z_POW row counts by angle class (rows where the
operation runs, as the official invsqrt charge counts them), the zero set of every wire at
region entry, and, when ``products`` is on, a hash of every executed Toffoli
product function (CCX/CCZ: AND of controls; CSWAP: control AND difference) over
all rows, for the compute-once census.
"""
from __future__ import annotations

import hashlib
import random

import numpy as np

from ssr.qhdl import kmb as K

# Base opcodes (``code & 0x7F``; PUSH_CONDITION is 0x81 itself).
NEG, POP, INFO = 0x00, 0x01, 0x06
BST0, BST1, BINV = 0x40, 0x41, 0x42
Z, X, R, ZPOW, HMR = 0x10, 0x11, 0x12, 0x13, 0x50
CZ, CX, SWAP = 0x20, 0x21, 0x22
CCZ, CCX, CSWAP = 0x30, 0x31, 0x32
PUSH = 0x81
TOFFOLI = (CCZ, CCX, CSWAP)


# Keep small panels exact and bound retained keys for exhaustive, multi-million-row panels.
EXACT_PRODUCT_ROWS = 256


def product_key(product, rows):
    if rows <= EXACT_PRODUCT_ROWS:
        return product
    return hashlib.sha256(product.to_bytes((product.bit_length() + 7) // 8, "little")).digest()


def angle_classes(k):
    """Class of every Z_POW angle in file order: 0 Clifford, 1 T-like, 2 rotation.

    Angles are 128-bit little-endian fractions of a full turn. Clifford means a
    multiple of a quarter turn, T-like a multiple of an eighth turn.
    """
    off, n, _ = k.offsets["angles"]
    if not n:
        return np.zeros(0, np.uint8)
    raw = np.frombuffer(k.raw, dtype=np.uint8, count=16 * n, offset=off).reshape(n, 16)
    lo = raw[:, :8].copy().view("<u8").reshape(n)
    hi = raw[:, 8:].copy().view("<u8").reshape(n)
    quarter = (lo == 0) & ((hi & np.uint64((1 << 62) - 1)) == 0)
    eighth = (lo == 0) & ((hi & np.uint64((1 << 61) - 1)) == 0)
    return np.where(quarter, 0, np.where(eighth, 1, 2)).astype(np.uint8)


def condition_depth(op_types):
    """Condition depth *before* each operation (vectorised)."""
    t = np.asarray(op_types)
    delta = (t == PUSH).astype(np.int64) - (t == POP).astype(np.int64)
    depth = np.concatenate([[0], np.cumsum(delta)])
    if depth.min() < 0:
        raise ValueError("unbalanced condition stack")
    return depth


def registers(k):
    """``{name: (kind, [ids])}`` with kind ``"q"`` or ``"b"`` (registers mixing both are split by kind)."""
    out = {}
    for name, members in k.registers:
        qs = [int(i) for is_q, i, _ in members if is_q]
        bs = [int(i) for is_q, i, _ in members if not is_q]
        if qs:
            out[name] = ("q", qs)
        if bs:
            out[name if not qs else name + "#bits"] = ("b", bs)
    return out


def register_qubits(k):
    """``{name: [qubit ids]}`` for named registers holding qubits (file order = little-endian bits)."""
    out = {}
    for name, members in k.registers:
        qs = [int(q) for is_q, q, _ in members if is_q]
        if qs:
            out[name] = qs
    return out


class Replay:
    """One streaming pass. Construct, then call :meth:`run`."""

    def __init__(self, k, rows, inputs, outcome="zero", boundaries=None, products=False, chunk=1 << 16):
        if rows < 1:
            raise ValueError("rows must be positive")
        self.k = k
        self.n = int(rows)
        self.valid = (1 << self.n) - 1
        self.q = [0] * int(k.num_qubits)
        self.bits = [0] * max(1, int(k.num_bits))
        for key, value in inputs.items():
            if isinstance(key, tuple):
                self.bits[key[1]] = int(value) & self.valid
            else:
                self.q[key] = int(value) & self.valid
        self.outcome = outcome
        self.rng = None if outcome == "zero" else random.Random(int(outcome))
        nops = len(k.op_types)
        self.boundaries = sorted(set([0, nops] + list(boundaries or ())))
        self.products = products
        self.chunk = chunk
        self.dirty = 0
        self.angle_class = angle_classes(k)
        regions = len(self.boundaries) - 1
        self.toffoli_rows = [0] * regions
        self.toffoli_executed_ops = [0] * regions
        self.zpow_rows = [[0, 0, 0] for _ in range(regions)]
        self.entry_zero = [None] * regions
        self.product_log = [[] for _ in range(regions)]   # (op index, hash, kind) for nonzero products
        self.zero_products = [0] * regions                  # executed Toffoli-like ops whose product is 0 on every row
        self.hmr_ops = [0] * regions

    def _zero_mask(self):
        return [i for i, v in enumerate(self.q) if not v]

    def _outcome(self):
        if self.rng is None:
            return 0
        return self.rng.getrandbits(self.n)

    def run(self):
        k = self.k
        t_all = k.op_types
        names3 = [k.stream("qqq0"), k.stream("qqq1"), k.stream("qqq2")]
        names2 = [k.stream("qq0"), k.stream("qq1")]
        s1 = k.stream("q0")
        sb, sc = k.stream("b0"), k.stream("bc")
        c3 = c2 = c1 = cb = cc = ca = 0
        q, bits, valid = self.q, self.bits, self.valid
        stack = []
        act = valid
        bounds = self.boundaries
        region = 0
        next_bound = bounds[1]
        self.entry_zero[0] = self._zero_mask()
        nops = len(t_all)
        aclass = self.angle_class
        products = self.products
        trows, tops, zrows, plog, hmrs = self.toffoli_rows, self.toffoli_executed_ops, self.zpow_rows, self.product_log, self.hmr_ops
        zprod = self.zero_products
        for lo in range(0, nops, self.chunk):
            t = np.asarray(t_all[lo:lo + self.chunk], dtype=np.uint8)
            arity = t & 0x30
            n3, n2, n1 = int((arity == 0x30).sum()), int((arity == 0x20).sum()), int((arity == 0x10).sum())
            nb, nc = int(((t & 0x40) > 0).sum()), int(((t & 0x80) > 0).sum())
            a3 = [s[c3:c3 + n3].tolist() for s in names3]
            a2 = [s[c2:c2 + n2].tolist() for s in names2]
            a1 = s1[c1:c1 + n1].tolist()
            ab = sb[cb:cb + nb].tolist()
            ac = sc[cc:cc + nc].tolist()
            c3 += n3; c2 += n2; c1 += n1; cb += nb; cc += nc
            i3 = i2 = i1 = ib = ic = 0
            for offset, raw in enumerate(t.tolist()):
                index = lo + offset
                while index >= next_bound:
                    region += 1
                    next_bound = bounds[region + 1]
                    self.entry_zero[region] = self._zero_mask()
                cls = raw & 0x30
                if cls == 0x30:
                    a, b, c = a3[0][i3], a3[1][i3], a3[2][i3]; i3 += 1
                elif cls == 0x20:
                    a, b = a2[0][i2], a2[1][i2]; i2 += 1
                elif cls == 0x10:
                    a = a1[i1]; i1 += 1
                bit = None
                if raw & 0x40:
                    bit = ab[ib]; ib += 1
                cond = None
                if raw & 0x80:
                    cond = ac[ic]; ic += 1
                if raw == PUSH:
                    stack.append(bits[cond])
                    act &= bits[cond]
                    continue
                base = raw & 0x7F
                if base == POP:
                    if stack:
                        stack.pop()
                        act = valid
                        for s in stack:
                            act &= s
                    continue
                if base == INFO:
                    continue
                m = act if cond is None else act & bits[cond]
                if base == ZPOW:
                    if m:
                        zrows[region][int(aclass[ca])] += m.bit_count()
                    ca += 1
                    continue
                if not m:
                    continue
                if base == CX:
                    q[b] ^= q[a] & m
                elif base == CCX:
                    p = q[a] & q[b]
                    q[c] ^= p & m
                    trows[region] += m.bit_count(); tops[region] += 1
                    if products:
                        if p:
                            plog[region].append((index, product_key(p, self.n), 1))
                        else:
                            zprod[region] += 1
                elif base == X:
                    q[a] ^= m
                elif base == HMR:
                    out = self._outcome() & m
                    bits[bit] = (bits[bit] & ~m) | out
                    q[a] &= ~m
                    hmrs[region] += 1
                elif base == CCZ:
                    trows[region] += m.bit_count(); tops[region] += 1
                    if products:
                        p = q[a] & q[b] & q[c]
                        if p:
                            plog[region].append((index, product_key(p, self.n), 0))
                        else:
                            zprod[region] += 1
                elif base == SWAP:
                    d = (q[a] ^ q[b]) & m
                    q[a] ^= d; q[b] ^= d
                elif base == CSWAP:
                    p = q[a] & (q[b] ^ q[c])
                    d = p & m
                    q[b] ^= d; q[c] ^= d
                    trows[region] += m.bit_count(); tops[region] += 1
                    if products:
                        if p:
                            plog[region].append((index, product_key(p, self.n), 2))
                        else:
                            zprod[region] += 1
                elif base == R:
                    dirty = q[a] & m
                    if dirty:
                        self.dirty += dirty.bit_count()
                    q[a] &= ~m
                elif base == BINV:
                    bits[bit] ^= m
                elif base == BST0:
                    bits[bit] &= ~m
                elif base == BST1:
                    bits[bit] |= m
                elif base in (Z, CZ, NEG):
                    pass
                else:
                    raise ValueError(f"unsupported opcode {raw:#x} at op {index}")
        if stack:
            raise ValueError("circuit ends inside a condition block")
        while region + 1 < len(bounds) - 1:
            region += 1
            self.entry_zero[region] = self._zero_mask()
        self.exit_zero = self._zero_mask()
        return self


def build_inputs(k, mode, rows=None, seed=0, ranges=None, arrays=None):
    """Return ``(rows, {wire: column int}, description)`` for an input mode.

    ``mode``: ``"zero"`` (``rows`` rows, default 1, every register zero), ``"random"`` (``rows``
    rows; every named quantum register uniformly random), ``"range"``
    (exhaustive over one register's integer range ``ranges = (name, lo, hi)``,
    others zero), or ``"arrays"`` (``arrays = {register: int array (rows,) or bool (rows, width)}``,
    quantum or classical registers; integers up to 63 bits).
    """
    regs = register_qubits(k)
    if mode == "zero":
        rows = int(rows or 1)
        if rows < 1:
            raise ValueError("rows must be positive")
        return rows, {}, dict(mode="zero", rows=rows,
                              note="every named register zero" + ("; rows differ only in measurement draws" if rows > 1 else "; one row"))
    if mode == "random":
        if not rows or rows < 1:
            raise ValueError("random inputs need rows >= 1")
        rng = random.Random(seed)
        cols = {}
        for name, qs in regs.items():
            for wire in qs:
                cols[wire] = rng.getrandbits(rows)
        return rows, cols, dict(mode="random", rows=rows, seed=seed, registers=sorted(regs),
                                note="uniform over each named quantum register; not a task input distribution")
    if mode == "range":
        name, lo, hi = ranges
        if name not in regs:
            raise ValueError(f"unknown register {name!r}")
        qs = regs[name]
        if not 0 <= lo <= hi < (1 << len(qs)) or hi - lo + 1 > (1 << 23):
            raise ValueError("range must fit the register and hold at most 2^23 values")
        values = np.arange(lo, hi + 1, dtype=np.int64)
        cols = {wire: _pack_bool(((values >> j) & 1).astype(bool)) for j, wire in enumerate(qs)}
        return len(values), cols, dict(mode="range", register=name, lo=lo, hi=hi, rows=len(values),
                                       note="exhaustive over the stated register range; other registers zero")
    if mode == "arrays":
        allregs = registers(k)
        n = None
        cols = {}
        for name, values in arrays.items():
            if name not in allregs:
                raise ValueError(f"unknown register {name!r}")
            kind, ids = allregs[name]
            values = np.asarray(values)
            if values.ndim == 2:
                bitsm = values.astype(bool)
            else:
                v = values.astype(np.int64)
                bitsm = ((v[:, None] >> np.arange(len(ids))) & 1).astype(bool)
            if bitsm.shape[1] != len(ids):
                raise ValueError(f"register {name!r} has {len(ids)} members")
            if n is None:
                n = bitsm.shape[0]
            elif bitsm.shape[0] != n:
                raise ValueError("input arrays disagree on the row count")
            for j, i in enumerate(ids):
                cols[i if kind == "q" else ("b", i)] = _pack_bool(bitsm[:, j])
        if not n:
            raise ValueError("no input rows")
        return n, cols, dict(mode="arrays", rows=n, registers=len(arrays), note="caller-supplied input rows")
    raise ValueError(f"unknown input mode {mode!r}")


def _pack_bool(values):
    packed = np.packbits(np.asarray(values, dtype=np.uint8), bitorder="little")
    return int.from_bytes(packed.tobytes(), "little")


__all__ = ["Replay", "build_inputs", "angle_classes", "condition_depth", "registers", "register_qubits", "TOFFOLI"]
_ = K  # the reader is imported for callers that build Replay from a path
