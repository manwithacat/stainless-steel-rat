from types import SimpleNamespace
import json

import pytest

from ssr.proofs.toolchain import LEAN, probe
from ssr.workbench.erase_word import certificate, contract, emit, gate, plan, run


def test_nonlinear_known_bit_requires_retained_information():
    table = {"values": [0] * 7 + [1], "word_bits": 1}
    addr, word, saved = contract(table)
    assert plan(addr, word, saved, 2)[0] is None
    table["retained"] = [[int(i & 3 == 3) for i in range(8)]]
    addr, word, saved = contract(table)
    ops, receipt = plan(addr, word, saved, 0)
    assert receipt["ccx"] == 0 and any(g.code == 0x20 for g in ops)
    with pytest.raises(ValueError):
        contract({**table, "values": [True] * 8})


@pytest.mark.skipif(
    not probe([*LEAN, "--version"]), reason="requires packaged Lean toolchain"
)
def test_compiled_phase_and_missing_correction(tmp_path):
    source = tmp_path / "table.json"
    # Complemented AND requires a constant sign correction for one outcome.
    spec = {"word_bits": 1, "values": [1, 1, 1, 0]}
    source.write_text(json.dumps(spec))
    result = run(SimpleNamespace(table=source, out=tmp_path / "run", max_ccx=0))
    assert result["status"] == "checked" and result["search"]["ccx"] == 0
    addr, word, saved = contract(spec)
    ops, _ = plan(addr, word, saved, 0)
    assert any(g.code == 0 for g in ops)
    corrupt = [g for g in ops if g.code != 0x20] + [gate(0x40, record=0)]
    binary = tmp_path / "bad.kmb"
    emit(binary, corrupt, 2, 1, 0)
    with pytest.raises(RuntimeError, match="Lean could not check"):
        certificate(binary, tmp_path / "bad.lean", addr, word, saved)


@pytest.mark.skipif(not probe([*LEAN, "--version"]), reason="requires packaged Lean toolchain")
def test_single_guarded_cubic_repair(tmp_path):
    spec = {"word_bits": 1, "values": [int(i == 1) for i in range(8)]}
    source = tmp_path / "table.json"
    source.write_text(json.dumps(spec))
    a, w, s = contract(spec)
    assert plan(a, w, s, 0)[0] is None
    result = run(SimpleNamespace(table=source, out=tmp_path / "checked", max_ccx=0,
                                 allow_ccz_repair=True))
    assert result["status"] == "checked" and result["conditional_ccz"] == 1
    ops, _ = plan(a, w, s, 0, allow_ccz=True)
    bad = tmp_path / "missing.kmb"
    emit(bad, [g for g in ops if g.code != 0x30] + [gate(0x40, record=0)], 3, 1, 0)
    with pytest.raises(RuntimeError, match="Lean could not check"):
        certificate(bad, tmp_path / "Missing.lean", a, w, s)


def test_cubic_allowance_is_shared_across_word():
    spec = {"word_bits": 2, "values": [int(i & 7 == 7) | (int(i >> 3 == 7) << 1)
                                        for i in range(64)]}
    a, w, s = contract(spec)
    assert plan(a, w, s, 0, allow_ccz=True)[0] is None
