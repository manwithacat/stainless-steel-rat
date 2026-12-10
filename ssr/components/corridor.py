"""Decide whether two nominated charged endpoints can be removed together.

Adapted from the vqcc-research corridor and measured follow-up (R, Apache-2.0).
All entry qubits are dirty and all classical records are public.
"""
from . import measured, view
from .common import K


def endpoint(row):
    op = row['code']
    q = row['q']
    if len(q) != 3 or len(set(q)) != 3:
        return None
    if op == 0x30:
        return op, tuple(sorted(q))
    if op == 0x31:
        return op, tuple(sorted(q[:2])), q[2]
    if op == 0x32:
        return op, q[0], tuple(sorted(q[1:]))
    return None


def decide(source):
    rows = source['records']
    result = dict(schema='ssr-charged-corridor/1', tier='local component prescreen',
                  source={k: source[k] for k in ('path', 'sha256', 'start', 'stop', 'source_ops')},
                  scope='Delete both endpoints together. Arbitrary entry qubits, public records, exact phase '
                        'for each aligned HMR outcome. No full-task verifier run.',
                  full_task_admission='pending')
    if len(rows) < 2 or endpoint(rows[0]) is None or endpoint(rows[0]) != endpoint(rows[-1]):
        return dict(result, decision='ineligible', reason='requires two matching unconditional CCX, CCZ or CSWAP endpoints')
    candidate = rows[1:-1]
    outcomes = {i: f'source-{i}' for i, row in enumerate(rows) if row['code'] & 127 == K.HMR}
    aligned = dict(source=outcomes, child={i - 1: label for i, label in outcomes.items()})
    try:
        proof = measured.compare(rows, candidate, outcomes=aligned, inherited_conditions=source['inherited_conditions'])
    except measured.NotEntered as e:
        return dict(result, decision='not_entered', reason=str(e))
    result.update(proof=proof, costs=dict(source=view.costs(rows), candidate=view.costs(candidate)))
    if not proof['equivalent']:
        return dict(result, decision='counterexample')
    start, stop = source['start'], source['stop']
    return dict(result, decision='proved', edit_script=f'delete {start}\ndelete {stop - 1}\n')
