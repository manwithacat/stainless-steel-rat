"""Resynthesize a chemistry XOR loader over an explicitly promised address prefix."""
from collections import defaultdict
from pathlib import Path
import shutil

import numpy as np

from ssr.components.common import K, sha
from ssr.proofs import literature
from ssr.proofs.loader_table import check_child, decode


def polynomial(columns, rows):
    # Transpose bit-parallel columns into one packed integer per address.
    size = (rows + 7) // 8
    data = b"".join(col.to_bytes(size, "little") for col in columns)
    bits = np.unpackbits(np.frombuffer(data, np.uint8).reshape(len(columns), size), axis=1, bitorder="little")
    packed = np.packbits(bits[:, :rows].T, axis=1, bitorder="little")
    coeff = [int.from_bytes(row.tobytes(), "little") for row in packed]
    for i in range((rows - 1).bit_length()):
        bit = 1 << i
        for m in range(rows):
            if m & bit:
                coeff[m] ^= coeff[m ^ bit]
    needed = {m for m, value in enumerate(coeff) if value}
    for m in range(rows - 1, 0, -1):
        if m in needed:
            needed.add(m ^ (1 << (m.bit_length()-1)))
    return coeff, needed


def bounded_plan(needed, capacity):
    """Pivot at terminal products. Recompute the first AND for one extra level."""
    degree = max((m.bit_count() for m in needed), default=0)
    depth = min(max(0, degree - 2), capacity)
    parents = {m ^ (1 << (m.bit_length() - 1)) for m in needed if m}
    pivots = {m for m in needed - parents if m.bit_count() >= max(2, depth + 2)}
    loans = {m for m in needed - pivots if m.bit_count() > depth + 1}
    if loans and (depth < 2 or any(m.bit_count() != depth + 2 for m in loans)):
        raise ValueError("prefix tree needs more than one extra AND level")
    return depth, pivots, loans


def emit(path, regs, scratch, coeff, needed, pivot_masks=frozenset(), loans=frozenset(), *,
         pivot_parities=None, pivot_ancestors=None):
    by_name = dict(regs)
    sel = by_name["selection"]
    word = [q for i in range(len(regs)-1) for q in by_name[f"word_{i}"]]
    ops = []
    streams = defaultdict(list)

    def gate(op, *qs):
        ops.append(op)
        keys = {1: ("q0",), 2: ("qq0", "qq1"), 3: ("qqq0", "qqq1", "qqq2")}
        for key, q in zip(keys[len(qs)], qs):
            streams[key].append(q)
        if op == K.HMR:
            streams["b0"].append(0)
        if op == 0xa0:
            streams["bc"].append(0)

    def visit(mask, ctrl, depth):
        outputs = coeff[mask]
        while outputs:
            low = outputs & -outputs
            q = word[low.bit_length()-1]
            if ctrl is None:
                gate(0x11, q)
            else:
                gate(0x21, ctrl, q)
            outputs ^= low
        for j in range(mask.bit_length(), len(sel)):
            child = mask | (1 << j)
            if child not in needed:
                continue
            if ctrl is None:
                visit(child, sel[j], 1)
            elif child in pivot_masks:
                target_mask = coeff[child]
                targets = []
                while target_mask:
                    low = target_mask & -target_mask
                    targets.append(word[low.bit_length()-1])
                    target_mask ^= low
                pivot = targets[0]
                for q in targets[1:]:
                    gate(0x21, pivot, q)
                parity = (pivot_parities or {}).get(child, ())
                controls = [sel[bit] for bit in parity]
                for ancestor in (pivot_ancestors or {}).get(child, ()):
                    if (ancestor.bit_count() < 2 or ancestor == mask or
                            mask % (1 << ancestor.bit_length()) != ancestor):
                        raise ValueError("control must be a proper live prefix")
                    path = mask
                    while path != ancestor:
                        if path in loans:
                            raise ValueError("ancestor crosses a stack loan")
                        path ^= 1 << (path.bit_length()-1)
                    controls.append(scratch[ancestor.bit_count()-2])
                for wire in controls:
                    gate(0x21, wire, ctrl)
                gate(0x31, ctrl, sel[j], pivot)
                for wire in reversed(controls):
                    gate(0x21, wire, ctrl)
                for q in targets[1:]:
                    gate(0x21, pivot, q)
            else:
                if child in loans:
                    # The first scratch wire holds the first two selected bits' AND.
                    # Its descendants keep their values while that wire is available.
                    first = mask & -mask
                    rest = mask ^ first
                    second = rest & -rest
                    a, b = sel[first.bit_length()-1], sel[second.bit_length()-1]
                    target = scratch[0]
                    if target == ctrl:
                        raise ValueError("a conjunction cannot lend its live control")
                    gate(K.HMR, target)
                    gate(0xa0, a, b)
                else:
                    target = scratch[depth-1]
                gate(0x31, ctrl, sel[j], target)
                visit(child, target, depth + 1)
                gate(K.HMR, target)
                gate(0xa0, ctrl, sel[j])
                if child in loans:
                    gate(0x31, a, b, target)

    visit(0, None, 0)
    K.write_kmb(str(path), ops, streams,
                registers=[(name, [(True, q) for q in qs]) for name, qs in regs])


def family(loaders, npz, hashes, out, rows, census_only, output_pivot=False):
    from ssr.tasks.cli import write

    plans = []
    for p in loaders:
        parent = decode(p, rows)
        coeff, needed = polynomial(parent.columns, rows)
        charge = sum(m.bit_count() >= 2 for m in needed)
        degree = max((m.bit_count() for m in needed), default=0)
        pivots = {m for m in needed if m.bit_count() == degree} if output_pivot and degree >= 2 else set()
        depth = max(0, degree - 1 - bool(pivots))
        named = {q for _, qs in parent.registers for q in qs}
        spare = sorted(set(range(parent.width)) - named)
        width = 1 + max(named | set(spare[:depth]))
        cheaper = charge < parent.toffolis or (pivots and charge == parent.toffolis and width < parent.width)
        eligible = bool(cheaper and depth <= len(spare))
        row = dict(file=p.name, source_sha256=hashes[p.name], parent_ccx=parent.toffolis,
                   projected_ccx=charge, scratch_needed=max(0, depth), parent_width=parent.width,
                   parent_measurements=parent.measurements, eligible=eligible)
        if output_pivot:
            row.update(pivot_products=len(pivots), projected_width=width if depth <= len(spare) else None)
        plans.append((p, parent, coeff, needed, spare, pivots, row))
    report = dict(schema="ssr-prefix-anf-family/1", legal_rows=rows, npz_sha256=hashes[npz.name],
                  loaders=[plan[-1] for plan in plans], task_admission="NOT_RUN")
    if not census_only and any(row["eligible"] for row in report["loaders"]):
        proof_dir = Path(literature.__file__).parent
        claims = [
            ("AddressPolynomial.lean", "Rat.AddressPolynomial.reconstruct"),
            ("AddressPolynomial.lean", "Rat.AddressPolynomial.outside_prefix"),
            ("MeasuredUncompute.lean", "MeasuredUncompute.branch")]
        if output_pivot:
            claims.append(("SharedFanout.lean", "SharedFanout.correct"))
        report["lean_checks"] = [literature.check_companion(proof_dir / file, name) for file, name in claims]
        dest = out / "submission" / "dfthcsos"
        dest.mkdir(parents=True)
        for p, parent, coeff, needed, spare, pivots, row in plans:
            child = dest / p.name
            if row["eligible"]:
                emit(child, parent.registers, spare, coeff, needed, pivots)
                checked = check_child(parent, child, rows)
                if (checked.toffolis != row["projected_ccx"] or checked.width > parent.width
                        or output_pivot and checked.width != row["projected_width"]):
                    raise ValueError("decoded child exceeds resource projection")
                row.update(child_ccx=checked.toffolis, child_width=checked.width, child_measurements=checked.measurements)
            else:
                shutil.copyfile(p, child)
                if sha(child) != hashes[p.name]:
                    raise ValueError("copied loader differs")
            row["child_sha256"] = sha(child)
        shutil.copyfile(npz, dest / npz.name)
        if sha(dest / npz.name) != hashes[npz.name]:
            raise ValueError("copied factorization differs")
        report.update(submission="submission", task_admission="PENDING")
    if any(sha(p) != hashes[p.name] for p in [*loaders, npz]):
        raise ValueError("family changed during analysis")
    write(out / "decision.json", report)
    return report
