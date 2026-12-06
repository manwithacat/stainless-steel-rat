"""Packed finite rows and outcome histories for circuit certificates."""

from itertools import product


def packed_columns(rows, width):
    """Pack each bit position across the rows into one column word."""
    return [sum(((word >> bit) & 1) << row for row, word in enumerate(rows))
            for bit in range(width)]


def first_history_failure(records, row_mask, check, *, affine_history=False):
    """Replay packed histories with a checker returning reason, rows and coordinate.

    Set affine_history only after proving that the checked data and phase
    equations are affine in the listed independent record outcomes.
    """
    if affine_history:
        assignments = (tuple(row_mask if i == active else 0 for i in range(len(records)))
                       for active in range(-1, len(records)))
    else:
        assignments = product((0, row_mask), repeat=len(records))
    for values in assignments:
        failure = check(dict(zip(records, values, strict=True)))
        if failure is not None:
            reason, mask, coordinate = failure
            return dict(reason=reason, coordinate=coordinate, row=(mask & -mask).bit_length() - 1,
                        history=dict(zip(records, map(bool, values), strict=True)))
    return None


def wire_columns(words, wires):
    """Transpose binary row strings into one packed column per wire.

    ``words[i]`` is row ``i`` written as a binary string whose least significant
    character belongs to ``wires[0]``. Returns ``{wire: column}`` with bit ``i``
    of the column equal to that wire's value in row ``i``.
    (Promoted from the research helper ``v10_retiring_wire_bind.columns``.)
    """
    return {q: sum(((int(word, 2) >> j) & 1) << i for i, word in enumerate(words))
            for j, q in enumerate(wires)}
