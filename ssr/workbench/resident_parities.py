"""Factor mixed ANF terms using resident address parities and reversible output fanout."""

from collections import defaultdict
from ssr.components.common import K


def bits(mask):
    while mask:
        bit = mask & -mask
        yield bit
        mask ^= bit


def _fold_row(row, residents):
    """Eliminate dependent resident controls onto independent surviving fanouts."""
    basis = {}
    folds = defaultdict(list)
    for mask in sorted((x for x in row if x), key=lambda x: (x in residents, x)):
        value = row[mask]
        combination = 1 << mask
        while value:
            lead = value.bit_length() - 1
            if lead not in basis:
                basis[lead] = value, combination
                break
            vector, terms = basis[lead]
            value ^= vector
            combination ^= terms
        if value == 0 and mask in residents:
            for term in bits(combination ^ (1 << mask)):
                folds[term.bit_length() - 1].append(mask)
            folds[mask] = None
    return folds


def plan(coeff, bank, first_spare, *, resident_pairs=None, resident_products=None, max_width=128, factor_tree=False, subtree_bit=0):
    rows = defaultdict(dict)
    for mask, outputs in enumerate(coeff):
        if outputs:
            rows[mask & bank][mask & ~bank] = outputs

    # Both domains are downward closed for the frozen legal prefix. Include all
    # ancestors to make the preparation charge explicit even for sparse tables.
    def closure(masks):
        result = set(masks) | {0}
        for value in list(result):
            while value:
                value ^= 1 << (value.bit_length() - 1)
                result.add(value)
        return sorted(result)

    banks = closure(rows)
    high = closure(a for row in rows.values() for a in row)
    low_products = [b for b in banks if b.bit_count() > 1]
    depth = max(0, max(a.bit_count() for a in high) - 1)
    room = max_width - first_spare - len(low_products) - depth
    available = [a for a in high if a.bit_count() == 2]
    if resident_products is not None:
        if resident_pairs is not None:
            raise ValueError("choose either explicit pairs or explicit cached products")
        cached = sorted(set(resident_products))
        if any(m not in high or m.bit_count() < 2 for m in cached):
            raise ValueError("cached product outside the streamed address domain")
        for m in cached:
            prefix = m ^ (1 << (m.bit_length() - 1))
            if prefix.bit_count() > 1 and prefix not in cached:
                raise ValueError("cached product is missing its immediate prefix")
    elif resident_pairs is None:
        if room < 0:
            return None
        cached = available[:room]
    else:
        cached = sorted(set(resident_pairs))
        if not set(cached).issubset(available):
            raise ValueError("resident pair is outside the streamed address domain")
    residents = {a for a in high if a.bit_count() == 1} | set(cached)
    levels = {0: 0}
    edges = {}
    if factor_tree:
        factors = set(cached).union(*(bits(a) for a in high))
    for a in high[1:]:
        parent = a ^ (1 << (a.bit_length() - 1))
        if factor_tree and a not in residents:
            # The other operand stays resident through this entire subtree.
            # Proper subsets precede a in numeric order.
            options = ((levels[a ^ m], a ^ m, m) for m in factors
                       if (m & a) == m and (a ^ m) in levels
                       and (not a & subtree_bit or (a ^ m) & subtree_bit))
            edge = min(options, default=None)
            if edge is None:
                return None
            depth_to_parent, parent, factor = edge
            edges[a] = (parent, factor)
            levels[a] = depth_to_parent + 1
        else:
            levels[a] = levels[parent] + int(a.bit_count() > 1 and a not in residents)
    width = first_spare + len(low_products) + max(levels.values()) + len(cached)
    if width > max_width:
        return None
    folds = defaultdict(list)
    saved = 0
    for b, row in rows.items():
        if not b:
            continue
        for m, sources in _fold_row(row, residents).items():
            folds[(m, b)] = sources
            saved += sources is None
    charged = (
        len(low_products)
        + sum(a.bit_count() > 1 for a in high)
        + sum(1 for b, row in rows.items() if b for a in row if a)
        - saved
    )
    return dict(
        bank=bank,
        rows=rows,
        high=high,
        banks=banks,
        pairs=[m for m in cached if m.bit_count() == 2],
        cached_products=cached,
        folds=folds,
        saved=saved,
        charged=charged,
        width=width,
        factor_edges=edges,
        reserved=first_spare + len(low_products) + depth + len(cached),
    )


def emit(path, regs, design, *, omit_first_gather=False, address_order=None, address_xor=0,
         address_cx=None, lazy_bank=None, omit_bank_repair=False):
    ops = []
    streams = defaultdict(list)

    def gate(op, *qs):
        ops.append(op)
        names = {1: ("q0",), 2: ("qq0", "qq1"), 3: ("qqq0", "qqq1", "qqq2")}[len(qs)]
        for key, q in zip(names, qs, strict=True):
            streams[key].append(q)
        if op == K.HMR:
            streams["b0"].append(0)
        if op == 0xA0:
            streams["bc"].append(0)

    sel = regs[0][1]
    if not 0 <= address_xor < (1 << len(sel)):
        raise ValueError("address XOR mask exceeds selection register")
    flipped = [sel[i] for i in range(len(sel)) if (address_xor >> i) & 1]
    for q in flipped:
        gate(0x11, q)
    if address_cx is not None:
        control, target = address_cx
        if control == target or not all(0 <= i < len(sel) for i in address_cx):
            raise ValueError("controlled address flip requires two distinct selection bits")
        cx_wires = (sel[control], sel[target])
        gate(0x21, *cx_wires)
    if address_order is not None:
        if sorted(address_order) != list(range(len(sel))):
            raise ValueError("address order must be a permutation of the selection bits")
        sel = [sel[i] for i in address_order]
    words = [q for _, word in regs[1:] for q in word]
    addr = {1 << i: q for i, q in enumerate(sel)}
    first_spare = 1 + max(sel + words)
    free = list(range(design["width"] - 1, first_spare - 1, -1))
    stored = []

    def make(m, edge=None):
        top = 1 << (m.bit_length() - 1)
        left, right = edge or (m ^ top, top)
        a, b = addr[left], addr[right]
        target = free.pop()
        gate(0x31, a, b, target)
        addr[m] = target
        return a, b, target

    def erase(m, triple):
        a, b, q = triple
        gate(K.HMR, q)
        if not (omit_bank_repair and m == lazy_bank):
            gate(0xA0, a, b)
        del addr[m]
        free.append(q)

    def fanout(mask, *controls):
        targets = [words[b.bit_length() - 1] for b in bits(mask)]
        if len(controls) < 2:
            for t in targets:
                gate(0x11 if not controls else 0x21, *controls, t)
        elif targets:
            pivot, *rest = targets
            for q in rest:
                gate(0x21, pivot, q)
            gate(0x31, *controls, pivot)
            for q in rest:
                gate(0x21, pivot, q)

    if lazy_bank is not None and (lazy_bank not in design["rows"] or lazy_bank.bit_count() < 2 or
                                  any(m and (m ^ (1 << (m.bit_length()-1))) == lazy_bank for m in design["banks"])):
        raise ValueError("lazy bank must be a nonlinear bank leaf")
    leaf_triple = None
    for m in design["banks"] + design.get("cached_products", design["pairs"]):
        if m.bit_count() > 1 and m != lazy_bank:
            stored.append((m, make(m)))
    children = defaultdict(list)
    for a in design["high"]:
        if a:
            edges = design.get("factor_edges", {})
            if edges:
                ancestor = edges[a][0] if a in edges else 0
            else:
                ancestor = a ^ (1 << (a.bit_length() - 1))
            children[ancestor].append(a)
    dropped = False

    def visit(a):
        nonlocal dropped, leaf_triple
        for b, row in design["rows"].items():
            if a not in row:
                continue
            if b == lazy_bank and leaf_triple is None and design["folds"].get((a, b), []) is not None:
                leaf_triple = make(b)
            if not a or not b:
                fanout(row[a], *(addr[v] for v in (a, b) if v))
                continue
            changes = design["folds"].get((a, b), [])
            if changes is None:
                continue
            for r in changes:
                if omit_first_gather and not dropped:
                    dropped = True
                else:
                    gate(0x21, addr[r], addr[a])
            fanout(row[a], addr[a], addr[b])
            for r in reversed(changes):
                gate(0x21, addr[r], addr[a])
        for child in design.get("child_order", {}).get(a, children[a]):
            fresh = child not in addr
            if fresh and not free and leaf_triple is not None:
                erase(lazy_bank, leaf_triple)
                leaf_triple = None
            triple = make(child, design.get("factor_edges", {}).get(child)) if fresh else None
            visit(child)
            if fresh:
                erase(child, triple)

    if "tensor_terms" in design:
        for b, row in design["rows"].items():
            for a, outputs in row.items():
                if not a or not b:
                    fanout(outputs, *(addr[m] for m in (a,b) if m))
        for left, right, outputs in design["tensor_terms"]:
            gathers = [(addr[m], addr[group[0]]) for group in (left, right) for m in group[1:]]
            for control, target in gathers:
                if omit_first_gather and not dropped:
                    dropped = True
                else:
                    gate(0x21, control, target)
            fanout(outputs, addr[left[0]], addr[right[0]])
            for control, target in reversed(gathers):
                gate(0x21, control, target)
    else:
        visit(0)
    if leaf_triple is not None:
        erase(lazy_bank, leaf_triple)
    for m, triple in reversed(stored):
        erase(m, triple)
    if address_cx is not None:
        gate(0x21, *cx_wires)
    for q in reversed(flipped):
        gate(0x11, q)
    assert not omit_first_gather or dropped
    K.write_kmb(
        str(path),
        ops,
        streams,
        registers=[(n, [(True, q) for q in qs]) for n, qs in regs],
    )


def candidates(coeff, address_bits, first_spare):
    """Enumerate distinct cyclic banks of at most four address bits."""
    seen = set()
    for size in range(1, min(4, address_bits - 1) + 1):
        for start in range(address_bits):
            bank = sum(1 << ((start + i) % address_bits) for i in range(size))
            if bank not in seen:
                seen.add(bank)
                design = plan(coeff, bank, first_spare)
                if design is not None:
                    yield design


def priority(design):
    return design["charged"], design["reserved"], design["bank"]


def terminal_plan(coeff, needed, n, capacity):
    """Use free address controls to fold terminal products in the existing prefix tree."""
    from ssr.workbench.prefix_anf import bounded_plan

    bank = 1 << (n - 1)
    outputs = {m ^ bank: coeff[m] for m in needed if m > bank and coeff[m]}
    singles = {m for m in outputs if m.bit_count() == 1}
    folds = _fold_row(outputs, singles)
    omitted = {bank | m for m, sources in folds.items() if sources is None}
    parities = {bank | m: [s.bit_length() - 1 for s in sources]
                for m, sources in folds.items() if sources is not None}
    needed = needed - omitted
    depth, pivots, loans = bounded_plan(needed, capacity)
    pivots = pivots | set(parities)
    assert pivots.isdisjoint(loans)
    return needed, depth, pivots, loans, parities, omitted


def terminal_ancestor_plan(coeff, needed, n, capacity):
    """Fold terminal products into descendants that keep their address prefix live."""
    from ssr.workbench.prefix_anf import bounded_plan
    bank = 1 << (n - 1)
    row = {m ^ bank: coeff[m] for m in sorted(needed) if m > bank and coeff[m]}
    _, _, loans = bounded_plan(needed, capacity)
    reserved = set()
    removed = set()
    ancestors = defaultdict(list)
    for mask in sorted(row, key=lambda m: (m.bit_length(), m)):
        if mask.bit_count() < 2 or mask in reserved:
            continue
        children = {}
        for m, v in row.items():
            if m == mask or m % (1 << mask.bit_length()) != mask or m in removed:
                continue
            path = m
            while path != mask and path not in loans:
                path ^= 1 << (path.bit_length() - 1)
            if path == mask:
                children[m] = v
        folds = _fold_row({**children, mask: row[mask]}, {mask})
        if mask not in folds:
            continue
        assert folds[mask] is None
        removed.add(mask)
        for m in children:
            if m in folds:
                ancestors[bank | m].append(mask)
                reserved.add(m)
    remaining = {m: v for m, v in row.items() if m not in removed}
    singles = {m for m in remaining if m.bit_count() == 1}
    folds = _fold_row(remaining, singles)
    singles_removed = {m for m, sources in folds.items() if sources is None}
    parities = {
        bank | m: [v.bit_length() - 1 for v in sources]
        for m, sources in folds.items()
        if sources is not None
    }
    reduced = needed - {bank | m for m in removed | singles_removed}
    depth, pivots, loans = bounded_plan(reduced, capacity)
    return (
        reduced,
        depth,
        pivots | set(parities) | set(ancestors),
        loans,
        parities,
        ancestors,
        removed,
        singles_removed,
    )
