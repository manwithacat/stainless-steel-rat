"""Choose a weaker CNF for parity-heavy obligations by omitting definitions.

Selection is only a heuristic. Every retained clause comes from the original
gate graph. A satisfiable cut or a cut timeout goes back to the full graph.
"""
from heapq import heapify, heappop, heappush
from itertools import combinations


def xor_frontier(nodes, seeds, limit=8192):
    # Descending graph IDs put each definition after all its uses in this walk.
    # A shared term occurring twice can be left free at the cut.
    pending = set()
    for seed in seeds:
        pending.symmetric_difference_update((seed,))
    queue = [-n for n in pending]
    heapify(queue)
    definitions, leaves = set(), set()
    while queue and len(definitions) + len(leaves) < limit:
        n = -heappop(queue)
        if n not in pending:
            continue
        pending.remove(n)
        kind, *args = nodes[n]
        if kind == "xor":
            definitions.add(n)
            for parent in args:
                if parent in pending:
                    pending.remove(parent)
                else:
                    pending.add(parent)
                    heappush(queue, -parent)
        elif kind != "false":
            leaves.add(n)
    return definitions, leaves | pending


def parity_definitions(graph, roots):
    definitions = {0, 1}
    for root in roots:
        linear, leaves = xor_frontier(graph.nodes, [root])
        definitions.update(linear)
        factors = {0, 1}
        for n in leaves:
            if graph.nodes[n][0] == "and":
                definitions.add(n)
                factors.update(graph.nodes[n][1:])
        if len(factors) <= 12:
            for pair in combinations(sorted(factors), 2):
                linear, remainder = xor_frontier(graph.nodes, pair)
                if not remainder:
                    definitions.update(linear)
    return definitions
