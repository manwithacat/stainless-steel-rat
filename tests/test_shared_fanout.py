import json
import pytest
from ssr.components import cli, view, fanout
from ssr.components.common import K


@pytest.mark.parametrize('body', ['X q0', 'CX q5 q2', 'Z q3', 'HMR q5 b0', 'CX q2 q5 if b1'])
def test_blocked(body):
    rows = [view.parse(s) for s in ['CCX q0 q1 q2', body, 'CCX q1 q0 q3']]
    pair, reasons = fanout.first_pair(rows)
    assert pair is None and sum(reasons.values()) == 1


def test_dirty_fanout_binary(tmp_path):
    src, child, receipt = [tmp_path/name for name in ('src.kmb', 'new.kmb', 'proof.json')]
    ops = ['X q6','CCX q0 q1 q2','CX q2 q4','Z q2','CCX q1 q0 q3','X q4']
    view.write_module(src, [view.parse(s) for s in ops], range(7))
    assert cli.main(['fanout','--source',str(src),'--start','1','--stop','5',
                     '--out',str(receipt),'--emit-child',str(child)]) == 0
    assert json.loads(receipt.read_text())['decision'] == 'proved'
    actual = view.window(child,0,len(K.read(str(child)).op_types))['records']
    assert [view.text(r) for r in actual] == [ops[0],'CX q2 q3', *ops[1:4], 'CX q2 q3', ops[5]]
