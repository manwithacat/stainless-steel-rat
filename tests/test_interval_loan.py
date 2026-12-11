import json
import struct

import pytest

from ssr.components import cli
from ssr.components.common import K, sha
from ssr.components.interval_loan import decide, verify, cuts
from ssr.proofs.toolchain import LEAN, probe


def example(path, *, guarded=False, named=False, alias=False):
    # q1 is first used by the exterior and reset before the proposed loan.
    # The donor is used again after the interval. Only q3 is scan-only.
    ops = [0x21, K.HMR, 0x21, 0x20, K.HMR, 0x21]
    streams = dict(qq0=[0, 2, 0, 0], qq1=[1, 3, 3, 1], q0=[1, 3], b0=[0, 0])
    if guarded:
        ops[1] |= 128
        streams["bc"] = [0]
    if alias:
        streams["qq0"][2] = 1
    registers = [("s", [(True, 0), (True, 2)] + ([(True, 1)] if named else []))]
    K.write_kmb(str(path), ops, streams, registers=registers, num_qubits=4, num_bits=1)
    return path


def test_proof_and_alias_control(tmp_path):
    if not probe([*LEAN, "--version"]):
        pytest.skip("pinned Lean toolchain unavailable")
    source = example(tmp_path / "parent.kmb")
    receipt, child = tmp_path / "decision.json", tmp_path / "child.kmb"
    args = [
        "compact-interval",
        "--source",
        str(source),
        "--expected-sha256",
        sha(source),
        "--start",
        "2",
        "--stop",
        "5",
        "--out",
        str(receipt),
        "--emit-child",
        str(child),
    ]
    assert cli.main(args) == 0
    result = json.loads(receipt.read_text())
    assert result["loans"] == {"3": 1}
    assert result["child_sha256"] == sha(child)
    data = K.read(str(child))
    assert data.num_qubits == 3
    assert data.stream("qq1").tolist() == [1, 1, 1, 1]
    raw = bytearray(child.read_bytes())
    # Alias the live control q2 onto the lender in the middle of the interval.
    struct.pack_into("<I", raw, data.offsets["qq0"][0] + 4, 1)
    bad = tmp_path / "alias.kmb"
    bad.write_bytes(raw)
    with pytest.raises(ValueError, match="lift"):
        decide(source, sha(source), 2, 5, replay=bad)
    k = K.read(str(source))
    with pytest.raises(ValueError, match="loan map"):
        verify(k, child, cuts(k, 2, 5), {3: 1, 2: 1})


@pytest.mark.parametrize(
    "opts,stop",
    [({"guarded": True}, 5), ({"named": True}, 5), ({"alias": True}, 5), ({}, 4)],
)
def test_refuses_unproved_loans(tmp_path, opts, stop):
    source = example(tmp_path / "parent.kmb", **opts)
    result = decide(source, sha(source), 2, stop)
    assert result["status"] == "no_loan"
    assert result["lower_width"] == 4


def test_automatic_cut_encloses_entire_guard_and_all_top_wire_uses(tmp_path):
    from ssr.components.interval_loan import top_interval

    path = tmp_path / "guard.kmb"
    ops = [
        0x11,
        K.PUSH_CONDITION,
        K.PUSH_CONDITION,
        0x21,
        K.POP_CONDITION,
        K.POP_CONDITION,
        K.PUSH_CONDITION,
        K.HMR,
        K.POP_CONDITION,
        0x11,
    ]
    K.write_kmb(
        str(path),
        ops,
        dict(q0=[0, 3, 0], qq0=[3], qq1=[2], bc=[0, 0, 0], b0=[0]),
        num_qubits=4,
        num_bits=1,
    )
    assert top_interval(K.read(str(path))) == (1, 9)
    with pytest.raises(ValueError, match="half-open"):
        decide(path, sha(path), None, 9)
