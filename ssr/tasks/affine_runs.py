# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Resynthesize consecutive unconditional X/CX gates, checking each affine map."""

from array import array
from collections import defaultdict
from pathlib import Path
from ssr.qhdl import kmb as K
from ssr.qhdl.edit import raw_tags
from .source import operations, sha


def cancel(ops):
    # A previous identical gate can cancel until a gate writes our source
    # or reads our destination. Parallel reads and same-target XORs commute.
    live = bytearray()
    matches, reads, writes = defaultdict(list), defaultdict(list), defaultdict(list)

    def latest(stack):
        while stack and not live[stack[-1]]:
            stack.pop()
        return stack[-1] if stack else -1

    for i, (src, dst) in enumerate(ops):
        prior = latest(matches[src, dst])
        barrier = max(latest(writes[src]), latest(reads[dst]))
        if prior > barrier:
            live[prior] = 0
            live.append(0)
        else:
            live.append(1)
            matches[src, dst].append(i)
            if src >= 0:
                reads[src].append(i)
            writes[dst].append(i)
    return [gate for gate, keep in zip(ops, live, strict=True) if keep]


def matrix(ops, wires):
    rows = {q: 1 << (1 + q) for q in wires}
    for src, dst in ops:
        rows[dst] ^= 1 if src < 0 else rows[src]
    return rows


def synth(rows, wires, limit):
    rows = rows.copy()
    ops = []
    for pos, q in enumerate(wires):
        bit = 1 << (q + 1)
        if not rows[q] & bit:
            src = min(
                (s for s in wires[pos + 1 :] if rows[s] & bit),
                key=lambda s: (rows[s] ^ rows[q]).bit_count(),
            )
            rows[q] ^= rows[src]
            ops.append((src, q))
        for dst in wires:
            if dst != q and rows[dst] & bit:
                rows[dst] ^= rows[q]
                ops.append((q, dst))
        if len(ops) >= limit:
            return None
    for q in wires:
        if rows[q] & 1:
            ops.append((-1, q))
    return ops[::-1]


def simplify(ops):
    if len(ops) < 2:
        return ops
    wires = sorted({q for gate in ops for q in gate if q >= 0})
    rows = matrix(ops, wires)
    best = cancel(ops)
    for order in [wires, wires[::-1]]:
        candidate = synth(rows, order, len(best))
        if candidate is not None and len(candidate) < len(best):
            best = candidate
    if matrix(best, wires) != rows:
        raise ValueError("affine synthesis changed the symbolic transfer map")
    return best


def optimize(source, target):
    k = K.read(str(source))
    ops = bytearray()
    streams = defaultdict(lambda: array("I"))
    run = []
    counts = dict(runs=0, shorter=0)

    def flush():
        if not run:
            return
        new = simplify(run)
        counts["runs"] += 1
        counts["shorter"] += len(new) < len(run)
        for src, dst in new:
            if src < 0:
                ops.append(0x11)
                streams["q0"].append(dst)
            else:
                ops.append(0x21)
                streams["qq0"].append(src)
                streams["qq1"].append(dst)
        run.clear()

    for raw, record in zip(k.op_types, operations(k), strict=True):
        op = int(raw)
        qs = record["q"]
        if op in (0x11, 0x21):
            run.append((qs[0] if op == 0x21 else -1, qs[-1]))
            continue
        flush()
        ops.append(op)
        keys = {0: [], 1: ["q0"], 2: ["qq0", "qq1"], 3: ["qqq0", "qqq1", "qqq2"]}[
            len(qs)
        ]
        for key, q in zip(keys, qs, strict=True):
            streams[key].append(q)
        if op & 0x40:
            streams["b0"].append(record["b"])
        if op & 0x80:
            streams["bc"].append(record["condition"])
    flush()
    K.write_kmb(
        str(target),
        ops,
        streams,
        registers=[
            (n, [(is_q, q) for is_q, q, _ in items]) for n, items in k.registers
        ],
        angles=k.stream("angles").tobytes(),
        tags=raw_tags(k),
        num_qubits=k.num_qubits,
        num_bits=k.num_bits,
    )
    child = K.read(str(target))
    for key in ("angles", "b0", "bc"):
        assert k.stream(key).tobytes() == child.stream(key).tobytes()
    return dict(**counts, old=len(k.op_types), new=len(ops))


def run(args):
    from .cli import write

    source = Path(args.source)
    digest = sha(source)
    if args.expected_sha256 and args.expected_sha256 != digest:
        raise ValueError("source SHA-256 differs from requested pin")
    out = Path(args.out)
    out.mkdir(parents=True)
    child = out / "child.kmb"
    counts = optimize(source, child)
    if sha(source) != digest:
        raise ValueError("source changed during affine synthesis")
    result = dict(
        schema="ssr-affine-runs/1",
        source_sha256=digest,
        child_sha256=sha(child),
        child=str(child),
        **counts,
        task_admission="PENDING",
        scope="Full binary affine transfer map for each replaced X/CX run.",
    )
    write(out / "decision.json", result)
    return result
