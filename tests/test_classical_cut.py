import json
from types import SimpleNamespace

import pytest

from ssr.components import view
from ssr.components.common import K, sha
from ssr.proofs.classical_cut import compare, run


def circuit(path, gates, n):
    view.write_module(path, [view.parse(g) for g in gates], range(n))
    return path


def contract(a,b,inputs,zero):
    return dict(schema="ssr-classical-cut/1",source_sha256=sha(a),child_sha256=sha(b),
                inputs=inputs,zero_on_entry=zero,source_cut=[0,len(K.read(a).op_types)],
                child_cut=[0,len(K.read(b).op_types)])


def test_classical_cut_all_wires_and_first_counterexample(tmp_path):
    a = circuit(tmp_path/"a.kmb", ["CCX q0 q1 q3", "CX q3 q2", "CCX q0 q1 q3"], 4)
    b = circuit(tmp_path/"b.kmb", ["CCX q0 q1 q2"], 4)
    spec = contract(a,b,[0,1,2],[3])
    result = compare(a,b,spec)
    assert (result["status"],result["input_assignments"],result["source_toffoli_like"],
            result["child_toffoli_like"]) == ("equivalent",8,2,1)
    result = compare(a,b,dict(spec,source_cut=[0,2]))
    assert result["differing_assignments"] == 2
    assert result["witness"] == {"input_bits":[1,1,0],"differences":[{"wire":3,"source":1,"child":0}]}
    with pytest.raises(ValueError,match="undeclared"):
        compare(a,b,dict(spec,zero_on_entry=[]))
    with pytest.raises(ValueError,match="hashes"):
        compare(a,b,dict(spec,child_sha256=sha(a)))


@pytest.mark.parametrize("n",range(17))
def test_widths_and_empty_cut(tmp_path,n):
    a = circuit(tmp_path/"a.kmb", ["X q0","X q0"], max(1,n))
    spec = contract(a,a,list(range(n)), [] if n else [0])
    result = compare(a,a,dict(spec,child_cut=[0,0]))
    assert result["status"] == "equivalent" and result["input_assignments"] == 1<<n


def test_cut_rejects_phase_guard_and_overwrite(tmp_path):
    a = circuit(tmp_path/"phase.kmb", ["Z q0"], 1)
    with pytest.raises(ValueError,match="contract"):
        compare(a,a,contract(a,a,[0],[]))
    b = tmp_path/"guard.kmb"
    K.write_kmb(b,[K.PUSH_CONDITION,0x11,K.POP_CONDITION],dict(bc=[0],q0=[0]))
    spec = contract(b,b,[0],[])
    with pytest.raises(ValueError,match="inside a classical condition"):
        compare(b,b,dict(spec,source_cut=[1,2]))
    spec.update(source_cut=[3,3],child_cut=[3,3])
    path = tmp_path/"contract.json"
    path.write_text(json.dumps(spec))
    args = SimpleNamespace(source=b,child=b,contract=path,out=tmp_path/"result.json")
    assert run(args)["status"] == "equivalent"
    with pytest.raises(FileExistsError):
        run(args)
