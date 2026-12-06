"""Linear algebra on GF(2) vectors packed into nonnegative integers."""


def remainder(word, pivots):
    """Reduce a word against pivots in decreasing bit order."""
    for bit, column in pivots:
        if word & bit:
            word ^= column
    return word


def pivot_basis(columns):
    """Return a descending list of (pivot bit mask, column) pairs."""
    basis = {}
    for value in columns:
        while value:
            bit = 1 << (value.bit_length() - 1)
            if bit not in basis:
                basis[bit] = value
                break
            value ^= basis[bit]
    return sorted(basis.items(), reverse=True)


def span_key(columns):
    """Return a canonical, hashable key for a binary column span."""
    basis = pivot_basis(columns)
    return tuple((pivot, remainder(word, basis[i + 1:]))
                 for i, (pivot, word) in enumerate(basis))


def coordinate_basis(columns):
    """Retain each pivot's coefficients in the original column order."""
    basis = {}
    for index, word in enumerate(columns):
        mask = 1 << index
        while word:
            pivot = word.bit_length() - 1
            if pivot not in basis:
                basis[pivot] = word, mask
                break
            value, coordinates = basis[pivot]
            word ^= value
            mask ^= coordinates
    return basis


def decode_coordinates(basis, word):
    """Express a word in the original columns, or return None."""
    mask = 0
    while word:
        item = basis.get(word.bit_length() - 1)
        if item is None:
            return None
        value, coordinates = item
        word ^= value
        mask ^= coordinates
    return mask


def tracked_remainder(value, pivots, positions):
    """Reduce ``value`` against ``pivots`` while tracking the combination used.

    ``pivots`` maps a pivot bit index to ``(vector, coordinate mask)`` and
    ``positions`` is the OR of all pivot bits. Returns ``(residual, mask)``,
    where ``mask`` is the XOR of the coordinate masks of the pivots applied.
    (Promoted from the research helper ``retimed_restore.remainder``.)
    """
    mask = 0
    while leaders := value & positions:
        vector, expression = pivots[leaders.bit_length() - 1]
        value ^= vector
        mask ^= expression
    return value, mask
