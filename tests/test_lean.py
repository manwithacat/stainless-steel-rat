"""Exercise public proof workflows, including receipt tampering and tool absence."""
import json
from types import SimpleNamespace

import pytest

from ssr.components import cli, view
from ssr.components.common import sha
from ssr.components.materialize import materialize
from ssr.proofs.runner import certify
from ssr.proofs.toolchain import readiness
from ssr.rules import dirty_conjunction, product_value
from ssr.workbench.investigate import run


DIRTY = ["CX q0 q2", "CCX q1 q2 q3", "CX q0 q2", "CCX q2 q1 q3"]


def circuit(path, ops, named=range(5)):
    view.write_module(path, [view.parse(s) for s in ops], named)
    return path


def test_math_catalog_without_local_specializations(monkeypatch):
    from ssr.proofs import literature

    monkeypatch.setenv("PATH", "")
    assert "local_checks" not in literature.sources("invsqrt")
    with pytest.raises(FileNotFoundError):
        literature.sources("invsqrt", check_local=True)
    monkeypatch.setattr(literature, "COMPANIONS", {})
    assert literature.sources("dqi", check_local=True)["local_checks"] == {"status": "no_companions", "proofs": []}


def test_upstream_audit_rejects_unpinned_sources_and_untrusted_axioms(tmp_path):
    import subprocess
    from ssr.proofs import literature

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    nested = tmp_path / "wrong-root"
    nested.mkdir()
    with pytest.raises(ValueError, match="wrong source revision"):
        literature.sources("dqi", upstream_checkout=nested)
    with pytest.raises(ValueError, match="sorryAx"):
        literature.read_axioms("'Fake' depends on axioms: [sorryAx]", "Fake")
    with pytest.raises(RuntimeError, match="did not report"):
        literature.read_axioms("'Unrelated' does not depend on any axioms", "Fake")


def test_upstream_kernel_replay_requires_checker_success_and_exact_module(tmp_path, monkeypatch):
    from ssr.proofs import literature

    module = "TauCeti.Example"
    result = SimpleNamespace(returncode=0, stdout=f"replaying {module}.Other\n", stderr="")

    def checker(cmd, **kwargs):
        assert cmd == ["elan", "run", literature.UPSTREAM_TOOLCHAIN, "lake", "env",
                       "leanchecker", "--verbose", module]
        assert kwargs["cwd"] == tmp_path
        return result

    monkeypatch.setattr(literature.subprocess, "run", checker)
    with pytest.raises(RuntimeError, match="did not report"):
        literature.replay_upstream_modules(tmp_path, [module])
    result.stdout = f"replaying {module}\n"
    result.returncode = 1
    with pytest.raises(RuntimeError, match="kernel replay failed"):
        literature.replay_upstream_modules(tmp_path, [module])
    result.returncode = 0
    assert literature.replay_upstream_modules(tmp_path, [module])["modules"] == [
        {"requested": module, "replayed": [module]}]
    with pytest.raises(ValueError, match="prepared checkout"):
        literature.sources("dqi", replay_modules=True)


def test_math_replay_checks_the_named_theorem_and_its_axioms(tmp_path):
    from ssr.proofs.literature import check_companion, sources

    if not readiness()["lean_version"]:
        pytest.skip("install the pinned Lean toolchain for replay")
    proofs = sources("invsqrt", check_local=True)["local_checks"]["proofs"]
    assert {p["theorem"] for p in proofs} == {"Rat.Newton.implemented_defect", "Rat.Newton.offset_improves_iff",
                                               "Rat.PartialAccumulator.hoist", "Rat.SymmetricSquare.truncated_square"}
    dqi = sources("dqi", check_local=True)["local_checks"]["proofs"]
    assert [(p["source_declaration"], p["theorem"]) for p in dqi] == [
        ("TauCeti.euclideanDual_grsCode", "Rat.SyndromeProjection.shift_phase"),
        ("TauCeti.FiniteField.exists_apply_mul_self_eq", "Rat.DQIFourProduct.contract"),
        ("TauCeti.FiniteField.exists_apply_mul_self_eq", "Rat.DQIFourProduct.noThreeForBase"),
        ("TauCeti.FiniteField.exists_apply_mul_self_eq", "Rat.DQIFourProduct.reciprocalHyperplane"),
    ]
    chemistry = sources("chemistry", check_local=True)
    assert {p["theorem"] for p in chemistry["local_checks"]["proofs"]} == {
        "Rat.AddressPolynomial.reconstruct", "Rat.AddressPolynomial.outside_prefix", "Rat.EncodedCache.operand", "Rat.EncodedCache.changeFactor"
    }
    assert "real representing polynomial" in next(row["statement"] for row in chemistry["declarations"]
                                                   if row["repository"] == "TauCetiProject/TauCeti")
    proof = tmp_path / "Test.lean"
    proof.write_text("theorem example_ok : True := True.intro\n")
    assert check_companion(proof, "example_ok")["axioms"] == []
    with pytest.raises(RuntimeError, match="Lean could not check"):
        check_companion(proof, "absent")
    proof.write_text("axiom hidden : False\ntheorem unchecked : False := hidden\n")
    with pytest.raises(ValueError, match="hidden"):
        check_companion(proof, "unchecked")
    proof.write_text("theorem unchecked : False := by sorry\n")
    with pytest.raises(ValueError, match="sorryAx"):
        check_companion(proof, "unchecked")


def investigation(source, out, workflow):
    return run(SimpleNamespace(source=source, out=out, workflow=workflow, expected_sha256=None,
                               rule="reversible", limit=10))


def test_dirty_boundary_and_guards(tmp_path):
    source = circuit(tmp_path / "source", ["X q4"] + DIRTY)
    assert dirty_conjunction.first_match(source, block=2) == (1, (0, 1, 2, 3))
    guarded = circuit(tmp_path / "guard", ["PUSH_CONDITION if b0", *DIRTY, "POP_CONDITION"])
    assert dirty_conjunction.first_match(guarded, block=2) is None
    alias = circuit(tmp_path / "alias", [s.replace("q1", "q0") for s in DIRTY])
    assert dirty_conjunction.first_match(alias) is None


@pytest.mark.parametrize("workflow", ["dirty-conjunction", "product-value"])
def test_certified_workflow_and_freshness(tmp_path, workflow):
    if not readiness()[workflow.replace("-", "_") + "_ready"]:
        pytest.skip("install pinned Lean and the solver required for this workflow")
    ops = DIRTY if workflow == "dirty-conjunction" else ["CCX q0 q1 q2", "CCX q0 q1 q3"]
    source = circuit(tmp_path / "in", ops, range(4) if workflow == "dirty-conjunction" else [0, 1])
    out = tmp_path / "run"
    result = investigation(source, out, workflow)
    assert result["status"] == "certified" and result["task_admission"] == "PENDING"
    proof = json.loads((out / "proof/verified.json").read_text())
    assert proof["receipt_sha256"] == sha(out / "build/decision.json")
    assert proof["source_sha256"] == sha(source)
    assert proof["child_sha256"] == sha(out / result["candidate"])
    if workflow == "product-value":
        assert proof["proof_format"] == "binary LRAT"
        assert proof["proof_bytes"] == (out / "proof" / proof["proof_path"]).stat().st_size
    with pytest.raises(FileExistsError):
        certify(source, out / result["candidate"], out / "build/decision.json", out / "proof")
    assert not (out / "proof/failure.json").exists()


def test_missing_tool_and_scoped_miss(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    assert not readiness()["dirty_conjunction_ready"]
    src = circuit(tmp_path / "empty", ["X q0"])
    assert investigation(src, tmp_path / "miss", "dirty-conjunction")["status"] == "scoped_miss"
    src = circuit(tmp_path / "match", DIRTY)
    with pytest.raises(ValueError, match="elan"):
        investigation(src, tmp_path / "bad", "dirty-conjunction")
    assert (tmp_path / "bad/proof/failure.json").exists()
    assert not (tmp_path / "bad/proof/verified.json").exists()


def test_fanout_resealed_outside_edit(tmp_path):
    ops = ["X q4", "CCX q0 q1 q2", "CCX q0 q1 q3"]
    src = circuit(tmp_path / "src", ops)
    receipt, child = tmp_path / "receipt", tmp_path / "child"
    assert cli.main(["fanout", "--source", str(src), "--start", "1", "--stop", "3",
                     "--out", str(receipt), "--emit-child", str(child)]) == 0
    rec = json.loads(receipt.read_text())
    wrong = circuit(tmp_path / "wrong", ["Z q4", "CX q2 q3", ops[1], "CX q2 q3"])
    rec["materialization"]["child_sha256"] = sha(wrong)
    receipt.write_text(json.dumps(rec))
    with pytest.raises(ValueError, match="reconstructed edit"):
        certify(src, wrong, receipt, tmp_path / "out")


def test_product_guard_cannot_be_a_proved_site(tmp_path):
    src = circuit(tmp_path / "src", ["CCX q0 q1 q2", "CCX q0 q1 q3",
                                      "PUSH_CONDITION if b0", "X q4", "POP_CONDITION"], [0, 1])
    rec = product_value.build(src, tmp_path / "build")
    wrong = tmp_path / "wrong"
    rec["materialization"] = materialize(src, "replace 1 => CX q2 q3\ndelete 2\ndelete 4\n", wrong)
    rec["events"]["reversible"] += [{"op": 2}, {"op": 4}]
    receipt = tmp_path / "forged"
    receipt.write_text(json.dumps(rec))
    with pytest.raises(ValueError, match="outside the translated"):
        certify(src, wrong, receipt, tmp_path / "out")


def test_dirty_resealed_wrong_target(tmp_path):
    src = circuit(tmp_path / "src", DIRTY)
    wrong = tmp_path / "wrong"
    rec = dict(schema="ssr-dirty-conjunction/1", start=0, status="constructed", source_sha256=sha(src),
               materialization=materialize(src, "replace 0:4 => CCX q0 q1 q2\n", wrong))
    receipt = tmp_path / "forged"
    receipt.write_text(json.dumps(rec))
    with pytest.raises(ValueError, match="reconstructed edit"):
        certify(src, wrong, receipt, tmp_path / "out")


def test_solver_rejects_resealed_wrong_toggle(tmp_path):
    if not readiness()["product_value_ready"]:
        pytest.skip("requires the installed LRAT solver")
    src = circuit(tmp_path / "src", ["CCX q0 q1 q2", "CCX q0 q1 q3"], [0, 1])
    rec = product_value.build(src, tmp_path / "build")
    wrong = tmp_path / "wrong"
    rec["materialization"] = materialize(src, "replace 1 => CX q0 q3\n", wrong)
    receipt = tmp_path / "forged"
    receipt.write_text(json.dumps(rec))
    with pytest.raises(ValueError, match="exit 10"):
        certify(src, wrong, receipt, tmp_path / "out")
    assert not (tmp_path / "out/verified.json").exists()


def test_fanout_theorem_from_decoded_child(tmp_path):
    if not readiness()["shared_fanout_ready"]:
        pytest.skip("requires the pinned Lean")
    src = circuit(tmp_path / "src", ["CCX q0 q1 q2", "Z q2", "CCX q1 q0 q3"])
    receipt, child = tmp_path / "receipt", tmp_path / "child"
    assert cli.main(["fanout", "--source", str(src), "--start", "0", "--stop", "3",
                     "--out", str(receipt), "--emit-child", str(child)]) == 0
    proof = certify(src, child, receipt, tmp_path / "out")
    assert proof["backend"] == "shared-fanout" and proof["child_sha256"] == sha(child)


@pytest.mark.parametrize("fallback", [False, True])
def test_external_store_proof_remains_readable_after_projection(tmp_path, monkeypatch, fallback):
    from ssr.proofs.check_product_value import Graph, check_mismatches

    if not readiness()["product_value_ready"]:
        pytest.skip("requires Lean and CaDiCaL")
    store, run_dir = tmp_path / "raw", tmp_path / "report"
    run_dir.mkdir()
    monkeypatch.setenv("SSR_PROOF_STORE", str(store))
    g = Graph()
    bit = g.node("free")
    copied = g.node("ite", bit, 1, 0) if fallback else bit
    result = check_mismatches(g, [g.node("xor", copied, bit)], run_dir)
    proof = run_dir / result["proof_path"]
    assert proof.is_symlink() and proof.resolve(strict=True).is_relative_to(store)
    assert sha(proof) == result["proof_sha256"]
    origin = json.loads(proof.resolve().with_name("origin.json").read_text())
    assert origin["solver_status"] == "unsat" and origin["exit_code"] == 20
    assert origin["proof_bytes"] == result["proof_bytes"]
    assert result["projection"] == ("full_graph_after_inconclusive_cut" if fallback else "unsat")
    assert len(list(store.glob("*/origin.json"))) == (2 if fallback else 1)


def test_external_store_keeps_partial_solver_trace(tmp_path, monkeypatch):
    from pathlib import Path
    import subprocess
    from ssr.proofs.check_product_value import Graph, solve_mismatch

    store, run_dir = tmp_path / "raw", tmp_path / "report"
    run_dir.mkdir()
    monkeypatch.setenv("SSR_PROOF_STORE", str(store))

    def timeout(command, **kwargs):
        raw = Path(command[-1])
        assert raw.is_relative_to(store)
        raw.write_bytes(b"partial")
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(subprocess.TimeoutExpired):
        solve_mismatch(Graph(), [0], run_dir, "cadical", 1)
    proof = run_dir / "mismatch.lrat"
    assert proof.is_symlink() and proof.read_bytes() == b"partial"
    origin = json.loads(proof.resolve().with_name("origin.json").read_text())
    assert origin["solver_status"] == "timed_out" and origin["proof_bytes"] == 7


def test_direct_proof_uses_project_store(tmp_path, monkeypatch):
    from ssr.proofs.check_product_value import Graph, check_mismatches, proof_store

    project = tmp_path / "project"
    caller = project / "scripts"
    caller.mkdir(parents=True)
    config = project / "pyproject.toml"
    config.write_text('[tool.ssr]\nproof-store = "work/proofs"\n')
    monkeypatch.chdir(caller)
    monkeypatch.delenv("SSR_PROOF_STORE", raising=False)
    store = project / "work/proofs"
    assert proof_store() == store
    if readiness()["product_value_ready"]:
        evidence = project / "outputs/proof"
        evidence.mkdir(parents=True)
        result = check_mismatches(Graph(), [0], evidence)
        proof = evidence / result["proof_path"]
        assert proof.is_symlink() and proof.resolve(strict=True).is_relative_to(store)
        assert sha(proof) == result["proof_sha256"]
    monkeypatch.setenv("SSR_PROOF_STORE", str(tmp_path / "override"))
    assert proof_store() == tmp_path / "override"
    monkeypatch.delenv("SSR_PROOF_STORE")
    (caller / "pyproject.toml").write_text("[project]\n")
    assert proof_store() is None
