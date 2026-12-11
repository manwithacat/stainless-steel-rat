"""Rank bounds for shared address-product caches in XOR word loaders."""
from collections import Counter

from .resident_parities import plan


def translated_coefficients(coeff, shift):
    """Return coefficients of f(x XOR shift) in the positive monomial basis."""
    if shift < 0:
        raise ValueError("address XOR mask must be nonnegative")
    result = list(coeff)
    while shift:
        bit = shift & -shift
        for mask in range(len(result)):
            if mask & bit:
                result[mask ^ bit] ^= result[mask]
        shift ^= bit
    return result


def sheared_coefficients(coeff, control, target, address_bits):
    """Substitute x_target XOR x_control in the full Boolean polynomial."""
    if control == target or not all(0 <= i < address_bits for i in (control, target)):
        raise ValueError("controlled address flip requires two distinct selection bits")
    result = list(coeff) + [0] * ((1 << address_bits) - len(coeff))
    control_bit, target_bit = 1 << control, 1 << target
    for mask, value in enumerate(coeff):
        if mask & target_bit:
            result[(mask ^ target_bit) | control_bit] ^= value
    return result


def physical_masks(order):
    """Map each logical monomial mask to its physical selection-bit mask."""
    masks = [0] * (1 << len(order))
    for m in range(1, len(masks)):
        low = m & -m
        masks[m] = masks[m ^ low] | (1 << order[low.bit_length() - 1])
    return masks


def reduce_vector(pivots, v):
    for k in sorted(pivots, reverse=True):
        if (v >> k) & 1:
            v ^= pivots[k]
    return v


def insert(pivots, v):
    while v:
        k = v.bit_length() - 1
        if k not in pivots:
            pivots[k] = v
            return True
        v ^= pivots[k]
    return False


def projected_relations(row, singles, pairs):
    coords = sorted(a for a in row if a)
    basis = {}
    relations = []
    for i, a in enumerate(coords):
        v = row[a]
        mask = 1 << i
        while v:
            k = v.bit_length() - 1
            if k not in basis:
                basis[k] = v, mask
                break
            d, t = basis[k]
            v ^= d
            mask ^= t
        if not v:
            relations.append(mask)
    signatures = {
        a: sum(((r >> i) & 1) << j for j, r in enumerate(relations))
        for i, a in enumerate(coords)
    }
    free = {}
    for a in singles:
        insert(free, signatures.get(a, 0))
    return len(free), [reduce_vector(free, signatures.get(a, 0)) for a in pairs]


def parent(m):
    return m ^ (1 << (m.bit_length() - 1))


def optimize(coeff, bank, first_spare, incumbent, *, max_nodes=None):
    """Minimize charged products using a prefix-closed cache at this bank."""
    base = plan(coeff, bank, first_spare, resident_products=[])
    if base is None:
        return None, 0
    products = [a for a in base["high"] if a.bit_count() >= 2]
    singles = [a for a in base["high"] if a.bit_count() == 1]
    capacity = 128 - first_spare - sum(b.bit_count() >= 2 for b in base["banks"])
    if capacity >= len(products):
        whole = plan(coeff, bank, first_spare, resident_products=products)
        return (whole if whole["charged"] < incumbent else None), 1
    paths = {}
    for m in products:
        paths[m] = paths.get(parent(m), ()) + (m,)
    grouped = Counter()
    for b, row in base["rows"].items():
        if b:
            _, sig = projected_relations(row, singles, products)
            if any(sig):
                grouped[tuple(sig)] += 1
    weights = list(grouped.values())
    cols = {m: [sig[i] for sig in grouped] for i, m in enumerate(products)}

    def add(bases, m):
        result = [p.copy() for p in bases]
        gain = sum(w for w, p, v in zip(weights, result, cols[m]) if insert(p, v))
        return result, gain

    best = incumbent
    winner = None
    nodes = 0
    for count in range(min(capacity, len(products)), -1, -1):
        if max_nodes is not None and nodes >= max_nodes:
            break
        mandatory = set()
        for path in paths.values():
            mandatory.update(path[: max(0, len(path) + count - capacity)])
        if len(mandatory) > count:
            continue
        cost = base["charged"]
        bases = [{} for _ in weights]
        for m in sorted(mandatory):
            bases, gain = add(bases, m)
            cost -= gain

        def visit(start, chosen, bases, cost):
            nonlocal best, winner, nodes
            if max_nodes is not None and nodes >= max_nodes:
                return
            nodes += 1
            if cost < best:
                d = plan(coeff, bank, first_spare, resident_products=chosen)
                assert d is not None and d["charged"] == cost
                best, winner = cost, d
            slots = count - len(chosen)
            if not slots:
                return
            options = []
            for j in range(start, len(products)):
                m = products[j]
                if m in chosen or any(
                    q < products[start] and q not in chosen for q in paths[m][:-1]
                ):
                    continue
                new, gain = add(bases, m)
                options.append((j, m, gain, new))
            if (
                cost - sum(sorted((r[2] for r in options), reverse=True)[:slots])
                >= best
            ):
                return
            for j, m, gain, new in options:
                if m.bit_count() == 2 or parent(m) in chosen:
                    visit(j + 1, chosen | {m}, new, cost - gain)

        visit(0, mandatory, bases, cost)
    return winner, nodes
