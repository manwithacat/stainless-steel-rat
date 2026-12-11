"""Bound rank-one updates to a GF(2) linear map observed at successive epochs."""


def _observations(epochs):
    if not isinstance(epochs, list):
        raise ValueError("epochs must be an ordered list")
    rows = []
    index = 0
    for epoch in epochs:
        if not isinstance(epoch, list):
            raise ValueError("each epoch must contain input/output mask pairs")
        tagged = []
        for pair in epoch:
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or any(type(v) is not int or v < 0 for v in pair)
            ):
                raise ValueError(
                    "each observation requires two nonnegative integer masks"
                )
            tagged.append((*pair, 1 << index))
            index += 1
        rows.append(tagged)
    return rows


def _add(basis, vector, output, witness):
    while vector:
        p = vector.bit_length()
        if p not in basis:
            basis[p] = (vector, output, witness)
            return 0, 0
        row, rhs, indices = basis[p]
        vector ^= row
        output ^= rhs
        witness ^= indices
    return output, witness


def _pack(residuals):
    return [
        {
            "output_mask": v,
            "observation_indices": [i for i in range(w.bit_length()) if w >> i & 1],
        }
        for v, _, w in residuals.values()
    ]


def check_epochs(epochs):
    """Return disjoint transition intervals and independent witnessed residuals."""
    rows = _observations(epochs)
    result = dict(model="linear-epochs", evidence="static model", epochs=len(rows))
    best = [0] * len(rows)
    parent = [None] * len(rows)
    for start in range(len(rows)):
        if start and best[start - 1] > best[start]:
            best[start] = best[start - 1]
            parent[start] = (start - 1, None)
        inputs = {}
        residuals = {}
        for end in range(start, len(rows)):
            for row in rows[end]:
                value, witness = _add(inputs, *row)
                if value:
                    _add(residuals, value, 0, witness)
            if start == end and residuals:
                return dict(
                    result,
                    status="inconsistent_epoch",
                    epoch=start,
                    witnesses=_pack(residuals),
                )
            bound = best[start] + len(residuals)
            if bound > best[end]:
                best[end] = bound
                parent[end] = (
                    start,
                    dict(first_epoch=start, last_epoch=end, witnesses=_pack(residuals)),
                )
    chosen = []
    pos = len(rows) - 1
    while pos >= 0 and parent[pos] is not None:
        pos, interval = parent[pos]
        if interval is not None:
            chosen.append(interval)
    return dict(
        result,
        status="bounded",
        update_lower_bound=best[-1] if rows else 0,
        intervals=list(reversed(chosen)),
    )
