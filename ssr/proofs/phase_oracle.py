"""Exhaustive comparison of reversible, measurement-free binary phase oracles."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ssr.components.common import K, sha

HALF_TURN = 1 << 127
CLASSICAL = {0x11, 0x21, K.SWAP, 0x31, 0x32}
DIAGONAL = {0x00, 0x10, K.Z_POW, 0x20, 0x30}


@dataclass
class Oracle:
    digest: str
    width: int
    registers: list
    inputs: list
    ops: list


def read(path):
    digest = sha(path)
    k = K.read(path)
    if k.num_bits or k.num_qubits > 4096 or len(k.op_types) > 200_000:
        raise ValueError(
            "phase-oracle supports at most 4096 qubits, zero classical bits and 200000 gates"
        )
    registers = []
    inputs = []
    for name, entries in k.registers:
        wires = [q for is_q, q, _ in entries if is_q and 0 <= q < k.num_qubits]
        if len(wires) != len(entries):
            raise ValueError("expected quantum registers within the circuit width")
        registers.append((name, wires))
        inputs.extend(wires)
    if len(inputs) > 22 or len(set(inputs)) != len(inputs):
        raise ValueError("expected at most 22 distinct public input qubits")
    if len({name for name, _ in registers}) != len(registers):
        raise ValueError("public register names must be unique")
    codes = k.op_types
    if any(int(code) not in CLASSICAL | DIAGONAL for code in np.unique(codes)):
        raise ValueError("unsupported opcode in measurement-free phase oracle")
    for width, key in ((0x10, "q"), (0x20, "qq"), (0x30, "qqq")):
        if np.count_nonzero((codes & 0x30) == width) != k.counts[key]:
            raise ValueError("qubit stream length differs from opcode arity")
    if k.counts["angle"] != np.count_nonzero(codes == K.Z_POW) or any(
        k.counts[key] for key in ("b", "c", "info_tags", "info_tag_chars")
    ):
        raise ValueError("operand stream lengths differ from supported gate semantics")
    decoder = K.Decoder(k)
    angles = iter(k.stream("angles"))
    ops = []
    for i, op in enumerate(codes):
        code = int(op)
        wires = tuple(decoder.qubits(i))
        if len(set(wires)) != len(wires) or any(q >= k.num_qubits for q in wires):
            raise ValueError(f"invalid quantum operands at op {i}")
        angle = int.from_bytes(next(angles), "little") if code == K.Z_POW else HALF_TURN
        ops.append((code, wires, angle))
    return Oracle(digest, k.num_qubits, registers, inputs, ops)


def add_phase(planes, angle, selected):
    """Bit-sliced addition modulo a full turn, only on selected input rows."""
    if not angle or not selected:
        return
    bit = (angle & -angle).bit_length() - 1
    remaining = angle >> bit
    carry = 0
    while bit < 128 and (remaining or carry):
        old = planes[bit]
        addend = selected if remaining & 1 else 0
        toggle = old ^ addend
        planes[bit] = toggle ^ carry
        carry = (old & addend) | (carry & toggle)
        remaining >>= 1
        bit += 1


def evaluate(oracle, inputs, ones):
    state = [0] * oracle.width
    for q, value in zip(oracle.inputs, inputs, strict=True):
        state[q] = value
    phase = [0] * 128
    for code, ws, angle in oracle.ops:
        if code == 0x11:
            state[ws[0]] ^= ones
        elif code == 0x21:
            a, b = ws
            state[b] ^= state[a]
        elif code == K.SWAP:
            a, b = ws
            state[a], state[b] = state[b], state[a]
        elif code == 0x31:
            a, b, c = ws
            state[c] ^= state[a] & state[b]
        elif code == 0x32:
            c, a, b = ws
            toggle = state[c] & (state[a] ^ state[b])
            state[a] ^= toggle
            state[b] ^= toggle
        else:
            selected = ones
            for q in ws:
                selected &= state[q]
            add_phase(phase, angle, selected)
    # XOR off the expected public outputs. Any remaining 1 is a restoration error.
    for q, value in zip(oracle.inputs, inputs, strict=True):
        state[q] ^= value
    dirty = 0
    for value in state:
        dirty |= value
    return phase, state, dirty


def phase_hex(planes, row):
    value = sum(((plane >> row) & 1) << i for i, plane in enumerate(planes))
    return f"{value:032x}"


def compare(source, child):
    a, b = read(source), read(child)
    if [(n, len(w)) for n, w in a.registers] != [(n, len(w)) for n, w in b.registers]:
        raise ValueError("public register names, sizes or order differ")
    width = len(a.inputs)
    total = 1 << width
    # Keep the encoded state of both oracles and the two phase accumulators bounded.
    chunk = min(total, 1 << 18, (32 << 20) * 8 // (a.width + b.width + 256))
    phase_count = dirty_a = dirty_b = failing = 0
    witness = None
    for start in range(0, total, chunk):
        rows = np.arange(start, min(start + chunk, total), dtype=np.uint32)
        ones = (1 << len(rows)) - 1
        inputs = [
            int.from_bytes(np.packbits((rows >> bit) & 1, bitorder="little").tobytes(), "little")
            for bit in range(width)
        ]
        pa, sa, da = evaluate(a, inputs, ones)
        pb, sb, db = evaluate(b, inputs, ones)
        delta = 0
        for left, right in zip(pa, pb, strict=True):
            delta |= left ^ right
        phase_count += delta.bit_count()
        dirty_a += da.bit_count()
        dirty_b += db.bit_count()
        bad = delta | da | db
        failing += bad.bit_count()
        if bad and witness is None:
            row = (bad & -bad).bit_length() - 1
            witness = dict(
                input=start + row,
                source_phase=phase_hex(pa, row),
                child_phase=phase_hex(pb, row),
                source_unrestored=[q for q, v in enumerate(sa) if v >> row & 1],
                child_unrestored=[q for q, v in enumerate(sb) if v >> row & 1],
            )
    if sha(source) != a.digest or sha(child) != b.digest:
        raise ValueError("source or child changed during comparison")
    return dict(
        schema="ssr-phase-oracle/1",
        status="failed" if failing else "equivalent",
        input_assignments=total,
        phase_differences=phase_count,
        source_unrestored_assignments=dirty_a,
        child_unrestored_assignments=dirty_b,
        failing_assignments=failing,
        witness=witness,
        source_sha256=a.digest,
        child_sha256=b.digest,
        source_qubits=a.width,
        child_qubits=b.width,
        source_registers=a.registers,
        child_registers=b.registers,
        task_admission="NOT_RUN",
        scope="All public inputs in register order, low bit first. Private qubits start at zero. "
        "Both oracles must restore every qubit and agree on phase modulo one turn in 2^-128 units.",
    )


def run(args):
    from ssr.tasks.cli import write

    if Path(args.out).exists():
        raise FileExistsError(args.out)
    result = compare(args.source, args.child)
    write(args.out, result)
    return result
