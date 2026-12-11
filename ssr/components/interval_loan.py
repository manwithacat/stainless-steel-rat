"""Use physically idle, known-zero wires inside a nominated interval to lower width."""

import os
from pathlib import Path
import shutil
import struct
import tempfile

import numpy as np

from ssr.proofs.literature import check_companion
from ssr.rules.zero_control_cx import scan
from .common import E, K, sha

STREAMS = dict(qqq0="q3", qqq1="q3", qqq2="q3", qq0="q2", qq1="q2", q0="q1")
CHUNK = 1 << 18


def top_interval(k):
    """Find the lifetime of the highest ID and enclose it in complete guards."""
    top = k.num_qubits - 1
    columns = {16: ("q0",), 32: ("qq0", "qq1"), 48: ("qqq0", "qqq1", "qqq2")}
    positions = dict.fromkeys(columns, 0)
    first, last = None, None
    for lo in range(0, len(k.op_types), CHUNK):
        groups = k.op_types[lo : lo + CHUNK] & 48
        for group, keys in columns.items():
            ops = np.flatnonzero(groups == group)
            offset = positions[group]
            hits = np.zeros(len(ops), dtype=bool)
            for key in keys:
                hits |= k.stream(key)[offset : offset + len(ops)] == top
            ix = np.flatnonzero(hits)
            if len(ix):
                a, b = lo + int(ops[ix[0]]), lo + int(ops[ix[-1]])
                first = a if first is None else min(first, a)
                last = b if last is None else max(last, b)
            positions[group] += len(ops)
    if first is None:
        return None
    depth = 0
    left = 0
    right = None
    for lo in range(0, len(k.op_types), CHUNK):
        ops = k.op_types[lo : lo + CHUNK]
        delta = (ops == K.PUSH_CONDITION).astype(np.int8) - (ops == K.POP_CONDITION)
        after = np.cumsum(delta, dtype=np.int64) + depth
        if np.any(after < 0):
            raise ValueError("malformed classical condition stack")
        depth = int(after[-1])
        # Positions are half-open cuts after the corresponding operations.
        zero = np.flatnonzero(after == 0) + lo + 1
        before = zero[zero <= first]
        beyond = zero[zero > last]
        if len(before):
            left = int(before[-1])
        if right is None and len(beyond):
            right = int(beyond[0])
    if depth or right is None:
        raise ValueError("unclosed classical condition stack")
    return left, right


def cuts(k, a, b):
    src = E.Source(k)
    start, stop = src.at(a), src.at(b)
    return {col: (start[key], stop[key]) for col, key in STREAMS.items()}


def used(parts, width):
    seen = np.zeros(width, dtype=bool)
    for part in parts:
        for i in range(0, len(part), CHUNK):
            chunk = part[i : i + CHUNK]
            if np.any(chunk >= width):
                raise ValueError("operand outside declared width")
            seen[chunk] = True
    return set(np.flatnonzero(seen).tolist())


def verify(k, path, bounds, mapping):
    """Lift each child operand to its parent ID and byte-compare everything else."""
    child = K.read(str(path))
    width = k.num_qubits - len(mapping)
    if (
        child.num_qubits != width
        or child.offsets != k.offsets
        or len(child.raw) != len(k.raw)
        or set(mapping) != set(range(width, k.num_qubits))
        or len(set(mapping.values())) != len(mapping)
        or any(q < 0 or q >= width for q in mapping.values())
    ):
        raise ValueError("inconsistent width, layout or loan map")
    inverse = np.arange(width, dtype="<u4")
    for high, low in mapping.items():
        inverse[low] = high
    # Skip precisely the width field and the six interval operand ranges.
    cursor = 0
    skips = [(20, 24)]
    for key, (a, b) in bounds.items():
        off = k.offsets[key][0]
        if a < b:
            skips.append((off + 4 * a, off + 4 * b))
        for i in range(a, b, CHUNK):
            end = min(i + CHUNK, b)
            actual = child.stream(key)[i:end]
            if np.any(actual >= width) or not np.array_equal(
                inverse[actual], k.stream(key)[i:end]
            ):
                raise ValueError(
                    f"child does not lift to the original operands in {key}"
                )
    for a, b in sorted(skips) + [(len(k.raw), len(k.raw))]:
        for lo in range(cursor, a, CHUNK):
            end = min(lo + CHUNK, a)
            if not np.array_equal(k.raw[lo:end], child.raw[lo:end]):
                raise ValueError(
                    "child changed bytes outside the width and interval operands"
                )
        cursor = b


def emit(k, path, bounds, mapping):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        tmp = Path(temp) / "candidate.kmb"
        shutil.copyfile(k.path, tmp)
        buf = np.memmap(tmp, mode="r+")
        struct.pack_into("<I", buf, 20, k.num_qubits - len(mapping))
        ids = np.arange(k.num_qubits, dtype="<u4")
        for high, low in mapping.items():
            ids[high] = low
        for key, (a, b) in bounds.items():
            off = k.offsets[key][0]
            for i in range(a, b, CHUNK):
                end = min(b, i + CHUNK)
                buf[off + 4 * i : off + 4 * end] = ids[k.stream(key)[i:end]].view(
                    np.uint8
                )
        buf.flush()
        del buf
        verify(k, tmp, bounds, mapping)
        os.link(
            tmp, path
        )  # publish a fully checked file and refuse a simultaneous writer


def decide(source, pin, start, stop, child=None, replay=None):
    source = Path(source)
    if sha(source) != pin:
        raise ValueError("source SHA mismatch")
    if child is not None and Path(child).exists():
        raise FileExistsError(child)
    if child is not None and replay is not None:
        raise ValueError("choose construction or replay")
    k = K.read(str(source))
    auto = start is None and stop is None
    if auto:
        interval = top_interval(k)
        if interval is None:
            if replay is not None:
                raise ValueError("no interval to replay")
            return dict(
                source_sha256=pin, source_qubits=k.num_qubits, status="no_top_operand"
            )
        start, stop = interval
    if start is None or stop is None or not 0 <= start < stop <= len(k.op_types):
        raise ValueError("expected a nonempty half-open interval")
    bounds = cuts(k, start, stop)
    named = {q for _, regs in k.registers for isq, q, _ in regs if isq}
    inside = used((k.stream(key)[a:b] for key, (a, b) in bounds.items()), k.num_qubits)
    outside = used(
        (
            part
            for key, (a, b) in bounds.items()
            for part in (k.stream(key)[:a], k.stream(key)[b:])
        ),
        k.num_qubits,
    )
    zeros = scan(source, stop, (stop, stop), 0, cuts=(start, stop))
    if zeros["source_sha256"] != pin or any(zeros["depth_at_cuts"].values()):
        raise ValueError(
            "source changed or selected boundary lies in a classical guard"
        )
    entry = set(zeros["zero_at_cuts"][str(start)])
    exit_zero = set(zeros["zero_at_cuts"][str(stop)])
    candidates = sorted(entry - named - inside)
    exterior = named | outside
    clean_at_both = entry & exit_zero
    # Remove the highest contiguous suffix. Lowest lenders maximize available pairings.
    mapping = {}
    for i, high in enumerate(reversed(range(k.num_qubits))):
        if (
            high in exterior
            or high not in inside
            or high not in clean_at_both
            or i == len(candidates)
            or candidates[i] >= high
        ):
            break
        mapping[high] = candidates[i]
    result = dict(
        source_sha256=pin,
        interval_source="highest qubit operands" if auto else "caller",
        start=start,
        stop=stop,
        source_qubits=k.num_qubits,
        lower_width=k.num_qubits - len(mapping),
        named_wires=len(named),
        clean_idle_lenders=candidates,
        scan_only_scratch=sorted(inside - named - outside),
        loans=mapping,
        checker_sha256=sha(__file__),
        zero_checker_sha256=sha(Path(scan.__code__.co_filename)),
        status="proved" if mapping else "no_loan",
    )
    if mapping:
        lemma = Path(__file__).resolve().parents[1] / "proofs/IntervalLoan.lean"
        result["lean"] = check_companion(lemma, "Rat.IntervalLoan.borrow")
        result["entry_and_exit_zero"] = sorted(mapping)
        if replay is not None:
            verify(k, replay, bounds, mapping)
            result["child_sha256"] = sha(replay)
        if child is not None:
            emit(k, child, bounds, mapping)
            result["child_sha256"] = sha(child)
    elif replay is not None:
        raise ValueError("no loan to replay")
    if sha(source) != pin:
        raise ValueError("source changed during interval check")
    return result
