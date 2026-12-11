from ssr.core.gf2 import product_on_domain


def value(mask, signals):
    out = 0
    for i, col in enumerate(signals):
        if mask & (1 << i):
            out ^= col
    return out


def test_witness_and_complete_miss_against_all_operand_pairs():
    for signals in ([255, 170, 204, 240], [255, 97, 54, 75], [255, 170, 170, 0]):
        span = {value(mask, signals) for mask in range(1 << len(signals))}
        products = {a & b for a in span for b in span}
        for target in range(256):
            pair, complete = product_on_domain(target, signals)
            assert complete and (pair is not None) == (target in products)
            if pair is not None:
                assert value(pair[0], signals) & value(pair[1], signals) == target


def test_a_bounded_miss_is_inconclusive():
    assert product_on_domain(1, [255, 170, 204, 240], max_kernel_dimension=0) == (
        None,
        False,
    )
