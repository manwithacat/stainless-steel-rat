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


def affine_control_pivots(left, right):
    """Gather two affine controls on existing wires using reversible XORs.

    Mask bit zero is the constant, and bit i names variable i for i >= 1.
    Each returned (pivot index, toggle mask) replaces that pivot by its XOR
    with the toggle. Apply both steps in order to expose the controls and in
    reverse order to restore the wires. Requires independent linear parts.
    """
    if min(left, right) < 0:
        raise ValueError("affine masks must be nonnegative")
    variables = left & ~1
    if not variables:
        raise ValueError("the first control is constant")
    pivot = variables & -variables
    change = left ^ pivot
    if right & pivot:
        right ^= change
    choices = right & ~(pivot | 1)
    if not choices:
        raise ValueError("control linear parts must be independent")
    second = choices & -choices
    return ((pivot.bit_length() - 1, change),
            (second.bit_length() - 1, right ^ second))


def product_span_relations(multiplier, factors, targets):
    """Basis of factor masks whose product with multiplier lies in span(targets).

    Each nonnegative integer is a packed Boolean truth column. A factor mask
    selects columns to XOR before taking their bitwise AND with the multiplier.
    Zero products and dependencies among the factors are included.
    """
    if multiplier < 0:
        raise ValueError("truth columns must be nonnegative")
    pivots = {}
    relations = []
    for is_factor, columns in ((False, targets), (True, factors)):
        for index, column in enumerate(columns):
            if column < 0:
                raise ValueError("truth columns must be nonnegative")
            value = multiplier & column if is_factor else column
            mask = 1 << index if is_factor else 0
            while value:
                lead = value.bit_length() - 1
                row = pivots.get(lead)
                if row is None:
                    pivots[lead] = value, mask
                    break
                value ^= row[0]
                mask ^= row[1]
            if value == 0 and is_factor:
                relations.append(mask)
    return relations


def quadratic_erasure_basis(controls, outputs, *, repair_only=(), partial_controls=()):
    """Find independent output parities repairable from singles and pairs of live signals.

    Inputs are truth columns packed in a common row order. Each returned pair
    contains an XOR mask on the original outputs and a list of control tuples.
    Indices address the initial controls followed by the earlier returned parities.
    A full basis permits erasure in reverse order after an invertible output CX
    transform. A partial basis reports only the reachable subspace for these
    controls. The caller supplies any constant signal explicitly. An optional
    repair_only column represents an independently available sign operation.
    Its singleton index is -1-index; these columns never become live controls.
    Each partial control is a (known-one, variable) pair of disjoint row masks.
    Its returned CZ terms have the form (-1-index, live_index). Their aggregate
    live parity vanishes wherever the partial control varies.
    """
    from itertools import combinations

    live = list(controls)
    outputs = list(outputs)
    repair_only = list(repair_only)
    if any(column < 0 for column in live + outputs + repair_only):
        raise ValueError("truth columns must be nonnegative")
    partial_controls = list(partial_controls)
    for ones, unknown in partial_controls:
        if min(ones, unknown) < 0 or ones & unknown:
            raise ValueError("partial control masks must be nonnegative and disjoint")
    domain = (1 << max((v.bit_length() for v in outputs), default=0)) - 1
    steps = []
    masks = []
    while len(masks) < len(outputs):
        indices = range(len(live))
        terms = [(i,) for i in indices] + list(combinations(indices, 2))
        values = live + [live[i] & live[j] for i, j in terms[len(live):]]
        terms.extend([(-1-i,) for i in range(len(repair_only))])
        values.extend(repair_only)
        expansions = {}
        for p, (ones, unknown) in enumerate(partial_controls):
            for mask in product_span_relations(unknown, live, []):
                parity = 0
                gates = []
                while mask:
                    bit = mask & -mask
                    j = bit.bit_length() - 1
                    parity ^= live[j]
                    gates.append((-1-p, j))
                    mask ^= bit
                if parity & ones:
                    expansions[len(values)] = gates
                    values.append(parity & ones)
        basis = coordinate_basis(values)
        start = len(masks)
        for mask in product_span_relations(domain, outputs, values):
            if decode_coordinates(coordinate_basis(masks), mask) is not None:
                continue
            truth = 0
            for i, value in enumerate(outputs):
                if mask & (1 << i):
                    truth ^= value
            coeff = decode_coordinates(basis, truth)
            repairs = []
            while coeff:
                bit = coeff & -coeff
                index = bit.bit_length() - 1
                if index in expansions:
                    repairs.extend(expansions[index])
                else:
                    repairs.append(terms[index])
                coeff ^= bit
            steps.append((mask, repairs))
            masks.append(mask)
            live.append(truth)
        if start == len(masks):
            break
    return steps


def extend_linear_map(equations, operand, image):
    """Constrain a GF(2) linear map on one packed input with a packed output.

    The dictionary stores echelon rows by input pivot index. An inconsistent
    constraint returns False and leaves the dictionary unchanged. A shallow
    copy is sufficient when testing a batch of constraints speculatively.
    """
    if min(operand, image) < 0:
        raise ValueError("linear-map masks must be nonnegative")
    while operand:
        pivot = operand.bit_length() - 1
        if pivot not in equations:
            equations[pivot] = operand, image
            return True
        mask, rhs = equations[pivot]
        operand ^= mask
        image ^= rhs
    return image == 0


def linear_map_columns(equations):
    """Return one completing map indexed by input bit, with free columns zero."""
    columns = {}
    for pivot, (mask, image) in sorted(equations.items()):
        lower = mask ^ (1 << pivot)
        while lower:
            bit = lower & -lower
            image ^= columns.get(bit.bit_length() - 1, 0)
            lower ^= bit
        columns[pivot] = image
    return columns


def invertible_row_xors(masks):
    """Return CX (source, target) pairs taking identity rows to the requested basis.

    Each mask names an output parity of the original wires in little-endian
    order. The operations require no scratch wires and preserve relative phase.
    """
    rows = list(masks)
    width = len(rows)
    if any(mask < 0 or mask.bit_length() > width for mask in rows):
        raise ValueError("row mask outside square matrix")
    moves = []

    def add(i, j):
        rows[j] ^= rows[i]
        moves.append((i, j))

    for i in range(width):
        if not rows[i] & (1 << i):
            pivot = next((j for j in range(i + 1, width) if rows[j] & (1 << i)), None)
            if pivot is None:
                raise ValueError("output parities are linearly dependent")
            add(pivot, i)
        for j in range(width):
            if j != i and rows[j] & (1 << i):
                add(i, j)
    return list(reversed(moves))


def product_on_domain(target, signals, *, max_kernel_dimension=10):
    """Find two XOR masks whose AND is target on the common packed truth rows.

    The first signal must be the constant one on the domain. If enumeration
    exceeds the specified kernel dimension, only basis directions are tried;
    a miss then has complete=False. A witness always establishes existence.
    """
    signals = list(signals)
    if not signals or max_kernel_dimension < 0:
        raise ValueError("provide a constant signal and a nonnegative search limit")
    domain = signals[0]
    if domain < 0 or target < 0 or target & ~domain or any(
        col < 0 or col & ~domain for col in signals
    ):
        raise ValueError("truth column outside the domain of the constant signal")
    direct = decode_coordinates(coordinate_basis(signals), target)
    if direct is not None:
        return (1, direct), True
    kernel = product_span_relations(target, signals, [])
    exhaustive = len(kernel) <= max_kernel_dimension
    if exhaustive:
        candidates = [0]
        for direction in kernel:
            candidates += [mask ^ direction for mask in candidates]
    else:
        candidates = kernel
    for direction in candidates:
        if not direction:
            continue
        mask = direction ^ 1
        left = 0
        remaining = mask
        while remaining:
            bit = remaining & -remaining
            left ^= signals[bit.bit_length() - 1]
            remaining ^= bit
        restricted = coordinate_basis([left & col for col in signals])
        right = decode_coordinates(restricted, target)
        if right is not None:
            return (mask, right), True
    return None, exhaustive
