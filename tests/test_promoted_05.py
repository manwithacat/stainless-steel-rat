"""Promoted 0.5 mechanisms: known answers reproduced from the original research scripts.

The expected values for the span search and the peak cover were computed by
running the original research drivers (``genpeb3.plan``, ``complete_peak_cover.scan``)
on these same synthetic inputs; whole-circuit parity on a real circuit was
checked outside the package (no circuit bytes ship here).
"""
from pathlib import Path
import tempfile

import numpy as np
import pytest

import kmb_fixture as fx
from ssr.core import history as H
from ssr.core import panel as PN
from ssr.core.finite import wire_columns
from ssr.core.gf2 import tracked_remainder
from ssr.qhdl import bitsim as B
from ssr.schedule import span_pebble as SP
from ssr.schedule.quadratic_rule import QuadraticPhaseRule


def F(x=(), g=(), c=0):
    return {"x": list(x), "g": list(g), "c": c}


NETS = {
    "one_and": {"gates": [[F([0]), F([1])]], "out": F(g=[0]), "s": 1},
    "chain": {"gates": [[F([0]), F([1])], [F([2]), F(g=[0])]], "out": F(g=[1]), "s": 2},
    "xor_pair": {"gates": [[F([0]), F([1])], [F([2]), F([3])]], "out": F(g=[0, 1]), "s": 2},
    "tree3": {"gates": [[F([0]), F([1])], [F([2]), F([3])], [F(g=[0]), F(g=[1])]], "out": F(g=[2]), "s": 3},
}
# (cost, states explored) from the original genpeb3.plan(net, "ops", nscratch=k, arm_max=6, max_cost=12)
PLAN_CONTROL = {
    ("one_and", 1): (1, 2), ("one_and", 2): (1, 2), ("one_and", 3): (1, 2),
    ("chain", 1): (None, 2), ("chain", 2): (2, 5), ("chain", 3): (2, 5),
    ("xor_pair", 1): (2, 4), ("xor_pair", 2): (2, 5), ("xor_pair", 3): (2, 5),
    ("tree3", 1): (None, 4), ("tree3", 2): (None, 5), ("tree3", 3): (3, 16),
}


@pytest.mark.parametrize("name,k", sorted(PLAN_CONTROL))
def test_span_plan_reproduces_original(name, k):
    cost, steps, states = SP.plan(NETS[name], "ops", nscratch=k, arm_max=6, max_cost=12)
    assert (cost, states) == PLAN_CONTROL[(name, k)]
    if cost is not None:
        assert sum(1 for s in steps if s[0] == "add") <= cost


def test_span_canon_and_hyperplanes():
    assert SP.canon([0b110, 0b011, 0b101]) == SP.canon([0b110, 0b011])
    assert SP.canon([0b1, 0b1]) == (1,)
    planes = SP.hyperplanes([0b01, 0b10])
    assert len(planes) == 3 and all(len(w) == 1 for w, _ in planes)
    assert sorted(SP.elems([0b01, 0b10])) == [0, 1, 2, 3]


def test_span_plan_rejects_bad_rule():
    with pytest.raises(ValueError):
        SP.plan(NETS["one_and"], rule=object())


def test_quadratic_rule_known_answers():
    rows = np.array([[a, b, c, 0, 0] for a in (0, 1) for b in (0, 1) for c in (0, 1)], dtype=np.uint8).T
    net = {"gates": [[F([0]), F([1])], [F([2]), F(g=[0])]], "out": F(g=[1]), "s": 2}
    rule = QuadraticPhaseRule(rows, net, scratch=[3, 4])
    assert rule.R == 8 and rule.fixed == [0, 1, 2]
    assert rule.test(0b01, []) is True           # x0 x1 is quadratic in fixed wires
    assert rule.test(0b10, []) is False          # x0 x1 x2 is cubic
    assert rule.test(0b10, [0b01]) is True       # g0 * x2 with g0 held in the span
    plan = SP.plan(net, rule, nscratch=2, arm_max=4, max_cost=6)
    assert plan[0] == 2


def test_tracked_remainder_and_wire_columns():
    pivots = {5: (0b101101, 1), 3: (0b1001, 2)}
    assert tracked_remainder(0b111111, pivots, (1 << 5) | (1 << 3)) == (0b10010, 1)
    words = [format(v, "06b") for v in (5, 17, 63, 0, 42)]
    cols = wire_columns(words, [3, 9, 1, 0, 7, 2])
    assert cols == {3: 0b00111, 9: 0b10100, 1: 0b00101, 0: 0b10100, 7: 0b00110, 2: 0b10100}


def test_payment_lines_and_edited_tape():
    assert H.payment_lines("q", [4, -3], 1, 2) == [
        "BIT_INVERT b2", "PUSH_CONDITION if b2", "CZ q1 q2 if b4", "POP_CONDITION", "BIT_INVERT b2"]
    assert H.payment_lines("c", [0]) == ["NEG if b0"]
    with pytest.raises(ValueError):
        H.payment_lines("t", [0], 1, 1, 2)
    ops = [B.parse_line(t) for t in ("CX q0 q1", "HMR q1 b0", "X q2")]
    child, ids = H.edited_tape(ops, {"deleted": [2], "terms": [["l", 2, [0], 0]]})
    assert [o.text for o in child] == ["CX q0 q1", "HMR q1 b0", "Z q0 if b0"]
    assert ids == [0, 1, None]
    with pytest.raises(ValueError):
        H.edited_tape(ops, {"deleted": [5], "terms": []})


def test_replay_changed_and_reduce_draws():
    ops = [B.parse_line(t) for t in ("CX q0 q1", "HMR q1 b0")]
    child, ids = H.edited_tape(ops, {"deleted": [], "terms": [["l", 2, [0], 0]]})
    xs = np.arange(0, 8, dtype=np.int64)
    ones = H.seeded_draw(3)
    a = H.replay(ops, range(len(ops)), 3, [0, 2], xs, ones)
    b = H.replay(child, ids, 3, [0, 2], xs, ones)
    flags = H.changed(a, b, {0})
    drawn = B.unpack_bits(ones(1, a.W) & a.valid, 8)
    assert np.array_equal(flags["sign"], drawn & (xs & 1).astype(bool))
    assert not flags["data"].any() and not flags["record"].any()
    assert H.reduce_draws(list(range(0, 40, 3)), lambda s: 9 in s and 21 in s) == ([9, 21], 15)


def test_affine_product_fit():
    rng = np.random.default_rng(0)
    rows = 256
    full = (1 << rows) - 1
    cols = {w: int.from_bytes(rng.integers(0, 256, rows // 8, dtype=np.uint8).tobytes(), "little") for w in range(4)}
    ops = [(w, cols[w]) for w in range(4)]
    fit = PN.affine_product_fit(cols[0] ^ (cols[1] & cols[2]) ^ full, ops, full, 4)
    assert fit == {"affine": [0], "constant": True, "products": [[1, 2]]}
    two = (cols[0] & cols[1]) ^ (cols[2] & cols[3])
    assert PN.affine_product_fit(two, ops, full, 4) is None
    paired = PN.affine_product_fit(two, ops, full, 4, paired=True)
    assert sorted(map(sorted, paired["products"])) == [[0, 1], [2, 3]] and not paired["affine"]


def test_proof_panel_snapshots():
    ops = [B.parse_line(t) for t in ("CX q0 q2", "CCX q0 q1 q3", "X q2")]
    seen = []
    PN.proof_panel(ops, 4, [0, 1], np.arange(4), {1: ["a"], 2: ["b"]}, "zero",
                   lambda cut, sim, job: seen.append((cut, job, PN.packed(sim.q[2] & sim.valid), PN.packed(sim.q[3]))))
    assert seen == [(1, "a", 0b1010, 0), (2, "b", 0b1010, 0b1000)]


def test_peak_cover_reproduces_original():
    pytest.importorskip("kickmix")
    from ssr.crosscut import peak_cover
    ops = ["CX q0 q2", "CCX q0 q1 q3", "CX q3 q4", "CCX q0 q1 q3", "X q5", "CX q2 q5", "CCX q4 q5 q6",
           "HMR q6 b0", "CX q0 q2", "CX q3 q4", "X q5", "CX q0 q5", "CCX q1 q5 q7", "CX q7 q1", "CCX q1 q5 q7",
           "HMR q5 b1"]
    with tempfile.TemporaryDirectory() as d:
        src = fx.write_kmb(Path(d) / "s.kmb", ops, num_qubits=8, num_bits=2, registers=(("x", [(True, 0), (True, 1)]),))
        r = peak_cover.scan(src)
    assert r["schema"] == "rat-complete-peak-cover/1"
    assert (r["width"], r["peak"], r["peak_ops"], r["gap_count"], r["uncovered_count"], r["minimum_cover_count"]) == \
        (8, 7, 2, 4, 0, 1)
    assert r["cover"] == [{"wire": 2, "after": 5, "before": 8, "peak_ops": 2, "first_peak": 6, "last_peak": 7}]


def test_legacy_aliases_resolve():
    import importlib
    from ssr import legacy
    pytest.importorskip("kickmix")    # complete_peak_cover aliases read circuits through kickmix
    shipped = {p.stem for p in Path(legacy.__file__).parent.glob("*.py")} - {"__init__"}
    for old, new in legacy.ALIASES.items():
        module, _, name = old.partition(".")
        if module not in shipped:
            continue
        mod = importlib.import_module(f"ssr.legacy.{module}")
        assert hasattr(mod, name), old
    from ssr.legacy import finite_coupled_fibers, retimed_restore
    from ssr.core import gf2
    assert finite_coupled_fibers.pivot_basis is gf2.pivot_basis
    assert retimed_restore.fit is PN.affine_product_fit
