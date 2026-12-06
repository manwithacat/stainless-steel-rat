from functools import reduce
from itertools import combinations, permutations
from operator import xor

from ssr.core.finite import first_history_failure, packed_columns
from ssr.core.gf2 import coordinate_basis, decode_coordinates, pivot_basis, remainder, span_key
from ssr.crosscut.interval_cover import minimum_interval_cover


def test_packed_gf2_span_and_coordinate_replay():
    columns = [1 << 94 | 1, 1 << 75 | 2, 3, 1 << 94 | 1, 0]
    expected = span_key(columns)
    assert len(expected) == 3
    for order in permutations(columns):
        assert span_key(order) == expected
    pivot = pivot_basis(columns)
    mapping = coordinate_basis(columns)
    for active in range(8):
        word = reduce(xor, (columns[i] for i in range(3) if active >> i & 1), 0)
        assert remainder(word, pivot) == 0
        mask = decode_coordinates(mapping, word)
        assert mask is not None
        assert reduce(xor, (value for i, value in enumerate(columns) if mask >> i & 1), 0) == word
    assert remainder(1 << 80, pivot) != 0
    assert decode_coordinates(mapping, 1 << 80) is None


def test_packed_rows_keep_coordinate_and_row_order():
    assert packed_columns([0b010, 0b101, 0b111, 0b001], 4) == [0b1110, 0b0101, 0b0110, 0]


def test_history_failure_reports_first_failed_row_and_outcomes():
    def check(records):
        return ("phase", 0b10100, 7) if records[11] ^ records[19] else None

    failure = first_history_failure([11, 19], 31, check, affine_history=True)
    assert failure == dict(reason="phase", row=2, coordinate=7, history={11: True, 19: False})
    assert first_history_failure([11, 19], 31, check)["row"] == 2


def test_non_affine_history_requires_exhaustive_replay():
    def check(records):
        return ("phase", 4, None) if records[11] & records[19] else None

    failure = first_history_failure([11, 19], 31, check)
    assert failure == dict(reason="phase", row=2, coordinate=None, history={11: True, 19: True})


def test_static_interval_cover_matches_small_exact_optima():
    sites = set(range(4))
    all_intervals = [(begin, end) for begin in sites for end in range(begin + 1, 5)]

    def covered(intervals):
        return set().union(*(set(range(begin, end)) for begin, end in intervals))

    for mask in range(1 << len(all_intervals)):
        intervals = [interval for i, interval in enumerate(all_intervals) if mask >> i & 1]
        target = covered(intervals)
        chosen, missing = minimum_interval_cover(4, intervals)
        assert set(missing) == sites - target
        assert covered([intervals[i] for i in chosen]) == target
        for size in range(len(chosen)):
            assert all(covered(group) != target for group in combinations(intervals, size))
