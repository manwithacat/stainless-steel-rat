from random import Random

import pytest

from ssr.components import view
from ssr.components.common import K
from ssr.proofs.phase_oracle import add_phase, compare, phase_hex


def circuit(path, gates, inputs):
    view.write_module(path, [view.parse(gate) for gate in gates], inputs)
    return path


def test_exact_phase_carry_wrap_and_global_sign(tmp_path):
    a = circuit(
        tmp_path / "a.kmb",
        [
            "Z_POW q2 angle128:ffffffffffffffffffffffffffffffff",
            "Z_POW q2 angle128:00000000000000000000000000000002",
        ],
        [2],
    )
    b = circuit(tmp_path / "b.kmb", ["Z_POW q0 angle128:00000000000000000000000000000001"], [0])
    assert compare(a, b)["status"] == "equivalent"
    c = circuit(tmp_path / "c.kmb", ["NEG"], [0])
    result = compare(b, c)
    assert result["phase_differences"] == 2 and result["witness"]["input"] == 0
    d = circuit(tmp_path / "d.kmb", [], [0])
    result = compare(a, d)
    assert result["phase_differences"] == 1
    assert result["witness"] == dict(
        input=1,
        source_phase="0" * 31 + "1",
        child_phase="0" * 32,
        source_unrestored=[],
        child_unrestored=[],
    )


def test_conditioned_phases_and_reversible_workspace(tmp_path):
    a = circuit(tmp_path / "a.kmb", ["CCZ q0 q1 q2", "CZ q0 q1"], range(3))
    b = circuit(tmp_path / "b.kmb", ["CCX q0 q1 q4", "Z q4", "CZ q2 q4", "CCX q0 q1 q4"], range(3))
    assert compare(a, b)["status"] == "equivalent"
    c = circuit(tmp_path / "c.kmb", ["CCZ q0 q1 q2"], range(3))
    result = compare(a, c)
    assert (result["phase_differences"], result["witness"]["input"]) == (2, 3)


def test_restoration_includes_public_and_private_wires(tmp_path):
    a = circuit(tmp_path / "a.kmb", ["CX q0 q1", "X q0"], [0])
    # Even identical oracles can fail their zero-scratch and input restoration promises.
    result = compare(a, a)
    assert result["phase_differences"] == 0 and result["source_unrestored_assignments"] == 2
    assert result["failing_assignments"] == 2 and result["witness"]["source_unrestored"] == [0]
    b = circuit(tmp_path / "b.kmb", ["CX q0 q1"], [0])
    result = compare(b, b)
    assert result["witness"]["input"] == 1 and result["witness"]["child_unrestored"] == [1]


def test_unsupported_gates_registers_and_width(tmp_path):
    a = circuit(tmp_path / "a.kmb", [], [0])
    for gates in (["R q0"], ["HMR q0 b0"], ["X q0 if b0"]):
        b = circuit(tmp_path / "b.kmb", gates, [0])
        with pytest.raises(ValueError):
            compare(a, b)
    for regs in (
        [("x", [(True, 0)])],
        [("interface", [(True, 0)] * 2)],
        [("interface", [(False, 0)])],
        [("interface", [(True, q) for q in range(23)])],
    ):
        b = tmp_path / "b.kmb"
        K.write_kmb(b, [], {}, registers=regs)
        with pytest.raises(ValueError):
            compare(a, b)
    empty = circuit(tmp_path / "empty.kmb", [], [])
    assert compare(empty, empty)["input_assignments"] == 1


def test_bit_sliced_angles_match_scalar_modular_arithmetic():
    rng = Random(9124)
    planes = [0] * 128
    scalar = [0] * 19
    for _ in range(96):
        mask, angle = rng.getrandbits(19), rng.getrandbits(128)
        add_phase(planes, angle, mask)
        for i in range(19):
            if mask >> i & 1:
                scalar[i] = (scalar[i] + angle) % (1 << 128)
    assert [int(phase_hex(planes, i), 16) for i in range(19)] == scalar
