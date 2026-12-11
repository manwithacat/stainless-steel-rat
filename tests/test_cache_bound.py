from itertools import combinations, permutations
import pytest
from ssr.workbench.cache_bound import check


def test_bound_against_all_orders_and_resident_choices():
    requests = list(combinations(range(5), 2))
    for chosen in combinations(requests, 4):
        best = 100
        for order in permutations(chosen):
            states = {frozenset(): 0}
            for req in map(frozenset, order):
                states = {
                    req: min(cost + len(req - state) for state, cost in states.items())
                }
            best = min(best, min(states.values()))
        result = check(2, list(map(list, chosen)))
        assert result["reload_lower_bound"] <= best - result["distinct_signals"]


def test_separated_triples_need_reloads():
    # Each request omits a different signal. Each change replaces one resident.
    reads = [sorted(set(range(5)) - {i}) for i in range(5)]
    assert check(4, reads)["reload_lower_bound"] == 3
    assert check(3, reads)["status"] == "request_exceeds_capacity"
    assert check(0, [])["reload_lower_bound"] == 0
    assert check(1, [[2000, 2000]])["distinct_signals"] == 1
    with pytest.raises(ValueError):
        check(2, [[-1]])


def test_linear_interval_witnesses_and_unconstrained_gaps():
    from ssr.workbench.linear_cache_bound import check_epochs

    epochs = [[[1, 0], [2, 0]], [[1, 1], [2, 2]], [], [[3, 0]]]
    bound = check_epochs(epochs)
    assert bound["update_lower_bound"] == 3
    assert check_epochs([])["update_lower_bound"] == 0
    bad = check_epochs([[[1, 0], [2, 0], [3, 2]]])
    assert bad["status"] == "inconsistent_epoch"
    assert bad["witnesses"] == [dict(output_mask=2, observation_indices=[0, 1, 2])]


def test_linear_bound_against_exhaustive_two_bit_maps():
    from random import Random
    from itertools import product
    from ssr.workbench.linear_cache_bound import check_epochs
    from ssr.core.gf2 import pivot_basis

    all_maps = list(product(range(4), repeat=2))

    def apply(f, x):
        return (f[0] if x & 1 else 0) ^ (f[1] if x & 2 else 0)

    rng = Random(20261211)
    for _ in range(200):
        epochs = []
        costs = {f: 0 for f in all_maps}
        for _ in range(5):
            source = rng.choice(all_maps)
            obs = [
                [x, apply(source, x)] for x in rng.sample(range(1, 4), rng.randrange(4))
            ]
            epochs.append(obs)
            costs = {
                f: min(
                    q + len(pivot_basis([f[0] ^ g[0], f[1] ^ g[1]]))
                    for g, q in costs.items()
                )
                for f in all_maps
                if all(apply(f, x) == y for x, y in obs)
            }
        receipt = check_epochs(epochs)
        assert receipt["update_lower_bound"] <= min(costs.values())
        flat = sum(epochs, [])
        previous_end = 0
        total = 0
        for r in receipt["intervals"]:
            assert previous_end <= r["first_epoch"] < r["last_epoch"]
            previous_end = r["last_epoch"]
            vals = []
            for w in r["witnesses"]:
                x = y = 0
                for i in w["observation_indices"]:
                    assert (
                        len(sum(epochs[: r["first_epoch"]], []))
                        <= i
                        < len(sum(epochs[: r["last_epoch"] + 1], []))
                    )
                    x ^= flat[i][0]
                    y ^= flat[i][1]
                assert x == 0 and y == w["output_mask"]
                vals.append(y)
            assert len(pivot_basis(vals)) == len(vals)
            total += len(vals)
        assert total == receipt["update_lower_bound"]
