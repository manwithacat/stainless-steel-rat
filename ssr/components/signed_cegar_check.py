"""Independent re-check of the learned clauses logged by ``signed_cegar``.

This module deliberately shares no code with ``signed_cegar`` or
``signed_synthesis``. For each logged clause it re-derives, from the logged
values and the contract tables only, that the row set Y gives 0 = 1:

* the sum over Y of every quadratic monomial (1, x_q, x_p x_q) vanishes at each
  constrained cut: the exact cuts (logged states), the input cut for an
  incoming record, and the exit cut (the outputs);
* the paired cut's classes are a partition of Y into classes of even size;
* the sum over Y of every export word vanishes for a private record;
* the sum over Y of the required word plus the logged intrinsic parity is one;
* the clause contains exactly the required atoms, and every variable keeps one
  meaning across all clauses.

Together with the encoding semantics (unit-tested), this makes each learned
clause a sound lemma: any data model satisfying all atoms has the same
certificate and so no Clifford phase solution.
"""

from itertools import combinations


def _monomials_vanish(points, width):
    """True iff the multiset of points is orthogonal to every quadratic monomial."""
    if len(points) % 2:
        return False
    for q in range(width):
        if sum(p >> q & 1 for p in points) % 2:
            return False
    for p_, q in combinations(range(width), 2):
        if sum((p >> p_ & 1) & (p >> q & 1) for p in points) % 2:
            return False
    return True


def _word(row):
    return sum(int(v) << q for q, v in enumerate(row))


def check_sum_entry(entry, inputs, outputs, desired, incoming, exportable, slots, meanings):
    """A "sum" lemma: the clause asserts that some monomial sum over Y at a live cut is one."""
    width = len(inputs[0])
    bit = entry["record"]
    Y = list(entry["rows"])
    if not Y or len(set(Y)) != len(Y) or len(Y) % 2:
        raise AssertionError("empty, repeated or odd core rows")
    mask = sum(1 << r for r in Y)
    fresh = bit not in incoming
    if fresh != entry["fresh"]:
        raise AssertionError("fresh flag mismatch")
    private = set(desired) - set(incoming) - set(exportable) if exportable else set()
    draw = entry["draw_slot"]
    first = draw + 1 if fresh else 0
    required = {("no_draw", k, bit) for k in range(draw)} if fresh else set()
    for i in range(max(first, 1), slots):
        required |= {("sum", i, (q,)) for q in range(width)}
        required |= {("sum", i, pq) for pq in combinations(range(width), 2)}
    if first == 0 and not _monomials_vanish([_word(inputs[r]) for r in Y], width):
        raise AssertionError("monomials do not vanish at the input cut")
    if not _monomials_vanish([_word(outputs[r]) for r in Y], width):
        raise AssertionError("monomials do not vanish at the exit cut")
    if bit in private:
        for t in exportable:
            if bin(desired[t] & mask).count("1") % 2:
                raise AssertionError("an export word is not annihilated by the core")
    parity = entry["parity"]
    if (bin(desired[bit] & mask).count("1") + parity) % 2 != 1:
        raise AssertionError("the certificate does not give 0 = 1")
    required.add(("parity", bit, parity))
    present = set()
    key_rows = tuple(sorted(Y))
    for literal, meaning in entry["atoms"]:
        kind = meaning[0]
        key = (kind, meaning[1], tuple(meaning[2])) if kind == "sum" else tuple(meaning)
        present.add(key)
        if literal is None:
            if kind == "no_draw":
                raise AssertionError("a draw atom cannot be constant")
            continue
        if kind == "no_draw":
            name = ("hmr",) + key[1:]
            if literal < 0 or meanings.setdefault(literal, name) != name:
                raise AssertionError(f"draw variable {literal} sign or meaning is wrong")
        elif kind == "sum":
            # The clause literal must be the defined sum itself (true when the sum is one).
            name = ("sum", key[1], key[2], key_rows)
            if meanings.setdefault(literal, name) != name:
                raise AssertionError(f"sum literal {literal} changes meaning")
    if present != required:
        raise AssertionError(f"clause atoms differ from the certificate: missing {sorted(required - present)[:3]}, "
                             f"extra {sorted(present - required)[:3]}")
    return True


def check_entry(entry, inputs, outputs, desired, incoming, exportable, slots, meanings):
    if entry.get("lemma") == "sum":
        return check_sum_entry(entry, inputs, outputs, desired, incoming, exportable, slots, meanings)
    width = len(inputs[0])
    bit = entry["record"]
    Y = list(entry["rows"])
    if not Y or len(set(Y)) != len(Y):
        raise AssertionError("empty or repeated core rows")
    mask = sum(1 << r for r in Y)
    fresh = bit not in incoming
    if fresh != entry["fresh"]:
        raise AssertionError("fresh flag mismatch")
    private = set(desired) - set(incoming) - set(exportable) if exportable else set()
    draw = entry["draw_slot"]
    first = draw + 1 if fresh else 0
    paired = entry["paired_cut"]
    stop = paired if paired is not None else slots + 1
    required = set()
    if fresh:
        required |= {("no_draw", k, bit) for k in range(draw)}
    exact = {int(i): {int(r): w for r, w in v.items()} for i, v in entry["exact"].items()}
    if set(exact) != set(range(max(first, 1), min(stop, slots))):
        raise AssertionError("exact cuts do not cover the live cuts before pairing")
    for i, states in exact.items():
        if set(states) != set(Y):
            raise AssertionError("exact cut misses a core row")
        if not _monomials_vanish(list(states.values()), width):
            raise AssertionError(f"monomials do not vanish at exact cut {i}")
        for r, w in states.items():
            required |= {("state", r, i, q, w >> q & 1) for q in range(width)}
    if first == 0 and stop > 0:
        if not _monomials_vanish([_word(inputs[r]) for r in Y], width):
            raise AssertionError("monomials do not vanish at the input cut")
    if not _monomials_vanish([_word(outputs[r]) for r in Y], width):
        raise AssertionError("monomials do not vanish at the exit cut")
    if paired is not None:
        if not first <= paired <= slots:
            raise AssertionError("paired cut outside the live range")
        classes = entry["classes"]
        flat = sorted(r for group in classes for r in group)
        if flat != sorted(Y) or any(len(group) % 2 for group in classes):
            raise AssertionError("paired classes are not an even partition of the core")
        if 0 < paired < slots:
            required |= {("equal", group[0], r, paired) for group in classes for r in group[1:]}
    if bit in private:
        for t in exportable:
            if bin(desired[t] & mask).count("1") % 2:
                raise AssertionError("an export word is not annihilated by the core")
    parity = entry["parity"]
    if (bin(desired[bit] & mask).count("1") + parity) % 2 != 1:
        raise AssertionError("the certificate does not give 0 = 1")
    required.add(("parity", bit, parity))
    present = set()
    for literal, meaning in entry["atoms"]:
        key = tuple(meaning)
        present.add(key)
        if literal is None:
            if key[0] in ("no_draw",):
                raise AssertionError("a draw atom cannot be constant")
            continue
        kind = key[0]
        if kind == "state":
            _, r, i, q, value = key
            state_literal = -literal if value else literal
            name = ("state", r, i, q)
            sign = state_literal > 0
            prior = meanings.setdefault(abs(state_literal), (name, sign))
            if prior != (name, sign):
                raise AssertionError(f"variable {abs(state_literal)} changes meaning")
        elif kind == "no_draw":
            if literal < 0:
                raise AssertionError("a draw atom must be a positive flag")
            prior = meanings.setdefault(literal, (("hmr",) + key[1:], True))
            if prior != (("hmr",) + key[1:], True):
                raise AssertionError(f"variable {literal} changes meaning")
        elif kind == "equal":
            _, a, b, i = key
            name = ("equal", min(a, b), max(a, b), i)
            if literal > 0:
                raise AssertionError("an equality atom must be negated in the clause")
            prior = meanings.setdefault(-literal, (name, True))
            if prior != (name, True):
                raise AssertionError(f"variable {-literal} changes meaning")
    if present != required:
        raise AssertionError(f"clause atoms differ from the certificate: missing {sorted(required - present)[:3]}, "
                             f"extra {sorted(present - required)[:3]}")
    return True


def check_log(entries, inputs, outputs, desired, incoming, exportable, slots):
    meanings = {}
    for entry in entries:
        check_entry(entry, inputs, outputs, desired, incoming, exportable, slots, meanings)
    return dict(checked=len(entries), variables_with_meaning=len(meanings))
