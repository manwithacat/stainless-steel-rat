import json
from types import SimpleNamespace

import pytest

from ssr.components.common import K, sha
from ssr.proofs.runner import certify
from ssr.proofs.toolchain import readiness
from ssr.workbench.investigate import run


def trial(tmp_path, label, cap=6, census=True):
    src = tmp_path / "source.kmb"
    if not src.exists():
        K.write_kmb(
            str(src),
            [49, 49],
            dict(qqq0=[0, 0], qqq1=[1, 1], qqq2=[3, 4]),
            registers=[("selection", [(True, i) for i in range(3)])],
            num_qubits=5,
        )
    return run(
        SimpleNamespace(
            workflow="address-cache",
            source=src,
            expected_sha256=sha(src),
            out=tmp_path / label,
            limit=1,
            qubit_cap=cap,
            census_only=census,
        )
    )


def test_cap_and_census(tmp_path):
    assert trial(tmp_path, "cap", 5)["status"] == "width_cap"
    r = trial(tmp_path, "census")
    assert r["status"] == "eligible" and r["selected_pairs"] == 1
    assert not (tmp_path / "census/build/child.kmb").exists()


@pytest.mark.parametrize(
    "different,dirty", [(False, False), (True, False), (False, True)]
)
def test_replay_rechecks_both_products_and_clean_target(tmp_path, different, dirty):
    if not readiness()["address_cache_ready"]:
        pytest.skip("requires pinned Lean and LRAT solver")
    r = trial(tmp_path, "trial", census=False)
    assert r["static_ccx_removed"] == 1 and r["task_admission"] == "PENDING"
    if not (different or dirty):
        return
    # Reseal a syntactically correct splice for a false second predicate.
    from ssr.qhdl import edit as E

    src = tmp_path / "altered.kmb"
    registers = [("selection", [(True, i) for i in range(3)])]
    if dirty:
        registers.append(("dirty", [(True, 4)]))
    K.write_kmb(
        str(src),
        [49, 49],
        dict(qqq0=[0, 0], qqq1=[1, 2 if different else 1], qqq2=[3, 4]),
        registers=registers,
        num_qubits=5,
    )
    child = tmp_path / "altered-child.kmb"
    script = (tmp_path / "trial/build/edit.qed").read_text()
    m = E.edit_file(str(src), script, str(child))
    rec = json.loads((tmp_path / "trial/build/decision.json").read_text())
    rec.update(source_sha256=sha(src), child_sha256=sha(child), hunks=m["hunks"])
    path = tmp_path / "resealed.json"
    path.write_text(json.dumps(rec))
    with pytest.raises(ValueError, match="exit 10"):
        certify(src, child, path, tmp_path / "rejected")


@pytest.mark.parametrize("obstruction", ["none", "phase_read", "dirty"])
def test_borrowed_wire_preserves_interior_phase_and_is_clean(tmp_path, obstruction):
    from ssr.qhdl import edit as E

    if not readiness()["address_cache_ready"]:
        pytest.skip("requires pinned Lean and LRAT solver")
    # Only q5 is idle at both endpoints. A phase read alone disqualifies it.
    src = tmp_path / "loan.kmb"
    dirty = obstruction == "dirty"
    phase = obstruction == "phase_read"
    ops = ([0x11] if dirty else []) + [49] + ([0x10] if phase else []) + [49]
    K.write_kmb(
        str(src),
        ops,
        dict(q0=[5] if dirty or phase else [], qqq0=[0, 0], qqq1=[1, 1], qqq2=[3, 4]),
        registers=[("input", [(True, i) for i in (0, 1, 2)])],
        num_qubits=6,
    )
    args = SimpleNamespace(
        workflow="address-cache",
        source=src,
        expected_sha256=sha(src),
        out=tmp_path / "run",
        limit=1,
        qubit_cap=6,
        census_only=False,
        borrow=True,
    )
    r = run(args)
    if not (dirty or phase):
        assert r["status"] == "certified" and r["static_ccx_removed"] == 1
        assert json.loads((args.out / "proof/verified.json").read_text())[
            "cache_wires"
        ] == [5]
        return
    # Reseal both binaries so the checker has to detect the semantic violation.
    assert r["status"] == "scoped_miss"
    a = int(dirty)
    b = a + 1 + int(phase)
    child = tmp_path / "altered.kmb"
    m = E.edit_file(
        str(src),
        f"replace {a} => CCX q0 q1 q3; CX q3 q5\nreplace {b} => CX q5 q4; CX q4 q5\n",
        str(child),
    )
    record = dict(
        schema="ssr-address-cache/1",
        status="constructed",
        pairs=[[a, b]],
        loans=[5],
        hunks=m["hunks"],
        source_sha256=sha(src),
        child_sha256=sha(child),
    )
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="source accesses" if phase else "exit 10"):
        certify(src, child, path, tmp_path / "failed")
