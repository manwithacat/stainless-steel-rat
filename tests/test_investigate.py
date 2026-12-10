import json
from pathlib import Path
import subprocess
import sys

import pytest

import kmb_fixture as fx
from ssr.workbench.investigate import coverage
from ssr.tasks.source import sha


@pytest.mark.parametrize("runs, intervals", [
    ([], []), ([(4, 10)], []), ([(1, 5), (8, 12)], [(2, 4), (3, 9), (11, 14)]),
    ([(1, 3), (5, 6), (8, 12)], [(0, 12), (2, 8)]),
    ([(3, 6)], [(0, 3), (4, 5), (5, 6), (6, 8)]),
])
def test_loan_union_matches_independent_sets(runs, intervals):
    peaks = {op for a, b in runs for op in range(a, b)}
    loans = {op for a, b in intervals for op in range(a, b)}
    missing = peaks - loans
    assert coverage(runs, [dict(start=a, stop=b) for a, b in intervals]) == dict(
        covered_ops=len(peaks & loans), peak_ops=len(peaks), uncovered_ops=len(missing),
        first_uncovered_op=min(missing, default=None))


def run(mode, src, out, *extra):
    return subprocess.run([sys.executable, "-m", "ssr.rat", "investigate", mode,
                           "--source", str(src), "--out", str(out), *extra],
                          capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1], timeout=30)


@pytest.mark.parametrize("hit", [True, False])
def test_quick_candidate_or_scoped_miss(tmp_path, hit):
    # q3 starts zero and has no writes. q0 and q1 are public registers.
    gate = "CCX q3 q1 q2" if hit else "CCX q0 q1 q2"
    src = fx.write_kmb(tmp_path/"source.kmb", [gate, "X q1"], num_qubits=4, num_bits=0,
                       registers=(("x", [(True, 0), (True, 1)]),))
    out = tmp_path/"out with spaces"
    proc = run("quick", src, out, "--task", "dqi", "--build-first")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    r = json.loads(proc.stdout)
    assert r == json.loads((out/"decision.json").read_text())
    assert r["source_sha256"] == sha(src)
    assert r["status"] == ("candidate" if hit else "scoped_miss")
    for path, digest in r["receipts"].items():
        assert sha(out/path) == digest
    if hit:
        assert r["task_admission"] == "PENDING" and sha(out/r["candidate"]) == r["candidate_sha256"]
    else:
        assert r["task_admission"] == "NOT_RUN" and not (out/"child.kmb").exists()
    assert run("width", src, out).returncode != 0
    assert not (out/"failure.json").exists()


def test_failure_receipt(tmp_path):
    src = tmp_path/"bad.kmb"
    src.write_bytes(b"bad")
    out = tmp_path/"run"
    assert run("width", src, out).returncode != 0
    r = json.loads((out/"failure.json").read_text())
    assert r["status"] == "error" and r["source_sha256"] == sha(src)
    assert not (out/"decision.json").exists()



@pytest.mark.parametrize("gate", ["CCX", "CCZ", "CSWAP"])
@pytest.mark.parametrize("adjacent", [False, True])
def test_saved_pair_reproves_and_restores_exact_child(tmp_path, gate, adjacent):
    g = gate + " q0 q1 q2"
    registers = (("x", [(True, q) for q in range(4)]),)
    ops = [g, g, "X q3"] if adjacent else [g, "X q3", g]
    src = fx.write_kmb(tmp_path/"pair.kmb", ops, num_qubits=4, num_bits=0, registers=registers)
    control = fx.write_kmb(tmp_path/"expected.kmb", ["X q3"], num_qubits=4, num_bits=0, registers=registers)
    out = tmp_path/"run"
    p = run("quick", src, out, "--task", "invsqrt", "--build-first")
    assert p.returncode == 0, p.stdout
    assert json.loads(p.stdout)["rule"] == "disjoint-involution"
    assert (out/"child.kmb").read_bytes() == control.read_bytes()
    # The handle is JSON on both sides of the public CLI boundary. A new seal
    # validates its encoding, but the source must independently reproduce its event.
    from ssr.tasks import cli
    from argparse import Namespace
    h = json.loads((out/"scan/handle-0.json").read_text())
    h["event"]["signature"][1] = 3
    h["id"] = cli.seal(h)
    forged = out/"forged.json"
    cli.write(forged, h)
    with pytest.raises(ValueError, match="not reproduced"):
        cli.construct(Namespace(source=src, out=out/"recheck", handle=forged, words=None, emit_child=None))


def test_intervening_touch_blocks_pair(tmp_path):
    src = fx.write_kmb(tmp_path/"touch.kmb", ["CCX q0 q1 q2", "X q0", "CCX q0 q1 q2"],
                       num_qubits=3, num_bits=0, registers=(("x", [(True, q) for q in range(3)]),))
    p = run("quick", src, tmp_path/"out", "--task", "invsqrt", "--build-first")
    assert p.returncode == 0 and json.loads(p.stdout)["status"] == "scoped_miss"


def test_eligible_loan_covers_whole_peak(tmp_path):
    src = fx.write_kmb(tmp_path/"loan.kmb", ["CCX q0 q1 q2", "X q3", "X q3", "CCX q0 q1 q2"],
                       num_qubits=4, num_bits=0, registers=(("x", [(True, 0), (True, 1)]),))
    p = run("width", src, tmp_path/"out")
    assert p.returncode == 0, p.stdout
    r = json.loads(p.stdout)
    assert (r["handles"], r["peak"], r["covered_ops"], r["peak_ops"]) == (1, 4, 2, 2)
    assert r["status"] == "covers_peaks" and r["task_admission"] == "NOT_RUN"


@pytest.mark.parametrize("limit", [1, 1024])
def test_batch_preserves_live_and_guarded_effects(tmp_path, limit):
    # q3 starts zero. An X establishes a nonzero value. A guarded reset alone
    # cannot make it known zero again. Only the final unconditional reset does.
    ops = ["CCX q3 q0 q2", "CCZ q0 q3 q1", "CSWAP q3 q1 q2",
           "X q3", "CCX q0 q3 q2", "R q3 if b0", "CCZ q0 q1 q3",
           "R q3", "CCZ q3 q0 q1", "CSWAP q0 q3 q4", "X q0",
           "CCX q3 q1 q2 if b0", "PUSH_CONDITION if b0", "CCZ q0 q3 q2", "POP_CONDITION"]
    registers = (("x", [(True, q) for q in (0, 1, 2)]), ("history", [(False, 0)]))
    src = fx.write_kmb(tmp_path/"mixed.kmb", ops, num_qubits=5, num_bits=1, registers=registers)
    removable = [0, 1, 2, 8, 9, 11, 13][:limit]
    control = fx.write_kmb(tmp_path/"expected.kmb", [op for i, op in enumerate(ops) if i not in removable],
                           num_qubits=5, num_bits=1, registers=registers)
    out = tmp_path/"run"
    p = run("zero-batch", src, out, "--task", "dqi", "--limit", str(limit))
    assert p.returncode == 0, p.stdout
    r = json.loads(p.stdout)
    assert (r["matched"], r["selected"], r["truncated"]) == (7, len(removable), limit == 1)
    assert (out/"child.kmb").read_bytes() == control.read_bytes() and r["task_admission"] == "PENDING"
    for name, digest in r["receipts"].items():
        assert sha(out/name) == digest
    if limit == 1024:
        p = run("zero-batch", control, tmp_path/"clean", "--task", "dqi")
        assert p.returncode == 0 and json.loads(p.stdout)["status"] == "scoped_miss"
        assert not (tmp_path/"clean/child.kmb").exists()


def test_stage_width_then_resume_and_refuse_wrong_evidence(tmp_path):
    ops = ["CCX q0 q1 q2", "X q3", "X q3", "CCX q0 q1 q2"]
    regs = (("x", [(True, 0), (True, 1)]),)
    src = fx.write_kmb(tmp_path/"source.kmb", ops, num_qubits=4, num_bits=0, registers=regs)
    first = tmp_path/"first"
    stage = run("width", src, first, "--invoice-only")
    assert stage.returncode == 0, stage.stdout
    r = json.loads(stage.stdout)
    assert (r["status"], r["peak_ops"], r["covered_ops"]) == ("width_only", 2, None)
    previous = first/"width/result.json"
    complete = json.loads(run("width", src, tmp_path/"single").stdout)
    resumed = run("width", src, tmp_path/"second", "--width-invoice", str(previous))
    assert resumed.returncode == 0, resumed.stdout
    assert json.loads(resumed.stdout) == complete
    other = fx.write_kmb(tmp_path/"other.kmb", ops + ["X q0"], num_qubits=4, num_bits=0, registers=regs)
    assert "source/schema mismatch" in run("width", other, tmp_path/"wrong", "--width-invoice", str(previous)).stdout
    (first/"width/intervals.npz").write_bytes(b"tampered")
    assert "digest mismatch" in run("width", src, tmp_path/"tampered", "--width-invoice", str(previous)).stdout
