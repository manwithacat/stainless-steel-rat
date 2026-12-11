from itertools import product
import pytest
from ssr.core.gf2 import coordinate_basis, invertible_row_xors


def test_every_three_bit_basis_and_singular_matrix():
    for masks in product(range(8), repeat=3):
        if len(coordinate_basis(masks)) < 3:
            with pytest.raises(ValueError):
                invertible_row_xors(masks)
        else:
            rows = [1, 2, 4]
            for i, j in invertible_row_xors(masks):
                assert i != j
                rows[j] ^= rows[i]
            assert rows == list(masks)


def test_empty_and_out_of_range():
    assert invertible_row_xors([]) == []
    for bad in ([2], [-1], [1, 4]):
        with pytest.raises(ValueError):
            invertible_row_xors(bad)
