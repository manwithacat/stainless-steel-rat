"""Retire a known word by measuring its bits and repairing their branch signs."""

from collections import defaultdict
from hashlib import sha256
import heapq
from itertools import combinations
import json
from pathlib import Path

from ssr.components.common import E, K, sha
from ssr.proofs.literature import check_companion
from ssr.proofs.window import Gate, decoded_window


def gate(code, *wires, record=None):
    return Gate(code, wires, record)


def express(target, signals, ones):
    """Represent a column by surviving signal columns and their pairwise products."""
    terms = [(i,) for i in range(len(signals))]
    terms.extend(combinations(range(len(signals)), 2))
    terms.append(())
    basis = {}
    for index, term in enumerate(terms):
        value = signals[term[0]] & signals[term[-1]] if term else ones
        witness = 1 << index
        while value:
            lead = value.bit_length() - 1
            if lead not in basis:
                basis[lead] = value, witness
                break
            row, combo = basis[lead]
            value ^= row
            witness ^= combo
    witness = 0
    while target:
        pivot = basis.get(target.bit_length() - 1)
        if pivot is None:
            return None
        target ^= pivot[0]
        witness ^= pivot[1]
    return tuple(term for j, term in enumerate(terms) if witness >> j & 1)


def erase_order(address, live, saved=(), *, allow_ccz=False):
    if not live:
        return []
    for idx, (wire, target) in enumerate(live):
        rest = live[:idx] + live[idx + 1 :]
        ports = [*range(len(address)), *(w for w, _ in saved), *(w for w, _ in rest)]
        signals = address + tuple(v for _, v in saved) + tuple(v for _, v in rest)
        ones = (1 << (1 << len(address))) - 1
        terms = express(target, signals, ones)
        used_ccz = False
        if terms is None and allow_ccz:
            for a, b, c in combinations(range(len(signals)), 3):
                residual = target ^ (signals[a] & signals[b] & signals[c])
                quadratic = express(residual, signals, ones)
                if quadratic is not None:
                    terms = (*quadratic, (a, b, c))
                    used_ccz = True
                    break
        if terms is None:
            continue
        tail = erase_order(address, rest, saved, allow_ccz=allow_ccz and not used_ccz)
        if tail is not None:
            return [
                gate(K.HMR, wire, record=0),
                gate(K.PUSH_CONDITION, record=0),
                *(
                    gate((0x00, 0x10, 0x20, 0x30)[len(term)], *(ports[i] for i in term))
                    for term in terms
                ),
                gate(K.POP_CONDITION),
                *tail,
            ]
    return None


def plan(address, start, saved, limit, *, allow_ccz=False):
    offset = len(address)
    queue = [(0, 0, (), start)]
    seen = set()
    counts = {}
    cubic = None
    while queue:
        ccx, depth, prefix, values = heapq.heappop(queue)
        if ccx and cubic is not None:
            break
        if values in seen:
            continue
        seen.add(values)
        counts[ccx] = counts.get(ccx, 0) + 1
        suffix = erase_order(address, list(enumerate(values, offset)), saved)
        if suffix is None and allow_ccz and not prefix:
            cubic = erase_order(address, list(enumerate(values, offset)), saved, allow_ccz=True)
        if suffix is not None:
            ops = [
                gate(0x21 if len(row) == 2 else 0x31, *(offset + i for i in row))
                for row in prefix
            ]
            return ops + suffix, dict(prefix=prefix, ccx=ccx, states=counts)
        for t in range(len(values)):
            # Cyclic order keeps the transition enumeration deterministic.
            controls = [(t + j) % len(values) for j in range(1, len(values))]
            terms = [(i,) for i in controls] + list(combinations(controls, 2))
            for group in terms:
                mask = values[group[0]] & values[group[-1]]
                term = group + (t,)
                ncc = ccx + int(len(group) == 2)
                if ncc > limit:
                    continue
                after = list(values)
                after[t] ^= mask
                if tuple(after) not in seen:
                    heapq.heappush(
                        queue, (ncc, depth + 1, prefix + (term,), tuple(after))
                    )
    if cubic is not None:
        return cubic, dict(prefix=(), ccx=0, states=counts)
    return None, dict(states=counts)


def contract(spec):
    if not isinstance(spec, dict) or set(spec) - {"values", "word_bits", "retained"}:
        raise ValueError(
            "expected a word table with values, word_bits and optional retained tables"
        )
    values = spec.get("values")
    width = spec.get("word_bits")
    if type(width) is not int or not 1 <= width <= 3:
        raise ValueError("word_bits must be between one and three")
    if not isinstance(values, list) or len(values) not in (2, 4, 8, 16, 32, 64):
        raise ValueError("values must cover exactly 2, 4, 8, 16, 32 or 64 addresses")
    rows = len(values)
    n = (rows - 1).bit_length()

    def planes(table, size):
        if (
            not isinstance(table, list)
            or len(table) != rows
            or any(type(v) is not int or not 0 <= v < 1 << size for v in table)
        ):
            raise ValueError("invalid row count or value for declared width")
        return tuple(
            sum(((v >> j) & 1) << i for i, v in enumerate(table)) for j in range(size)
        )

    address = planes(list(range(rows)), n)
    initial = planes(values, width)
    retained = spec.get("retained", [])
    if not isinstance(retained, list) or len(retained) > 3:
        raise ValueError("expected at most three retained one-bit tables")
    saved = tuple((n + width + i, planes(t, 1)[0]) for i, t in enumerate(retained))
    return address, initial, saved


def emit(path, program, n, w, r):
    streams = defaultdict(list)
    for g in program:
        names = {0: (), 1: ("q0",), 2: ("qq0", "qq1"), 3: ("qqq0", "qqq1", "qqq2")}[
            len(g.qs)
        ]
        for key, q in zip(names, g.qs):
            streams[key].append(q)
        if g.bit is not None:
            streams["bc" if g.code & 128 else "b0"].append(g.bit)
    regs = [("address", range(n)), ("word", range(n, n + w))]
    if r:
        regs.append(("retained", range(n + w, n + w + r)))
    K.write_kmb(
        str(path),
        [g.code for g in program],
        streams,
        registers=[(name, [(True, q) for q in qs]) for name, qs in regs],
        num_qubits=n + w + r,
        num_bits=1,
    )


def certificate(binary, path, address, initial, saved):
    """Generate an exact BitVec proof from the decoded file, one lane per address."""
    k = K.read(str(binary))
    n, w = len(address), len(initial)
    values = [*address, *initial, *(v for _, v in saved)]
    rows = 1 << n
    expected = [*address, *([0] * w), *(v for _, v in saved)]
    ports = [("address", list(range(n))), ("word", list(range(n, n + w)))]
    if saved:
        ports.append(("retained", [i for i, _ in saved]))
    actual_ports = [
        (name, [q if isq else -1 for isq, q, _ in items]) for name, items in k.registers
    ]
    if k.num_qubits != len(values) or k.num_bits != 1 or actual_ports != ports:
        raise ValueError("unexpected template interface")
    q = [f"({v} : BitVec {rows})" for v in values]
    phase = None
    guard = False
    conditions = []
    measured = []
    cleared = False
    lines = ["namespace Rat.SmallWord", "def correct : Prop :="]
    for i, g in enumerate(decoded_window(E.Source(k), 0, len(k.op_types))):
        code, qs = g.code, g.qs
        if (
            any(j >= len(q) for j in qs)
            or len(set(qs)) != len(qs)
            or g.bit not in (None, 0)
            or cleared
        ):
            raise ValueError("invalid operands or early record clear")
        name = f"s{i}"
        if code in (0x21, 0x31) and phase is None:
            product = " &&& ".join(q[j] for j in qs[:-1])
            lines.append(f"  let {name} := {q[qs[-1]]} ^^^ ({product})")
            q[qs[-1]] = name
        elif code == K.HMR and phase is None and qs[0] in range(n, n + w):
            phase = q[qs[0]]
            q[qs[0]] = f"(0 : BitVec {rows})"
            measured.append(qs[0])
        elif code == K.PUSH_CONDITION and not guard and phase is not None:
            guard = True
        elif code in (0, 0x10, 0x20, 0x30) and guard:
            prod = (
                " &&& ".join(q[j] for j in qs) or f"({(1 << rows) - 1} : BitVec {rows})"
            )
            lines.append(f"  let {name} := {phase} ^^^ ({prod})")
            phase = name
        elif code == K.POP_CONDITION and guard:
            conditions.append(f"{phase} = 0")
            phase, guard = None, False
        elif code == 0x40 and phase is None:
            cleared = True
        else:
            raise ValueError(f"unsupported measurement sequence at {i}")
    if not cleared or sorted(measured) != list(range(n, n + w)):
        raise ValueError("incomplete word or record cleanup")
    conditions.extend(f"{value} = {want}" for value, want in zip(q, expected))
    lines += [
        "  " + " ∧ ".join(conditions),
        "theorem checked : correct := by unfold correct; decide",
        "end Rat.SmallWord",
    ]
    path.write_text("\n".join(lines) + "\n")
    return check_companion(path, "Rat.SmallWord.checked")


def run(args):
    from ssr.tasks.cli import write

    source = Path(args.table)
    raw = source.read_bytes()
    address, initial, saved = contract(json.loads(raw))
    limit = args.max_ccx
    if type(limit) is not int or not 0 <= limit <= 3:
        raise ValueError("max-ccx must be between zero and three")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    allow_ccz = getattr(args, "allow_ccz_repair", False)
    program, details = plan(address, initial, saved, limit, allow_ccz=allow_ccz)
    report = dict(
        table_sha256=sha256(raw).hexdigest(),
        rows=1 << len(address),
        search=details,
        max_ccx=limit,
        task_admission="NOT_RUN",
        scope="CX/CCX on the word followed by sequential quadratic sign repairs. At entry each word and retained bit must equal its supplied address table. Use a private classical record.",
    )
    if allow_ccz:
        report["scope"] += " Before prefix synthesis, also try one measurement-conditional CCZ across the whole word."
        report["conditional_ccz"] = sum(g.code == 0x30 for g in program) if program is not None else None
    if program is None:
        report["status"] = "no_plan_within_bound"
    else:
        path = out / "erase.kmb"
        emit(
            path,
            program + [gate(0x40, record=0)],
            len(address),
            len(initial),
            len(saved),
        )
        proof = certificate(path, out / "Erase.lean", address, initial, saved)
        report.update(status="checked", binary_sha256=sha(path), lean=proof)
    write(out / "decision.json", report)
    return report
