"""Decode the XOR load and every measurement-dependent sign on a promised address prefix."""
from dataclasses import dataclass

import numpy as np

from ssr.components.common import K


@dataclass
class Load:
    registers: list
    width: int
    columns: list
    toffolis: int
    measurements: int


def read_layout(path, rows):
    k = K.read(str(path))
    if not 1 <= k.num_qubits <= 128 or len(k.op_types) > 2_000_000:
        raise ValueError("unsupported loader size")
    ops = k.op_types
    fields = {"q": (ops & 0x30) == 0x10, "qq": (ops & 0x30) == 0x20,
              "qqq": (ops & 0x30) == 0x30, "b": ops & 0x40, "c": ops & 0x80,
              "info_tags": ops == K.INFO_TAG, "angle": (ops & 0x7f) == K.Z_POW}
    if any(np.count_nonzero(present) != k.counts[name] for name, present in fields.items()):
        raise ValueError("operand stream sizes disagree with loader instructions")
    regs = [(name, [q for is_q, q, _ in items if is_q]) for name, items in k.registers]
    names = [name for name, _ in regs]
    expected = {"selection"} | {f"word_{i}" for i in range(len(names) - 1)}
    if len(names) < 2 or set(names) != expected:
        raise ValueError("expected selection and consecutively numbered word registers")
    for (_, items), (_, wires) in zip(k.registers, regs):
        if not wires or len(wires) != len(items):
            raise ValueError("registers must contain only qubits")
    named = [q for _, wires in regs for q in wires]
    if len(set(named)) != len(named) or max(named) >= k.num_qubits:
        raise ValueError("invalid or overlapping register wires")
    by_name = dict(regs)
    sel = by_name["selection"]
    if not 1 <= rows <= min(4096, 1 << len(sel)):
        raise ValueError("promised row count exceeds the address space or 4096-row bound")
    words = [q for i in range(len(regs)-1) for q in by_name[f"word_{i}"]]
    return k, regs, sel, words


def decode(path, rows):
    k, regs, sel, words = read_layout(path, rows)
    dirty = set(words)
    word_terms = [0] * k.num_qubits
    for i, q in enumerate(words):
        word_terms[q] = 1 << i
    incoming_terms = word_terms.copy()
    values = [0] * k.num_qubits
    for bit, q in enumerate(sel):
        values[q] = sum(1 << a for a in range(rows) if (a >> bit) & 1)
    initial = values.copy()
    ones = (1 << rows) - 1
    dec = K.Decoder(k)
    guard = None
    residual = {}
    ccx = measurements = 0
    for i, op in enumerate(k.op_types.tolist()):
        qs = dec.qubits(i)
        if len(set(qs)) != len(qs) or any(q >= k.num_qubits for q in qs):
            raise ValueError(f"invalid qubit operand at {i}")
        if op == K.INFO_TAG:
            continue
        if op & 0x80:
            bit = int(dec.s["bc"][dec.cc[i]])
            if guard is not None or bit not in residual:
                raise ValueError(f"uninitialised or nested condition at {i}")
        if op == K.PUSH_CONDITION:
            guard = bit
        elif op == K.POP_CONDITION:
            if guard is None:
                raise ValueError(f"unexpected condition pop at {i}")
            guard = None
        elif op in (0x20, 0xa0):
            record = bit if op == 0xa0 else guard
            if record is None or any(q in dirty for q in qs):
                raise ValueError(f"unsupported phase at {i}")
            residual[record] ^= values[qs[0]] & values[qs[1]]
        elif guard is not None:
            raise ValueError(f"unsupported guarded write at {i}")
        elif op in (0x11, 0x21, 0x31):
            if op == 0x21 and qs[0] in dirty and qs[1] in dirty:
                word_terms[qs[1]] ^= word_terms[qs[0]]
            elif any(q in dirty for q in qs[:-1]):
                raise ValueError(f"loader reads a dirty word at {i}")
            toggle = ones
            for q in qs[:-1]:
                toggle &= values[q]
            values[qs[-1]] ^= toggle
            ccx += op == 0x31
        elif op == K.SWAP:
            a, b = qs
            if a in dirty or b in dirty:
                raise ValueError(f"unsupported word swap at {i}")
            values[a], values[b] = values[b], values[a]
        elif op == K.HMR:
            record = int(dec.s["b0"][dec.cb[i]])
            if record >= k.num_bits or qs[0] in dirty or residual.get(record, 0):
                raise ValueError(f"invalid measurement or unrepaired phase at {i}")
            residual[record] = values[qs[0]]
            values[qs[0]] = 0
            measurements += 1
        else:
            raise ValueError(f"unsupported loader instruction {op:#x} at {i}")
    if guard is not None or any(residual.values()):
        raise ValueError("unbalanced guard or unrepaired measurement phase")
    if word_terms != incoming_terms:
        raise ValueError("loader changes an arbitrary incoming output word")
    if any(v != initial[q] for q, v in enumerate(values) if q not in dirty):
        raise ValueError("selection or scratch was not restored")
    return Load(regs, k.num_qubits, [values[q] for q in words], ccx, measurements)


def check_child(parent, child, rows):
    actual = decode(child, rows)
    if actual.registers != parent.registers or actual.columns != parent.columns:
        raise ValueError("loader interface or XOR table differs")
    return actual
