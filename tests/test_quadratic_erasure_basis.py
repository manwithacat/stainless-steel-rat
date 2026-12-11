from itertools import combinations
from ssr.core.gf2 import quadratic_erasure_basis


def span(columns):
    values = {0}
    for col in columns:
        values |= {x ^ col for x in values}
    return values


def test_quadratic_closure_matches_exhaustive_parity_search():
    a, b, c = 0xAA, 0xCC, 0xF0
    for controls in ([a, b], [a, b, c], [], [0, a, a]):
        for outputs in (
            [a & b ^ a & b & c, a & b & c, a, 0],
            [0, 0],
            [a, b, c, a ^ b ^ c],
            [],
        ):
            truth = []
            for mask in range(1 << len(outputs)):
                word = 0
                for i, col in enumerate(outputs):
                    if mask & (1 << i):
                        word ^= col
                truth.append(word)
            live = list(controls)
            reachable = {0}
            while True:
                available = span(live + [x & y for x, y in combinations(live, 2)])
                new = {
                    mask for mask, val in enumerate(truth) if val in available
                } - reachable
                if not new:
                    break
                reachable |= new
                live += [truth[m] for m in new]
            live = list(controls)
            basis = []
            for mask, terms in quadratic_erasure_basis(controls, outputs):
                assert mask not in span(basis)
                repair = 0
                for t in terms:
                    repair ^= live[t[0]] & live[t[-1]]
                assert repair == truth[mask]
                live.append(repair)
                basis.append(mask)
            assert span(basis) == reachable


def test_repair_only_terms_have_no_qubit_to_multiply_until_an_output_holds_them():
    a, b, c = 0xaa, 0xcc, 0xf0
    pair = b & c
    assert quadratic_erasure_basis([a], [a & pair], repair_only=[pair]) == []
    steps = quadratic_erasure_basis([a], [a & pair, pair], repair_only=[pair])
    assert steps == [(2, [(-1,)]), (1, [(0, 1)])]


def test_partial_control_repairs_cancel_at_uncertain_rows():
    a, b = 0xaa, 0xcc
    ones, variable = 2, 0x80
    assert quadratic_erasure_basis([a, b], [2]) == []
    steps = quadratic_erasure_basis([a, b], [2], partial_controls=[(ones, variable)])
    assert steps == [(1, [(-1, 0), (-1, 1)])]
    for actual in (ones, ones | variable):
        assert (actual & a) ^ (actual & b) == 2
    assert quadratic_erasure_basis([a], [2], partial_controls=[(ones, variable)]) == []
