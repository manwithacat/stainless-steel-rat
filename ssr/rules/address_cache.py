"""Pair equal address predicates across disjoint unguarded CCXs."""

from bisect import bisect_right

from ssr.rules.product_value import census
from ssr.components.common import K, E, sha


def address_products(k):
    """Yield unguarded CCXs with entry truth tables. None denotes an unknown basis value."""
    named = {i for _, items in k.registers for isq, i, _ in items if isq}
    matches = [items for name, items in k.registers if name == "selection"]
    if len(matches) != 1:
        raise ValueError("one named selection register is required")
    selection = matches[0]
    if (not 1 <= len(selection) <= 12 or any(not q for q, _, _ in selection)
            or len({w for _, w, _ in selection}) != len(selection)):
        raise ValueError("expected a selection register of 1..12 qubits")
    size = 1 << len(selection)
    mask = (1 << size) - 1
    values = [None if i in named else 0 for i in range(k.num_qubits)]
    for bit, (_, wire, _) in enumerate(selection):
        values[wire] = sum(1 << row for row in range(size) if row >> bit & 1)
    depth = 0
    decoder = K.Decoder(k)
    for pos, raw in enumerate(k.op_types):
        code = int(raw)
        if code == K.PUSH_CONDITION:
            depth += 1
            continue
        if code == K.POP_CONDITION:
            depth -= 1
            if depth < 0:
                raise ValueError("unbalanced condition")
            continue
        op = code & 127
        if op not in K.NAMES:
            raise ValueError("unknown operation")
        if op not in (0x11, K.R, K.HMR, 0x21, 0x22, 0x31, 0x32):
            continue
        qs = decoder.qubits(pos)
        if len(qs) != len(set(qs)):
            raise ValueError(f"aliased gate at {pos}")
        t = qs[-1]
        if depth or code & 128 or op == 0x32:
            for w in qs[-2:] if op in (0x22, 0x32) else [t]:
                values[w] = None
        elif op in (K.R, K.HMR):
            values[t] = 0
        elif op == 0x22:
            a, b = qs
            values[a], values[b] = values[b], values[a]
        else:
            controls = [values[w] for w in qs[:-1]]
            p = mask
            for c in controls:
                if c is None:
                    p = None
                    break
                p &= c
            if op == 0x31:
                yield pos, qs, values, p, mask
            values[t] = None if p is None or values[t] is None else p ^ values[t]
    if depth:
        raise ValueError("unclosed condition")


def find_pairs(k, limit):
    seen = {}
    pairs = []
    for pos, qs, values, p, mask in address_products(k):
        if values[qs[-1]] != 0 or p in (0, None, mask):
            continue
        if p in seen:
            pairs.append((seen[p], pos))
            if len(pairs) == limit:
                break
            seen.clear()
        else:
            seen[p] = pos
    return pairs


def borrowed_pairs(source, k, limit):
    """Find idle anonymous qubits using ordered references, including phase reads."""
    dec = K.Decoder(k)
    references = [[] for _ in range(k.num_qubits)]
    for i in range(len(k.op_types)):
        for wire in dec.qubits(i):
            references[wire].append(i)
    named = {i for _, items in k.registers for isq, i, _ in items if isq}
    available = [w for w in range(k.num_qubits) if w not in named]
    starts, pairs, loans = {}, [], []

    def consider(pos, product, values):
        if len(pairs) == limit:
            return
        start = starts.get(product)
        if start is not None:
            for w in available:
                if values[w]:
                    continue
                refs = references[w]
                j = bisect_right(refs, pos)
                if j == 0 or refs[j - 1] < start:
                    pairs.append((start, pos))
                    loans.append(w)
                    starts.clear()
                    return
        starts[product] = pos

    census(source, 1, on_clean_product=consider)
    return pairs, loans


def build(source, out, limit, cap, census_only=False, borrow=False):
    if not 1 <= limit <= 128:
        raise ValueError("pair limit must be in 1..128")
    out.mkdir(parents=True, exist_ok=False)
    k = K.read(str(source))
    if len(k.op_types) > 2_000_000:
        raise ValueError("address-cache supports at most two million operations")
    record = dict(
        schema="ssr-address-cache/1",
        source_sha256=sha(source),
        source_qubits=k.num_qubits,
    )
    if cap < 1:
        raise ValueError("qubit-cap must be positive")
    width = k.num_qubits + int(not borrow)
    if width > cap:
        return dict(record, status="width_cap")
    if borrow:
        pairs, loans = borrowed_pairs(source, k, limit)
        record["loans"] = loans
    else:
        pairs = find_pairs(k, limit)
        loans = [k.num_qubits] * len(pairs)
    if not pairs:
        return dict(record, status="scoped_miss")
    record.update(pairs=pairs, static_ccx_removed=len(pairs), child_qubits=width)
    if census_only:
        return dict(record, status="eligible")
    lines = []
    dec = K.Decoder(k)
    for (start, end), cache in zip(pairs, loans, strict=True):
        a, b, t = dec.qubits(start)
        lines.append(f"replace {start} => CCX q{a} q{b} q{t}; CX q{t} q{cache}")
        u = dec.qubits(end)[-1]
        lines.append(f"replace {end} => CX q{cache} q{u}; CX q{u} q{cache}")
    script = "\n".join(lines) + "\n"
    (out / "edit.qed").write_text(script)
    child = out / "child.kmb"
    m = E.edit_file(str(source), script, str(child), str(out / "map.json"))
    return dict(record, status="constructed", hunks=m["hunks"], child_sha256=sha(child))
