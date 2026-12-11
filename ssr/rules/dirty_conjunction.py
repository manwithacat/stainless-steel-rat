"""First adjacent dirty-predicate conjunction in source order."""
import numpy as np

from ssr.components.common import K


def interface(first, second, third, fourth):
    a, work = first
    left, right, target = second
    if work not in (left, right):
        return None
    b = right if left == work else left
    if (len({a, b, work, target}) == 4 and third == first and fourth[-1] == target
            and set(fourth[:2]) == {work, b}):
        return a, b, work, target
    return None


def first_match(path, block=1 << 18):
    k = K.read(str(path))
    ops = k.op_types
    pairs = [k.stream(name) for name in ("qq0", "qq1")]
    triples = [k.stream(name) for name in ("qqq0", "qqq1", "qqq2")]
    offset2 = offset3 = depth = 0
    for start in range(0, len(ops), block):
        # Three extra opcodes let a match straddle a block boundary.
        window = ops[start:start + block + 3]
        chunk = window[:block]
        guards = depth + np.cumsum((chunk == K.PUSH_CONDITION).astype("i4") -
                                   (chunk == K.POP_CONDITION), dtype="i4")
        if guards.min() < 0:
            raise ValueError("unbalanced condition stack")
        types = chunk & 0x30
        is2, is3 = types == 0x20, types == 0x30
        matches = np.flatnonzero((window[:-3] == 0x21) & (window[1:-2] == 0x31) &
                                 (window[2:-1] == 0x21) & (window[3:] == 0x31))
        matches = matches[guards[matches] == 0]
        if len(matches):
            p = offset2 + np.cumsum(is2)[matches] - 1
            t = offset3 + np.cumsum(is3)[matches]
            for pos, i, j in zip(matches, p, t):
                wires = interface([int(col[i]) for col in pairs], [int(col[j]) for col in triples],
                                  [int(col[i+1]) for col in pairs], [int(col[j+1]) for col in triples])
                if wires:
                    return int(start + pos), wires
        offset2 += int(is2.sum())
        offset3 += int(is3.sum())
        depth = int(guards[-1])
    if depth:
        raise ValueError("unclosed condition stack")
    return None


def replacement(start, wires):
    a, b, _, target = wires
    return f"replace {start}:{start+4} => CCX q{a} q{b} q{target}\n"
