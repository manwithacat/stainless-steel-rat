"""External proof tools are optional. Checking readiness never installs them."""
import os
from pathlib import Path
import shutil
import subprocess

TOOLCHAIN = "leanprover/lean4:v4.21.0"
LEAN = ["elan", "run", TOOLCHAIN, "lean"]


SKIP_ENV = "SSR_SKIP_LEAN"


def lean_skip_reason(requested=False):
    """Why Lean companion checks are skipped, or None when they should run.

    Skipped on request (a command flag or SSR_SKIP_LEAN=1) or automatically when
    elan is not on PATH. Callers must say so loudly and record it in their receipt."""
    if requested:
        return "requested (--skip-lean)"
    if os.environ.get(SKIP_ENV, "").strip().lower() in {"1", "true", "yes", "on"}:
        return f"requested ({SKIP_ENV}=1)"
    if shutil.which(LEAN[0]) is None:
        return f"{LEAN[0]} not found on PATH"
    return None


def probe(command):
    if not shutil.which(command[0]):
        return None
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def solver():
    prefix = probe([*LEAN, "--print-prefix"])
    candidates = [Path(prefix) / "bin/cadical"] if prefix else []
    candidates.append("cadical")
    for candidate in candidates:
        options = probe([str(candidate), "--help"])
        if options and "--lrat" in options and "--binary" in options:
            return str(candidate)
    return None


def readiness():
    lean = probe([*LEAN, "--version"])
    cadical = solver()
    return dict(toolchain=TOOLCHAIN, lean_version=lean, cadical=cadical,
                cadical_version=probe([cadical, "--version"]) if cadical else None,
                shared_fanout_ready=bool(lean), dirty_conjunction_ready=bool(lean),
                address_cache_ready=bool(lean and cadical), measured_uncompute_ready=bool(lean and cadical), product_value_ready=bool(lean and cadical))
