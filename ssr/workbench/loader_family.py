"""Compare width-preserving rewrites and assemble a complete chemistry loader family."""
from functools import partial
import json
from pathlib import Path
import shutil
import subprocess
import sys

from ssr.components.common import K, sha
from ssr.rules import address_affine, address_cache, measured_uncompute, product_value
from ssr.tasks.cli import write


def choices(source, limit):
    k = K.read(str(source))
    if k.num_qubits > 128 or len(k.op_types) > 2_000_000:
        raise ValueError(f"loader exceeds the 128-qubit or two-million-operation bound: {source}")
    finder = partial(measured_uncompute.find_residual, mode="affine-residual", max_toggles=4)
    existing = product_value.census(source, limit, residual_finder=finder)["counts"]
    address = address_affine.census(source, limit)["counts"]
    pairs, _ = address_cache.borrowed_pairs(source, k, limit)
    # Dictionary order is the documented tie break. The pair search stops at limit.
    counts = {"reversible": existing.get("reversible", 0), "address-affine": address.get("address-affine", 0),
              "borrow": len(pairs), "pure": existing.get("erase", 0), "affine-residual": existing.get("residual", 0)}
    rule = max(counts, key=lambda name: min(limit, counts[name]))
    return dict(counts=counts, address_classification=address, rule=rule if counts[rule] else None)


def rule_args(rule):
    if rule in ("reversible", "address-affine"):
        return ["product-value", "--rule", rule]
    if rule == "borrow":
        return ["address-cache", "--borrow", "--qubit-cap", "128"]
    return ["measured-uncompute", "--mode", rule, "--max-toggles", "4"]


def run(args):
    source, out = Path(args.source).resolve(), Path(args.out)
    if not 1 <= args.limit <= 128:
        raise ValueError("choose a per-loader limit in 1..128")
    loaders = list(source.glob("angle_k_*.kmb"))
    expected = [source / f"angle_k_{i}.kmb" for i in range(len(loaders))]
    npz = source / "submission.npz"
    if not expected or set(loaders) != set(expected) or not npz.is_file():
        raise ValueError("supply consecutively numbered KMB loaders starting at zero and submission.npz")
    output_pivot = getattr(args, "output_pivot", False)
    if output_pivot and getattr(args, "prefix_anf", None) is None:
        raise ValueError("--output-pivot requires --prefix-anf ROWS")
    transition_rows = getattr(args, "transition_rows", None)
    arbitrary_words = getattr(args, "arbitrary_words", False)
    if arbitrary_words and transition_rows is None:
        raise ValueError("--arbitrary-words requires --transition-rows")
    if transition_rows is not None and getattr(args, "prefix_anf", None) is not None:
        raise ValueError("choose one of the transition audit and prefix synthesis")
    out.mkdir(parents=True, exist_ok=False)
    hashes = {p.name: sha(p) for p in [*expected, npz]}
    if transition_rows is not None:
        from ssr.proofs.loader_transition import audit
        report = audit(expected, hashes, transition_rows, args.limit, arbitrary_words=arbitrary_words)
        if any(sha(source / name) != digest for name, digest in hashes.items()):
            raise ValueError("family changed during transition audit")
        write(out / "decision.json", report)
        return report
    if getattr(args, "prefix_anf", None) is not None:
        from .prefix_anf import family
        return family(expected, npz, hashes, out, args.prefix_anf, args.census_only, output_pivot)
    rows, children = [], []
    saved = 0
    for i, p in enumerate(expected):
        row = dict(file=p.name, source_sha256=hashes[p.name], **choices(p, args.limit))
        candidate = p
        rule = row["rule"]
        if rule and not args.census_only:
            stage = out / f"loader-{i}"
            cmd = [sys.executable, "-m", "ssr.rat", "investigate", *rule_args(rule),
                   "--source", str(p), "--expected-sha256", hashes[p.name], "--out", str(stage),
                   "--limit", str(args.limit)]
            try:
                check = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
                if check.returncode:
                    row.update(status="proof_failed", error=(check.stderr or check.stdout)[-1200:])
                else:
                    result = json.loads((stage / "decision.json").read_bytes())
                    if result["status"] != "certified" or result["source_sha256"] != hashes[p.name]:
                        raise ValueError(f"unexpected construction result at {stage}")
                    candidate = stage / result["candidate"]
                    if sha(candidate) != result["candidate_sha256"]:
                        raise ValueError(f"changed child at {stage}")
                    saved += result["static_ccx_removed"]
                    row.update(status="certified", decision=str((stage / "decision.json").relative_to(out)),
                               static_ccx_removed=result["static_ccx_removed"])
            except subprocess.TimeoutExpired:
                row.update(status="proof_timeout")
        else:
            row["status"] = "eligible" if rule else "scoped_miss"
        if hashes[p.name] != sha(p):
            raise ValueError(f"changed source during analysis: {p}")
        row["result_sha256"] = sha(candidate)
        children.append(candidate)
        rows.append(row)
    if any(sha(source / name) != digest for name, digest in hashes.items()):
        raise ValueError("family changed during analysis")
    report = dict(schema="ssr-loader-family/1", limit=args.limit, loaders=rows,
                  npz_sha256=hashes[npz.name], static_ccx_removed=saved, task_admission="NOT_RUN")
    if saved:
        dest = out / "submission" / "dfthcsos"
        dest.mkdir(parents=True)
        for p, row in zip(children, rows, strict=True):
            target = dest / row["file"]
            shutil.copyfile(p, target)
            if sha(target) != row["result_sha256"]:
                raise ValueError(f"assembled bytes changed for {target.name}")
        shutil.copyfile(npz, dest / npz.name)
        if sha(dest / npz.name) != report["npz_sha256"]:
            raise ValueError("assembled factorization changed")
        report.update(submission="submission", task_admission="PENDING")
    write(out / "decision.json", report)
    return report
