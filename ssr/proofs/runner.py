"""Replay a supported construction receipt against the actual KMB pair."""
import json
from pathlib import Path
import subprocess

from ssr.components.common import sha
from ssr.tasks.cli import write
from . import check_address_cache, check_dirty_conjunction, check_fanout, check_measured_uncompute, check_product_value
from .toolchain import LEAN, TOOLCHAIN


def certify(source, child, receipt, out):
    source, child, receipt, out = map(Path, (source, child, receipt, out))
    out.mkdir(parents=True, exist_ok=False)
    try:
        pins = {name: sha(path) for name, path in
                (("source_sha256", source), ("child_sha256", child), ("receipt_sha256", receipt))}
        record = json.loads(receipt.read_bytes())
        if not isinstance(record, dict):
            raise ValueError("expected a construction receipt object")
        schema = record.get("schema")
        if schema in ("ssr-shared-fanout/1", "ssr-dirty-conjunction/1"):
            if schema == "ssr-shared-fanout/1":
                backend = check_fanout
                result = dict(backend="shared-fanout", endpoints=record["endpoints"])
            else:
                backend = check_dirty_conjunction
                result = dict(backend="dirty-conjunction", start=record["start"])
            program = out / "Concrete.lean"
            program.write_text(backend.certificate(source, child, record))
            with (out / "lean.log").open("x") as log:
                subprocess.run([*LEAN, program], stdout=log, stderr=subprocess.STDOUT,
                               check=True, timeout=120)
            result.update(certificate_sha256=sha(program), translator_sha256=sha(backend.__file__),
                          scope="Lean equality of decoded windows on arbitrary wires and phase, with exact full-child reconstruction.")
        elif schema == "ssr-address-cache/1":
            result = check_address_cache.check(source, child, record, out)
        elif schema == "ssr-measured-uncompute/1":
            result = check_measured_uncompute.check(source, child, record, out)
        elif (schema in (None, "ssr-product-value/1") and record.get("status") == "constructed"
              and record.get("rule") in ("reversible", "implied-zero", "address-affine")):
            result = check_product_value.check(source, child, record, out)
            result.update(backend="product-value", translator_sha256=sha(check_product_value.__file__),
                          scope="Lean LRAT check of simultaneous site obligations from decoded dataflow. Named wires arbitrary, unnamed wires initially zero.")
        else:
            raise ValueError("unsupported proof receipt or no constructed child")
        if (pins["source_sha256"], pins["child_sha256"], pins["receipt_sha256"]) != (
                sha(source), sha(child), sha(receipt)):
            raise ValueError("proof inputs changed during verification")
        result.update(**pins, schema="ssr-lean-certificate/1", status="certified",
                      toolchain=TOOLCHAIN, task_admission="PENDING")
        write(out / "verified.json", result)
        return result
    except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError) as exc:
        write(out / "failure.json", dict(status="error", error=str(exc), task_admission="NOT_RUN"))
        raise ValueError(f"proof failed: {exc}") from exc
