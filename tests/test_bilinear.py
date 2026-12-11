import json
from types import SimpleNamespace

import pytest

from ssr.components.common import K, sha
from ssr.proofs.bilinear import run, xor_map


def test_scratch_phase_and_symbolic_product():
    # q3 temporarily holds q0 AND q1; q2 receives the product.
    ops = [
        (0x31, 0, 1, 3),
        (0x21, 3, 2),
        (K.HMR, 3, 0),
        (K.PUSH_CONDITION, 0),
        (0x20, 0, 1),
        (K.POP_CONDITION,),
    ]
    assert xor_map(ops, [0], [1, 2], [3], 0) == [0, 1 << 4]
    with pytest.raises(ValueError, match="measurement phase"):
        xor_map(ops[:4] + ops[5:], [0], [1, 2], [3], 0)
    with pytest.raises(ValueError, match="bilinear basis"):
        xor_map([(0x31, 1, 2, 3)], [0], [1, 2], [3], 0)


def test_encoded_map_uses_pinned_ordered_ports(tmp_path):
    path = tmp_path / "source.kmb"
    K.write_kmb(
        str(path),
        [0x31],
        {"qqq0": [0], "qqq1": [1], "qqq2": [2]},
        num_bits=0,
        num_qubits=3,
    )
    ports = dict(
        source_sha256=sha(path),
        start=0,
        stop=1,
        left=[0],
        right=[1, 2],
        scratch=[],
        record=None,
    )
    spec = tmp_path / "ports.json"
    args = SimpleNamespace(source=path, ports=spec, out=tmp_path / "result.json")
    spec.write_text(json.dumps(ports))
    result = run(args)
    assert result["coefficients_per_output"] == 6
    spec.write_text(json.dumps(dict(ports, right=[2, 1])))
    args.out = tmp_path / "swapped.json"
    assert run(args)["xor_map_sha256"] != result["xor_map_sha256"]
    spec.write_text(json.dumps(dict(ports, source_sha256="wrong")))
    with pytest.raises(ValueError, match="another binary"):
        run(args)
