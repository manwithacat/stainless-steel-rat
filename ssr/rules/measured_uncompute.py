"""Replace reachable CCX product erasures with a private HMR and a phase repair."""
from functools import partial
from pathlib import Path

from ssr.components.common import K, sha
from ssr.components.materialize import materialize
from ssr.core.gf2 import coordinate_basis, decode_coordinates
from ssr.rules.product_value import ONE, census
from ssr.tasks.cli import write


def possibly_dirty(k, sites):
    """Find bits potentially nonzero on entry to at least one selected CCX.

    A definite zero store ends a risky interval. The number of selected sites
    seen at its two ends tells whether it intersected any edit, in one pass.
    """
    opened, excluded = {}, set()
    seen = depth = index = 0
    destinations = k.stream("b0")
    for pos, raw in enumerate(k.op_types):
        op = int(raw)
        if pos in sites:
            seen += 1
        if op == K.PUSH_CONDITION:
            depth += 1
        elif op == K.POP_CONDITION:
            depth -= 1
            if depth < 0:
                raise ValueError("unbalanced condition stack")
        elif op & 0x40:
            bit = int(destinations[index])
            index += 1
            if op == 0x40 and depth == 0:
                if opened.pop(bit, seen) != seen:
                    excluded.add(bit)
            elif (op & 127) != 0x40:
                # An invert, store-one or measurement may leave a one.
                opened.setdefault(bit, seen)
    if depth:
        raise ValueError("unclosed condition stack")
    return excluded | {bit for bit, start in opened.items() if start != seen}


def scratch_record(k, sites=()):
    """Prefer an untouched unnamed slot, then one known zero at every edit."""
    named = {i for _, items in k.registers for is_qubit, i, _ in items if not is_qubit}
    occupied = set(named)
    for stream in ("b0", "bc"):
        occupied.update(map(int, k.stream(stream)))
    if any(i >= k.num_bits for i in occupied):
        raise ValueError("record outside declared source width")
    record = 0
    while record in occupied:
        record += 1
    result = dict(bit=record, source_bits=k.num_bits, unused_unnamed=k.num_bits-len(occupied),
                  appended=record == k.num_bits)
    if sites and result["appended"] and len(named) < k.num_bits:
        excluded = named | possibly_dirty(k, set(sites))
        candidate = 0
        while candidate in excluded:
            candidate += 1
        if candidate < k.num_bits:
            result.update(bit=candidate, appended=False, known_zero_at_sites=True)
    return result


def find_residual(values, target, product, *, mode, max_toggles):
    residual = values[target] ^ product
    for i, value in enumerate(values):
        if i != target and value == residual:
            witness = i if mode == "resident-residual" else dict(wires=[i], inverted=False)
            return "residual", witness
    if mode == "resident-residual":
        return "unmatched", None
    # Columns use the existing Rat coordinate solver. Compress the active
    # atom IDs so a late-circuit ID does not allocate a circuit-sized integer.
    columns = [v if i != target else frozenset() for i, v in enumerate(values)] + [ONE]
    atoms = set().union(*columns)
    if not residual <= atoms:
        return "unmatched", None
    indices = {atom: i for i, atom in enumerate(sorted(atoms))}

    def pack(value):
        return sum(1 << indices[atom] for atom in value)

    basis = coordinate_basis(map(pack, columns))
    mask = decode_coordinates(basis, pack(residual))
    if mask is None:
        return "unmatched", None
    if mask.bit_count() > max_toggles:
        return "over_budget", None
    return "residual", dict(wires=[i for i in range(len(values)) if (mask >> i) & 1],
                            inverted=bool(mask >> len(values)))


def build(source, directory, limit, expected_sha256, mode="pure", census_only=False, max_toggles=4):
    if not 1 <= limit <= 512:
        raise ValueError("choose 1..512 erasures")
    source, directory = Path(source), Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    if not 1 <= max_toggles <= 16:
        raise ValueError("choose 1..16 residual toggles per side")
    if mode not in ("pure", "resident-residual", "affine-residual"):
        raise ValueError("unknown measured-uncompute mode")
    kind = "erase" if mode == "pure" else "residual"
    finder = None if mode == "pure" else partial(find_residual, mode=mode, max_toggles=max_toggles)
    report = census(source, limit, residual_finder=finder)
    if expected_sha256 != report["source_sha256"]:
        raise ValueError("source SHA mismatch")
    events = report["events"][kind]
    scratch = scratch_record(K.read(str(source)), [event["op"] for event in events])
    result = dict(schema="ssr-measured-uncompute/1", status="scoped_miss", source_sha256=expected_sha256,
                  mode=mode, eligible_sites=report["counts"].get(kind, 0), sites=events, scratch=scratch)
    if mode == "affine-residual":
        result.update(max_toggles=max_toggles, over_budget=report["counts"].get("over_budget", 0))
    if events and census_only:
        result["status"] = "eligible"
    elif events:
        record = scratch["bit"]
        lines = []
        for event in events:
            a, b, t = event["qubits"]
            body = f"HMR q{t} b{record}; CZ q{a} q{b} if b{record}; BIT_STORE0 b{record}"
            if mode == "resident-residual":
                toggle = f"CX q{event['witness']} q{t}"
                body = f"{toggle}; {body}; {toggle}"
            elif mode == "affine-residual":
                witness = event["witness"]
                toggles = [f"CX q{w} q{t}" for w in witness["wires"]]
                if witness["inverted"]:
                    toggles.append(f"X q{t}")
                body = "; ".join([*toggles, body, *toggles])
            lines.append(f"replace {event['op']} => {body}")
        script = "\n".join(lines) + "\n"
        (directory / "edit.qed").write_text(script)
        result["materialization"] = materialize(source, script, directory / "child.kmb", append_record=scratch["appended"])
        result["status"] = "constructed"
    if sha(source) != expected_sha256:
        raise ValueError("source changed during construction")
    write(directory / "decision.json", result)
    return result
