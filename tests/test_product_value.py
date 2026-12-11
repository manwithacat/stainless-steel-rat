import pytest
from ssr.components import view
from ssr.rules.product_value import build


def circuit(path, ops, named):
    view.write_module(path, [view.parse(op) for op in ops], named)
    return path


def test_resident_product_roundtrip(tmp_path):
    src = circuit(tmp_path / "in.kmb", ["CCX q0 q1 q2", "CCX q1 q0 q3"], [0, 1])
    evidence = build(src, tmp_path / "exact")
    assert evidence["events"]["reversible"] == [
        dict(op=1, qubits=[1, 0, 3], witness=("copy", 2))
    ]
    assert (
        view.text(view.window(tmp_path / "exact/child.kmb", 1, 2)["records"][0])
        == "CX q2 q3"
    )
    with pytest.raises(ValueError, match="SHA mismatch"):
        build(src, tmp_path / "stale", expected_sha256="0" * 64)


def test_named_dirty_entry_and_guarded_write(tmp_path):
    src = circuit(
        tmp_path / "in.kmb",
        ["CCX q0 q1 q2", "X q2 if b0", "CCX q0 q1 q3"],
        [0, 1, 2, 3],
    )
    assert build(src, tmp_path / "miss")["status"] == "scoped_miss"


def test_zero_rule_excludes_old_and_keeps_proved_cancellation(tmp_path):
    src = circuit(
        tmp_path / "in.kmb",
        ["CCX q2 q0 q3", "CX q0 q2", "CX q0 q2", "CCX q2 q0 q3"],
        [0, 1],
    )
    evidence = build(src, tmp_path / "extra", rule="implied-zero")
    assert evidence["simple_zero_exclusions"] == 1
    assert [e["op"] for e in evidence["events"]["implied-zero"]] == [3]
