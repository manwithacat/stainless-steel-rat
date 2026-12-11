"""Compare bounded, reversible classical KMB regions over their whole input domain."""
import json
from pathlib import Path

import numpy as np

from ssr.components.common import K, integer, sha
from ssr.components.view import KEYS, advance


def evaluate(k, bounds, inputs, zero):
    if not isinstance(bounds, list) or len(bounds) != 2:
        raise ValueError("each cut requires [start, stop] operation indices")
    start = integer(bounds[0], "start", 0, len(k.op_types))
    stop = integer(bounds[1], "stop", start, min(len(k.op_types), start+200_000))
    counts = dict.fromkeys(KEYS, 0)
    stack = []
    advance(k, 0, start, counts, stack)
    if stack:
        raise ValueError("cut begins inside a classical condition")
    rows = np.arange(1 << len(inputs), dtype=np.uint32)
    ones = (1 << len(rows)) - 1
    state = dict.fromkeys(zero, 0)
    for bit, q in enumerate(inputs):
        plane = np.packbits((rows >> bit) & 1, bitorder="little")
        state[q] = int.from_bytes(plane.tobytes(), "little")
    operands = {0x11:("q1",("q0",)), 0x21:("q2",("qq0","qq1")),
                0x31:("q3",("qqq0","qqq1","qqq2")), 0x32:("q3",("qqq0","qqq1","qqq2"))}
    streams = {name:k.stream(name) for _, names in operands.values() for name in names}
    charges = 0
    for i in range(start,stop):
        code = int(k.op_types[i])
        if code not in operands:
            raise ValueError(f"op {i} is outside the X/CX/CCX/CSWAP contract")
        key, names = operands[code]
        index = counts[key]
        if any(index >= len(streams[name]) for name in names):
            raise ValueError(f"missing qubit operand at op {i}")
        qs = [int(streams[name][index]) for name in names]
        counts[key] += 1
        if len(set(qs)) != len(qs) or any(q not in state for q in qs):
            raise ValueError(f"op {i} touches an undeclared or repeated wire")
        if code == 0x11:
            state[qs[0]] ^= ones
        elif code == 0x21:
            state[qs[1]] ^= state[qs[0]]
        elif code == 0x31:
            state[qs[2]] ^= state[qs[0]] & state[qs[1]]
            charges += 1
        else:
            c,a,b = qs
            toggle = state[c] & (state[a] ^ state[b])
            state[a] ^= toggle
            state[b] ^= toggle
            charges += 1
    return state, charges


def compare(source, child, spec):
    if spec.get("schema") != "ssr-classical-cut/1":
        raise ValueError("expected ssr-classical-cut/1 contract")
    pins = [spec.get("source_sha256"),spec.get("child_sha256")]
    if [sha(source),sha(child)] != pins:
        raise ValueError("cut contract does not match source and child hashes")
    a, b = K.read(str(source)), K.read(str(child))
    if a.num_qubits != b.num_qubits:
        raise ValueError("classical-cut compares identical physical wire layouts")
    inputs, zero = spec.get("inputs"), spec.get("zero_on_entry")
    if not isinstance(inputs,list) or len(inputs)>16 or not isinstance(zero,list):
        raise ValueError("declare up to 16 input wires and a zero_on_entry list")
    wires = inputs + zero
    if len(wires)>4096:
        raise ValueError("cut exceeds 4096 declared wires")
    for wire in wires:
        integer(wire, "wire", 0, a.num_qubits-1)
    if len(set(wires)) != len(wires):
        raise ValueError("declared wires must be distinct")
    left, old_cost = evaluate(a,spec["source_cut"],inputs,zero)
    right, new_cost = evaluate(b,spec["child_cut"],inputs,zero)
    mismatch = 0
    for wire in wires:
        mismatch |= left[wire] ^ right[wire]
    witness = None
    if mismatch:
        index = (mismatch & -mismatch).bit_length()-1
        witness = dict(input_bits=[(index >> bit) & 1 for bit in range(len(inputs))],
                       differences=[dict(wire=q,source=(left[q] >> index)&1,child=(right[q] >> index)&1)
                                    for q in wires if (left[q]^right[q]) >> index & 1])
    if [sha(source),sha(child)] != pins:
        raise ValueError("binary changed during cut replay")
    return dict(schema="ssr-classical-cut-result/1",status="different" if mismatch else "equivalent",
                contract=spec,input_assignments=1<<len(inputs),differing_assignments=mismatch.bit_count(),
                witness=witness,source_toffoli_like=old_cost,child_toffoli_like=new_cost,
                scope="All physical outputs of the declared classical windows; listed zeroes are entry assumptions.",
                task_admission="NOT_RUN")


def run(args):
    from ssr.tasks.cli import write
    result = compare(args.source,args.child,json.loads(Path(args.contract).read_text()))
    write(args.out,result)
    return result
