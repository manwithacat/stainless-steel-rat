"""DIMACS export of the signed synthesis encoding and external-model replay."""

from itertools import product
import random
import shutil
import subprocess

import pytest

from ssr.components.signed_cnf import read_model, recording, xor_cnf
from ssr.components.signed_synthesis import Event, solve_schedule, verify_schedule


def _satisfies(clauses, values):
    return all(any(values[abs(l)] == (l > 0) for l in clause) for clause in clauses)


def test_xor_chains_preserve_exactly_the_parity_projection():
    rng = random.Random(7)
    for _ in range(40):
        n = rng.randint(0, 7)
        terms = [rng.choice((1, -1)) * rng.randint(1, 6) for _ in range(n)]
        rhs = rng.random() < 0.5
        counter = [6]

        def fresh():
            counter[0] += 1
            return counter[0]

        clauses = list(xor_cnf(terms, rhs, fresh))
        aux = list(range(7, counter[0] + 1))
        for bits in product((False, True), repeat=6):
            values = [None, *bits]
            expected = (sum(values[abs(t)] for t in terms) + sum(t < 0 for t in terms)) % 2 == rhs
            extended = any(_satisfies(clauses, values + list(more))
                           for more in product((False, True), repeat=len(aux)))
            assert extended == expected


def _fixture():
    inputs = [[0, row >> 1, row & 1, 0] for row in range(4)]
    outputs = [[0, a, b, a & b] for _, a, b, _ in inputs]
    events = [Event("hmr", (0,), 11), Event("ccx", (1, 2, 3))]
    return inputs, outputs, events


@pytest.mark.parametrize("budget,expected", [(0, "UNSATISFIABLE"), (1, "SATISFIABLE"), (2, "SATISFIABLE")])
def test_external_solver_model_replays_through_the_same_decoder(tmp_path, budget, expected):
    solver = shutil.which("kissat") or shutil.which("cadical")
    if solver is None:
        pytest.skip("no external SAT solver")
    inputs, outputs, events = _fixture()
    args = (inputs, outputs, events, [], {11: 0}, budget, 3)
    with recording() as built:
        early = solve_schedule(*args, unordered=True)["status"]
    if early == "unsat":  # refused by the exact pre-screens before any clause is solved
        assert expected == "UNSATISFIABLE"
        return
    assert early == "timeout"
    cnf = tmp_path / "f.cnf"
    variables, _, digest = built[0].solver.write(cnf)
    out = tmp_path / "f.out"
    with open(out, "w") as handle:
        subprocess.run([solver, "-q", str(cnf)], stdout=handle, check=False)
    status, model = read_model(out, variables)
    assert status == expected
    if status != "SATISFIABLE":
        return
    with recording(model) as again:
        found = solve_schedule(*args, unordered=True)
    assert again[0].solver.write(tmp_path / "g.cnf")[2] == digest
    assert found["status"] == "sat"
    assert not verify_schedule(inputs, outputs, events, {11: 0}, found)["rows"]


@pytest.mark.parametrize("ccz,expected", [(False, "UNSATISFIABLE"), (True, "SATISFIABLE")])
def test_external_solver_agrees_on_the_compact_cubic_fixture(tmp_path, ccz, expected):
    solver = shutil.which("kissat") or shutil.which("cadical")
    if solver is None:
        pytest.skip("no external SAT solver")
    inputs = [[row >> i & 1 for i in range(3)] for row in range(8)]
    events, desired = [Event("none", ())], {11: 1 << 7}
    kwargs = dict(unordered=True, rank_one=True, order_controls=True, conditional_ccz=ccz)
    with recording() as built:
        assert solve_schedule(inputs, inputs, events, [11], desired, 0, 3, **kwargs)["status"] == "timeout"
    variables, _, digest = built[0].solver.write(tmp_path / "c.cnf")
    with open(tmp_path / "c.out", "w") as handle:
        subprocess.run([solver, "-q", str(tmp_path / "c.cnf")], stdout=handle, check=False)
    status, model = read_model(tmp_path / "c.out", variables)
    assert status == expected
    if status == "SATISFIABLE":
        with recording(model) as again:
            found = solve_schedule(inputs, inputs, events, [11], desired, 0, 3, **kwargs)
        assert again[0].solver.write(tmp_path / "d.cnf")[2] == digest
        assert [event["kind"] for event in found["events"]] == ["ccz"]
        assert not verify_schedule(inputs, inputs, events, desired, found)["rows"]
