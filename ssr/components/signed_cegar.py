"""Counterexample-guided signed synthesis: data in SAT, Clifford phase by linear algebra.

This solves the same model as ``solve_schedule(..., unordered=True, rank_one=True)``
in ``signed_synthesis`` (free event order, rank-one affine actions, free exit
frame, conditional CCZ, private draws exported into named records), but the
quadratic Clifford phase coefficients and the export flags are left out of the
SAT encoding. For each data model the phase is decided exactly over GF(2): for
every record, are the required phase words in the span of the quadratic
monomials at the cuts where the record is live (plus export words)?

When a record fails, an irreducible row set Y with a 0 = 1 certificate is found
(the indicator of Y annihilates every column and hits the target with odd
parity). The learned clause blocks every data model that satisfies a sufficient
condition for the same certificate:

* the record is not drawn earlier than now (fresh records only);
* at live cuts before the first cut where Y's states pair off completely,
  Y's states equal their current values (exact atoms);
* at that first fully paired cut, the paired rows have equal states (equal
  states stay equal: every later action acts identically on them);
* the parity of Y's intrinsic phase signals (reset and cube signals of the
  record) over the slots before the paired cut equals its current value.

Input and exit cuts are constants. Each learned clause is logged with its
certificate so that ``signed_cegar_check`` can re-verify it independently.
"""

from itertools import combinations
from time import monotonic, process_time

from ssr.components.signed_synthesis import (
    Equations, data_product_floor, event_choices, fit_signed_phases, frame_variables,
    order_affine_controls, packed_trace, partition_failure, rank_one_events, verify_schedule,
)


class Bits:
    """Constant-folding Boolean layer over ``Equations``: a bit is a bool or a literal."""

    def __init__(self, eq):
        self.eq = eq

    def AND(self, x, y):
        if x is False or y is False:
            return False
        if x is True:
            return y
        if y is True:
            return x
        if x == y:
            return x
        if x == -y:
            return False
        return self.eq.and_(x, y)

    def XOR(self, terms, parity=False):
        counts = {}
        for t in terms:
            if t is True:
                parity = not parity
            elif t is False:
                continue
            else:
                if t < 0:
                    parity = not parity
                    t = -t
                counts[t] = counts.get(t, 0) ^ 1
        variables = [v for v, odd in counts.items() if odd]
        if not variables:
            return parity
        if len(variables) == 1:
            return -variables[0] if parity else variables[0]
        out, = self.eq.bits(1)
        # out ^ v1 ^ ... ^ vn == parity
        self.eq.solver.add_xor_clause([out, *variables], bool(parity))
        return out

    def mul(self, forms, state):
        return [self.AND(f, s) for f, s in zip(forms, state, strict=True)]

    def fix(self, bit, value):
        if isinstance(bit, bool):
            if bit != bool(value):
                self.eq.solver.add_clause([])
            return
        self.eq.solver.add_clause([bit if value else -bit])


def value_of(assignment, bit):
    if isinstance(bit, bool):
        return bit
    v = bool(assignment[abs(bit)])
    return v if bit > 0 else not v


def echelon(words):
    pivots = {}
    for word in words:
        while word:
            top = word.bit_length() - 1
            if top not in pivots:
                pivots[top] = word
                break
            word ^= pivots[top]
    return pivots


def reduce(pivots, word):
    while word:
        top = word.bit_length() - 1
        if top not in pivots:
            return word
        word ^= pivots[top]
    return 0


def in_span(words, target):
    return not reduce(echelon(words), target)


def irreducible_core(columns, target, rows, order=None):
    """Return an irreducible row mask Y with t|Y outside span(columns|Y), or None if feasible."""
    basis = list(echelon(columns).values())
    full = (1 << rows) - 1
    if in_span(basis, target & full):
        return None
    mask = full
    for r in (order if order is not None else range(rows)):
        trial = mask & ~(1 << r)
        if not in_span([w & trial for w in basis], target & trial):
            mask = trial
    return mask


class CegarModel:
    """Data-only encoding plus the bookkeeping needed for learned clauses."""

    def __init__(self, inputs, outputs, slots, incoming, desired, budget, *, exportable=(),
                 private_order=(), order_controls=True, conditional_ccz=True):
        self.inputs, self.outputs = inputs, outputs
        self.rows, self.width, self.slots = len(inputs), len(inputs[0]), slots
        self.incoming, self.desired = list(incoming), dict(desired)
        self.exportable = tuple(exportable)
        self.private = set(desired) - set(incoming) - set(self.exportable) if self.exportable else set()
        self.eq = eq = Equations()
        self.b = b = Bits(eq)
        width = self.width
        self.matrix, self.shift = frame_variables(eq, width, None)
        self.choices = event_choices(eq, slots, incoming, desired, budget, private_order,
                                     conditional_ccz=conditional_ccz)
        self.actions = rank_one_events(eq, self.choices, width)
        self.cubes = [(eq.bits(width), eq.bits(1)[0]) for _ in range(slots)] if conditional_ccz else []
        if order_controls:
            for i, ((ccx, _, ccz, _), (left, right, _, _)) in enumerate(zip(self.choices, self.actions, strict=True)):
                order_affine_controls(eq, left, right, [ccx, *ccz.values()])
                if ccz:
                    order_affine_controls(eq, right, self.cubes[i][0], ccz.values())
        self.states = []   # states[r][i] = list of width bits at cut i (cut slots = exit, after the frame)
        self.signals = []  # signals[r][k] = {record: [bits]} intrinsic phase signals at slot k
        for r in range(self.rows):
            state = [bool(v) for v in inputs[r]]
            cuts, sigs = [state], []
            for i in range(slots):
                ccx, hmr, ccz, _ = self.choices[i]
                left, right, direction, shifts = self.actions[i]
                a = b.XOR([shifts[0], *b.mul(left, state)])
                bb = b.XOR([shifts[1], *b.mul(right, state)])
                ab = b.AND(a, bb)
                here = {}
                reset = {}
                for bit, flag in hmr.items():
                    reset[bit] = b.AND(flag, a)
                    here.setdefault(bit, []).append(reset[bit])
                if ccz:
                    third, offset = self.cubes[i]
                    c = b.XOR([offset, *b.mul(third, state)])
                    cube = b.AND(ab, c)
                    for bit, flag in ccz.items():
                        here.setdefault(bit, []).append(b.AND(flag, cube))
                change = b.XOR([b.AND(ccx, ab), *reset.values()])
                state = [b.XOR([s, b.AND(d, change)]) for s, d in zip(state, direction, strict=True)]
                cuts.append(state)
                sigs.append(here)
            exit_state = [b.XOR([offset, *b.mul(row, state)]) for row, offset in zip(self.matrix, self.shift, strict=True)]
            for bit, value in zip(exit_state, outputs[r], strict=True):
                b.fix(bit, value)
            cuts[-1] = [bool(v) for v in outputs[r]]  # the exit cut is a constant after the frame
            self.states.append(cuts)
            self.signals.append(sigs)
        self.equal_cache = {}
        self.pair_cache = {}
        self.base_variables = eq.variables

    # ----- pins ---------------------------------------------------------------------------
    def pin(self, frame_codes, slot_pins):
        """Pin the exit frame and, per slot, (is_ccx, left, right, direction, shifts, cube or None)."""
        fix = self.b.fix
        for row, offset, code in zip(self.matrix, self.shift, frame_codes, strict=True):
            for j, var in enumerate(row):
                fix(var, code >> (j + 1) & 1)
            fix(offset, code & 1)
        for i, (is_ccx, left, right, direction, shifts, cube) in enumerate(slot_pins):
            ccx = self.choices[i][0]
            fix(ccx, is_ccx)
            lv, rv, dv, sv = self.actions[i]
            for bits, mask in ((lv, left), (rv, right), (dv, direction)):
                for q, var in enumerate(bits):
                    fix(var, mask >> q & 1)
            fix(sv[0], shifts & 1)
            fix(sv[1], shifts >> 1 & 1)
            if cube is not None:
                third, offset = self.cubes[i]
                for q, var in enumerate(third):
                    fix(var, cube[0] >> q & 1)
                fix(offset, cube[1])

    # ----- decoding -----------------------------------------------------------------------
    def decode(self, assignment):
        val = lambda bit: value_of(assignment, bit)
        mask = lambda bits: sum(1 << i for i, bit in enumerate(bits) if val(bit))
        identity = [1 << (i + 1) for i in range(self.width)]
        exit_codes = [mask(row) << 1 | int(val(offset)) for row, offset in zip(self.matrix, self.shift)]
        events = []
        for ccx, hmr, ccz, _ in self.choices:
            event = dict(kind="none", wires=(), record=None)
            if val(ccx):
                event = dict(kind="ccx", wires=(0, 1, 2), record=None)
            for name, flags, wires in (("hmr", hmr, (2,)), ("ccz", ccz, (0, 1, 2))):
                for bit, flag in flags.items():
                    if val(flag):
                        event = dict(kind=name, wires=wires, record=bit)
            events.append(event)
        model = dict(frames=[identity] * self.slots + [exit_codes],
                     actions=[[mask(a), mask(b), mask(d), mask(s)] for a, b, d, s in self.actions],
                     cube_controls=[[mask(bits), int(val(offset))] for bits, offset in self.cubes] if self.cubes
                     else [[0, 0]] * self.slots,
                     events=events, enabled=[True] * sum(e["kind"] == "ccx" for e in events))
        return model

    # ----- learned clauses ----------------------------------------------------------------
    def equal_literal(self, r0, r1, i):
        key = (min(r0, r1), max(r0, r1), i)
        if key in self.equal_cache:
            return self.equal_cache[key]
        diffs = [self.b.XOR([x, y]) for x, y in zip(self.states[r0][i], self.states[r1][i], strict=True)]
        if any(d is True for d in diffs):
            result = False
        else:
            live = [d for d in diffs if d is not False]
            if not live:
                result = True
            else:
                result, = self.eq.bits(1)
                self.eq.solver.add_clause([*live, result])  # equal states force the flag on
        self.equal_cache[key] = result
        return result


def record_system(cuts, intrinsic, desired, bit, private, exportable):
    columns = [word for available, monomials in cuts if bit in available for word in monomials]
    if bit in private:
        columns.extend(desired[t] for t in exportable)
    return columns, desired[bit] ^ intrinsic[bit]


def state_word(cuts, i, r, width):
    monomials = cuts[i][1]
    return sum((monomials[1 + q] >> r & 1) << q for q in range(width))


def learn_sum(cm, assignment, model, cuts, intrinsic, bit, core, iteration):
    """Theory lemma for a fixed row set Y: the monomial sums over Y at every live cut, as defined bits.

    Any data model in which the record is not drawn earlier, every sum over Y of every quadratic monomial at
    every live non-constant cut is zero, and the intrinsic parity over Y is the current one, has the same
    0 = 1 certificate. The clause is the negation of that condition, so it is the most general lemma for Y.
    """
    width, slots = cm.width, cm.slots
    Y = [r for r in range(cm.rows) if core >> r & 1]
    events = model["events"]
    draw = next((k for k, e in enumerate(events) if e["kind"] == "hmr" and e["record"] == bit), None)
    fresh = bit not in cm.incoming
    if fresh and draw is None:
        raise ValueError("a fresh record has no draw in the decoded model")
    first = draw + 1 if fresh else 0
    literals, atoms = [], []
    if fresh:
        for k in range(draw):
            flag = cm.choices[k][1][bit]
            literals.append(flag)
            atoms.append([flag, ["no_draw", k, bit]])
    b = cm.b
    for i in range(max(first, 1), slots):
        for r in Y:
            word = state_word(cuts, i, r, width)
            for q in range(width):
                if value_of(assignment, cm.states[r][i][q]) != bool(word >> q & 1):
                    raise ValueError("SAT state and packed trace disagree")
        words = {r: state_word(cuts, i, r, width) for r in Y}
        monomials = [((q,), [cm.states[r][i][q] for r in Y], sum(words[r] >> q & 1 for r in Y) & 1)
                     for q in range(width)]
        for p_, q in combinations(range(width), 2):
            terms = []
            for r in Y:
                key = (r, i, p_, q)
                if key not in cm.pair_cache:
                    cm.pair_cache[key] = b.AND(cm.states[r][i][p_], cm.states[r][i][q])
                terms.append(cm.pair_cache[key])
            monomials.append(((p_, q), terms, sum(words[r] >> p_ & words[r] >> q & 1 for r in Y) & 1))
        for label, terms, current in monomials:
            if current:
                raise ValueError("the certificate does not annihilate a live cut")
            total = b.XOR(terms)
            if total is True:
                raise ValueError("a monomial sum folded to one")
            if total is not False:
                literals.append(total)
            atoms.append([None if total is False else total, ["sum", i, list(label)]])
    terms = [s for r in Y for k in range(slots) for s in cm.signals[r][k].get(bit, [])]
    parity = b.XOR(terms)
    current = False
    for term in terms:
        current ^= value_of(assignment, term)
    expected = 0
    for r in Y:
        expected ^= intrinsic[bit] >> r & 1
    if int(current) != expected:
        raise ValueError("SAT signals and packed intrinsic phase disagree on the core")
    if isinstance(parity, bool):
        atoms.append([None, ["parity", bit, int(current)]])
    else:
        lit = parity if not current else -parity
        literals.append(lit)
        atoms.append([lit, ["parity", bit, int(current)]])
    cm.eq.solver.add_clause(literals)
    return dict(lemma="sum", iteration=iteration, record=bit, fresh=fresh, draw_slot=draw, rows=Y,
                first_cut=first, parity=int(current), parity_terms=len(terms), clause_length=len(literals),
                atoms=atoms)


def learn(cm, assignment, model, cuts, intrinsic, bit, core, iteration):
    """Build, add and return the logged learned clause for one record certificate."""
    width, slots = cm.width, cm.slots
    Y = [r for r in range(cm.rows) if core >> r & 1]
    events = model["events"]
    draw = next((k for k, e in enumerate(events) if e["kind"] == "hmr" and e["record"] == bit), None)
    fresh = bit not in cm.incoming
    if fresh and draw is None:
        raise ValueError("a fresh record has no draw in the decoded model")
    first = draw + 1 if fresh else 0
    states = {i: {r: state_word(cuts, i, r, width) for r in Y} for i in range(first, slots + 1)}
    paired = None
    for i in range(first, slots + 1):
        groups = {}
        for r in Y:
            groups.setdefault(states[i][r], []).append(r)
        if all(len(g) % 2 == 0 for g in groups.values()):
            paired = (i, sorted(groups.values()))
            break
    stop = paired[0] if paired else slots + 1
    literals, atoms = [], []
    if fresh:
        for k in range(draw):
            flag = cm.choices[k][1][bit]
            literals.append(flag)
            atoms.append([flag, ["no_draw", k, bit]])
    exact = {}
    for i in range(max(first, 1), min(stop, slots)):
        exact[i] = {r: states[i][r] for r in Y}
        for r in Y:
            for q in range(width):
                var = cm.states[r][i][q]
                value = bool(states[i][r] >> q & 1)
                if value_of(assignment, var) != value:
                    raise ValueError("SAT state and packed trace disagree")
                if isinstance(var, bool):
                    atoms.append([None, ["state", r, i, q, int(value)]])
                    continue
                literals.append(-var if value else var)
                atoms.append([-var if value else var, ["state", r, i, q, int(value)]])
    classes = []
    if paired and 0 < paired[0] < slots:
        i0, classes = paired
        for group in classes:
            for r in group[1:]:
                lit = cm.equal_literal(group[0], r, i0)
                if lit is False:
                    raise ValueError("an equal pair was folded to unequal")
                if lit is not True:
                    literals.append(-lit)
                atoms.append([None if lit is True else -lit, ["equal", group[0], r, i0]])
    elif paired:
        classes = paired[1]
    terms = [s for r in Y for k in range(min(stop, slots)) for s in cm.signals[r][k].get(bit, [])]
    parity = cm.b.XOR(terms)
    current = False
    for term in terms:
        current ^= value_of(assignment, term)
    expected = 0
    for r in Y:
        expected ^= intrinsic[bit] >> r & 1
    if int(current) != expected:
        raise ValueError("SAT signals and packed intrinsic phase disagree on the core")
    if isinstance(parity, bool):
        atoms.append([None, ["parity", bit, int(current)]])
    else:
        lit = parity if not current else -parity
        literals.append(lit)
        atoms.append([lit, ["parity", bit, int(current)]])
    cm.eq.solver.add_clause(literals)
    return dict(lemma="exact", iteration=iteration, record=bit, fresh=fresh, draw_slot=draw, rows=Y,
                first_cut=first, paired_cut=paired[0] if paired else None, classes=classes,
                exact={str(i): {str(r): w for r, w in v.items()} for i, v in exact.items()},
                parity=int(current), parity_terms=len(terms), clause_length=len(literals), atoms=atoms)


def cegar_schedule(inputs, outputs, events, incoming, desired, budget, seconds, *, exportable=(),
                   private_order=(), order_controls=True, conditional_ccz=True, pins=None, log=None,
                   progress=None, cores_per_record=1, cpu_seconds=None, lemma="sum", **options):
    """Drop-in for ``solve_schedule`` in the source-free rank-one mode (see module doc)."""
    required = dict(unordered=True, rank_one=True)
    unsupported = sorted(key for key, value in options.items()
                         if (value is not True if key in required else bool(value)))
    if unsupported or any(options.get(key) is not True for key in required):
        raise ValueError(f"CEGAR supports only the free unordered rank-one model: {unsupported}")
    start, cpu0 = monotonic(), process_time()
    rows, width = len(inputs), len(inputs[0])
    metadata = dict(rows=rows, width=width, budget=budget, unordered=True, rank_one=True, engine="cegar", lemma=lemma,
                    encoded_rows=rows)
    floor = data_product_floor(inputs, outputs, range(rows))
    if floor > budget:
        return dict(status="unsat", reason="data_affine_rank", required_products=floor, **metadata)
    partition = partition_failure(inputs, outputs, range(rows), len(set(desired) - set(incoming)))
    if partition:
        return dict(status="unsat", **partition, **metadata)
    cm = CegarModel(inputs, outputs, len(events), incoming, desired, budget, exportable=exportable,
                    private_order=private_order, order_controls=order_controls, conditional_ccz=conditional_ccz)
    if pins is not None:
        cm.pin(*pins)
    metadata.update(base_variables=cm.base_variables, build_seconds=round(monotonic() - start, 3))
    iteration, solver_seconds, oracle_seconds = 0, 0.0, 0.0
    lengths, core_sizes = [], []
    status = "timeout"
    found = None
    while True:
        elapsed = monotonic() - start
        cpu = process_time() - cpu0
        if elapsed >= seconds or (cpu_seconds is not None and cpu >= cpu_seconds):
            break
        t = monotonic()
        result, assignment = cm.eq.solver.solve(time_limit=seconds - elapsed)
        solver_seconds += monotonic() - t
        if result is None:
            break
        if result is False:
            status = "unsat"
            break
        iteration += 1
        t = monotonic()
        model = cm.decode(assignment)
        final, cuts, intrinsic = packed_trace(inputs, None, desired, model)
        target = [sum(v << i for i, v in enumerate(col)) for col in zip(*outputs, strict=True)]
        if final != target:
            raise ValueError("decoded data model does not reach the outputs")
        learned = []
        for bit in sorted(desired):
            columns, goal = record_system(cuts, intrinsic, desired, bit, cm.private, cm.exportable)
            orders = [None, list(reversed(range(rows)))][:max(1, cores_per_record)]
            seen = set()
            for order in orders:
                core = irreducible_core(columns, goal, rows, order)
                if core is None:
                    break
                if core in seen:
                    continue
                seen.add(core)
                entry = (learn_sum if lemma == "sum" else learn)(cm, assignment, model, cuts, intrinsic, bit,
                                                                 core, iteration)
                learned.append(entry)
                lengths.append(entry["clause_length"])
                core_sizes.append(len(entry["rows"]))
                if log is not None:
                    log(entry)
        oracle_seconds += monotonic() - t
        if progress is not None:
            progress(dict(iteration=iteration, learned=len(learned), records=sorted({e["record"] for e in learned}),
                          core_sizes=[len(e["rows"]) for e in learned],
                          clause_lengths=[e["clause_length"] for e in learned],
                          variables=cm.eq.variables, solver_seconds=round(solver_seconds, 1),
                          oracle_seconds=round(oracle_seconds, 1), wall=round(monotonic() - start, 1),
                          cpu=round(process_time() - cpu0, 1)))
        if not learned:
            found = model
            status = "sat"
            break
    stats = dict(iterations=iteration, learned_clauses=len(lengths), variables=cm.eq.variables,
                 solver_seconds=round(solver_seconds, 3), oracle_seconds=round(oracle_seconds, 3),
                 wall_seconds=round(monotonic() - start, 3), cpu_seconds=round(process_time() - cpu0, 3),
                 core_size_max=max(core_sizes, default=0),
                 core_size_mean=round(sum(core_sizes) / len(core_sizes), 2) if core_sizes else 0,
                 clause_length_max=max(lengths, default=0),
                 clause_length_mean=round(sum(lengths) / len(lengths), 2) if lengths else 0)
    outcome = metadata | stats | dict(status=status)
    if status != "sat":
        return outcome
    from ssr.components.signed_synthesis import Event
    events_obj = [Event(e["kind"], tuple(e["wires"]), e["record"]) for e in found["events"]]
    fitted, refusals = fit_signed_phases(inputs, events_obj, incoming, desired, found, exportable=exportable)
    if fitted is None:
        raise ValueError(f"oracle accepted a model that fit_signed_phases refuses: {refusals}")
    failure = verify_schedule(inputs, outputs, events_obj, desired, fitted)
    if failure["rows"]:
        raise ValueError("fitted model fails the packed replay")
    fitted["events"] = [dict(kind=e["kind"], wires=tuple(e["wires"]), record=e["record"]) for e in found["events"]]
    return outcome | fitted | dict(full_rows_verified=rows)
