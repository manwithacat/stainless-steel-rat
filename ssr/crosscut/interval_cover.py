"""Static coverage of ordered sites by half-open intervals."""


def minimum_interval_cover(size, intervals):
    """Return chosen interval indices and uncovered site indices.

    Intervals are measured on site indices in [0, size).
    The greedy choice covers the attainable sites with the fewest
    intervals. Callers must evaluate interactions between edits separately.
    """
    ordered = sorted(enumerate(intervals), key=lambda entry: entry[1])
    uncovered = []
    chosen = []
    cursor, index = 0, 0
    while cursor < size:
        farthest, candidate = cursor, None
        while index < len(ordered) and ordered[index][1][0] <= cursor:
            handle, (_, stop) = ordered[index]
            if stop > farthest:
                farthest, candidate = stop, handle
            index += 1
        if candidate is not None:
            chosen.append(candidate)
            cursor = farthest
        else:
            next_start = ordered[index][1][0] if index < len(ordered) else size
            uncovered.extend(range(cursor, next_start))
            cursor = next_start
    return chosen, uncovered
