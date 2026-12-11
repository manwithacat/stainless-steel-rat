"""Exact bounded Boolean-polynomial check on arbitrary incoming loader words."""

from ssr.components.common import K


class CapacityError(Exception):
    """The symbolic calculation exceeded its advertised bound."""


def toggle(poly, mask, value):
    value ^= poly.get(mask, 0)
    if value:
        poly[mask] = value
    else:
        poly.pop(mask, None)


def add(left, right):
    result = left.copy()
    for mask, column in right.items():
        toggle(result, mask, column)
    if len(result) > 4096:
        raise CapacityError("word monomial limit")
    return result


def multiply(left, right):
    if len(left) * len(right) > 1_000_000:
        raise CapacityError("monomial product limit")
    result = {}
    for a, x in left.items():
        for b, y in right.items():
            toggle(result, a | b, x & y)
    if len(result) > 4096:
        raise CapacityError("word monomial limit")
    return result


def witness(residual):
    # At this address select a least-degree active monomial. Setting exactly
    # its variables to one makes it the only active monomial evaluating to one.
    column = next(iter(residual.values()))
    address = (column & -column).bit_length() - 1
    inputs = min(
        (m for m, v in residual.items() if (v >> address) & 1), key=int.bit_count
    )
    return dict(address=address, incoming_word_mask=inputs)


def check(k, selection, words, rows, deltas):
    """The calling transition audit has already validated opcodes and operands."""
    ones = (1 << rows) - 1
    values = [{} for _ in range(k.num_qubits)]
    for i, q in enumerate(selection):
        col = sum(1 << a for a in range(rows) if (a >> i) & 1)
        if col:
            values[q] = {0: col}
    expected = values.copy()
    for i, (q, delta) in enumerate(zip(words, deltas, strict=True)):
        values[q] = {1 << i: ones}
        expected[q] = add(values[q], {0: delta})
    failed_addresses = 0
    first_failure = None

    def record_failure(residual, **details):
        nonlocal failed_addresses, first_failure
        if residual:
            if first_failure is None:
                first_failure = dict(status="counterexample", **details, **witness(residual))
            for column in residual.values():
                failed_addresses |= column

    signs = {}
    dec = K.Decoder(k)
    peak = 1
    try:
        for pos, op in enumerate(k.op_types.tolist()):
            qs = dec.qubits(pos)
            if op == K.INFO_TAG:
                continue
            if op in (0x11, 0x21, 0x31):
                change = {0: ones} if op == 0x11 else values[qs[0]]
                if op == 0x31:
                    change = multiply(change, values[qs[1]])
                values[qs[-1]] = add(values[qs[-1]], change)
                peak = max(peak, len(values[qs[-1]]))
            elif op == K.HMR:
                record = int(dec.s["b0"][dec.cb[pos]])
                record_failure(signs.get(record), kind="private_phase", op=pos, record=record)
                signs[record] = values[qs[0]]
                values[qs[0]] = {}
            elif op == 0xA0:
                record = int(dec.s["bc"][dec.cc[pos]])
                signs[record] = add(
                    signs[record], multiply(values[qs[0]], values[qs[1]])
                )
            else:
                raise ValueError(f"unsupported word-oracle instruction {op:#x}")
        for record, residual in signs.items():
            record_failure(residual, kind="private_phase", record=record)
        for q, (actual, target) in enumerate(zip(values, expected, strict=True)):
            residual = add(actual, target)
            record_failure(residual, kind="output" if q in words else "restoration", wire=q)
    except CapacityError as exc:
        if first_failure is not None:
            return dict(**first_failure, address_profile_incomplete=str(exc))
        return dict(status="inconclusive", reason=str(exc))
    result = first_failure or dict(status="exact", peak_wire_terms=peak)
    return dict(**result, universally_correct_addresses=rows - failed_addresses.bit_count(),
                failing_address_mask_hex=hex(failed_addresses))
