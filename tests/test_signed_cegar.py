"""Data-only CEGAR with an exact GF(2) phase oracle agrees with the full phase-in-SAT encoding."""

import copy
import random

import pytest

from ssr.components.signed_synthesis import Event, solve_schedule, verify_schedule
from ssr.components.signed_cegar import cegar_schedule, irreducible_core
from ssr.components.signed_cegar_check import check_log

pytest.importorskip("pycryptosat")

FREE = dict(unordered=True, rank_one=True)


def run(inputs, outputs, slots, incoming, desired, budget, **kw):
    """Run both lemma forms; they must agree, and both certificate logs must pass the checker."""
    found = {}
    for lemma in ("exact", "sum"):
        entries = []
        result = cegar_schedule(inputs, outputs, [Event("none", ())] * slots, incoming, desired, budget, 30,
                                log=entries.append, lemma=lemma, **FREE, **kw)
        check_log(entries, inputs, outputs, desired, incoming, tuple(kw.get("exportable", ())), slots)
        found[lemma] = result, entries
    assert found["exact"][0]["status"] == found["sum"][0]["status"]
    return found["sum"]


def test_irreducible_core_finds_the_minimal_contradiction():
    # Columns: constant word only over 4 rows; target hits rows 0 and 1 oddly, so {0, 1} is a core.
    columns = [0b1111]
    assert irreducible_core(columns, 0b1111, 4) is None
    core = irreducible_core(columns, 0b0001, 4)
    assert core is not None and bin(core).count("1") == 2 and core & 1


def test_planted_unsat_by_phase_only_and_certificates_check():
    # Identity data, one live record that needs the cubic x0 x1 x2: no CCZ allowed -> UNSAT by phase alone.
    inputs = [[row >> i & 1 for i in range(3)] for row in range(8)]
    desired = {11: 1 << 7}
    full = solve_schedule(inputs, inputs, [Event("none", ())], [11], desired, 0, 10,
                          conditional_ccz=False, order_controls=True, **FREE)
    result, entries = run(inputs, inputs, 1, [11], desired, 0, conditional_ccz=False)
    assert full["status"] == "unsat" and result["status"] == "unsat"
    assert result["iterations"] >= 1 and entries
    summary = check_log(entries, inputs, inputs, desired, [11], (), 1)
    assert summary["checked"] == len(entries)
    broken = copy.deepcopy(entries)
    broken[0]["parity"] ^= 1
    with pytest.raises(AssertionError):
        check_log(broken, inputs, inputs, desired, [11], (), 1)
    dropped = copy.deepcopy(entries)
    dropped[0]["atoms"] = dropped[0]["atoms"][1:]
    if entries[0]["atoms"]:
        with pytest.raises(AssertionError):
            check_log(dropped, inputs, inputs, desired, [11], (), 1)
    shrunk = copy.deepcopy(entries)
    shrunk[0]["rows"] = shrunk[0]["rows"][:-2]
    with pytest.raises(AssertionError):
        check_log(shrunk, inputs, inputs, desired, [11], (), 1)


def test_sum_lemma_blocks_more_than_the_exact_lemma():
    # A fresh record drawn mid-schedule: the sum lemma never needs more iterations than exact states.
    rng = random.Random(7)
    inputs = [[row >> i & 1 for i in range(3)] for row in range(8)]
    outputs = [[a, b, 0] for a, b, _ in inputs]
    desired = {11: rng.getrandbits(8), 12: rng.getrandbits(8)}
    counts = {}
    for lemma in ("exact", "sum"):
        result = cegar_schedule(inputs, outputs, [Event("none", ())] * 3, [11], desired, 1, 30,
                                lemma=lemma, **FREE)
        counts[lemma] = result["iterations"]
    assert counts["sum"] <= counts["exact"]


def test_planted_sat_pays_the_cubic_with_the_conditional_ccz():
    inputs = [[row >> i & 1 for i in range(3)] for row in range(8)]
    desired = {11: 1 << 7}
    result, entries = run(inputs, inputs, 1, [11], desired, 0, conditional_ccz=True)
    assert result["status"] == "sat"
    assert [e["kind"] for e in result["events"]] == ["ccz"]
    events = [Event(**e) for e in result["events"]]
    assert not verify_schedule(inputs, inputs, events, desired, result)["rows"]
    check_log(entries, inputs, inputs, desired, [11], (), 1)


def test_pinned_data_is_accepted_on_the_first_model():
    inputs = [[0, 0, row >> 1, row & 1] for row in range(4)]
    outputs = [[a & b, 0, a, b] for _, _, a, b in inputs]
    # slot 0: CCX with controls x2, x3 and target direction x0; slot 1: the draw resets the zero wire x1.
    pins = ([2, 4, 8, 16], [(True, 0b0100, 0b1000, 0b0001, 0, None), (False, 0b0010, 0, 0b0010, 0, None)])
    result, entries = run(inputs, outputs, 2, [], {12: 0}, 1, conditional_ccz=False, pins=pins)
    assert result["status"] == "sat" and result["iterations"] == 1 and not entries


STATUSES = []


@pytest.mark.parametrize("seed", range(16))
def test_random_small_instances_agree_with_the_full_encoding(seed):
    rng = random.Random(seed)
    inputs = [[row >> i & 1 for i in range(3)] for row in range(8)]
    # Data: erase wire 2 by one fresh draw (and optionally a Toffoli), with random required phases.
    if seed % 2:
        outputs = [[a, b, 0] for a, b, _ in inputs]
    else:
        outputs = [[a, b ^ (a & c), 0] for a, b, c in inputs]
    incoming = [11]
    budget, slots = 1, 2 + (seed % 3 == 0)
    ccz = seed % 4 < 2
    desired = {11: rng.getrandbits(8), 12: rng.getrandbits(8)}
    if seed >= 8:
        # Planted: quadratic phase on the inputs for the live record (plus the cube when a CCZ is allowed),
        # and for the fresh record the reset signal x2 plus a quadratic of the outputs.
        word = lambda f, rows: sum(1 << r for r, row in enumerate(rows) if f(*row))
        def quad(rows):
            c = [rng.getrandbits(1) for _ in range(4)]
            return word(lambda *x: c[0] & x[0] ^ c[1] & x[1] ^ c[2] & x[0] & x[1] ^ c[3], rows)
        desired[11] = quad(inputs) ^ (word(lambda a, b, c: a & b & c, inputs) if ccz else 0)
        desired[12] = word(lambda a, b, c: c, inputs) ^ quad(outputs)
    events = [Event("none", ())] * slots
    full = solve_schedule(inputs, outputs, events, incoming, desired, budget, 60, conditional_ccz=ccz,
                          order_controls=True, **FREE)
    result, entries = run(inputs, outputs, slots, incoming, desired, budget, conditional_ccz=ccz)
    assert full["status"] in ("sat", "unsat")
    assert result["status"] == full["status"]
    STATUSES.append(result["status"])
    check_log(entries, inputs, outputs, desired, incoming, (), slots)
    if result["status"] == "sat":
        events = [Event(**e) for e in result["events"]]
        assert not verify_schedule(inputs, outputs, events, desired, result)["rows"]


def test_random_instances_cover_both_verdicts():
    assert len(STATUSES) == 16 and {"sat", "unsat"} <= set(STATUSES)


@pytest.mark.parametrize("seed", range(6))
def test_private_exports_agree_with_the_full_encoding(seed):
    rng = random.Random(100 + seed)
    inputs = [[row >> i & 1 for i in range(3)] for row in range(8)]
    outputs = [[a, 0, 0] for a, _, _ in inputs]
    incoming = []
    desired = {12: rng.getrandbits(8), 13: 0}
    events = [Event("none", ())] * 3
    kw = dict(exportable=[12], conditional_ccz=False)
    full = solve_schedule(inputs, outputs, events, incoming, desired, 0, 60, order_controls=True, **FREE, **kw)
    result, entries = run(inputs, outputs, 3, incoming, desired, 0, **kw)
    assert result["status"] == full["status"]
    check_log(entries, inputs, outputs, desired, incoming, (12,), 3)
