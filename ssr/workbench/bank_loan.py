"""Borrow a bank leaf wire for a streamed-product cache during a single traversal."""

from collections import defaultdict
from functools import lru_cache
from .cache_search import parent
from .resident_parities import plan


def ordering(children, force):
    @lru_cache(None)
    def solve(a, entry):
        start = force.get(a, entry)
        choices = children.get(a, [])
        states = {(0, start): (int(start and not entry), ())}
        for mask in range(1 << len(choices)):
            for live in (False, True):
                if (mask, live) not in states:
                    continue
                cost, route = states[mask, live]
                for i, c in enumerate(choices):
                    if mask >> i & 1:
                        continue
                    for end, (extra, _) in solve(c, live).items():
                        k = mask | (1 << i), end
                        if k not in states or cost + extra < states[k][0]:
                            states[k] = cost + extra, route + ((c, live),)
        return {
            end: v
            for (mask, end), v in states.items()
            if mask == (1 << len(choices)) - 1
        }

    orders = {}

    def recover(a, entry, end):
        cost, seq = solve(a, entry)[end]
        orders[a] = [c for c, _ in seq]
        for i, (c, start) in enumerate(seq):
            recover(c, start, seq[i + 1][1] if i + 1 < len(seq) else end)
        return cost

    end = min(solve(0, False), key=lambda e: solve(0, False)[e][0])
    return recover(0, False, end), orders


def pressure(design, first, leaf):
    """Return the DFS tree and events that require the loan present or absent."""
    cache = set(design["cached_products"])
    root_width = (
        first + len(cache) + sum(b.bit_count() > 1 for b in design["banks"]) - 1
    )
    widths = {0: root_width}
    children = defaultdict(list)
    force = {}
    for a in design["high"]:
        if a:
            edges = design.get("factor_edges", {})
            ancestor = (edges[a][0] if a in edges else 0) if edges else parent(a)
            children[ancestor].append(a)
            widths[a] = widths[ancestor] + int(a.bit_count() > 1 and a not in cache)
        need = (
            a in design["rows"][leaf] and design["folds"].get((a, leaf), []) is not None
        )
        if widths[a] + int(need) > 128:
            return None
        if need or widths[a] == 128:
            force[a] = need
    return children, force, widths


def traversal_cost(children, force, widths):
    live = False
    builds = 0
    peak = 0

    def visit(a):
        nonlocal builds, live, peak
        if a in force:
            builds += int(force[a] and not live)
            live = force[a]
        peak = max(peak, widths[a] + int(live))
        for child in children.get(a, []):
            visit(child)

    visit(0)
    return builds, peak


def extend(design, first):
    """Compare one extra cached product at every loanable leaf, then reorder the winner."""
    rows = design["rows"]
    if not rows:
        return design
    coeff = [0] * (1 + max(a | b for b, row in rows.items() for a in row))
    for b, row in rows.items():
        for a, value in row.items():
            coeff[a | b] = value
    cache = set(design["cached_products"])
    leaves = set(design["banks"]) - {parent(b) for b in design["banks"] if b}
    leaves = sorted(b for b in leaves if b.bit_count() > 1 and b in rows)
    best = design["charged"]
    winner = None
    for a in design["high"]:
        if (
            a in cache
            or a.bit_count() < 2
            or (a.bit_count() > 2 and parent(a) not in cache)
        ):
            continue
        trial = plan(
            coeff, design["bank"], first, resident_products=cache | {a}, max_width=129
        )
        if trial is None or trial["charged"] - 1 >= best:
            continue
        for leaf in leaves:
            events = pressure(trial, first, leaf)
            if events is None:
                continue
            children, force, widths = events
            builds, _ = traversal_cost(children, force, widths)
            cost = trial["charged"] + builds - 1
            if cost < best:
                best = cost
                winner = trial, leaf, children, force, widths
    if winner is None:
        return design
    trial, leaf, children, force, widths = winner
    builds, order = ordering(children, force)
    measured_builds, width = traversal_cost(order, force, widths)
    assert measured_builds == builds
    trial.update(
        lazy_bank=leaf,
        leaf_builds=builds,
        width=width,
        child_order=order,
        charged=trial["charged"] + builds - 1,
    )
    for key in ("address_order", "address_cx", "address_xor"):
        if key in design:
            trial[key] = design[key]
    return trial
