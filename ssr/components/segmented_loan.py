"""Cover every use of the highest qubit with separate loans between proved resets."""

from pathlib import Path
import os
import shutil
import struct
import tempfile

import numpy as np

from .common import E, K, sha
from .interval_loan import CHUNK, STREAMS, used
from ssr.proofs.literature import check_companion
from ssr.rules.zero_control_cx import scan


def references(k):
    """Return the operation and operand-stream index for each reference to the top ID."""
    cols = {16: ("q0",), 32: ("qq0", "qq1"), 48: ("qqq0", "qqq1", "qqq2")}
    pos = dict.fromkeys(cols, 0)
    pieces = {key: [] for key in STREAMS}
    resets = []
    depth = 0
    for lo in range(0, len(k.op_types), CHUNK):
        types = k.op_types[lo : lo + CHUNK]
        groups = types & 48
        delta = (types == K.PUSH_CONDITION).astype(np.int8) - (types == K.POP_CONDITION)
        after = np.cumsum(delta, dtype=np.int64) + depth
        if np.any(after < 0):
            raise ValueError("negative condition depth")
        depth = int(after[-1])
        for group, keys in cols.items():
            ops = np.flatnonzero(groups == group)
            for key in keys:
                wires = k.stream(key)[pos[group] : pos[group] + len(ops)]
                if len(wires) != len(ops) or np.any(wires >= k.num_qubits):
                    raise ValueError("invalid quantum operand stream")
                idx = np.flatnonzero(wires == k.num_qubits - 1)
                if len(idx):
                    offsets = ops[idx]
                    pieces[key].append(
                        np.stack((lo + offsets, pos[group] + idx), axis=1)
                    )
                    if key == "q0":
                        clear = (
                            (types[offsets] == K.HMR) | (types[offsets] == K.R)
                        ) & (after[offsets] == 0)
                        resets.append(lo + offsets[clear])
            pos[group] += len(ops)
    if depth or any(
        len(k.stream(key)) != pos[group] for group, keys in cols.items() for key in keys
    ):
        raise ValueError("unclosed guard or invalid stream length")
    refs = {
        key: np.concatenate(v) if v else np.empty((0, 2), dtype=np.int64)
        for key, v in pieces.items()
    }
    return refs, np.concatenate(resets) if resets else np.empty(0, dtype=np.int64)


def lifetimes(refs, resets):
    ops = np.unique(np.concatenate([rows[:, 0] for rows in refs.values()]))
    if not len(ops):
        return []
    ends = np.unique(np.append(resets, ops[-1]))
    starts = ops[np.r_[0, np.searchsorted(ops, ends[:-1], side="right")]]
    return list(zip(starts.tolist(), (ends + 1).tolist(), strict=True))


def cover(k, path, pin, intervals, borrow_named):
    boundaries = {cut for interval in intervals for cut in interval}
    last = intervals[-1][1]
    fact = scan(
        path, last, (last, last), 0, cuts=boundaries, include_register_cuts=borrow_named
    )
    if fact["source_sha256"] != pin:
        raise ValueError("source changed during zero check")
    top = k.num_qubits - 1
    named = {q for _, regs in k.registers for isq, q, _ in regs if isq}
    src = E.Source(k)
    plan = []
    for a, b in intervals:
        start, stop = src.at(a), src.at(b)
        busy = used(
            (
                src.src[key][start[count] : stop[count]]
                for key, count in STREAMS.items()
            ),
            k.num_qubits,
        )
        before = set(fact["zero_at_cuts"][str(a)])
        exits_clean = top in fact["zero_at_cuts"][str(b)]
        lenders = before - busy
        scratch = lenders - named
        if not borrow_named:
            lenders = scratch
        loan = (
            min(scratch or lenders)
            if lenders and top in before and exits_clean
            else None
        )
        plan.append(
            dict(
                start=a,
                stop=b,
                lender=loan,
                named_lender=loan in named,
                clean_entry=top in before,
                clean_exit=exits_clean,
                idle_scratch=k.num_qubits - len(named | busy),
                clean_idle=len(lenders),
            )
        )
    return plan


def rewritten_columns(k, refs, plan):
    """Bind every reference to its interval and compute its replacement ID."""
    starts = np.array([r["start"] for r in plan])
    stops = np.array([r["stop"] for r in plan])
    lenders = np.array([r["lender"] for r in plan], dtype="<u4")
    cols = {}
    for key, pairs in refs.items():
        ops, indices = pairs.T
        segment = np.searchsorted(stops, ops, side="right")
        if (
            np.any(segment >= len(plan))
            or np.any(starts[segment] > ops)
            or np.any(k.stream(key)[indices] != k.num_qubits - 1)
        ):
            raise ValueError("high operand lacks a certified interval")
        cols[key] = (indices, lenders[segment])
    return cols


def check_file(k, path, cols):
    """Compare all bytes, substituting just the width and certified high operands."""
    child = K.read(str(path))
    if (
        child.num_qubits != k.num_qubits - 1
        or child.offsets != k.offsets
        or len(k.raw) != len(child.raw)
    ):
        raise ValueError("invalid width or circuit layout")
    cursor = 24
    if not np.array_equal(child.raw[:20], k.raw[:20]):
        raise ValueError("invalid header")
    for key in STREAMS:
        off, n, _ = k.offsets[key]
        if not np.array_equal(k.raw[cursor:off], child.raw[cursor:off]):
            raise ValueError("non-operand bytes differ")
        indices, lenders = cols[key]
        for lo in range(0, n, CHUNK):
            hi = min(n, lo + CHUNK)
            a, b = np.searchsorted(indices, [lo, hi])
            expected = k.stream(key)[lo:hi].copy()
            if not np.array_equal(
                np.flatnonzero(expected == k.num_qubits - 1), indices[a:b] - lo
            ):
                raise ValueError("incomplete list of high operands")
            expected[indices[a:b] - lo] = lenders[a:b]
            if not np.array_equal(expected, child.stream(key)[lo:hi]):
                raise ValueError(f"unexpected child operands in {key}")
        cursor = off + 4 * n
    if not np.array_equal(k.raw[cursor:], child.raw[cursor:]):
        raise ValueError("classical, angle or metadata bytes differ")


def decide(source, pin, child=None, replay=None, borrow_named=False):
    source = Path(source)
    if sha(source) != pin:
        raise ValueError("source SHA mismatch")
    if child is not None and (child.exists() or replay is not None):
        raise ValueError("choose a fresh child path or a replay")
    k = K.read(str(source))
    top = k.num_qubits - 1
    if any(q == top for _, regs in k.registers for isq, q, _ in regs if isq):
        if replay is not None:
            raise ValueError("cannot remove a named top wire")
        return dict(
            source_sha256=pin,
            source_width=k.num_qubits,
            borrower=top,
            status="named_top",
        )
    refs, resets = references(k)
    intervals = lifetimes(refs, resets)
    plan = cover(k, source, pin, intervals, borrow_named) if intervals else []
    missing = sum(r["lender"] is None for r in plan)
    result = dict(
        source_sha256=pin,
        source_width=k.num_qubits,
        named_lenders_enabled=borrow_named,
        borrower=top,
        references=sum(len(rows) for rows in refs.values()),
        unconditional_resets=len(resets),
        intervals=len(plan),
        uncovered=missing,
        schedule=plan,
        status="no_top_operand" if not plan else "incomplete" if missing else "proved",
        checker_sha256=sha(__file__),
        zero_checker_sha256=sha(Path(scan.__code__.co_filename)),
    )
    if missing or not plan:
        if replay is not None:
            raise ValueError("cannot replay an incomplete cover")
    else:
        lemma = Path(__file__).resolve().parents[1] / "proofs/IntervalLoan.lean"
        result["lean"] = check_companion(lemma, "Rat.IntervalLoan.borrow")
        result["child_width"] = top
        if child is not None or replay is not None:
            cols = rewritten_columns(k, refs, plan)
            if child is not None:
                child.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=child.parent) as d:
                    tmp = Path(d) / "candidate.kmb"
                    shutil.copyfile(source, tmp)
                    buf = np.memmap(tmp, mode="r+")
                    struct.pack_into("<I", buf, 20, top)
                    for key, (indices, ids) in cols.items():
                        off, n, _ = k.offsets[key]
                        np.frombuffer(buf, dtype="<u4", count=n, offset=off)[
                            indices
                        ] = ids
                    buf.flush()
                    del buf
                    check_file(k, tmp, cols)
                    os.link(tmp, child)
            else:
                check_file(k, replay, cols)
            result["child_sha256"] = sha(child or replay)
    if sha(source) != pin:
        raise ValueError("source changed during construction")
    return result
