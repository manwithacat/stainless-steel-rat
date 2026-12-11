"""Construction, proof replay and deliberately resealed counterexamples."""
import json
from subprocess import TimeoutExpired
from types import SimpleNamespace

import pytest

from ssr.components import view
from ssr.components.common import K, sha
from ssr.components.materialize import materialize
from ssr.proofs.runner import certify
from ssr.proofs.toolchain import readiness
from ssr.rules.measured_uncompute import build, scratch_record
from ssr.workbench.investigate import run


@pytest.mark.parametrize("has_prefix", [True, False])
def test_sweep_keeps_last_certified_child_after_a_smaller_timeout(tmp_path, monkeypatch, has_prefix):
    from ssr.workbench import investigate
    from ssr.workbench.measured_sweep import sweep

    source = tmp_path / "parent"
    source.write_bytes(b"source")
    limits = []

    def attempt(args):
        args.out.mkdir()
        limits.append(args.limit)
        if has_prefix and len(limits) == 1:
            child = args.out/"child"
            child.write_bytes(b"certified test child")
            return dict(status="certified", candidate="child", candidate_sha256=sha(child),
                        static_ccx_removed=1, eligible_sites=1)
        (args.out/"build").mkdir()
        (args.out/"build/decision.json").write_text(json.dumps({"sites":list(range(args.limit))}))
        (args.out/"failure.json").write_text("{}")
        raise ValueError("proof failed") from TimeoutExpired("checker", 300)

    monkeypatch.setattr(investigate, "run", attempt)
    args = SimpleNamespace(max_rounds=3, expected_sha256=sha(source), limit=64, max_toggles=4)
    result = sweep(args, source, tmp_path, sha(source))
    assert limits == ([64,64,16] if has_prefix else [64,16])
    assert result["stop_reason"] == "proof_timeout" and result["rounds"] == int(has_prefix)
    if has_prefix:
        assert result["status"] == "certified" and sha(tmp_path/result["candidate"]) == result["candidate_sha256"]
    else:
        assert result["status"] == "proof_limited" and "candidate" not in result


def test_sweep_propagates_proof_rejection(tmp_path, monkeypatch):
    from ssr.workbench import investigate
    from ssr.workbench.measured_sweep import sweep
    source = tmp_path/"parent"
    source.write_bytes(b"parent")
    def reject(args):
        raise ValueError("counterexample")
    monkeypatch.setattr(investigate, "run", reject)
    args = SimpleNamespace(max_rounds=1, expected_sha256=sha(source), limit=64, max_toggles=4)
    with pytest.raises(ValueError, match="counterexample"):
        sweep(args,source,tmp_path,sha(source))

PAIR = ["CCX q0 q1 q2", "CCX q1 q0 q2"]


def circuit(path, ops):
    view.write_module(path, [view.parse(op) for op in ops], [0, 1])
    return path


def test_record_allocation_and_named_bits(tmp_path):
    # b0 is named, b1 is read-only, b3 is written. b2 is the only private hole.
    path = tmp_path / "records.kmb"
    K.write_kmb(str(path), [0x91, 0x40], {"q0": [1], "bc": [1], "b0": [3]},
                registers=[("result", [(False, 0)])])
    assert scratch_record(K.read(str(path))) == dict(bit=2, source_bits=4, unused_unnamed=1, appended=False)


def test_match_safety_and_scope(tmp_path):
    src = circuit(tmp_path / "src", ["CCX q0 q1 q2", "X q2 if b0", "CCX q0 q1 q2"])
    assert build(src, tmp_path / "miss", 1, sha(src))["status"] == "scoped_miss"
    src = circuit(tmp_path / "guard", [*PAIR[:1], "PUSH_CONDITION if b0", PAIR[1], "POP_CONDITION"])
    assert build(src, tmp_path / "guard-miss", 1, sha(src))["status"] == "scoped_miss"
    with pytest.raises(ValueError, match="1..512"):
        build(src, tmp_path / "bad", 0, sha(src))


@pytest.mark.parametrize("prefix,expected_record,appended", [([], 0, True), (["BIT_STORE1 b1"], 0, False)])
def test_measured_workflow(tmp_path, prefix, expected_record, appended):
    if not readiness()["measured_uncompute_ready"]:
        pytest.skip("requires the pinned Lean and LRAT-capable solver")
    src = circuit(tmp_path / "src", prefix + PAIR * 2)
    out = tmp_path / "run"
    result = run(SimpleNamespace(workflow="measured-uncompute", census_only=False, max_toggles=4, mode="pure", source=src, out=out,
                                 expected_sha256=sha(src), limit=2))
    assert result["eligible_sites"] == result["static_ccx_removed"] == 2
    assert result["scratch"]["bit"] == expected_record
    assert result["scratch"]["appended"] is appended
    assert result["status"] == "certified" and result["task_admission"] == "PENDING"
    proof = json.loads((out / "proof/verified.json").read_text())
    assert proof["child_sha256"] == sha(out / result["candidate"])
    assert proof["sites"] == [1 + len(prefix), 3 + len(prefix)]


@pytest.mark.parametrize("body", [
    "HMR q2 b0; BIT_STORE0 b0",
    "HMR q2 b0; CZ q0 q1; BIT_STORE0 b0",
    "HMR q2 b0; CZ q0 q1 if b0",
    "HMR q2 b1; CZ q0 q1 if b1; BIT_STORE0 b1",
])
def test_rejects_missing_repair_clear_or_live_record(tmp_path, body):
    src = circuit(tmp_path / "src", [*PAIR, "X q1 if b1"])
    rec = build(src, tmp_path / "build", 1, sha(src))
    bad = tmp_path / "wrong"
    rec["materialization"] = materialize(src, f"replace 1 => {body}\n", bad)
    forged = tmp_path / "forged"
    forged.write_text(json.dumps(rec))
    with pytest.raises(ValueError, match="emitted operations"):
        certify(src, bad, forged, tmp_path / "rejected")
    assert not (tmp_path / "rejected/verified.json").exists()


def test_rejects_false_predicate_even_with_correct_spelling(tmp_path):
    if not readiness()["measured_uncompute_ready"]:
        pytest.skip("requires the pinned Lean and LRAT-capable solver")
    src = circuit(tmp_path / "src", PAIR)
    rec = build(src, tmp_path / "build", 1, sha(src))
    bad = tmp_path / "wrong"
    rec.update(sites=[dict(op=0, qubits=[0, 1, 2])],
               materialization=materialize(src, "replace 0 => HMR q2 b0; CZ q0 q1 if b0; BIT_STORE0 b0\n",
                                           bad, append_record=True))
    forged = tmp_path / "forged"
    forged.write_text(json.dumps(rec))
    with pytest.raises(ValueError, match="exit 10"):
        certify(src, bad, forged, tmp_path / "rejected")


def test_borrow_only_after_a_definite_clear(tmp_path):
    def plan(name, ops, sites):
        src = circuit(tmp_path / name, ops)
        return scratch_record(K.read(str(src)), sites)
    prefix = ["BIT_STORE1 b0", "BIT_STORE0 b0"]
    assert plan("clean", prefix + PAIR, [3])["known_zero_at_sites"]
    guarded = ["BIT_STORE1 b0", "PUSH_CONDITION if b0", "BIT_STORE0 b0", "POP_CONDITION"]
    assert plan("guarded", guarded + PAIR, [5])["appended"]
    assert plan("once-dirty", PAIR + ["BIT_STORE1 b0"] + PAIR + ["BIT_STORE0 b0"], [1, 4])["appended"]
    assert plan("late-write", PAIR + ["BIT_STORE1 b0"], [1])["known_zero_at_sites"]


def test_repeat_uses_one_record_and_replays(tmp_path):
    if not readiness()["measured_uncompute_ready"]:
        pytest.skip("requires pinned proof tools")
    src = circuit(tmp_path / "src", PAIR * 2)
    parent = build(src, tmp_path / "first", 1, sha(src))
    child = tmp_path / "first/child.kmb"
    assert parent["scratch"]["appended"]
    batch = build(child, tmp_path / "second", 1, sha(child))
    proof = certify(child, tmp_path / "second/child.kmb", tmp_path / "second/decision.json", tmp_path / "proof")
    assert proof["scratch"] == batch["scratch"] == dict(bit=0, source_bits=1, unused_unnamed=0,
                                                       appended=False, known_zero_at_sites=True)


def test_residual_requires_the_actual_wire_value(tmp_path):
    if not readiness()["measured_uncompute_ready"]:
        pytest.skip("requires pinned proof tools")
    src = tmp_path / "src"
    ops = ["CCX q0 q1 q3", "CX q2 q3", "CCX q1 q0 q3"]
    view.write_module(src, [view.parse(op) for op in ops], [0, 1, 2])
    assert build(src, tmp_path / "pure", 1, sha(src))["status"] == "scoped_miss"
    result = build(src, tmp_path / "residual", 1, sha(src), "resident-residual")
    assert result["sites"] == [dict(op=2, qubits=[1, 0, 3], witness=2)]
    proof = certify(src, tmp_path / "residual/child.kmb", tmp_path / "residual/decision.json", tmp_path / "proof")
    assert proof["branch_theorem"] == "MeasuredUncompute.residual_pair"
    # Reseal both the witness and the byte-identical pair of CX spellings on
    # another wire. Only the reachable-state obligation can refute this edit.
    result["sites"][0]["witness"] = 1
    wrong = tmp_path / "wrong"
    script = (tmp_path/"residual/edit.qed").read_text().replace("CX q2 q3", "CX q1 q3")
    result["materialization"] = materialize(src, script, wrong, append_record=True)
    receipt = tmp_path / "forged"
    receipt.write_text(json.dumps(result))
    with pytest.raises(ValueError, match="exit 10"):
        certify(src, wrong, receipt, tmp_path / "rejected")


def test_known_zero_record_cannot_be_forged(tmp_path):
    src = circuit(tmp_path / "src", ["BIT_STORE1 b0", *PAIR, "X q0 if b0"])
    rec = build(src, tmp_path / "build", 1, sha(src))
    assert rec["scratch"]["appended"]
    rec["scratch"].update(bit=0, appended=False, known_zero_at_sites=True)
    wrong = tmp_path / "wrong"
    script = (tmp_path/"build/edit.qed").read_text().replace("b1", "b0")
    rec["materialization"] = materialize(src, script, wrong)
    forged = tmp_path / "forged"
    forged.write_text(json.dumps(rec))
    with pytest.raises(ValueError, match="incorrect private record"):
        certify(src, wrong, forged, tmp_path / "rejected")


def test_inconclusive_projection_falls_back_to_full_graph(tmp_path):
    from ssr.proofs.check_product_value import Graph, check_mismatches, encode
    from ssr.proofs.cone import parity_definitions

    if not readiness()["measured_uncompute_ready"]:
        pytest.skip("requires pinned proof tools")
    graph = Graph()
    control = graph.node("free")
    # Dropping the ITE definition permits a spurious counterexample.
    value = graph.node("ite", control, 1, 0)
    mismatch = graph.node("xor", value, control)
    roots = [mismatch]
    cut = encode(graph, roots, parity_definitions(graph, roots)).splitlines()[1:]
    full = encode(graph, roots).splitlines()[1:]
    assert set(cut) < set(full)
    result = check_mismatches(graph, roots, tmp_path)
    assert result["projection"] == "full_graph_after_inconclusive_cut"
    assert result["proof_sha256"] == sha(tmp_path / result["proof_path"])


def test_census_only_needs_no_solver(tmp_path, monkeypatch):
    src = circuit(tmp_path / "src", PAIR)
    monkeypatch.setenv("PATH", "")
    result = run(SimpleNamespace(workflow="measured-uncompute", source=src, out=tmp_path/"scan",
                                 census_only=True, max_toggles=4, mode="pure", expected_sha256=sha(src), limit=1))
    assert result["status"] == "eligible" and result["eligible_sites"] == 1
    assert not (tmp_path/"scan/build/child.kmb").exists()
    assert not (tmp_path/"scan/proof").exists()


def test_affine_budget_and_signed_toggle_replay(tmp_path):
    if not readiness()["measured_uncompute_ready"]:
        pytest.skip("requires pinned proof tools")
    src = tmp_path/"src"
    ops = ["CCX q0 q1 q4", "X q4", "CX q2 q4", "CX q3 q4", "CCX q0 q1 q4"]
    view.write_module(src, [view.parse(op) for op in ops], range(4))
    low = build(src, tmp_path/"low", 1, sha(src), "affine-residual", max_toggles=2)
    assert low["status"] == "scoped_miss" and low["over_budget"] == 1
    rec = build(src, tmp_path/"fit", 1, sha(src), "affine-residual", max_toggles=3)
    assert rec["sites"][0]["witness"] == {"wires": [2, 3], "inverted": True}
    proof = certify(src, tmp_path/"fit/child.kmb", tmp_path/"fit/decision.json", tmp_path/"proof")
    assert proof["branch_theorem"] == "MeasuredUncompute.affine_pair"
    wrong = tmp_path/"wrong"
    script = (tmp_path/"fit/edit.qed").read_text().replace("CX q2 q4; ", "", 1)
    rec["materialization"] = materialize(src, script, wrong, append_record=True)
    receipt = tmp_path/"forged"
    receipt.write_text(json.dumps(rec))
    with pytest.raises(ValueError, match="emitted operations"):
        certify(src, wrong, receipt, tmp_path/"rejected")


@pytest.mark.parametrize("round_limit,expected,stop", [(1, 1, "round_limit"), (3, 2, "no_eligible_edits")])
def test_sweep_binds_chain_and_stops(tmp_path, round_limit, expected, stop):
    if not readiness()["measured_uncompute_ready"]:
        pytest.skip("requires pinned proof tools")
    src = circuit(tmp_path/"src", PAIR * 2)
    out = tmp_path/"sweep"
    result = run(SimpleNamespace(workflow="measured-sweep", source=src, out=out, limit=1,
                                 expected_sha256=sha(src), max_toggles=4, max_rounds=round_limit))
    assert result["status"] == "certified" and result["stop_reason"] == stop
    assert result["rounds"] == result["static_ccx_removed"] == expected
    current = sha(src)
    for attempt in result["attempts"]:
        receipt = out / attempt["decision"]
        assert sha(receipt) == result["receipts"][attempt["decision"]]
        stage = json.loads(receipt.read_text())
        assert stage["source_sha256"] == current
        if stage["status"] == "certified":
            current = stage["candidate_sha256"]
    assert current == result["candidate_sha256"] == sha(out / result["candidate"])
