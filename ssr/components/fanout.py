"""Nominate shared-control CCX pairs satisfying SharedFanout.correct."""
from collections import Counter
from . import measured, view

THEOREM = 'SharedFanout.correct'
WRITES_LAST = {'X', 'CX', 'CCX'}
DIAGONAL = {'Z', 'CZ', 'CCZ', 'Z_POW'}


def flat(row):
    return row['bc'] is None and not row['condition_depth'] and len(row['q']) == len(set(row['q']))


def obstruction(body, controls, pivot, other):
    for row in body:
        wires = row['q']
        if not flat(row) or row['opcode'] not in WRITES_LAST | DIAGONAL:
            return 'unsupported body operation or guard'
        if other in wires:
            return 'body accesses second target'
        if row['opcode'] in WRITES_LAST and wires[-1] in (*controls, pivot):
            return 'body writes a control or pivot'
    return None


def first_pair(rows):
    rejected = Counter()
    for end, last in enumerate(rows):
        if last['opcode'] != 'CCX' or not flat(last):
            continue
        controls = set(last['q'][:2])
        for start in range(max(0, end - 32), end):
            first = rows[start]
            if first['opcode'] != 'CCX' or not flat(first) or controls != set(first['q'][:2]):
                continue
            pivot, other = first['q'][2], last['q'][2]
            if pivot == other:
                continue
            reason = obstruction(rows[start+1:end], controls, pivot, other)
            if reason:
                rejected[reason] += 1
            else:
                return (start, end), dict(rejected)
    return None, dict(rejected)


def decide(source):
    rows = source['records']
    pair, rejected = first_pair(rows)
    result = dict(schema='ssr-shared-fanout/1', theorem=THEOREM, tier='local component prescreen',
                  source={k:source[k] for k in ('path','sha256','start','stop','source_ops')},
                  full_task_admission='pending', rejected_before_first_match=rejected)
    if pair is None:
        return dict(result, decision='ineligible', reason='no qualifying shared product in this window')
    lo, hi = pair
    pivot, other = rows[lo]['q'][2], rows[hi]['q'][2]
    cx = f'CX q{pivot} q{other}'
    original = rows[lo:hi+1]
    candidate = [view.parse(cx), *rows[lo:hi], view.parse(cx)]
    try:
        proof = measured.compare(original, candidate, outcomes={'source':{}, 'child':{}})
    except measured.NotEntered as e:
        return dict(result, decision='not_entered', reason=str(e))
    if not proof['equivalent']:
        return dict(result, decision='counterexample', proof=proof)
    a, b = source['start'] + lo, source['start'] + hi
    return dict(result, decision='proved', proof=proof, endpoints=[a,b],
                edit_script=f'insert {a} => {cx}\nreplace {b} => {cx}\n',
                costs=dict(source=view.costs(original), candidate=view.costs(candidate)))
