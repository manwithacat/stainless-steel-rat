"""Census of source-bound CCX substitutions on initialized KMB circuits.

An abstract value is the XOR of Boolean atoms. Atom 0 denotes one. Input
wires and forgotten writes have unique atoms, and an AND of two known
abstract values can reuse the atom previously allocated to that exact pair.
"""

from collections import Counter
from itertools import count
from pathlib import Path
from ssr.qhdl import kmb as K
from ssr.components.common import sha

ZERO = frozenset()
ONE = frozenset([0])


class Values:
    def __init__(self):
        self.ids = count(1)
        self.products = {}

    def fresh(self):
        return frozenset([next(self.ids)])

    def xor(self, a, b):
        result = a ^ b
        return result if len(result) <= 32 else self.fresh()

    def product(self, a, b):
        if not a or not b or a ^ b == ONE:
            return ZERO
        if a == ONE or a == b:
            return b
        if b == ONE:
            return a
        key = frozenset([a, b])
        if key not in self.products:
            self.products[key] = self.fresh()
        return self.products[key]


def classify(values, a, b, t, product):
    if not values[a] or not values[b]:
        return "zero_control", None
    if product in (ZERO, ONE):
        return "reversible", ("one" if product else "zero", None)
    for negated in (False, True):
        want = product ^ ONE if negated else product
        for w, v in enumerate(values):
            if w != t and v == want:
                return "reversible", ("inverted" if negated else "copy", w)
    if product == values[t]:
        return "erase", None
    return "unmatched", None


def census(path, limit=512, exclude_simple_zeros=None, *, residual_finder=None, on_clean_product=None):
    path = Path(path)
    digest = sha(path)
    k = K.read(str(path))
    if len(k.op_types) > 2_000_000:
        raise ValueError("pilot supports at most two million operations per KMB")
    decoder = K.Decoder(k)
    alg = Values()
    named = {i for _, items in k.registers for isq, i, _ in items if isq}
    values = [alg.fresh() if w in named else ZERO for w in range(k.num_qubits)]
    counts = Counter()
    events = {"reversible": [], "erase": []}
    if residual_finder is not None:
        events["residual"] = []
    if exclude_simple_zeros is not None:
        events["implied-zero"] = []
    depth = 0
    for i, raw in enumerate(k.op_types):
        code = int(raw)
        if code == K.PUSH_CONDITION:
            depth += 1
            continue
        if code == K.POP_CONDITION:
            depth -= 1
            if depth < 0:
                raise ValueError("malformed guard stack")
            continue
        base = code & 127
        if base not in K.NAMES:
            raise ValueError(f"unsupported opcode {code}")
        if base not in (0x11, K.R, K.HMR, 0x21, 0x31, 0x22, 0x32):
            continue  # all other supported primitives preserve quantum basis values
        q = decoder.qubits(i)
        if len(q) != len(set(q)):
            raise ValueError(f"aliased gate at {i}")
        if depth or code & 128:
            writes = q[-2:] if base in (0x22, 0x32) else q[-1:]
            for w in writes:
                values[w] = alg.fresh()
            continue
        t = q[-1]
        if base in (K.R, K.HMR):
            values[t] = ZERO
        elif base == 0x11:
            values[t] = alg.xor(values[t], ONE)
        elif base == 0x21:
            values[t] = alg.xor(values[t], values[q[0]])
        elif base == 0x31:
            a, b, _ = q
            p = alg.product(values[a], values[b])
            if on_clean_product is not None and values[t] == ZERO and p not in (ZERO, ONE):
                on_clean_product(i, p, values)
            kind, witness = classify(values, a, b, t, p)
            if (
                kind == "zero_control"
                and exclude_simple_zeros is not None
                and i not in exclude_simple_zeros
            ):
                kind, witness = "implied-zero", ("zero", None)
            if residual_finder is not None and kind == "unmatched":
                kind, witness = residual_finder(values, t, p)
            counts[kind] += 1
            if kind in events and len(events[kind]) < limit:
                events[kind].append(dict(op=i, qubits=q, witness=witness))
            values[t] = alg.xor(values[t], p)
        elif base == 0x22:
            a, b = q
            values[a], values[b] = values[b], values[a]
        else:
            c, a, b = q
            delta = alg.product(values[c], alg.xor(values[a], values[b]))
            values[a], values[b] = alg.xor(values[a], delta), alg.xor(values[b], delta)
    if depth or sha(path) != digest:
        raise ValueError("unbalanced guards or changed source")
    return dict(
        source_sha256=digest,
        source=str(path),
        operations=len(k.op_types),
        counts=dict(counts),
        events=events,
    )


def script_for(events):
    lines = []
    for event in events:
        op, target = event["op"], event["qubits"][2]
        kind, wire = event["witness"]
        if kind == "zero":
            lines.append(f"delete {op}")
        elif kind == "one":
            lines.append(f"replace {op} => X q{target}")
        elif kind in ("copy", "inverted") and wire != target:
            cx = f"CX q{wire} q{target}"
            gates = cx if kind == "copy" else f"{cx}; X q{target}"
            lines.append(f"replace {op} => {gates}")
        elif kind == "affine":
            toggles = [f"CX q{w} q{target}" for w in wire["wires"]]
            if wire["inverted"]:
                toggles.append(f"X q{target}")
            lines.append(f"replace {op} => {'; '.join(toggles)}" if toggles else f"delete {op}")
        else:
            raise ValueError("invalid product witness")
    return "\n".join(lines) + "\n"


def build(source, directory, limit=512, rule="reversible", expected_sha256=None):
    from ssr.components.materialize import materialize
    import json

    source, directory = Path(source), Path(directory)
    if not 1 <= limit <= 512:
        raise ValueError("choose 1..512 substitutions")
    directory.mkdir(parents=True, exist_ok=False)
    if rule not in ("implied-zero", "reversible", "address-affine"):
        raise ValueError("unknown rule")
    excluded = None
    if rule == "implied-zero":
        from .zero_control_cx import scan

        n = len(K.read(str(source)).op_types)
        if n > 2_000_000:
            raise ValueError("pilot supports at most two million operations per KMB")
        baseline = scan(source, n, (0, n), n, event_kinds={"CCX"})
        if baseline["events_truncated"]:
            raise ValueError("incomplete zero-control baseline")
        excluded = {e["op"] for e in baseline["events"]}
    if rule == "address-affine":
        from .address_affine import census as address_census
        report = address_census(source, limit)
    else:
        report = census(source, limit, excluded)
    if expected_sha256 is not None and report["source_sha256"] != expected_sha256:
        raise ValueError("source SHA mismatch")
    if excluded is not None:
        if baseline["source_sha256"] != report["source_sha256"]:
            raise ValueError("different source in baseline and census")
        report["simple_zero_exclusions"] = len(excluded)
    report["schema"] = "ssr-product-value/1"
    report["rule"] = rule
    events = report["events"][rule]
    report["status"] = "scoped_miss"
    if events:
        script = script_for(events)
        (directory / "edit.qed").write_text(script)
        report["materialization"] = materialize(source, script, directory / "child.kmb")
        report["status"] = "constructed"
    if sha(source) != report["source_sha256"]:
        raise ValueError("source changed during construction")
    report["full_task_admission"] = "pending"
    (directory / "decision.json").write_text(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--limit", type=int, default=512)
    parser.add_argument(
        "--rule", choices=["reversible", "implied-zero", "address-affine"], default="reversible"
    )
    args = parser.parse_args()
    report = build(args.source, args.out, args.limit, args.rule, args.expected_sha256)
    print(report["status"], len(report["events"][args.rule]), report["source_sha256"])
