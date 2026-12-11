"""Search for an eager streamed cache with disjoint resident factors."""

from collections import defaultdict
from itertools import islice
from .cache_search import insert, parent, projected_relations
from .resident_parities import bits, plan


def partitions(coordinates):
    """Generate set partitions once, starting from singleton blocks."""
    if not coordinates:
        yield ()
        return
    bit = coordinates[-1]
    for blocks in partitions(coordinates[:-1]):
        yield blocks + (bit,)
        for i, block in enumerate(blocks):
            yield blocks[:i] + (block | bit,) + blocks[i + 1 :]


def cache_price(design, first):
    """Score candidates from the same traversal and fanout relations as the emitter."""
    high = design["high"]
    singles = [m for m in high if m.bit_count() == 1]
    products = [m for m in high if m.bit_count() > 1]
    bank_count = sum(b.bit_count() > 1 for b in design["banks"])
    base_charge = bank_count + len(products)
    relations = []
    for b, row in design["rows"].items():
        if b:
            free, signatures = projected_relations(row, singles, products)
            base_charge += sum(m != 0 for m in row) - free
            if any(signatures):
                relations.append(dict(zip(products, signatures)))

    coordinates = {bit for a in high for bit in bits(a)}
    domain = sum(1 << a for a in high)
    initial = 1 + sum(1 << a for a in singles)
    disjoint = {
        m: sum(1 << a for a in high if not a & m) for m in coordinates.union(products)
    }

    def price(cache):
        depth = 128 - first - bank_count - len(cache)
        if depth < 0:
            return None
        reachable = initial | sum(1 << a for a in cache)
        factors = coordinates.union(cache)
        for _ in range(depth):
            if reachable == domain:
                break
            expanded = reachable
            for m in factors:
                # For disjoint masks a and m, their union has index a + m.
                expanded |= (reachable & disjoint[m]) << m
            reachable = expanded & domain
        if reachable != domain:
            return None
        charge = base_charge
        for row in relations:
            basis = {}
            charge -= sum(insert(basis, row[a]) for a in cache)
        return charge

    return price


def search(design, first, limit):
    """Complete the prior cache and the three cheapest block seeds of each size."""
    rows = design["rows"]
    if not rows:
        return design, {"partitions": 0, "evaluated": 0}
    coeff = [0] * (1 + max(a | b for b, row in rows.items() for a in row))
    for b, row in rows.items():
        for a, value in row.items():
            coeff[a | b] = value
    products = [a for a in design["high"] if a.bit_count() > 1]
    coordinates = sorted({bit for a in design["high"] for bit in bits(a)})
    capacity = 128 - first - sum(b.bit_count() > 1 for b in design["banks"])
    prices = {}

    def build(cache):
        return plan(
            coeff, design["bank"], first, resident_products=cache, factor_tree=True
        )

    score_cache = cache_price(design, first)

    def price(cache):
        if cache not in prices:
            prices[cache] = score_cache(cache)
        return prices[cache]

    buckets = defaultdict(set)
    tried = 0
    choices = partitions(coordinates)
    for blocks in islice(choices, limit):
        tried += 1
        cache = frozenset(a for a in products if any((a & b) == a for b in blocks))
        if len(cache) <= capacity and price(cache) is not None:
            buckets[len(cache)].add(cache)
    seeds = [frozenset(design["cached_products"])]
    for bucket in buckets.values():
        seeds.extend(sorted(bucket, key=lambda c: (prices[c], sorted(c)))[:3])
    best = design["charged"]
    winner = None
    for cache in seeds:
        current = price(cache)
        while current is not None:
            if current < best:
                best, winner = current, cache
            additions = []
            if len(cache) < capacity:
                for a in products:
                    if a not in cache and (a.bit_count() == 2 or parent(a) in cache):
                        score = price(cache | {a})
                        if score is not None and score < current:
                            additions.append((score, a))
            if not additions:
                break
            current, a = min(additions)
            cache = cache | {a}
    receipt = {
        "partitions": tried,
        "more_partitions": next(choices, None) is not None,
        "evaluated": len(prices),
    }
    if winner is None:
        return design, receipt
    candidate = build(winner)
    assert candidate is not None and candidate["charged"] == best
    for key in ("address_order", "address_xor", "address_cx"):
        if key in design:
            candidate[key] = design[key]
    return candidate, receipt


def regional_loan(design, first, limit):
    """Try a bank leaf whose uses all precede one whole streamed-bit subtree."""
    from itertools import combinations
    from .bank_loan import pressure, traversal_cost

    rows = design["rows"]
    if not rows:
        return design, 0
    coeff = [0] * (1 + max(a | b for b, row in rows.items() for a in row))
    for b, row in rows.items():
        for a, value in row.items():
            coeff[a | b] = value
    coordinates = sorted({bit for m in design["high"] for bit in bits(m)})
    products = [m for m in design["high"] if m.bit_count() > 1]
    leaves = set(rows) - {parent(b) for b in design["banks"] if b}
    score = cache_price(design, first - 1)
    best = design
    tried = 0
    for leaf in sorted(b for b in leaves if b.bit_count() > 1):
        for bit in coordinates:
            if any(a & bit for a in rows[leaf]):
                continue
            others = [v for v in coordinates if v != bit]
            for group in combinations(others, len(others) // 2):
                if len(others) % 2 == 0 and others and others[0] not in group:
                    continue
                left = sum(group)
                right = sum(others) ^ left
                seed = {a for a in products if not (a & ~left) or not (a & ~right)}
                for extra in products:
                    if extra in seed or (
                        extra.bit_count() > 2 and parent(extra) not in seed
                    ):
                        continue
                    if tried >= limit:
                        return best, tried
                    tried += 1
                    cache = seed | {extra}
                    eager = score(cache)
                    # The constant streamed term requires the leaf at least once.
                    min_builds = int(0 in rows[leaf])
                    if eager is None or eager - 1 + min_builds >= best["charged"]:
                        continue
                    trial = plan(
                        coeff,
                        design["bank"],
                        first,
                        resident_products=cache,
                        max_width=129,
                        factor_tree=True,
                        subtree_bit=bit,
                    )
                    if trial is None:
                        continue
                    events = pressure(trial, first, leaf)
                    if events is None:
                        continue
                    children, force, widths = events
                    children[0].sort(key=lambda a: bool(a & bit))
                    builds, width = traversal_cost(children, force, widths)
                    cost = eager - 1 + builds
                    assert trial["charged"] == eager
                    if cost < best["charged"]:
                        trial.update(
                            charged=cost,
                            width=width,
                            child_order=dict(children),
                            lazy_bank=leaf,
                            leaf_builds=builds,
                            subtree_bit=bit,
                        )
                        for key in ("address_order", "address_xor", "address_cx"):
                            if key in design:
                                trial[key] = design[key]
                        best = trial
    return best, tried
