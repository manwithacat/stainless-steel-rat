"""Whole-circuit survey and decision records (0.5)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np
import pytest

import kmb_fixture as fx
from ssr.core import decisions as D
from ssr.qhdl import exec as QE
from ssr.qhdl import kmb as K
from ssr.survey import engine as E
from ssr.survey.survey import summary, survey, survey_kmb

T_ANGLE = "angle128:" + format(1 << 125, "032x")        # an eighth of a turn
ROT_ANGLE = "angle128:" + format((1 << 125) + 12345, "032x")
OPS = [
    "CX q0 q2",                 # 0
    "CCX q0 q1 q3",             # 1  product x0 x1
    "CCX q4 q1 q5",             # 2  q4 is zero: zero product
    "Z_POW q3 " + T_ANGLE,      # 3
    "HMR q2 b0",                # 4
    "PUSH_CONDITION if b0",     # 5
    "CCX q0 q1 q3",             # 6  guarded; runs only where b0 = 1
    "POP_CONDITION",            # 7
    "CCX q0 q1 q3",             # 8  same product again (repeat)
    "Z_POW q0 " + ROT_ANGLE,    # 9
    "CCX q1 q0 q3",             # 10 same product, operands swapped (repeat)
    "HMR q3 b1",                # 11
]


@pytest.fixture()
def source(tmp_path):
    return fx.write_kmb(tmp_path / "c.kmb", OPS, num_qubits=7, num_bits=2,
                        registers=(("x", [(True, 0), (True, 1)]),))


def test_engine_matches_qhdl_exec_zero_draw(source):
    k = K.read(str(source))
    rows, cols, _ = E.build_inputs(k, "range", ranges=("x", 0, 3))
    rep = E.Replay(k, rows, cols, "zero", products=True).run()
    from ssr.qhdl import bitsim as B
    ops = [B.parse_line(t) for t in OPS if not t.startswith("Z_POW")]   # Z_POW does not change values
    sim = B.BitSim(ops, rows=np.arange(4), num_qubits=7, x_qubits=[0, 1], outcome="zero", count_toffoli=True).run()
    assert sum(rep.toffoli_rows) == sim.toffoli_rows
    assert sum(rep.zero_products) == 1
    assert rep.zpow_rows[0] == [0, 4, 4]


@pytest.mark.parametrize("rows", [64, 256, 257, 4096])
def test_sparse_product_keys_distinguish_rows(tmp_path, rows):
    # On 64-bit CPython, hash(1 << 61) == hash(1). These are different row functions.
    src = fx.write_kmb(tmp_path / "sparse.kmb",
                       ["CCX q0 q2 q3", "CCX q1 q2 q3", "CCX q0 q2 q3"],
                       num_qubits=4, num_bits=0, registers=(("x", [(True, q) for q in range(3)]),))
    values = np.full(rows, 4)
    values[0], values[61] = 5, 6
    r = survey_kmb(src, inputs=("arrays", {"x": values}), regions=[[0, 2, "a"], [2, 3, "b"]])
    assert r["regions"][0]["compute_once"]["distinct"] == 2
    co = r["totals"]["compute_once"]
    assert (co["distinct"], co["repeats"], co["products_in_several_regions"]) == (2, 1, 1)


def test_angle_classes(source):
    assert E.angle_classes(K.read(str(source))).tolist() == [1, 2]


def test_survey_regions_censuses(source):
    r = survey_kmb(source, regions=[[0, 5, "head"], [5, 12, "tail"]], inputs=("range", "x", 0, 3), outcome=7)
    head, tail = r["regions"]
    assert head["name"] == "head" and tail["ops"] == [5, 12]
    assert head["static"]["toffoli_like"] == 2 and tail["static"]["toffoli_like"] == 3
    assert tail["static"]["guarded_toffoli_like"] == 1
    assert head["static"]["tier"] == "static model" and head["replay"]["tier"] == "local prescreen"
    co = r["totals"]["compute_once"]
    assert co["zero_product"] == 1
    assert co["distinct"] == 1 and co["products_in_several_regions"] == 1
    assert co["repeats"] == co["nonzero"] - 1
    # q6 is never touched and zero throughout: free in both regions
    assert 6 in head["free_wires"]["free"] and 6 in tail["free_wires"]["free"]
    assert r["totals"]["static"]["zpow"] == {"clifford": 0, "t_like": 1, "rotation": 1}
    assert r["totals"]["width"]["is_global_width_lower_bound"] is False
    assert "local prescreen" in summary(r)


def test_survey_rejects_cut_inside_condition(source):
    with pytest.raises(ValueError, match="condition block"):
        survey_kmb(source, regions=[[0, 6, "a"], [6, 12, "b"]], inputs=("zero",))


def test_survey_auto_regions_and_family(source, tmp_path):
    r = survey_kmb(source, region_count=3, inputs=("random", 64, 1))
    cuts = [g["ops"][0] for g in r["regions"]]
    assert cuts[0] == 0 and all(c not in (6, 7) for c in cuts)
    fam = tmp_path / "fam"
    fam.mkdir()
    for i in range(2):
        (fam / f"angle_k_{i}.kmb").write_bytes(Path(source).read_bytes())
    out = survey(fam, inputs=("zero",), region_count=2)
    assert out["aggregate"]["members"] == 2
    assert out["aggregate"]["sum_static_toffoli_like"] == 10


def test_survey_arrays_with_classical_register(tmp_path):
    src = fx.write_kmb(tmp_path / "b.kmb", ["PUSH_CONDITION if b0", "CCX q0 q1 q2", "POP_CONDITION"],
                       num_qubits=3, num_bits=1, registers=(("x", [(True, 0), (True, 1)]), ("e", [(False, 0)])))
    r = survey_kmb(src, inputs=("arrays", {"x": np.array([3, 3, 1, 0]), "e": np.array([1, 0, 1, 1])}))
    assert r["totals"]["replay"]["mean_charged_toffolis"] == pytest.approx(3 / 4)


def test_survey_cli(source, tmp_path):
    out = tmp_path / "run"
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    p = subprocess.run([sys.executable, "-m", "ssr.rat", "survey", "--source", str(source), "--out", str(out),
                        "--inputs", "range:x:0:3", "--outcome", "zero", "--regions", "2"],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stdout + p.stderr
    data = json.loads((out / "survey.json").read_text())
    assert data["schema"] == "ssr-survey/1" and (out / "summary.txt").exists()
    assert {"ssr.survey.engine", "ssr.survey.survey"} <= data["backend_sha256"].keys()
    p = subprocess.run([sys.executable, "-m", "ssr.rat", "survey", "--source", str(source), "--out", str(out)],
                       capture_output=True, text=True, env=env)
    assert p.returncode != 0


PICKS = os.environ.get("SSR_SURVEY_PICKS")


@pytest.mark.skipif(not PICKS, reason="SSR_SURVEY_PICKS is not set to a directory holding invsqrt.kmb")
def test_invsqrt_pick_zero_draw_matches_exec():
    pytest.importorskip("kickmix")
    from ssr.crosscut import rule
    path = Path(PICKS) / "invsqrt.kmb"
    r = survey_kmb(path, inputs=("range", "x", 1, 3_133_452), outcome="zero", products=False, width=False)
    _, ops, ports = rule.source_ops(path)
    ref = QE.executed(ops, ports, r["source"]["qubits"], "zero")
    assert r["totals"]["replay"]["mean_charged_toffolis"] == pytest.approx(ref["mean"])


LEGACY = [
    {"grammar": "g1", "status": "sat", "budget_total_ccx": 13, "rows": 95, "table_sha256": "aa", "mode": "control",
     "witness": "w.json", "receipt": "r1.json", "receipt_sha256": "11", "solver_seconds": 1.5},
    {"grammar": "g1", "status": "unsat", "budget_total_ccx": 13, "rows": 95, "table_sha256": "aa", "mode": "perturbed",
     "receipt": "r2.json"},
    {"grammar": "g2", "status": "timeout", "budget_total_ccx": 12, "rows": 95, "table_sha256": "aa", "mode": "control",
     "receipt": "r3.json"},
    {"grammar": "g2", "status": "unsat", "budget": 11, "rows": 95, "table_sha256": "aa", "mode": "control",
     "receipt": "r4.json"},
    {"grammar": "g3", "status": "scoped_exact_refusal", "suffix_ccx_budget": 5, "problem_sha256": "pp",
     "scope": "chart 120", "receipt": "r5.json"},
]


def test_decisions_normalize_query_closed(tmp_path):
    path = tmp_path / "d.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in LEGACY))
    rows = D.load(path)
    assert [r.status for r in rows] == ["SAT", "UNSAT", "TIMEOUT", "UNSAT", "UNSAT"]
    assert rows[0].problem != rows[1].problem            # a perturbed control is a different problem
    assert rows[4].qualifier == "scoped" and rows[4].problem == "pp" and rows[4].budget == 5
    control = rows[0].problem
    assert D.closed(rows, control, "g2", 10).receipt == "r4.json"
    assert D.closed(rows, control, "g2", 12) is None      # TIMEOUT closes nothing
    assert D.closed(rows, control, "g1", 14).status == "SAT"
    assert D.closed(rows, "pp", "g3", 4) is None          # scoped refusal needs its cut
    assert D.closed(rows, "pp", "g3", 4, cut="chart 120").receipt == "r5.json"
    assert len(D.query(rows, status="UNSAT")) == 3
    new = D.append(tmp_path / "d.jsonl", dict(problem=D.problem_hash({"t": 1}), grammar="g4", status="UNSAT", budget=3))
    again = D.load(path)
    assert again[-1] == new and again[-1].schema == "ssr-decision/1"
    with pytest.raises(ValueError):
        D.Decision(problem="p", grammar="g", status="SAT")


def test_decisions_cli(tmp_path):
    path = tmp_path / "d.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in LEGACY))
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    p = subprocess.run([sys.executable, "-m", "ssr.rat", "decisions", "--records", str(path), "--status", "UNSAT"],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["matched"] == 3
