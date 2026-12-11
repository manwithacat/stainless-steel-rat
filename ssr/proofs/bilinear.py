"""Exact XOR maps for bilinear field-arithmetic blocks with measured scratch."""

import hashlib
import json
from pathlib import Path

import numpy as np

from ssr.components.common import E, K, integer, sha


def xor_map(block, p_wires, s_wires, scratch, record):
    """Track exact multilinear coefficients. Index r*stride+c represents P_r S_c.

    Row and column zero represent linear terms and their common origin is one.
    Multiplication of separated linear forms is carry-free integer multiplication.
    The checker rejects any nonlinear control or dependence on two inputs of the
    same family. Each erased value has its own measurement sign to discharge.
    """
    stride = len(s_wires) + 1
    pmask = sum(1 << (r * stride) for r in range(len(p_wires) + 1))
    smask = (1 << stride) - 1
    pset, sset = set(p_wires), set(s_wires)
    state = {q: 1 << (r * stride) for r, q in enumerate(p_wires, 1)}
    state.update({q: 1 << r for r, q in enumerate(s_wires, 1)})
    if pset & sset or (pset | sset) & set(scratch):
        raise ValueError("overlapping evaluator ports")
    initial = state.copy()
    state.update(dict.fromkeys(scratch, 0))

    def product(x, y):
        if (x & pmask == x and y & smask == y) or (y & pmask == y and x & smask == x):
            return x * y
        raise ValueError("product lies outside the bilinear basis")

    residual, guarded, measured = 0, False, False
    for op in block:
        typ, *q = op
        operands = (
            q[:1]
            if typ == K.HMR
            else ([] if typ in (K.PUSH_CONDITION, K.POP_CONDITION) else q)
        )
        if any(wire not in state for wire in operands) or len(set(operands)) != len(
            operands
        ):
            raise ValueError("undeclared or aliased qubit operand")
        if guarded and typ not in (0x20, K.POP_CONDITION):
            raise ValueError("unsupported guarded effect")
        if typ == 0x21:
            state[q[1]] ^= state[q[0]]
        elif typ == 0x31:
            state[q[2]] ^= product(state[q[0]], state[q[1]])
        elif typ == K.SWAP:
            a, b = q
            state[a], state[b] = state[b], state[a]
        elif typ == K.HMR:
            if residual or q[1] != record:
                raise ValueError("unpaid measurement phase")
            measured, residual, state[q[0]] = True, state[q[0]], 0
        elif typ == K.PUSH_CONDITION and q[0] == record and measured and not guarded:
            guarded = True
        elif typ == K.POP_CONDITION and guarded:
            guarded = False
        elif typ == 0x20 and guarded:
            residual ^= product(state[q[0]], state[q[1]])
        else:
            raise ValueError(f"unsupported evaluator operation {op}")
    if guarded or residual:
        raise ValueError("unpaid measurement phase at exit")
    if any(state[q] != initial[q] for q in p_wires) or any(state[q] for q in scratch):
        raise ValueError("locator or scratch restoration failed")
    return [state[q] ^ initial[q] for q in s_wires]


def decoded(kmb, start, stop):
    """Read only the selected operands of the memory-mapped KMB."""
    source = E.Source(kmb)
    counts = source.at(start)
    one, two, three, bit, cond = (counts[key] for key in ("q1", "q2", "q3", "b0", "bc"))
    col = source.src
    depth = int(np.count_nonzero(source.t[:start] == K.PUSH_CONDITION))
    if depth != np.count_nonzero(source.t[:start] == K.POP_CONDITION):
        raise ValueError("window starts inside a condition")
    for op in source.t[start:stop]:
        op = int(op)
        if op == K.PUSH_CONDITION:
            yield op, int(col["bc"][cond])
            cond += 1
        elif op == K.POP_CONDITION:
            yield (op,)
        elif op == K.HMR:
            yield op, int(col["q0"][one]), int(col["b0"][bit])
            one += 1
            bit += 1
        elif op in (0x20, 0x21, K.SWAP):
            yield op, int(col["qq0"][two]), int(col["qq1"][two])
            two += 1
        elif op == 0x31:
            yield (
                op,
                int(col["qqq0"][three]),
                int(col["qqq1"][three]),
                int(col["qqq2"][three]),
            )
            three += 1
        else:
            raise ValueError(f"unsupported instruction {op:#x} in bilinear window")


def run(args):
    from ssr.tasks.cli import write

    path = Path(args.source)
    ports = json.loads(Path(args.ports).read_text())
    digest = sha(path)
    if digest != ports["source_sha256"]:
        raise ValueError("port specification belongs to another binary")
    kmb = K.read(path)
    start = integer(ports["start"], "start", 0, len(kmb.op_types))
    stop = integer(ports["stop"], "stop", start + 1, len(kmb.op_types))
    record = ports.get("record")
    if record is not None:
        integer(record, "record", 0, kmb.num_bits - 1)
    left, right, scratch = [ports[key] for key in ("left", "right", "scratch")]
    wires = [*left, *right, *scratch]
    for wire in wires:
        integer(wire, "qubit", 0, kmb.num_qubits - 1)
    if not left or not right or len(set(wires)) != len(wires):
        raise ValueError("expected disjoint ordered input and scratch ports")
    values = xor_map(decoded(kmb, start, stop), left, right, scratch, record)
    columns = (len(left) + 1) * (len(right) + 1)
    size = (columns + 7) // 8
    fingerprint = hashlib.sha256()
    fingerprint.update(f"ssr-bilinear-map/1 {len(left)} {len(right)}\n".encode())
    for value in values:
        fingerprint.update(value.to_bytes(size, "little"))
    if sha(path) != digest:
        raise ValueError("source changed during verification")
    report = dict(
        schema="ssr-bilinear-map/1",
        source_sha256=digest,
        start=start,
        stop=stop,
        left_bits=len(left),
        right_bits=len(right),
        clean_scratch=len(scratch),
        coefficients_per_output=columns,
        xor_map_sha256=fingerprint.hexdigest(),
        scope="All incoming values of the ordered ports. Scratch starts and finishes zero. The private record is disposable at exit. Every measurement sign cancels.",
    )
    write(Path(args.out), report)
    return report
