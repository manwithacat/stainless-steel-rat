"""Verify both address predicates, the two clean targets and every changed operation."""

from pathlib import Path
import subprocess

from ssr.components.common import K, sha
from . import check_product_value as dataflow
from .toolchain import LEAN


def check(source, child, record, out):
    if (
        record["status"] != "constructed"
        or sha(source) != record["source_sha256"]
        or sha(child) != record["child_sha256"]
    ):
        raise ValueError("expected a construction bound to both circuits")
    pairs, hunks = record["pairs"], record["hunks"]
    if (
        not isinstance(pairs, list)
        or not 1 <= len(pairs) <= 128
        or any(
            not isinstance(p, list) or len(p) != 2 or any(type(i) is not int for i in p)
            for p in pairs
        )
    ):
        raise ValueError("invalid cache intervals")
    old, new = K.read(str(source)), K.read(str(child))
    if len(old.op_types) > 2_000_000 or any(
        i < 0 or i >= len(old.op_types) for p in pairs for i in p
    ):
        raise ValueError("cache proof exceeds source bounds")
    borrowed = "loans" in record
    loans = record.get("loans", [old.num_qubits] * len(pairs))
    if not isinstance(loans, list) or len(loans) != len(pairs):
        raise ValueError("each interval requires a cache wire")
    if borrowed:
        named = {i for _, items in old.registers for isq, i, _ in items if isq}
        if any(
            type(w) is not int or not 0 <= w < old.num_qubits or w in named
            for w in loans
        ):
            raise ValueError("each loan must be an unnamed source wire")
    if (
        new.num_qubits != old.num_qubits + int(not borrowed)
        or old.num_bits != new.num_bits
        or old.registers != new.registers
    ):
        raise ValueError("changed original register or workspace declaration")
    positions = [pos for pair in pairs for pos in pair]
    if not pairs or positions != sorted(set(positions)):
        raise ValueError("cache intervals must be disjoint and nonempty")
    dec = K.Decoder(old)
    if borrowed:
        for (a, b), wire in zip(pairs, loans, strict=True):
            if any(wire in dec.qubits(i) for i in range(a, b + 1)):
                raise ValueError("source accesses the loan during its interval")
    sites = {p: {"qubits": dec.qubits(p)} for p in positions}
    changes = dataflow.decoded_edits(old, new, child, sites, hunks, 2)
    bad = []
    count = 0
    for pos, g, wires, (a, b, t) in dataflow.queries(old, sites):
        product = g.node("and", wires[a], wires[b])
        bad.append(wires[t])
        cache = loans[count // 2]
        if count % 2 == 0:
            if borrowed:
                bad.append(wires[cache])
            saved = product
            expected = [(0x31, [a, b, t]), (0x21, [t, cache])]
        else:
            bad.append(g.node("xor", saved, product))
            expected = [(0x21, [cache, t]), (0x21, [t, cache])]
        rows = changes[pos]
        if any(
            r["bc"] is not None or r["b0"] is not None or r["condition_depth"]
            for r in rows
        ):
            raise ValueError("unexpected guard or record")
        if [(r["code"], r["q"]) for r in rows] != expected:
            raise ValueError("cache gate mismatch")
        count += 1
    if count != len(sites):
        raise ValueError("missing plain source CCX")
    theorem = Path(__file__).with_name("ProductCache.lean")
    with (out / "branch.log").open("x") as f:
        subprocess.run(
            [*LEAN, "-DwarningAsError=true", theorem],
            stdout=f,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=60,
        )
    return dict(
        backend="address-cache",
        sites=[stop for _, stop in pairs],
        pairs=pairs,
        cache_wires=loans,
        scope="Both targets initially zero at their respective CCXs and the products agree. The cache starts zero and is restored after each interval. Borrowed wires are untouched by the source throughout their interval.",
        theorem_sha256=sha(theorem),
        translator_sha256=sha(dataflow.__file__),
        wrapper_sha256=sha(__file__),
        **dataflow.check_mismatches(g, bad, out),
    )
