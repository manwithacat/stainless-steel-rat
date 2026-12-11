from itertools import product
from types import SimpleNamespace

import pytest

from ssr.qhdl import kmb as K
from ssr.qhdl.edit import raw_tags
from ssr.tasks.affine_runs import simplify, run


def value(ops, x):
    for source, target in ops:
        if source < 0 or (x >> source) & 1:
            x ^= 1 << target
    return x


def test_three_wire_runs():
    gates = [(-1, 1), (0, 1), (2, 1), (1, 0), (1, 2)]
    for seq in product(gates, repeat=4):
        got = simplify(list(seq))
        assert len(got) <= len(seq)
        assert all(value(got, x) == value(seq, x) for x in range(8))


def test_kmb_with_measurement_guard_tag_and_angle(tmp_path):
    source = tmp_path / "source.kmb"
    ops = [
        0x21,
        0x11,
        0x21,
        K.HMR,
        K.PUSH_CONDITION,
        0x11,
        0x11,
        K.POP_CONDITION,
        K.Z_POW,
        K.INFO_TAG,
    ]
    streams = dict(qq0=[0, 0], qq1=[1, 1], q0=[1, 1, 0, 0, 1], b0=[0], bc=[0])
    angle = bytes(range(16))
    K.write_kmb(source, ops, streams, angles=angle, tags=[b"\xff"], registers=[])
    args = SimpleNamespace(source=source, out=tmp_path / "build", expected_sha256=None)
    receipt = run(args)
    child = K.read(receipt["child"])
    assert child.op_types.tolist() == [
        0x11,
        K.HMR,
        K.PUSH_CONDITION,
        K.POP_CONDITION,
        K.Z_POW,
        K.INFO_TAG,
    ]
    assert child.stream("q0").tolist() == [1, 1, 1]
    assert child.stream("angles").tobytes() == angle and raw_tags(child) == [b"\xff"]
    with pytest.raises(FileExistsError):
        run(args)
    args.out = tmp_path / "wrong"
    args.expected_sha256 = "bad"
    with pytest.raises(ValueError, match="pin"):
        run(args)
    assert not args.out.exists()
