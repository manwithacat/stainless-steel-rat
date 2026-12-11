"""Run certified erasure batches up to an explicit round budget."""
from argparse import Namespace
import json
from subprocess import TimeoutExpired

from ssr.tasks.source import sha


def timed_out(exc):
    while exc is not None:
        if isinstance(exc, TimeoutExpired):
            return True
        exc = exc.__cause__
    return False


def sweep(args, source, out, digest):
    from .investigate import run

    if args.max_rounds < 1:
        raise ValueError("max-rounds must be positive")
    if args.expected_sha256 and args.expected_sha256 != digest:
        raise ValueError("source SHA mismatch")
    rounds = edits = 0
    attempts = []
    current, current_sha = source, digest
    stop = "round_limit"
    modes = ("pure", "resident-residual", "affine-residual")
    mode_index = 0
    limit = args.limit
    retry_limit = getattr(args, "timeout_batch", 16)
    if not 0 <= retry_limit <= 512:
        raise ValueError("timeout batch must be between zero and 512")
    while rounds < args.max_rounds:
        if mode_index == len(modes):
            stop = "no_eligible_edits"
            break
        mode = modes[mode_index]
        stage = out / f"step-{len(attempts)+1:02d}-{mode}"
        try:
            step = run(Namespace(workflow="measured-uncompute", source=current, out=stage,
                                 mode=mode, limit=limit, expected_sha256=current_sha,
                                 max_toggles=args.max_toggles, census_only=False))
        except ValueError as exc:
            build = stage/"build/decision.json"
            failure = stage/"failure.json"
            if not timed_out(exc) or not build.is_file() or not failure.is_file():
                raise
            selected = len(json.loads(build.read_text())["sites"])
            attempts.append(dict(mode=mode, status="proof_timeout", selected_sites=selected, limit=limit,
                                 decision=str(failure.relative_to(out))))
            if 0 < retry_limit < min(selected,limit):
                limit = retry_limit
                continue
            stop = "proof_timeout"
            break
        attempts.append(dict(mode=mode, status=step["status"], eligible_sites=step["eligible_sites"],
                             limit=limit, decision=str((stage/"decision.json").relative_to(out))))
        if step["status"] == "certified":
            current = stage / step["candidate"]
            current_sha = step["candidate_sha256"]
            edits += step["static_ccx_removed"]
            rounds += 1
            mode_index = 0
        else:
            mode_index += 1
    result = dict(status="scoped_miss", task_admission="NOT_RUN", stop_reason=stop,
                  rounds=rounds, static_ccx_removed=edits, attempts=attempts,
                  receipts=[s["decision"] for s in attempts], next_action="Choose another mechanism.")
    if stop == "proof_timeout":
        result.update(status="proof_limited",next_action="Inspect the failed batch and its recorded proof trace.")
    if rounds:
        if sha(current) != current_sha:
            raise ValueError("last certified child changed")
        result.update(status="certified", candidate=str(current.relative_to(out)), candidate_sha256=current_sha,
                      task_admission="PENDING", next_action="Price the final child with the target task verifier.")
    return result
