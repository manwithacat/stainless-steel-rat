from itertools import product
from ssr.core.gf2 import extend_linear_map, linear_map_columns


def evaluate(columns, operand):
    result = 0
    for i, image in columns.items():
        if operand >> i & 1:
            result ^= image
    return result


def test_extension_matches_all_two_by_two_maps():
    maps = [dict(enumerate(images)) for images in product(range(4), repeat=2)]
    for a, b, c in product(range(4), repeat=3):
        eq = {}
        valid = maps
        for operand, image in [(3, a), (2, b), (1, c), (0, 1)]:
            possible = [m for m in valid if evaluate(m, operand) == image]
            before = eq.copy()
            assert extend_linear_map(eq, operand, image) == bool(possible)
            if possible:
                valid = possible
                solution = linear_map_columns(eq)
                assert {i: solution.get(i, 0) for i in range(2)} in valid
            else:
                assert eq == before
