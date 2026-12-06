"""Exact finite signed synthesis for an affine-framed event schedule.

An event acts on fixed wire positions in its incoming affine frame.
The solver chooses invertible frames, enabled Toffolis and Clifford
phase polynomials. Record identities and event order are contract
inputs. All coefficients are matched on every supplied care row.
"""

from dataclasses import dataclass
from itertools import combinations
from collections import defaultdict
from time import monotonic

from ssr.core.gf2 import coordinate_basis, decode_coordinates


@dataclass(frozen=True)
class Event:
    kind: str
    wires: tuple[int, ...]
    record: int | None = None


class Equations:
    def __init__(self):
        from pycryptosat import Solver

        self.solver = Solver(threads=1)
        self.variables = 0

    def bits(self, count):
        start = self.variables + 1
        self.variables += count
        return list(range(start, start + count))

    def fix(self, bit, value):
        self.solver.add_clause([bit if value else -bit])

    def xor(self, terms, value=False):
        self.solver.add_xor_clause(list(terms), bool(value))

    def and_(self, first, second):
        result, = self.bits(1)
        self.solver.add_clause([-first, -second, result])
        self.solver.add_clause([first, -result])
        self.solver.add_clause([second, -result])
        return result

    def mul(self, a, b):
        return [self.and_(x, y) for x, y in zip(a, b, strict=True)]


def exclude_frame_kernels(eq, matrix, vectors):
    width = len(matrix)
    for vector in vectors:
        if not 0 < vector < 1 << width:
            raise ValueError("invalid affine kernel counterexample")
        pivots = []
        for row in matrix:
            flag, = eq.bits(1)
            eq.xor([flag, *(bit for i, bit in enumerate(row) if vector >> i & 1)])
            pivots.append(flag)
        eq.solver.add_clause(pivots)


def frame_variables(eq, width, pinned, kernels=None):
    matrix = [eq.bits(width) for _ in range(width)]
    shift = eq.bits(width)
    if pinned is not None:
        for row, code in zip(matrix, pinned, strict=True):
            for j, bit in enumerate(row):
                eq.fix(bit, code >> (j + 1) & 1)
        for bit, code in zip(shift, pinned, strict=True):
            eq.fix(bit, code & 1)
        rows = [code >> 1 for code in pinned]
        for i in range(width):
            pivot = next((j for j in range(i, width) if rows[j] >> i & 1), None)
            if pivot is None:
                raise ValueError("the pinned affine frame is singular")
            rows[i], rows[pivot] = rows[pivot], rows[i]
            for j in range(i + 1, width):
                if rows[j] >> i & 1:
                    rows[j] ^= rows[i]
    elif kernels is not None:
        exclude_frame_kernels(eq, matrix, kernels)
    else:
        # A symbolic right inverse enforces exact invertibility.
        inverse_columns = [eq.bits(width) for _ in range(width)]
        for i, row in enumerate(matrix):
            for j, column in enumerate(inverse_columns):
                eq.xor(eq.mul(row, column), i == j)
    return matrix, shift


def event_choices(eq, slots, incoming, desired, budget, private_order=(), conditional_ccz=True):
    draws = sorted(set(desired) - set(incoming))
    stages, charged, cubic, prior = [], [], [], {b: [] for b in draws}
    for _ in range(slots):
        ccx, = eq.bits(1)
        hmr = dict(zip(draws, eq.bits(len(draws)), strict=True))
        ccz = dict(zip(desired, eq.bits(len(desired)), strict=True)) if conditional_ccz else {}
        for flags in combinations([ccx, *hmr.values(), *ccz.values()], 2):
            eq.solver.add_clause([-flag for flag in flags])
        for bit, flag in ccz.items():
            if bit in prior:
                eq.solver.add_clause([-flag, *prior[bit]])
        for previous, bit in zip(private_order, private_order[1:]):
            eq.solver.add_clause([-hmr[bit], *prior[previous]])
        stages.append((ccx, hmr, ccz, {bit: list(flags) for bit, flags in prior.items()}))
        charged.append(ccx)
        cubic.extend(ccz.values())
        for bit in draws:
            prior[bit].append(hmr[bit])
    for choices in prior.values():
        eq.solver.add_clause(choices)
        for a, b in combinations(choices, 2):
            eq.solver.add_clause([-a, -b])
    for a, b in combinations(cubic, 2):
        eq.solver.add_clause([-a, -b])
    spare = slots - len(draws) - budget
    if spare == 1:
        # Each draw takes its own slot. One other slot must contain
        # neither a draw nor a Toffoli. It may contain the phase gate.
        witnesses = eq.bits(slots)
        for witness, (ccx, hmr, _, _) in zip(witnesses, stages, strict=True):
            for occupied in (ccx, *hmr.values()):
                eq.solver.add_clause([-witness, -occupied])
        eq.solver.add_clause(witnesses)
    elif spare > 1:
        for group in combinations(charged, budget + 1):
            eq.solver.add_clause([-flag for flag in group])
    return stages


def data_product_floor(inputs, outputs, care):
    pivots = {}

    def extend(word):
        while word:
            bit = word.bit_length() - 1
            if bit not in pivots:
                pivots[bit] = word
                return
            word ^= pivots[bit]

    extend((1 << len(care)) - 1)
    for table in (inputs, outputs):
        before = len(pivots)
        for column in zip(*(table[row] for row in care), strict=True):
            extend(sum(value << i for i, value in enumerate(column)))
    return len(pivots) - before


def partition_failure(inputs, outputs, care, draws):
    fibres, entry_targets = defaultdict(set), {}
    for i in care:
        initial, final = tuple(inputs[i]), tuple(outputs[i])
        if entry_targets.setdefault(initial, final) != final:
            return dict(reason="initial_data_collision")
        fibres[final].add(initial)
    max_fibre = max(map(len, fibres.values()))
    if max_fibre > 1 << draws:
        return dict(reason="measurement_partition_bound", max_output_fibre=max_fibre, new_draws=draws)
    return {}


def early_merge_geometry(inputs, outputs, draw_slot, budget):
    """Price an immediate single reset, optionally preceded by one Toffoli."""
    if draw_slot not in (0, 1):
        raise ValueError("early merge geometry requires slot zero or one")
    width = len(inputs[0])
    labels = [sum(bit << q for q, bit in enumerate(row)) for row in inputs]
    if len(set(labels)) != len(labels):
        return {}
    pairs = [(a, b, x ^ labels[b], outputs[a] == outputs[b])
             for a, x in enumerate(labels) for b in range(a + 1, len(labels))]
    needed = [(a, b, diff) for a, b, diff, merge in pairs if merge]
    directions = sorted({diff for _, _, diff in needed})
    audit = dict(merge_pairs=needed, entry_directions=directions, draw_slot=draw_slot)
    if draw_slot == 0:
        if len(directions) > 1:
            return audit | dict(reason="distinct_entry_merge_directions")
        return {}
    if len(directions) > 2:
        return audit | dict(reason="one_product_cannot_align_merge_directions")
    if len(directions) != 2:
        return {}
    first, second = directions
    update = first ^ second
    # An annihilating control pair spans a two-dimensional space. Replacing
    # the basis or shifting either control changes only an affine shear.
    controls = [mask for mask in range(1, 1 << width) if (mask & update).bit_count() % 2 == 0]
    columns = {mask: sum(((mask & label).bit_count() % 2) << row
                         for row, label in enumerate(labels)) for mask in controls}
    constraints = {erased: [(a, b, merge == (diff != erased))
                             for a, b, diff, merge in pairs if diff in directions]
                   for erased in directions}
    planes = partition_fits = 0
    candidates = []
    min_floor = witness = None
    for a, b in combinations(controls, 2):
        if a ^ b <= b:
            continue
        planes += 1
        product = columns[a] & columns[b]
        for erased, requirements in constraints.items():
            if any(((product >> i ^ product >> j) & 1) != parity
                   for i, j, parity in requirements):
                continue
            partition_fits += 1
            pivot = erased & -erased
            post = []
            for row, label in enumerate(labels):
                value = label ^ (update if (product >> row) & 1 else 0)
                if value & pivot:
                    value ^= erased
                post.append(tuple((value >> q) & 1 for q in range(width)))
            care = range(len(labels))
            forward = data_product_floor(post, outputs, care)
            reverse = data_product_floor(outputs, post, care)
            floor = max(forward, reverse)
            candidate = dict(controls=[a, b], erased_direction=erased,
                             reset_control=pivot, tail_rank=floor,
                             forward_tail_rank=forward, reverse_tail_rank=reverse)
            if min_floor is None or floor < min_floor:
                min_floor = floor
                witness = candidate
            if floor <= budget - 1:
                candidates.append(candidate)
    audit.update(update_direction=update, control_planes=planes, exact_partition_fits=partition_fits,
                 tail_rank_fits=len(candidates), minimum_tail_rank=min_floor, witness=witness,
                 candidates=candidates)
    if not candidates:
        audit["reason"] = "first_product_merge_partition" if not partition_fits else "post_merge_data_rank"
    return audit


def rank_one_events(eq, choices, width):
    actions = []
    for ccx, hmr, _, _ in choices:
        left, right, direction, difference = [eq.bits(width) for _ in range(4)]
        for a, b, c in zip(left, right, difference, strict=True):
            eq.xor([a, b, c])
        for nonzero in (left, right, direction, difference):
            eq.solver.add_clause([-ccx, *nonzero])
        eq.xor([*eq.mul(left, direction), *hmr.values()])
        eq.xor(eq.mul(right, direction))
        actions.append((left, right, direction, eq.bits(2)))
    return actions


def order_affine_controls(eq, left, right, enabled):
    """Allow only left <= right when one of the listed event flags is on."""
    equal = None
    for index in reversed(range(len(left))):
        a, b = left[index], right[index]
        prefix = [] if equal is None else [-equal]
        for flag in enabled:
            eq.solver.add_clause([-flag, *prefix, -a, b])
        if index:
            difference, = eq.bits(1)
            eq.xor([a, b, difference])
            equal = -difference if equal is None else eq.and_(equal, -difference)


def require_row_merge(eq, states, earlier, draw_slots, phase_ok=None):
    """Require two trajectories to agree immediately after some draw."""
    witnesses = []
    for index, (left, right, draws) in enumerate(zip(states, earlier, draw_slots, strict=True)):
        if not draws:
            continue
        merged, = eq.bits(1)
        witnesses.append(merged)
        flags = [flag for flag in draws.values() if flag is not None]
        if flags:
            eq.solver.add_clause([-merged, *flags])
        for a, b in zip(left, right, strict=True):
            eq.solver.add_clause([-merged, -a, b])
            eq.solver.add_clause([-merged, a, -b])
        if phase_ok is not None:
            if index:
                distinct = eq.bits(len(left))
                for a, b, flag in zip(states[index - 1], earlier[index - 1], distinct, strict=True):
                    eq.xor([a, b, flag])
                eq.solver.add_clause([-merged, *distinct])
            for record, selection in draws.items():
                guard = [-merged] if selection is None else [-merged, -selection]
                eq.solver.add_clause([*guard, phase_ok[record]])
    eq.solver.add_clause(witnesses)


def merge_phase_flags(eq, fresh, desired, exports, export_words, row, other):
    flags = {}
    for raw in fresh:
        differs, = eq.bits(1)
        export_bits = [flag for bit, flag in exports.get(raw, {}).items()
                       if (export_words[bit] >> row ^ export_words[bit] >> other) & 1]
        desired_diff = (desired[raw] >> row ^ desired[raw] >> other) & 1
        eq.xor([differs, *export_bits], desired_diff)
        flags[raw] = differs
    return flags


def solve_schedule(inputs, outputs, events, incoming, desired, budget, seconds, *,
                   frames=None, unordered=False, care=None, exportable=(), pinned_exports=None,
                   kernel_constraints=None, distinguish_data=False, private_order=(), enforce_phase=True,
                   export_words=None, conditional_ccz=True, merge_constraints=False, omit_phase=(),
                   rank_one=False, fixed_draw_slot=None, merge_geometry=None, early_merge_directions=None,
                   early_merge_invariants=None, order_controls=False, phase_merge_witnesses=False,
                   _session=None):
    """Return SAT, UNSAT or timeout with ordered affine and phase parameters.

    Words pack the finite care rows, beginning at bit zero. The final
    event is followed by a free affine frame, just as at the entry.
    Incoming records occur before the first event. A private draw is
    specified with desired coefficient zero. A private draw can XOR
    into the explicitly named exportable records. For a fixed single-draw
    date, merge_geometry may supply the complete early_merge_geometry
    receipt computed from these same full rows and budget.
    """
    rows = len(inputs)
    if not rows:
        raise ValueError("the finite care set is empty")
    width = len(inputs[0])
    exportable = tuple(exportable)
    if len(outputs) != rows or any(len(row) != width for row in (*inputs, *outputs)):
        raise ValueError("input and output care rows have inconsistent widths")
    care = list(range(rows)) if care is None else sorted(set(care))
    if not care or any(not 0 <= i < rows for i in care):
        raise ValueError("the encoded row subset is empty or outside the table")
    if budget < 0:
        raise ValueError("the ordinary Toffoli budget cannot be negative")
    if omit_phase and (conditional_ccz or not set(omit_phase) <= set(incoming)
                       or any(desired[bit] for bit in omit_phase)):
        raise ValueError("phase omission requires zero debt on already live records and no conditional CCZ")
    if rank_one and (frames is not None or not unordered):
        raise ValueError("rank-one encoding requires an unpinned unordered schedule")
    if order_controls and (not rank_one or merge_geometry or early_merge_directions or early_merge_invariants):
        raise ValueError("control ordering requires an unrestricted affine-update model")
    if phase_merge_witnesses and not merge_constraints:
        raise ValueError("phase merge witnesses require merge constraints")
    floor = data_product_floor(inputs, outputs, care)
    metadata = dict(variables=0, solver_seconds=0, rows=rows, encoded_rows=len(care),
                    width=width, budget=budget, pinned=frames is not None, unordered=unordered,
                    phase_constrained=enforce_phase)
    if floor > budget:
        return dict(status="unsat", reason="data_affine_rank", required_products=floor, **metadata)
    fresh = sorted(set(desired) - set(incoming))
    if fixed_draw_slot is not None and (not unordered or len(fresh) != 1 or
                                       not 0 <= fixed_draw_slot < len(events)):
        raise ValueError("a fixed draw slot requires a single fresh record in an unordered schedule")
    if early_merge_directions is not None:
        if not rank_one or fixed_draw_slot != 2 or not early_merge_directions:
            raise ValueError("the ordered direction menu requires a rank-one reset at slot two")
        metadata["early_merge_direction_triples"] = len(early_merge_directions)
    if early_merge_invariants is not None:
        if not rank_one or fixed_draw_slot != 3 or not early_merge_invariants:
            raise ValueError("the invariant menu requires a rank-one reset at slot three")
        metadata["early_merge_invariant_spaces"] = len(early_merge_invariants)
    if fixed_draw_slot is not None:
        metadata["fixed_draw_slot"] = fixed_draw_slot
    if merge_geometry:
        metadata["merge_geometry"] = merge_geometry
        if "reason" in merge_geometry:
            return dict(status="unsat", reason=merge_geometry["reason"], **metadata)
    partition = partition_failure(inputs, outputs, care, len(fresh))
    if partition:
        return dict(status="unsat", **partition, **metadata)
    if _session is not None and "solve" in _session:
        return _session["solve"](care, seconds, kernel_constraints, reused=True)
    eq = Equations()
    frame_count = len(events) + 1
    if frames is not None and len(frames) != frame_count:
        raise ValueError("one affine frame is required at every event and the exit")
    affine = [None if rank_one and i < frame_count - 1 else
              frame_variables(eq, width, None if frames is None else frames[i],
                              None if kernel_constraints is None else sorted(kernel_constraints.get(i, ())))
              for i in range(frame_count)]
    if unordered and width < 3:
        raise ValueError("unordered synthesis requires at least three wires")
    private = set(desired) - set(incoming) - set(exportable)
    if private_order and (not unordered or frames is not None or pinned_exports is not None
                          or not exportable or set(private_order) != private
                          or len(private_order) != len(private)):
        raise ValueError("private chronology requires freely named private draws and a free export map")
    choices = event_choices(eq, len(events), incoming, desired, budget, private_order,
                            conditional_ccz=conditional_ccz) if unordered else []
    actions = rank_one_events(eq, choices, width) if rank_one else []
    cubes = [(eq.bits(width), eq.bits(1)[0]) for _ in events] if rank_one and conditional_ccz else []
    if order_controls:
        for i, ((ccx, _, ccz, _), (left, right, _, _)) in enumerate(zip(choices, actions, strict=True)):
            order_affine_controls(eq, left, right, [ccx, *ccz.values()])
            if ccz:
                order_affine_controls(eq, right, cubes[i][0], ccz.values())
    if fixed_draw_slot is not None:
        eq.fix(choices[fixed_draw_slot][1][fresh[0]], True)
        if rank_one and fixed_draw_slot == 1 and merge_geometry and "update_direction" in merge_geometry:
            eq.fix(choices[0][0], True)
            left, right, update, ccx_offsets = actions[0]
            reset, _, erase, hmr_offsets = actions[1]
            for q, variable in enumerate(update):
                eq.fix(variable, bool(merge_geometry["update_direction"] >> q & 1))
            for flag in (*ccx_offsets, *hmr_offsets):
                eq.fix(flag, False)
            menu = merge_geometry.get("solver_candidates", merge_geometry["candidates"])
            selectors = eq.bits(len(menu))
            eq.solver.add_clause(selectors)
            for flag, candidate in zip(selectors, menu, strict=True):
                a, b = candidate["controls"]
                for bits, mask in ((left, a), (right, b), (erase, candidate["erased_direction"]),
                                   (reset, candidate["reset_control"])):
                    for q, variable in enumerate(bits):
                        eq.solver.add_clause([-flag, variable if mask >> q & 1 else -variable])
    if early_merge_directions is not None:
        eq.fix(choices[0][0], True)
        eq.fix(choices[1][0], True)
        selectors = eq.bits(len(early_merge_directions))
        eq.solver.add_clause(selectors)
        for flag, triple in zip(selectors, early_merge_directions, strict=True):
            for action, direction in zip(actions[:3], triple, strict=True):
                for q, variable in enumerate(action[2]):
                    eq.solver.add_clause([-flag, variable if direction >> q & 1 else -variable])
    if early_merge_invariants is not None:
        for slot in range(3):
            eq.fix(choices[slot][0], True)
        directions = [action[2] for action in actions[:4]]
        independent = []
        for size in range(1, 5):
            for group in combinations(directions, size):
                delta = eq.bits(width)
                for column, bit in zip(zip(*group, strict=True), delta, strict=True):
                    eq.xor([*column, bit])
                independent.append(delta)
        parities = {}
        for mask in {mask for dual, _ in early_merge_invariants for mask in dual}:
            parities[mask] = eq.bits(4)
            for direction, value in zip(directions, parities[mask], strict=True):
                eq.xor([value, *(bit for q, bit in enumerate(direction) if mask >> q & 1)])
        selectors = eq.bits(len(early_merge_invariants))
        eq.solver.add_clause(selectors)
        for flag, (dual, full_rank) in zip(selectors, early_merge_invariants, strict=True):
            for mask in dual:
                for value in parities[mask]:
                    eq.solver.add_clause([-flag, -value])
            if full_rank:
                for nonzero in independent:
                    eq.solver.add_clause([-flag, *nonzero])
    if not conditional_ccz and any(event.kind == "ccz" for event in events):
        raise ValueError("the fixed schedule contains a spent conditional CCZ")
    if unordered and frames is not None:
        for event, (ccx, hmr, ccz, _) in zip(events, choices, strict=True):
            eq.fix(ccx, event.kind == "ccx")
            for bit, flag in hmr.items():
                eq.fix(flag, event.kind == "hmr" and event.record == bit)
            for bit, flag in ccz.items():
                eq.fix(flag, event.kind == "ccz" and event.record == bit)
    enabled = [] if unordered else eq.bits(sum(event.kind == "ccx" for event in events))
    if budget < len(enabled):
        for group in combinations(enabled, budget + 1):
            eq.solver.add_clause([-bit for bit in group])
    if frames is not None and budget >= len(enabled):
        for bit in enabled:
            eq.fix(bit, True)

    # The monomials are 1, x_i, and x_i*x_j at a single available cut.
    pairs = list(combinations(range(width), 2))
    phase = []
    available = list(incoming)
    for i, event in enumerate((*events, None)):
        if unordered:
            phase.append({bit: eq.bits(1 + width + len(pairs)) for bit in desired if bit not in omit_phase}
                         if enforce_phase else {})
            if enforce_phase and event is not None:
                for bit, earlier in choices[i][3].items():
                    for flag in phase[-1][bit]:
                        eq.solver.add_clause([-flag, *earlier])
            continue
        phase.append({bit: eq.bits(1 + width + len(pairs)) for bit in available if bit not in omit_phase}
                     if enforce_phase else {})
        if event and event.kind == "hmr":
            if event.record in available:
                raise ValueError("measurement records must be fresh")
            available.append(event.record)
    if unordered:
        available = list(desired)
    if set(available) != set(desired):
        raise ValueError("the coefficient contract must name every raw record")
    if (len(exportable) != len(set(exportable))
            or not set(exportable) <= set(available)
            or export_words is None and set(exportable) & set(incoming)
            or export_words is not None and set(export_words) != set(exportable)
            or exportable and any(desired[bit] for bit in private)):
        raise ValueError("record exports must map zero-phase private draws into named output draws")
    raw_export_words = desired if export_words is None else export_words
    exports = {bit: dict(zip(exportable, eq.bits(len(exportable)), strict=True))
               for bit in sorted(private)} if exportable else {}
    single_merge = merge_constraints and len(fresh) == 1
    multiple_merges = merge_constraints and len(fresh) > 1
    merge_slots = ()
    if multiple_merges:
        merge_slots = ([hmr for _, hmr, _, _ in choices] if unordered else
                       [{event.record: None} if event.kind == "hmr" else {} for event in events])
    if single_merge and enforce_phase:
        [raw] = fresh
        groups = defaultdict(dict)
        for i, final in enumerate(outputs):
            groups[tuple(final)].setdefault(tuple(inputs[i]), i)
        for reps in groups.values():
            for a, b in combinations(reps.values(), 2):
                flags = [flag for bit, flag in exports.get(raw, {}).items()
                         if (raw_export_words[bit] >> a ^ raw_export_words[bit] >> b) & 1]
                rhs = 1 ^ ((desired[raw] >> a ^ desired[raw] >> b) & 1)
                eq.xor(flags, rhs)
    if pinned_exports is not None:
        if not pinned_exports.keys() <= exports.keys() or any(
            not set(targets) <= set(exportable) for targets in pinned_exports.values()
        ):
            raise ValueError("the pinned record map falls outside available exports")
        for bit, flags in exports.items():
            for target, flag in flags.items():
                eq.fix(flag, target in pinned_exports.get(bit, ()))

    row_states = {}
    merge_pairs = 0
    encoded = set()
    excluded = {i: set(vectors) for i, vectors in (kernel_constraints or {}).items()}

    def solve_more(requested, seconds, kernels, *, reused=False):
        nonlocal merge_pairs
        if not encoded.issubset(requested):
            raise ValueError("incremental refinement cannot remove encoded rows")
        new_rows = sorted(set(requested) - encoded)
        if reused:
            for date, vectors in (kernels or {}).items():
                previous = excluded.setdefault(date, set())
                additional = set(vectors) - previous
                if additional and affine[date] is not None:
                    matrix, _ = affine[date]
                    exclude_frame_kernels(eq, matrix, sorted(additional))
                previous.update(additional)
        for row in new_rows:
            before, after = inputs[row], outputs[row]
            state = eq.bits(width)
            zero, = eq.bits(1)
            eq.fix(zero, False)
            for bit, value in zip(state, before, strict=True):
                eq.fix(bit, value)
            accumulated = {bit: [] for bit in available}
            gates = iter(enabled)
            states = []
            for i, event in enumerate((*events, None)):
                if affine[i] is not None:
                    matrix, shift = affine[i]
                    transformed = eq.bits(width)
                    for dest, flags, offset in zip(transformed, matrix, shift, strict=True):
                        eq.xor([dest, offset, *eq.mul(flags, state)])
                    state = transformed
                if enforce_phase:
                    monomials = eq.bits(1)
                    eq.fix(monomials[0], True)
                    monomials.extend(state)
                    monomials.extend(eq.and_(state[a], state[b]) for a, b in pairs)
                    for bit, coefficients in phase[i].items():
                        accumulated[bit].extend(eq.mul(coefficients, monomials))
                if event is None:
                    break
                if rank_one:
                    ccx, hmr, ccz, _ = choices[i]
                    left, right, direction, shifts = actions[i]
                    a, b, change = eq.bits(3)
                    eq.xor([a, shifts[0], *eq.mul(left, state)])
                    eq.xor([b, shifts[1], *eq.mul(right, state)])
                    reset = {bit: eq.and_(flag, a) for bit, flag in hmr.items()}
                    if enforce_phase:
                        for bit, signal in reset.items():
                            accumulated[bit].append(signal)
                        if ccz:
                            third, offset = cubes[i]
                            c, = eq.bits(1)
                            eq.xor([c, offset, *eq.mul(third, state)])
                            cube = eq.and_(eq.and_(a, b), c)
                            for bit, flag in ccz.items():
                                accumulated[bit].append(eq.and_(flag, cube))
                    eq.xor([change, eq.and_(ccx, eq.and_(a, b)), *reset.values()])
                    updated = eq.bits(width)
                    for dest, old_bit, dot in zip(updated, state, direction, strict=True):
                        eq.xor([dest, old_bit, eq.and_(dot, change)])
                    state = updated
                elif unordered:
                    ccx, hmr, ccz, _ = choices[i]
                    a, b, target = state[:3]
                    product = eq.and_(a, b)
                    reset = {bit: eq.and_(flag, target) for bit, flag in hmr.items()}
                    if enforce_phase:
                        cube = eq.and_(product, target)
                        for bit, signal in reset.items():
                            accumulated[bit].append(signal)
                        for bit, flag in ccz.items():
                            accumulated[bit].append(eq.and_(flag, cube))
                    updated, = eq.bits(1)
                    eq.xor([updated, target, eq.and_(ccx, product), *reset.values()])
                    state = state.copy()
                    state[2] = updated
                elif event.kind == "ccx":
                    a, b, target = event.wires
                    product = eq.and_(next(gates), eq.and_(state[a], state[b]))
                    updated, = eq.bits(1)
                    eq.xor([updated, product, state[target]])
                    state = state.copy()
                    state[target] = updated
                elif event.kind == "hmr":
                    target, = event.wires
                    accumulated[event.record].append(state[target])
                    state = state.copy()
                    state[target] = zero
                elif event.kind == "ccz":
                    a, b, c = event.wires
                    accumulated[event.record].append(eq.and_(eq.and_(state[a], state[b]), state[c]))
                else:
                    raise ValueError(f"unknown event kind: {event.kind}")
                if distinguish_data or merge_constraints:
                    states.append(state)
            for bit, value in zip(state, after, strict=True):
                eq.fix(bit, value)
            if enforce_phase:
                for bit, terms in accumulated.items():
                    terms.extend(flag for target, flag in exports.get(bit, {}).items() if raw_export_words[target] >> row & 1)
                    eq.xor(terms, desired[bit] >> row & 1)
            if distinguish_data or merge_constraints:
                for prior, prior_states in row_states.items():
                    same = outputs[row] == outputs[prior]
                    if multiple_merges and same and inputs[row] != inputs[prior]:
                        phase_ok = (merge_phase_flags(eq, fresh, desired, exports, raw_export_words, row, prior)
                                    if enforce_phase and phase_merge_witnesses else None)
                        require_row_merge(eq, states, prior_states, merge_slots, phase_ok)
                        merge_pairs += 1
                        continue
                    must_merge = single_merge and same and inputs[row] != inputs[prior]
                    if not must_merge and (same or not distinguish_data):
                        continue
                    for i, (live, other) in enumerate(zip(states, prior_states, strict=True)):
                        if must_merge and not unordered and events[i].kind != "hmr":
                            continue
                        different = eq.bits(width)
                        for a, b, flag in zip(live, other, different, strict=True):
                            eq.xor([a, b, flag])
                        if must_merge:
                            guard = [-choices[i][1][fresh[0]]] if unordered else []
                            for flag in different:
                                eq.solver.add_clause([*guard, -flag])
                        else:
                            eq.solver.add_clause(different)
                row_states[row] = states
        encoded.update(new_rows)
        started = monotonic()
        result, assignment = eq.solver.solve(time_limit=seconds)
        outcome = metadata | dict(encoded_rows=len(encoded), status="sat" if result is True else "unsat" if result is False else "timeout",
                                  variables=eq.variables, solver_seconds=round(monotonic() - started, 3),
                                  rank_one=rank_one)
        if result is True:
            def mask(bits):
                return sum(1 << i for i, bit in enumerate(bits) if assignment[bit])

            identity = [1 << (i + 1) for i in range(width)]
            outcome["frames"] = []
            for frame in affine:
                if frame is None:
                    outcome["frames"].append(identity)
                else:
                    matrix, shifts = frame
                    outcome["frames"].append([mask(row) << 1 | int(bool(assignment[offset]))
                                              for row, offset in zip(matrix, shifts, strict=True)])
            if rank_one:
                outcome["actions"] = [[mask(a), mask(b), mask(d), mask(shifts)] for a, b, d, shifts in actions]
            if cubes:
                outcome["cube_controls"] = [[mask(bits), int(bool(assignment[offset]))] for bits, offset in cubes]
            outcome["phase"] = [{bit: mask(choices) for bit, choices in cut.items()} for cut in phase]
            outcome["enabled"] = [bool(assignment[bit]) for bit in enabled]
            outcome["record_xors"] = {
                bit: [target for target, flag in flags.items() if assignment[flag]]
                for bit, flags in exports.items() if any(assignment[flag] for flag in flags.values())
            }
            if unordered:
                selected = []
                for ccx, hmr, ccz, _ in choices:
                    event = Event("none", ())
                    if assignment[ccx]:
                        event = Event("ccx", (0, 1, 2))
                    for name, flags, wires in (("hmr", hmr, (2,)), ("ccz", ccz, (0, 1, 2))):
                        for bit, flag in flags.items():
                            if assignment[flag]:
                                event = Event(name, wires, bit)
                    selected.append(event)
                outcome["events"] = [dict(kind=e.kind, wires=e.wires, record=e.record) for e in selected]
                outcome["enabled"] = [True] * sum(e.kind == "ccx" for e in selected)
        if _session is not None:
            outcome.update(new_rows=len(new_rows), reused_solver=reused)
        if multiple_merges:
            outcome["required_merge_pairs"] = merge_pairs
        return outcome

    if _session is not None:
        _session["solve"] = solve_more
    return solve_more(care, seconds, kernel_constraints)


def packed_trace(inputs, events, desired, model):
    one = (1 << len(inputs)) - 1
    columns = [sum(value << i for i, value in enumerate(col)) for col in zip(*inputs, strict=True)]
    events = [Event(**event) for event in model["events"]] if "events" in model else events
    coefficients = dict.fromkeys(desired, 0)
    available = set(desired) - {event.record for event in events if event.kind == "hmr"}
    cuts = []
    enabled = iter(model["enabled"])
    for i, (frame, event) in enumerate(zip(model["frames"], (*events, None), strict=True)):
        columns = [masked_xor(mask, [one, *columns]) for mask in frame]
        monomials = [one, *columns, *(a & b for a, b in combinations(columns, 2))]
        cuts.append((set(available), monomials))
        if event is None or event.kind == "none":
            continue
        if "actions" in model:
            left, right, direction, shifts = model["actions"][i]
            a = masked_xor(left, columns) ^ (one if shifts & 1 else 0)
            if event.kind == "ccz":
                third, offset = model["cube_controls"][i]
                b = masked_xor(right, columns) ^ (one if shifts & 2 else 0)
                c = masked_xor(third, columns) ^ (one if offset else 0)
                coefficients[event.record] ^= a & b & c
                continue
            if event.kind == "hmr":
                coefficients[event.record] ^= a
                change = a
                available.add(event.record)
            else:
                b = masked_xor(right, columns) ^ (one if shifts & 2 else 0)
                change = a & b
            columns = [old ^ (change if direction >> j & 1 else 0) for j, old in enumerate(columns)]
        elif event.kind == "ccx":
            a, b, c = event.wires
            if next(enabled):
                columns[c] ^= columns[a] & columns[b]
        elif event.kind == "hmr":
            wire, = event.wires
            coefficients[event.record] ^= columns[wire]
            columns[wire] = 0
            available.add(event.record)
        elif event.kind == "ccz":
            a, b, c = event.wires
            coefficients[event.record] ^= columns[a] & columns[b] & columns[c]
    return columns, cuts, coefficients


def masked_xor(mask, words):
    word = 0
    while mask:
        lowest = mask & -mask
        word ^= words[lowest.bit_length() - 1]
        mask ^= lowest
    return word


def verify_schedule(inputs, outputs, events, desired, model, *, export_words=None):
    """Replay a concrete model on all rows, including every raw sign."""
    columns, cuts, coefficients = packed_trace(inputs, events, desired, model)
    target = [sum(value << i for i, value in enumerate(col)) for col in zip(*outputs, strict=True)]
    for (available, monomials), phase in zip(cuts, model["phase"], strict=True):
        for record, mask in phase.items():
            bit = int(record)
            if mask and bit not in available:
                raise ValueError("phase refers to an unavailable raw record")
            coefficients[bit] ^= masked_xor(mask, monomials)
    wanted = dict(desired)
    for raw, targets in model.get("record_xors", {}).items():
        for bit in targets:
            wanted[int(raw)] ^= (desired if export_words is None else export_words)[bit]
    differences = [a ^ b for a, b in zip(columns, target, strict=True)]
    phase_differences = {bit: coefficients[bit] ^ word for bit, word in wanted.items()}
    bad = 0
    for word in (*differences, *phase_differences.values()):
        bad |= word
    return dict(rows=[i for i in range(len(inputs)) if bad >> i & 1], data=differences, phase=phase_differences)


def column_solution(words, target):
    return decode_coordinates(coordinate_basis(words), target)


def fit_signed_phases(inputs, events, incoming, desired, model, *,
                      exportable=(), pinned_exports=None, export_words=None, omit_phase=()):
    """Complete an existing data tape's signed phase by exact linear solves."""
    _, cuts, intrinsic = packed_trace(inputs, events, desired, model)
    dates = [dict.fromkeys(available - set(omit_phase), 0) for available, _ in cuts]
    exports = {} if pinned_exports is None else dict(pinned_exports)
    raw_export_words = desired if export_words is None else export_words
    private = set(desired) - set(incoming) - set(exportable) if exportable else set()
    labels = {}
    for bit, required in desired.items():
        if bit in omit_phase:
            if required != intrinsic[bit]:
                labels[bit] = "omitted_nonzero_phase"
            continue
        terms = [(date, j, word) for date, (available, monomials) in enumerate(cuts) if bit in available
                 for j, word in enumerate(monomials)]
        targets = exportable if pinned_exports is None and bit in private else ()
        if pinned_exports is not None:
            for named in pinned_exports.get(bit, ()):
                required ^= raw_export_words[named]
        code = column_solution([*(w for _, _, w in terms), *(raw_export_words[b] for b in targets)],
                               required ^ intrinsic[bit])
        if code is None:
            labels[bit] = "outside_dated_span"
            continue
        for i, (date, index, _) in enumerate(terms):
            if code >> i & 1:
                dates[date][bit] |= 1 << index
        selected = [named for i, named in enumerate(targets, len(terms)) if code >> i & 1]
        if selected:
            exports[bit] = selected
    if labels:
        return None, labels
    return model | dict(phase=dates, record_xors=exports), {}


def frame_kernel(frame):
    """Return independent vectors that a concrete linear frame sends to zero."""
    pivots, kernel = {}, []
    for j in range(len(frame)):
        word = sum((code >> (j + 1) & 1) << i for i, code in enumerate(frame))
        vector = 1 << j
        while word:
            bit = word.bit_length() - 1
            if bit not in pivots:
                pivots[bit] = word, vector
                break
            previous, witness = pivots[bit]
            word ^= previous
            vector ^= witness
        if not word:
            kernel.append(vector)
    return kernel


def refine_schedule(inputs, outputs, events, incoming, desired, budget, seconds, *,
                    initial_rows, batch=4, max_rounds=32, lazy_invertibility=False,
                    lift_phases=False, data_first=False, incremental=False, **options):
    """Add counterexample rows until the complete finite contract passes."""
    start = monotonic()
    care = set(initial_rows)
    if not care or batch < 1 or max_rounds < 1:
        raise ValueError("refinement needs initial rows and positive batch and round limits")
    partition = partition_failure(inputs, outputs, range(len(inputs)), len(set(desired) - set(incoming)))
    if partition:
        return dict(status="unsat", **partition, variables=0, encoded_rows=0, refinement=[],
                    wall_seconds=round(monotonic() - start, 3), learned_kernel_constraints=0)
    history = []
    kernels = {} if lazy_invertibility else None
    session = {} if incremental else None
    enforce_phase = not data_first
    result = dict(status="timeout")
    for _ in range(max_rounds):
        remaining = seconds - (monotonic() - start)
        if remaining <= 0:
            break
        candidate = solve_schedule(inputs, outputs, events, incoming, desired, budget, remaining,
                                   care=care, kernel_constraints=kernels, enforce_phase=enforce_phase,
                                   _session=session, **options)
        log = {key: candidate[key] for key in ("status", "variables", "encoded_rows", "solver_seconds")}
        if "reason" in candidate:
            log["reason"] = candidate["reason"]
        if incremental:
            log.update(reused_solver=candidate.get("reused_solver", False),
                       new_rows=candidate.get("new_rows", 0))
        if "required_merge_pairs" in candidate:
            log["required_merge_pairs"] = candidate["required_merge_pairs"]
        log["row_indices"] = sorted(care)
        log["phase_constrained"] = enforce_phase
        history.append(log)
        if candidate["status"] != "sat":
            result = candidate
            break
        export_words = options.get("export_words")
        failure = verify_schedule(inputs, outputs, events, desired, candidate, export_words=export_words)
        data_bad = 0
        for word in failure["data"]:
            data_bad |= word
        if lift_phases and (enforce_phase or not data_bad):
            lifted, refusals = fit_signed_phases(inputs, events, incoming, desired, candidate,
                                                exportable=options.get("exportable", ()),
                                                pinned_exports=options.get("pinned_exports"),
                                                export_words=export_words, omit_phase=options.get("omit_phase", ()))
            log["phase_lift_refusals"] = refusals
            if lifted is not None:
                candidate = lifted
                failure = verify_schedule(inputs, outputs, events, desired, candidate, export_words=export_words)
        singular = {}
        if lazy_invertibility:
            singular = {i: vectors for i, frame in enumerate(candidate["frames"])
                        if (vectors := frame_kernel(frame))}
            for i, vectors in singular.items():
                prior = kernels.setdefault(i, set())
                if prior.intersection(vectors):
                    raise ValueError("a solved matrix violates its learned invertibility constraints")
                prior.update(vectors)
            log["singular_frames"] = singular
        if not failure["rows"] and not singular:
            result = candidate | {"full_rows_verified": len(inputs)}
            break
        bad = failure["rows"] if enforce_phase else [i for i in range(len(inputs)) if data_bad >> i & 1]
        if care.intersection(bad):
            raise ValueError("the packed verifier disagrees on an encoded row")
        if not enforce_phase and not bad and not singular:
            enforce_phase = True
            if session is not None:
                session.clear()
            bad = [i for i in failure["rows"] if i not in care]
        count = min(batch, len(bad))
        added = [bad[i * len(bad) // count] for i in range(count)]
        log.update(failed_rows=bad, added_rows=added,
                   failed_phase_records=[bit for bit, word in failure["phase"].items() if word],
                   failed_data_wires=[wire for wire, word in enumerate(failure["data"]) if word])
        care.update(added)
    return result | dict(refinement=history, wall_seconds=round(monotonic() - start, 3),
                         learned_kernel_constraints=sum(map(len, kernels.values())) if kernels is not None else 0)
