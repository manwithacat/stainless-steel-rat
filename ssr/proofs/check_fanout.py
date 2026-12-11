"""Instantiate SharedFanout.correct against decoded parent and emitted child bytes."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from .local import require_child
from .toolchain import LEAN
from ssr.components import fanout, view
from ssr.components.common import sha


def tuple_expr(parts):
    return '(' + ', '.join(parts) + ')' if len(parts) > 1 else parts[0]


def operations(rows):
    lines = []
    for row in rows:
        op = row['opcode']
        wires = ['w'+str(w) for w in row['q']]
        if row['condition_depth'] or row['bc'] is not None:
            raise ValueError('guarded operation outside the theorem')
        if op in ('X', 'CX', 'CCX'):
            guard = ' && '.join(wires[:-1]) or 'true'
            lines.append(f'  let {wires[-1]} := xor {wires[-1]} ({guard})')
        elif op in ('Z', 'CZ', 'CCZ', 'Z_POW'):
            half = 1 << 127
            angle = int.from_bytes(bytes.fromhex(row['angle128_le_hex']), 'little') if op == 'Z_POW' else half
            guard = ' && '.join(wires)
            lines.append(f'  let phase := if {guard} then phase + ({angle} : BitVec 128) else phase')
        else:
            raise ValueError(f'unsupported opcode {op}')
    return lines


def certificate(source, child, receipt):
    if (receipt['schema'] != 'ssr-shared-fanout/1' or receipt['decision'] != 'proved'
            or sha(source) != receipt['source']['sha256'] or sha(child) != receipt['materialization']['child_sha256']):
        raise ValueError('requires a proved decision bound to both KMBs')
    start, end = receipt['endpoints']
    old = view.window(source,start,end+1)['records']
    new = view.window(child,start,end+2)['records']
    if (end <= start or any(row['opcode'] != 'CCX' or not fanout.flat(row)
                            for row in (old[0], old[-1]))):
        raise ValueError('expected two distinct unguarded CCX endpoints')
    a,b,t = old[0]['q']
    u = old[-1]['q'][-1]
    fixed = [a,b,t,u]
    if set(old[-1]['q'][:2]) != {a, b} or fanout.obstruction(old[1:-1], {a,b}, t, u):
        raise ValueError('fanout control or body precondition failed')
    if len(set(fixed)) != 4:
        raise ValueError('aliased interface')
    # Reconstruct the only permitted edit from decoded endpoints, including
    # every untouched byte outside the window. Ignore the receipt's edit text.
    cx = f'CX q{t} q{u}'
    script = f'insert {start} => {cx}\nreplace {end} => {cx}\n'
    require_child(source, script, receipt['materialization']['child_sha256'])
    all_wires = {w for row in old+new for w in row['q']}
    rest = sorted(all_wires-set(fixed))
    controls = [f'w{i}' for i in fixed]
    tail = [f'w{i}' for i in rest]+['phase']
    aux = ' × '.join(['Bool']*len(rest) + ['BitVec 128'])
    unpack = [f'  let {v} := s'+'.2'*i+('.1' if i < len(rest) else '') for i,v in enumerate(tail)]
    qargs = ' '.join(controls)
    state = tuple_expr([*controls[:2], tuple_expr([*controls[2:],tuple_expr(tail)])])
    lines = [f'abbrev Aux := {aux}']
    for name,rows,args,result in [('body',old[1:-1],controls[:3],tuple_expr(tail)),
                                  ('original',old,controls,state),('emitted',new,controls,state)]:
        lines += [f'def {name} ({" ".join(args)} : Bool) (s : Aux) :=', *unpack, *operations(rows), '  '+result]
    ctx = f'fun z : Bool × Bool × Aux => ({controls[0]}, {controls[1]}, z)'
    brute = f'cases {controls[0]} <;> cases {controls[1]} <;> rfl'
    lines += [f'theorem concrete ({qargs} : Bool) (s : Aux) : emitted {qargs} s = original {qargs} s := by',
              '  calc', f'    _ = ({ctx}) (SharedFanout.child body {qargs} s) := by {brute}',
              f'    _ = ({ctx}) (SharedFanout.source body {qargs} s) := congrArg ({ctx}) (SharedFanout.correct body {qargs} s)',
              f'    _ = _ := by {brute}', '#print axioms concrete']
    theorem = Path(__file__).with_name('SharedFanout.lean').read_text()
    binding = (f"-- Parent SHA-256 {receipt['source']['sha256']} ops [{start},{end+1})\n"
               f"-- Child SHA-256 {receipt['materialization']['child_sha256']} ops [{start},{end+2})\n")
    return binding+theorem+'\n'+'\n'.join(lines)+'\n'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for opt in ('source','child','receipt','out'):
        p.add_argument('--'+opt,required=True,type=Path)
    a = p.parse_args()
    program = certificate(a.source,a.child,json.loads(a.receipt.read_text()))
    with a.out.open('x') as f:
        f.write(program)
    subprocess.run([*LEAN,a.out],check=True,timeout=120)
    print('Certificate SHA-256', hashlib.sha256(program.encode()).hexdigest())
