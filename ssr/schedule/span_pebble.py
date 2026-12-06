# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Exact span-state schedule search for an AND network on k scratch wires (contract version 1).

Promoted in 0.5 from the OB-I6/OB-I7 research search (``genpeb2``/``genpeb3``,
Claude/P pathway). Problem: compute the output of an AND network onto scratch
wires, ending with exactly the goal held, at minimum expected Toffoli cost.

Network format (``net``)::

    {"gates": [[A, B], ...],   # gate j = A AND B; A, B are affine forms
     "out": F,                 # the form to leave on the scratch wires
     "s": s}                   # gates with index >= s must also be held at the end
    form = {"x": [input labels], "g": [earlier gate indices], "c": 0 or 1}

Inputs ``x`` live on fixed wires and are always available. Scratch wires hold
XORs of gate values; CNOTs among them are free, so the state is the span ``S``
(dimension at most ``nscratch``) of their contents, each vector a bit mask over
gates. Moves (cost in mean Toffolis):

``add j`` (1)
    Choose a hyperplane ``W`` of ``S`` and a coset ``c + W`` for the target
    wire: ``S' = W + <c ^ e_j>``; with a clean wire available, ``S' = S + <e_j>``.
    Both operands' gate parts must lie in span(``W``) (the physical rule).
``meas c`` (0)
    Measure ``c`` in ``S \\ W``: free if the phase rule accepts ``(c, W)``.
``drop c`` (arm / 2)
    Otherwise measure and, on outcome 1, run a closed walk back to ``W``
    paying the pending phase mask in rule-accepted pieces; the arm's Toffolis
    count one half.

Phase rules: ``"ops"`` (every gate in the mask has both operands in ``W``;
a single gate may be paid when its operands are in ``S``) or any object with
``test(phase_mask, span_masks) -> bool`` (for example
:class:`ssr.schedule.quadratic_rule.QuadraticPhaseRule`).

A *borrowed* (dirty) wire is modelled by ``virt``: a mask of virtual gates
standing for that wire's unknown value. They are never added, measured or paid;
the search starts from span ``<virt>`` and must end at ``<virt, goal>``.

Contract: Dijkstra over this state space returns the exact optimum *for this
model and gate set*, or ``None`` when nothing reaches the goal within
``max_cost``. It is not a bound for other encodings (different networks, more
wires, non-span states, or arms longer than ``arm_max``).
"""
from __future__ import annotations

import heapq


def canon(vectors):
    """Fully reduced row-echelon basis of span(vectors), as a sorted tuple."""
    basis = []
    for v in vectors:
        for x in basis:
            if v ^ x < v:
                v ^= x
        if v:
            basis = [x ^ v if x ^ v < x else x for x in basis]
            basis.append(v)
    basis.sort(reverse=True)
    out = []
    for v in basis:
        for x in out:
            if v ^ x < v:
                v ^= x
        if v:
            out.append(v)
    reduced = []
    for i, v in enumerate(out):
        for x in out[i + 1:]:
            if v ^ x < v:
                v ^= x
        reduced.append(v)
    return tuple(sorted(reduced))


def elems(basis):
    """All 2^d elements of the span of ``basis``."""
    e = [0]
    for v in basis:
        e = e + [x ^ v for x in e]
    return e


_HYPERPLANES = {}


def hyperplanes(basis):
    """All ``(canonical W, coset elements)`` with ``W`` a hyperplane of span(basis)."""
    key = tuple(basis)
    if key in _HYPERPLANES:
        return _HYPERPLANES[key]
    d = len(basis)
    out = []
    for lam in range(1, 1 << d):
        inside, coset = [], []
        for coord in range(1 << d):
            v = 0
            for i in range(d):
                if coord >> i & 1:
                    v ^= basis[i]
            (coset if bin(coord & lam).count("1") & 1 else inside).append(v)
        out.append((canon(inside), coset))
    _HYPERPLANES[key] = out
    return out


def form_mask(form):
    """Bit mask of the gate part of an affine form."""
    return sum(1 << g for g in form["g"])


def goal_mask(net):
    goal = form_mask(net["out"])
    for i in range(net["s"], len(net["gates"])):
        goal |= 1 << i
    return goal


def plan(net, rule="ops", nscratch=3, arm_max=8, max_cost=14, virt=0):
    """Return ``(optimum cost or None, steps, states explored)``.

    ``rule`` is ``"ops"`` or an object with ``test(mask, span_masks)``.
    ``steps`` lists moves: ``("add", j, coset or "clean", W)``,
    ``("meas", c, W)``, ``("drop", c, arm_steps, W)`` and in arms ``("pay", q)``.
    """
    gates = net["gates"]
    k = len(gates)
    exact = rule != "ops"
    if exact and not hasattr(rule, "test"):
        raise ValueError("rule must be 'ops' or provide test(mask, span_masks)")
    am = [form_mask(a) for a, _ in gates]
    bm = [form_mask(b) for _, b in gates]
    goal = goal_mask(net)
    spanset = {}

    def sset(span):
        if span not in spanset:
            spanset[span] = set(elems(span))
        return spanset[span]

    def ops_ok(j, span):
        if virt >> j & 1:
            return False
        s = sset(span)
        return am[j] in s and bm[j] in s

    def meas_free(c, span):
        if c & virt:
            return False
        if not exact:
            return all(ops_ok(j, span) for j in range(k) if c >> j & 1)
        return rule.test(c, list(span))

    def pay_free(q, span):
        if not exact:
            return bin(q).count("1") == 1 and ops_ok(q.bit_length() - 1, span)
        return rule.test(q, list(span))

    def adds(span):
        out = []
        if len(span) < nscratch:
            for j in range(k):
                if ops_ok(j, span):
                    out.append((canon(list(span) + [1 << j]), ("add", j, "clean", span)))
        for inside, coset in hyperplanes(list(span)):
            c = coset[0]
            for j in range(k):
                if ops_ok(j, inside):
                    out.append((canon(list(inside) + [c ^ (1 << j)]), ("add", j, c, inside)))
        return out

    arms = {}

    def arm(start_span, pending):
        key = (start_span, pending)
        if key in arms:
            return arms[key]
        first = (start_span, pending)
        heap = [(0, 0, first)]
        dist = {first: 0}
        back = {first: None}
        counter = 0
        result = (None, None)
        while heap:
            d, _, state = heapq.heappop(heap)
            if d > dist[state]:
                continue
            span, owed = state
            if span == start_span and owed == 0:
                steps = []
                while back[state] is not None:
                    state, step = back[state]
                    steps.append(step)
                result = (d, steps[::-1])
                break

            def push(nxt, cost, step):
                nonlocal counter
                nd = d + cost
                if nd <= arm_max and (nxt not in dist or nd < dist[nxt]):
                    dist[nxt] = nd
                    back[nxt] = (state, step)
                    counter += 1
                    heapq.heappush(heap, (nd, counter, nxt))

            if owed:
                if pay_free(owed, span):
                    push((span, 0), 0, ("pay", owed))
                elif exact:
                    for q in range(1, 1 << k):
                        if q != owed and pay_free(q, span):
                            push((span, owed ^ q), 0, ("pay", q))
                else:
                    for j in range(k):
                        if owed >> j & 1 and pay_free(1 << j, span):
                            push((span, owed ^ (1 << j)), 0, ("pay", 1 << j))
            for nxt, step in adds(span):
                push((nxt, owed), 1, step)
            for inside, coset in hyperplanes(list(span)):
                for c in coset:
                    if meas_free(c, inside):
                        push((inside, owed), 0, ("meas", c, inside))
        arms[key] = result
        return result

    start = canon([virt]) if virt else ()
    target = canon([virt, goal]) if virt else (goal,)
    heap = [(0, 0, start, None)]
    dist = {start: 0}
    back = {start: None}
    counter = 0
    # Lazy drop edges are queued at d + 0.5 (an arm costs at least one Toffoli)
    # and priced only when popped.
    while heap:
        d, _, span, lazy = heapq.heappop(heap)
        if lazy is not None:
            origin, d_origin, c = lazy
            if d_origin > dist.get(origin, float("inf")):
                continue
            arm_cost, arm_steps = arm(span, c)
            if arm_cost is None:
                continue
            nd = d_origin + 0.5 * arm_cost
            if nd <= max_cost and (span not in dist or nd < dist[span]):
                dist[span] = nd
                back[span] = (origin, ("drop", c, arm_steps, span))
                counter += 1
                heapq.heappush(heap, (nd, counter, span, None))
            continue
        if d > dist[span] or d > max_cost:
            continue
        if span == target:
            steps = []
            state = span
            while back[state] is not None:
                state, step = back[state]
                steps.append(step)
            return d, steps[::-1], len(dist)

        def push(nxt, cost, step):
            nonlocal counter
            nd = d + cost
            if nd <= max_cost and (nxt not in dist or nd < dist[nxt]):
                dist[nxt] = nd
                back[nxt] = (span, step)
                counter += 1
                heapq.heappush(heap, (nd, counter, nxt, None))

        for nxt, step in adds(span):
            push(nxt, 1, step)
        for inside, coset in hyperplanes(list(span)):
            for c in coset:
                if meas_free(c, inside):
                    push(inside, 0, ("meas", c, inside))
                elif c & virt:
                    continue
                elif d + 0.5 <= max_cost and (inside not in dist or d + 0.5 < dist[inside]):
                    counter += 1
                    heapq.heappush(heap, (d + 0.5, counter, inside, (span, d, c)))
    return None, None, len(dist)
