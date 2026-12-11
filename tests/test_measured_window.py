"""Exercise the measured template workflow on compiled public command inputs."""

import json

import pytest

from ssr.components import cli, view
from ssr.components.common import K, sha
from ssr.proofs.toolchain import LEAN, probe
from ssr.proofs.window import prove, variants


BEFORE = ["HMR q0 b0", "PUSH_CONDITION if b0", "CZ q1 q2", "POP_CONDITION"]
AFTER = [
    "HMR q0 b1",
    "BIT_STORE0 b0",
    "PUSH_CONDITION if b1",
    "BIT_INVERT b0",
    "BIT_STORE0 b1",
    "CZ q1 q2",
    "POP_CONDITION",
]
lean = pytest.mark.skipif(
    not probe([*LEAN, "--version"]), reason="requires pinned Lean"
)


def spec(after):
    return dict(
        schema="rat-measured-window/1",
        extra_records=1,
        variants=[dict(name="phase", before=BEFORE, after=after)],
    )


@lean
def test_replay_through_cli(tmp_path):
    source = tmp_path / "source.kmb"
    template = tmp_path / "template.json"
    out, census, child = (
        tmp_path / "result",
        tmp_path / "census",
        tmp_path / "child.kmb",
    )
    template.write_text(json.dumps(spec(AFTER)))
    # The second occurrence has different qubit and record numbers inside an enclosing guard.
    lines = [
        *BEFORE,
        "PUSH_CONDITION if b4",
        "HMR q3 b5",
        "PUSH_CONDITION if b5",
        "CZ q2 q1",
        "POP_CONDITION",
        "POP_CONDITION",
        "X q3",
    ]
    view.write_module(source, [view.parse(line) for line in lines], range(4))
    args = [
        "replay-measured",
        "--source",
        str(source),
        "--expected-sha256",
        sha(source),
        "--template",
        str(template),
    ]
    assert cli.main([*args, "--out", str(census)]) == 0
    assert (
        json.loads((census / "decision.json").read_text())["status"]
        == "placements_found"
    )
    assert cli.main([*args, "--out", str(out), "--emit-child", str(child)]) == 0
    report = json.loads((out / "decision.json").read_text())
    assert report["placements"] == 2 and report["child_sha256"] == sha(child)
    parent, result = K.read(str(source)), K.read(str(child))
    assert result.registers == parent.registers and result.num_qubits == 4
    assert result.num_bits == parent.num_bits + 1


@lean
@pytest.mark.parametrize(
    "bad",
    [
        [g for g in AFTER if not g.startswith("CZ")],
        [g for g in AFTER if g != "BIT_STORE0 b1"],
    ],
)
def test_phase_and_private_scratch_corruption(tmp_path, bad):
    with pytest.raises(ValueError, match="Lean rejected"):
        prove(spec(bad), tmp_path / "Concrete.lean")
    assert "counterexample" in (tmp_path / "Concrete.log").read_text().lower()


def test_undeclared_bit_or_changed_measurement_count(tmp_path):
    with pytest.raises(ValueError, match="undeclared"):
        variants(spec(AFTER + ["BIT_INVERT b2"]))
    with pytest.raises(ValueError, match="same positive number"):
        prove(spec(AFTER + ["HMR q1 b1"]), tmp_path / "Bad.lean")
