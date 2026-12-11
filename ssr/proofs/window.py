"""Prove and replay measured Boolean gate windows with private classical scratch."""

from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import os
import subprocess

from ssr.components.common import E, K, sha
from ssr.proofs.toolchain import LEAN
from ssr.tasks.cli import write
from ssr.components.materialize import check_equal_span, stream_edits


ALLOWED = {
    "X",
    "CX",
    "CCX",
    "Z",
    "CZ",
    "CCZ",
    "HMR",
    "PUSH_CONDITION",
    "POP_CONDITION",
    "BIT_INVERT",
    "BIT_STORE0",
}


@dataclass(frozen=True)
class Gate:
    code: int
    qs: tuple
    bit: int | None

    @property
    def name(self):
        return K.NAMES[self.code]

    @classmethod
    def decode(cls, row):
        code = row["code"]
        if K.NAMES.get(code) not in ALLOWED:
            raise ValueError(f"unsupported gate or inline condition: {code}")
        bit = row["bc"] if code == K.PUSH_CONDITION else row["b0"]
        qs = tuple(row["q"])
        if any(q < 0 for q in qs) or (bit is not None and bit < 0):
            raise ValueError("negative operand")
        return cls(code, qs, bit)

    def bind(self, wires, bits):
        return Gate(
            self.code,
            tuple(wires[q] for q in self.qs),
            None if self.bit is None else bits[self.bit],
        )

    def text(self):
        fields = [self.name, *(f"q{q}" for q in self.qs)]
        if self.bit is not None:
            if self.name == "PUSH_CONDITION":
                fields.append("if")
            fields.append(f"b{self.bit}")
        return " ".join(fields)


def parameters(gates):
    wires = {q for g in gates for q in g.qs}
    records = {g.bit for g in gates if g.bit is not None}
    if wires != set(range(len(wires))) or records != set(range(len(records))):
        raise ValueError("source operands must be numbered densely from zero")
    return len(wires), len(records)


def symbolic(gates, q0, b0, prefix):
    """Translate basis bits and the relative sign on each uniform HMR branch."""
    qs, bits, sign = q0.copy(), b0.copy(), "p"
    # Conditions snapshot their classical value at PUSH, even if the bit changes later.
    active = ["true"]
    lines, outcomes = [], 0

    def bind(expr):
        name = f"{prefix}{len(lines)}"
        lines.append(f"  let {name} := {expr}")
        return name

    for gate in gates:
        op, q, b = gate.name, gate.qs, gate.bit
        guard = active[-1]
        if op == "PUSH_CONDITION":
            active.append(bind(f"{guard} && {bits[b]}"))
        elif op == "POP_CONDITION":
            if len(active) == 1:
                raise ValueError("unbalanced POP")
            active.pop()
        elif op == "HMR":
            if len(active) != 1:
                raise ValueError("guarded HMR needs a different outcome coupling")
            h = f"h{outcomes}"
            outcomes += 1
            sign = bind(f"xor {sign} ({h} && {qs[q[0]]})")
            qs[q[0]], bits[b] = "false", h
        elif op == "BIT_STORE0":
            bits[b] = bind(f"{bits[b]} && !{guard}")
        elif op == "BIT_INVERT":
            bits[b] = bind(f"xor {bits[b]} {guard}")
        elif op in ("Z", "CZ", "CCZ"):
            product = " && ".join([guard, *(qs[i] for i in q)])
            sign = bind(f"xor {sign} ({product})")
        else:
            product = " && ".join([guard, *(qs[i] for i in q[:-1])])
            qs[q[-1]] = bind(f"xor {qs[q[-1]]} ({product})")
    if len(active) != 1:
        raise ValueError("unbalanced PUSH")
    return lines, qs + bits + [sign], outcomes


def theorem(i, before, after, extra):
    nq, nb = parameters(before)
    if not (0 < nq <= 24 and 0 < nb <= 12):
        raise ValueError("unsupported window width")
    q0 = [f"q{j}" for j in range(nq)]
    b0 = [f"b{j}" for j in range(nb)]
    left, ls, n = symbolic(before, q0, b0 + ["false"] * extra, "l")
    right, rs, m = symbolic(after, q0, b0 + ["false"] * extra, "r")
    if n != m or not 0 < n <= 24:
        raise ValueError(
            "both windows require the same positive number of unconditional HMRs"
        )
    args = " ".join([*q0, *b0, "p", *(f"h{j}" for j in range(n))])
    return "\n".join(
        [
            f"def agrees{i} ({args} : Bool) : Prop :=",
            *left,
            *right,
            "  " + " ∧ ".join(f"{a} = {b}" for a, b in zip(ls, rs, strict=True)),
            f"theorem window{i} ({args} : Bool) : agrees{i} {args} := by",
            f"  unfold agrees{i}",
            "  bv_decide",
            "",
        ]
    )


def variants(spec):
    if (
        spec["schema"] != "rat-measured-window/1"
        or type(spec["extra_records"]) is not int
        or not 0 <= spec["extra_records"] <= 4
    ):
        raise ValueError("invalid measured-window schema or scratch count")
    if not 1 <= len(spec["variants"]) <= 8:
        raise ValueError("expected 1..8 variants")
    names = [item["name"] for item in spec["variants"]]
    if any(not isinstance(name, str) or not name for name in names) or len(
        set(names)
    ) != len(names):
        raise ValueError("variant names must be nonempty and unique")
    pairs = []
    for item in spec["variants"]:
        pair = []
        for name in ("before", "after"):
            lines = item[name]
            if not 1 <= len(lines) <= 512:
                raise ValueError("expected 1..512 gates")
            pair.append([Gate.decode(E.parse_op(line)) for line in lines])
        before, after = pair
        nq, nb = parameters(before)
        for gate in after:
            if any(w >= nq for w in gate.qs) or (
                gate.bit is not None and gate.bit >= nb + spec["extra_records"]
            ):
                raise ValueError("replacement uses undeclared operands")
        pairs.append((before, after))
    return pairs


def prove(spec, path):
    pairs = variants(spec)
    statements = [
        theorem(i, a, b, spec["extra_records"]) for i, (a, b) in enumerate(pairs)
    ]
    with path.open("x") as f:
        f.write("import Std.Tactic.BVDecide\n" + "\n".join(statements))
    result = subprocess.run([*LEAN, path], capture_output=True, text=True, timeout=120)
    path.with_suffix(".log").write_text(result.stdout + result.stderr)
    if result.returncode:
        raise ValueError(
            f"Lean rejected the window proof; see {path.with_suffix('.log')}"
        )
    return pairs


def decoded_window(source, start, length):
    counts = source.at(start)
    columns = ((), ("q0",), ("qq0", "qq1"), ("qqq0", "qqq1", "qqq2"))
    for raw in source.t[start : start + length]:
        code = int(raw)
        size = (code & 48) >> 4
        qubits = ()
        if size:
            key = f"q{size}"
            qubits = tuple(int(source.src[c][counts[key]]) for c in columns[size])
            counts[key] += 1
        bit = None
        if code & 192:
            if code & 192 == 192:
                raise ValueError(
                    "inline guarded classical gate outside window contract"
                )
            key = "bc" if code & 128 else "b0"
            bit = int(source.src[key][counts[key]])
            counts[key] += 1
        yield Gate(code, qubits, bit)


def scan(k, old):
    decoder = E.Source(k)
    needle = bytes(g.code for g in old)
    nq, nb = parameters(old)
    step = 1 << 20
    pattern_end = 0
    for low in range(0, len(k.op_types), step):
        chunk = k.op_types[low : low + step + len(old) - 1].tobytes()
        at = chunk.find(needle, max(0, pattern_end - low))
        while 0 <= at < step:
            pos = low + at
            wires, bits = {}, {}
            for g, actual in zip(
                old, decoded_window(decoder, pos, len(old)), strict=True
            ):
                if any(
                    wires.setdefault(i, v) != v
                    for i, v in zip(g.qs, actual.qs, strict=True)
                ):
                    break
                if (
                    g.bit is not None
                    and bits.setdefault(g.bit, actual.bit) != actual.bit
                ):
                    break
            else:
                if (
                    len(set(wires.values())) == nq
                    and len(set(bits.values())) == nb
                    and max(wires.values()) < k.num_qubits
                    and max(bits.values()) < k.num_bits
                ):
                    yield (
                        pos,
                        [wires[i] for i in range(nq)],
                        [bits[i] for i in range(nb)],
                    )
                    pattern_end = pos + len(old)
            at = chunk.find(needle, max(at + 1, pattern_end - low))


def ensure_window(src, start, expected):
    for j, (actual, gate) in enumerate(
        zip(decoded_window(src, start, len(expected)), expected, strict=True)
    ):
        if actual != gate:
            raise ValueError(f"decoded literal mismatch at operation {start + j}")


def _replay(source, pin, template, out, child):
    if sha(source) != pin:
        raise ValueError("source SHA-256 mismatch")
    template_bytes = template.read_bytes()
    spec = json.loads(template_bytes)
    pairs = prove(spec, out / "Window.lean")
    k = K.read(str(source))
    sites = sorted(
        (pos, i, w, b) for i, (old, _) in enumerate(pairs) for pos, w, b in scan(k, old)
    )
    for (pos, i, _, _), (following, _, _, _) in zip(sites, sites[1:]):
        if pos + len(pairs[i][0]) > following:
            raise ValueError("variant windows overlap")
    info = dict(
        schema="ssr-measured-window-replay/1",
        source_sha256=pin,
        template_sha256=hashlib.sha256(template_bytes).hexdigest(),
        theorem_sha256=sha(out / "Window.lean"),
        translator_sha256=sha(__file__),
        placements=len(sites),
        variant_counts=dict(
            Counter(spec["variants"][i]["name"] for _, i, _, _ in sites)
        ),
    )
    if not sites or child is None:
        if sha(source) != pin:
            raise ValueError("source changed during census")
        write(out / "placements.json", sites)
        return dict(
            info,
            status="placements_found" if sites else "scoped_miss",
            placements_sha256=sha(out / "placements.json"),
        )
    extra = spec["extra_records"]
    additions = list(range(k.num_bits, k.num_bits + extra))
    patches = []
    for pos, i, w, b in sites:
        old, new = pairs[i]
        lines = [g.bind(w, b + additions).text() for g in new]
        patches.append(f"replace {pos}:{pos + len(old)} => " + "; ".join(lines))
    child.parent.mkdir(parents=True, exist_ok=True)
    stream_edits(k, "\n".join(patches), child, extra_records=extra)
    fresh = K.read(str(child))
    if (k.registers, k.num_qubits, k.num_bits + extra) != (
        fresh.registers,
        fresh.num_qubits,
        fresh.num_bits,
    ):
        raise ValueError("interface mismatch")
    left, right = E.Source(k), E.Source(fresh)
    a = c = 0
    for pos, i, w, b in sites:
        old, new = pairs[i]
        d = c + pos - a
        check_equal_span(left, right, a, pos, c, d)
        ensure_window(left, pos, [g.bind(w, b) for g in old])
        ensure_window(right, d, [g.bind(w, b + additions) for g in new])
        a, c = pos + len(old), d + len(new)
    check_equal_span(left, right, a, len(k.op_types), c, len(fresh.op_types))
    if sha(source) != pin:
        raise ValueError("source changed during replay")
    write(out / "placements.json", sites)
    return dict(
        info,
        status="certified",
        child_sha256=sha(child),
        child_bytes=child.stat().st_size,
        candidate=os.path.relpath(child, out),
        placements_sha256=sha(out / "placements.json"),
        extra_classical_bits=extra,
        task_admission="PENDING",
    )


def replay(source, pin, template, out, child=None):
    source, template, out = map(Path, (source, template, out))
    child = Path(child) if child is not None else None
    out.mkdir(parents=True, exist_ok=False)
    try:
        result = _replay(source, pin, template, out, child)
        write(out / "decision.json", result)
        return result
    except (
        OSError,
        KeyError,
        TypeError,
        ValueError,
        subprocess.SubprocessError,
    ) as exc:
        write(out / "failure.json", dict(status="error", error=str(exc)))
        raise ValueError(str(exc)) from exc
