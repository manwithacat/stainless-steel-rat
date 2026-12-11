"""Find phase-free XOR implementations of CCX toggles over the full address register."""
from collections import Counter

from ssr.components.common import K, sha
from ssr.core.gf2 import coordinate_basis, decode_coordinates
from ssr.rules.address_cache import address_products


def expression(values, target, product, mask):
    # Index the all-ones column as an X. Prefer a short literal expression
    # even when elimination in wire order returns a much longer witness.
    constant = len(values)
    if product == 0:
        return []
    columns = {mask: constant}
    for wire, value in enumerate(values):
        if wire != target and value is not None and value != 0:
            columns.setdefault(value, wire)
    if product in columns:
        return [columns[product]]
    for value, wire in columns.items():
        other = columns.get(value ^ product)
        if other is not None:
            return [wire, other]
    coords = decode_coordinates(coordinate_basis(columns), product)
    if coords is None:
        return None
    return [wire for i, wire in enumerate(columns.values()) if coords >> i & 1]


def census(path, limit):
    digest = sha(path)
    k = K.read(str(path))
    if len(k.op_types) > 2_000_000:
        raise ValueError("address-affine supports at most two million operations")
    counts = Counter()
    events = []
    for pos, qs, values, product, mask in address_products(k):
        if product is None:
            counts["unknown_controls"] += 1
            continue
        wires = expression(values, qs[-1], product, mask)
        if wires is None:
            counts["outside_span"] += 1
        elif len(wires) > 4:
            counts["over_budget"] += 1
        else:
            counts["address-affine"] += 1
            if len(events) < limit:
                witness = dict(wires=[w for w in wires if w != k.num_qubits], inverted=k.num_qubits in wires)
                events.append(dict(op=pos, qubits=list(qs), witness=["affine", witness]))
    if sha(path) != digest:
        raise ValueError("source changed during address census")
    return dict(source_sha256=digest, source=str(path), operations=len(k.op_types), counts=dict(counts),
                events={"address-affine": events})
