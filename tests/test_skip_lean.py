"""Lean-free build mode for build-loaders: flag, environment variable and missing elan."""
from types import SimpleNamespace

import numpy as np
import pytest

from ssr.proofs import literature, toolchain
from ssr.proofs.loader_table import decode


def _args(tmp_path, **extra):
    words = np.array([[0, 1, 1], [1, 0, 0], [1, 1, 0], [0, 0, 1]])
    table, factors = tmp_path / "words.npz", tmp_path / "factor.npz"
    np.savez(table, angle_words=words)
    np.savez(factors, sample=np.ones(2))
    return SimpleNamespace(words=table, factorization=factors, word_bits=1, batch_size=2,
                           census_only=False, out=tmp_path / "built", **extra)


def _no_lean(path, theorem):
    raise AssertionError("Lean must not run in skip mode")


def _assert_skipped(report, out, reason):
    assert report["lean"] == "skipped" and report["lean_skip_reason"] == reason
    assert report["lean_checks"] and all(c["status"] == "skipped" and len(c["sha256"]) == 64
                                         for c in report["lean_checks"])
    for i, row in enumerate(report["loaders"]):
        assert decode(out / "submission/dfthcsos" / f"angle_k_{i}.kmb", 4).toffolis == row["toffolis"]


def test_flag_skips_lean_and_says_so(tmp_path, monkeypatch, capsys):
    from ssr.workbench.word_loaders import run
    monkeypatch.delenv(toolchain.SKIP_ENV, raising=False)
    monkeypatch.setattr(literature, "check_companion", _no_lean)
    args = _args(tmp_path, skip_lean=True)
    report = run(args)
    _assert_skipped(report, args.out, "requested (--skip-lean)")
    assert "note: Lean companion-theorem checks skipped" in capsys.readouterr().err


def test_environment_variable_skips_lean(tmp_path, monkeypatch, capsys):
    from ssr.workbench.word_loaders import run
    monkeypatch.setenv(toolchain.SKIP_ENV, "1")
    monkeypatch.setattr(literature, "check_companion", _no_lean)
    args = _args(tmp_path)
    _assert_skipped(run(args), args.out, "requested (SSR_SKIP_LEAN=1)")
    assert "skipped" in capsys.readouterr().err


def test_missing_elan_skips_with_warning(tmp_path, monkeypatch, capsys):
    from ssr.workbench.word_loaders import run
    monkeypatch.delenv(toolchain.SKIP_ENV, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    monkeypatch.setattr(literature, "check_companion", _no_lean)
    args = _args(tmp_path)
    _assert_skipped(run(args), args.out, "elan not found on PATH")
    assert "warning: Lean companion-theorem checks skipped" in capsys.readouterr().err


def test_lean_runs_when_available_and_not_skipped(tmp_path, monkeypatch):
    from ssr.workbench.word_loaders import run
    monkeypatch.delenv(toolchain.SKIP_ENV, raising=False)
    monkeypatch.setattr(toolchain.shutil, "which", lambda name: "/fake/" + name)
    seen = []
    monkeypatch.setattr(literature, "check_companion",
                        lambda path, theorem: seen.append(theorem) or {"theorem": theorem, "status": "checked"})
    report = run(_args(tmp_path))
    assert report["lean"] == "checked" and "lean_skip_reason" not in report and seen


def test_skip_keeps_python_decode_acceptance(tmp_path, monkeypatch):
    from ssr.workbench import word_loaders
    monkeypatch.setenv(toolchain.SKIP_ENV, "1")
    real = word_loaders.decode

    def corrupt(path, rows):
        result = real(path, rows)
        result.columns = [c ^ 1 for c in result.columns]
        return result

    monkeypatch.setattr(word_loaders, "decode", corrupt)
    with pytest.raises(ValueError, match="decoded word map differs"):
        word_loaders.run(_args(tmp_path))


def test_cli_accepts_skip_lean():
    from ssr.rat.cli import p
    a = p.parse_args(["build-loaders", "--words", "w.npz", "--factorization", "f.npz", "--word-bits", "7",
                      "--batch-size", "15", "--out", "o", "--skip-lean"])
    assert a.skip_lean is True
