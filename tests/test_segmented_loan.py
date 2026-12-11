import json
import struct

import pytest

from ssr.components import cli
from ssr.components.common import K, sha
from ssr.components.segmented_loan import decide, references, lifetimes
from ssr.proofs.toolchain import LEAN, probe


def circuit(path, guarded=False):
    # First interval reads q2, leaving q1 idle. The next reads q1, leaving q2 idle.
    ops = [0x21, 0x20, K.HMR, 0x21, 0x20, K.HMR]
    streams = dict(qq0=[0, 2, 0, 1], qq1=[3, 3, 3, 3], q0=[3, 3], b0=[0, 0])
    if guarded:
        ops[2] |= 128
        streams["bc"] = [0]
    K.write_kmb(
        str(path),
        ops,
        streams,
        registers=[("s", [(True, 0)])],
        num_qubits=4,
        num_bits=1,
    )
    return path


def test_disjoint_lenders_and_binary_control(tmp_path):
    if not probe([*LEAN, "--version"]):
        pytest.skip("pinned Lean unavailable")
    parent = circuit(tmp_path / "parent.kmb")
    receipt, child = tmp_path / "decision.json", tmp_path / "child.kmb"
    assert (
        cli.main(
            [
                "compact-interval",
                "--segments",
                "--source",
                str(parent),
                "--expected-sha256",
                sha(parent),
                "--out",
                str(receipt),
                "--emit-child",
                str(child),
            ]
        )
        == 0
    )
    result = json.loads(receipt.read_bytes())
    assert [r["lender"] for r in result["schedule"]] == [1, 2]
    assert result["child_sha256"] == sha(child)
    k = K.read(str(child))
    assert k.num_qubits == 3 and k.stream("qq1").tolist() == [1, 1, 2, 2]
    assert decide(parent, sha(parent), replay=child)["child_sha256"] == sha(child)
    raw = bytearray(child.read_bytes())
    struct.pack_into("<I", raw, k.offsets["qq1"][0] + 12, 1)
    bad = tmp_path / "alias.kmb"
    bad.write_bytes(raw)
    with pytest.raises(ValueError, match="unexpected child operands"):
        decide(parent, sha(parent), replay=bad)


def test_conditional_measurement_cannot_separate_segments(tmp_path):
    parent = circuit(tmp_path / "parent.kmb", guarded=True)
    refs, resets = references(K.read(str(parent)))
    assert lifetimes(refs, resets) == [(0, 6)]
    child = tmp_path / "missing.kmb"
    result = decide(parent, sha(parent), child=child)
    assert result["status"] == "incomplete" and not child.exists()


@pytest.mark.parametrize(
    "reset,expected", [(K.HMR, "proved"), (K.HMR | 128, "incomplete")]
)
def test_named_lender_needs_proof_from_arbitrary_input(tmp_path, reset, expected):
    if expected == "proved" and not probe([*LEAN, "--version"]):
        pytest.skip("pinned Lean unavailable")
    path = tmp_path / "named.kmb"
    cols = dict(
        q0=[1, 2], qq0=[0, 0], qq1=[2, 1], b0=[0, 0], bc=[0] if reset & 128 else []
    )
    K.write_kmb(
        str(path),
        [reset, 0x21, K.HMR, 0x21],
        cols,
        registers=[("input", [(True, 0), (True, 1)])],
        num_qubits=3,
        num_bits=1,
    )
    assert decide(path, sha(path))["status"] == "incomplete"
    r = decide(path, sha(path), borrow_named=True)
    assert r["status"] == expected
    if expected == "proved":
        assert r["schedule"][0]["lender"] == 1
