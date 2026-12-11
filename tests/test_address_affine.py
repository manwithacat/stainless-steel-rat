import json
from types import SimpleNamespace

import pytest

from ssr.components.common import K, sha
from ssr.components.materialize import materialize
from ssr.proofs.runner import certify
from ssr.proofs.toolchain import readiness
from ssr.rules import address_affine, product_value
from ssr.workbench.loader_family import run


def test_four_toggles_and_resealed_wrong_child(tmp_path):
    family = tmp_path / "parents"
    family.mkdir()
    source = family / "angle_k_0.kmb"
    registers = [("selection", [(True, i) for i in range(3)]), ("word_0", [(True, 8)])]
    # (a xor b)(a xor c) = a xor ab xor ac xor bc, including on a dirty target.
    K.write_kmb(str(source), [49]*3 + [33]*4 + [49],
                dict(qqq0=[0, 0, 1, 6], qqq1=[1, 2, 2, 7], qqq2=[3, 4, 5, 8],
                     qq0=[0, 1, 0, 2], qq1=[6, 6, 7, 7]), registers=registers)
    miss = family / "angle_k_1.kmb"
    K.write_kmb(str(miss), [33], dict(qq0=[1], qq1=[8]), registers=registers)
    (family / "submission.npz").write_bytes(b"preserve the opaque factorization bytes")
    assert not product_value.census(source, 1)["counts"].get("reversible")
    assert address_affine.census(source, 1)["counts"] == {"outside_span": 3, "address-affine": 1}
    if not readiness()["product_value_ready"]:
        pytest.skip("requires pinned Lean and LRAT solver")
    out = tmp_path / "family"
    result = run(SimpleNamespace(source=family, out=out, limit=1, census_only=False))
    assert result["static_ccx_removed"] == 1
    assert result["loaders"][0]["rule"] == "address-affine"
    assert sha(out / "submission/dfthcsos/angle_k_1.kmb") == sha(miss)
    assert sha(out / "submission/dfthcsos/submission.npz") == sha(family / "submission.npz")
    receipt = json.loads((out / "loader-0/build/decision.json").read_text())
    bad = tmp_path / "wrong.kmb"
    receipt["materialization"] = materialize(source, "replace 7 => CX q0 q8\n", bad)
    path = tmp_path / "resealed.json"
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="exit 10"):
        certify(source, bad, path, tmp_path / "reject")


def test_named_data_makes_control_unknown(tmp_path):
    k = tmp_path / "data.kmb"
    K.write_kmb(str(k), [49], dict(qqq0=[0], qqq1=[2], qqq2=[3]),
                registers=[("selection", [(True, 0)]), ("word_0", [(True, 2)])])
    assert address_affine.census(k, 4)["counts"] == {"unknown_controls": 1}
