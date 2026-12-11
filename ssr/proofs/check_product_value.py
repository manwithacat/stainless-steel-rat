"""Check decoded child edits against exact, sliced parent dataflow in Lean.

The SSA translator retains exact wire dependencies or introduces a free
Boolean at a conservative cut. The union of all changed-site cones feeds a single SAT miter. A separate
Lean process runs the standard library LRAT checker against its certificate.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import tomllib

import numpy as np
from ssr.components import view
from ssr.components.common import K, sha
from ssr.qhdl import edit as E
from .toolchain import LEAN, probe, solver


class Graph:
    def __init__(self):
        self.nodes = [("false",), ("true",)]
        self.shared = {}

    def node(self, kind, *args):
        key = (kind, *args)
        if kind != "free" and key in self.shared:
            return self.shared[key]
        n = len(self.nodes)
        self.nodes.append(key)
        if kind != "free":
            self.shared[key] = n
        return n


def queries(k, events):
    graph = Graph()
    registers = {i for _, contents in k.registers for isq, i, _ in contents if isq}
    wires = [graph.node("free") if i in registers else 0 for i in range(k.num_qubits)]
    decoder = K.Decoder(k)
    depth = 0
    for pos, raw in enumerate(k.op_types):
        op = int(raw)
        if op == K.PUSH_CONDITION:
            depth += 1
            continue
        if op == K.POP_CONDITION:
            depth -= 1
            if depth < 0:
                raise ValueError("malformed guard")
            continue
        base = op & 127
        if base not in K.NAMES:
            raise ValueError("unknown gate")
        q = decoder.qubits(pos)
        if any(w >= k.num_qubits for w in q) or len(set(q)) != len(q):
            raise ValueError(f"invalid quantum operands at {pos}")
        if pos in events:
            if op != 0x31 or depth or q != events[pos]["qubits"]:
                raise ValueError("source endpoint mismatch")
            yield pos, graph, wires, q
        if base in (0x11, 0x21, 0x31, K.R, K.HMR):
            t = q[-1]
            if op & 128 or depth:
                value = graph.node("free")
            elif base in (K.R, K.HMR):
                value = 0
            else:
                controls = [wires[w] for w in q[:-1]]
                pred = (
                    1
                    if not controls
                    else controls[0]
                    if len(controls) == 1
                    else graph.node("and", *controls)
                )
                value = graph.node("xor", wires[t], pred)
            wires[t] = value
        elif base in (0x22, 0x32):
            a, b = q[-2:]
            x, y = wires[a], wires[b]
            if op & 128 or depth:
                wires[a], wires[b] = graph.node("free"), graph.node("free")
            elif base == 0x22:
                wires[a], wires[b] = y, x
            else:
                c = wires[q[0]]
                wires[a], wires[b] = (
                    graph.node("ite", c, y, x),
                    graph.node("ite", c, x, y),
                )
    if depth:
        raise ValueError("unclosed guard")


def encode(graph, mismatches, definitions=None):
    """Tseitin clauses for the union of source dataflow cones and one bad-site disjunction."""
    required = set(mismatches)
    clauses = []

    def add(*lits):
        clause = list(dict.fromkeys(lits))
        if not any(-x in clause for x in clause):
            clauses.append(clause)

    for n in reversed(range(len(graph.nodes))):
        if n not in required or (definitions is not None and n not in definitions):
            continue
        kind, *parents = graph.nodes[n]
        required.update(parents)
        z = n + 1
        args = [i + 1 for i in parents]
        if kind == "false":
            add(-z)
        elif kind == "true":
            add(z)
        elif kind == "and":
            a, b = args
            add(-z, a)
            add(-z, b)
            add(z, -a, -b)
        elif kind == "xor":
            a, b = args
            add(-a, -b, -z)
            add(a, b, -z)
            add(a, -b, z)
            add(-a, b, z)
        elif kind == "ite":
            c, y, x = args
            add(-c, -y, z)
            add(-c, y, -z)
            add(c, -x, z)
            add(c, x, -z)
        elif kind != "free":
            raise ValueError(f"unexpected node {kind}")
    add(*(n + 1 for n in mismatches))
    text = [f"p cnf {max(required) + 1} {len(clauses)}"]
    for c in clauses:
        text.append(" ".join(map(str, c)) + " 0")
    return "\n".join(text) + "\n"


def decoded_edits(old, new, child, evs, hunks, max_replacement):
    """Compare every unchanged stream and decode each listed replacement."""
    changes = {}
    ai = bi = 0
    so, sn = E.Source(old), E.Source(new)
    for kind, a, b, c, d in hunks:
        if (kind not in ("equal", "replace") or (a, c) != (ai, bi)
                or not a <= b <= len(old.op_types) or not c <= d <= len(new.op_types)):
            raise ValueError("invalid edit map")
        ai, bi = b, d
        la, ha = so.at(a), so.at(b)
        lc, hc = sn.at(c), sn.at(d)
        if kind == "equal":
            if not np.array_equal(old.op_types[a:b], new.op_types[c:d]):
                raise ValueError("changed untouched opcodes")
            for col, key in zip(E.U32, ["q3"] * 3 + ["q2"] * 2 + ["q1", "b0", "bc"]):
                if not np.array_equal(
                    so.src[col][la[key] : ha[key]], sn.src[col][lc[key] : hc[key]]
                ):
                    raise ValueError("changed untouched " + col)
            if (
                not np.array_equal(
                    so.angles[la["ang"] : ha["ang"]], sn.angles[lc["ang"] : hc["ang"]]
                )
                or so.tags[la["tag"] : ha["tag"]] != sn.tags[lc["tag"] : hc["tag"]]
            ):
                raise ValueError("changed angle or tag")
        else:
            if b != a + 1 or d - c > max_replacement or a not in evs:
                raise ValueError("unexpected hunk")
            changes[a] = view.window(child, c, d)["records"] if c < d else []
    if (ai, bi) != (
        len(old.op_types),
        len(new.op_types),
    ) or changes.keys() != evs.keys():
        raise ValueError("incomplete edit map")
    return changes


def check(source, child, r, out):
    if (
        sha(source) != r["source_sha256"]
        or sha(child) != r["materialization"]["child_sha256"]
    ):
        raise ValueError("binary digest mismatch")
    old, new = K.read(str(source)), K.read(str(child))
    if (old.num_qubits, old.num_bits, old.registers) != (
        new.num_qubits,
        new.num_bits,
        new.registers,
    ):
        raise ValueError("changed register or width")
    selected = r["events"][r["rule"]]
    evs = {e["op"]: e for e in selected}
    if len(old.op_types) > 2_000_000 or len(evs) > 512:
        raise ValueError("product-value proof exceeds the supported input or site limit")
    if not evs or len(selected) != len(evs):
        raise ValueError("empty or duplicate product sites")
    changes = decoded_edits(old, new, child, evs, r["materialization"]["hunks"],
                            4 if r["rule"] == "address-affine" else 2)
    mismatches = []
    sites = []
    for pos, g, wires, (a, b, t) in queries(old, evs):
        pred = 0
        for row in changes[pos]:
            qs = row["q"]
            if (
                row["code"] not in (0x11, 0x21)
                or any(w >= new.num_qubits for w in qs)
                or qs[-1] != t
                or (len(qs) > 1 and qs[0] == t)
            ):
                raise ValueError("child is not a phase-free toggle on the target")
            bit = 1 if row["code"] == 0x11 else wires[qs[0]]
            pred = bit if pred == 0 else g.node("xor", pred, bit)
        product = g.node("and", wires[a], wires[b])
        mismatches.append(g.node("xor", product, pred))
        sites.append(pos)
    if set(sites) != evs.keys():
        raise ValueError("receipt contains a site outside the translated CCX operations")
    return dict(source_sha256=sha(source), child_sha256=sha(child), sites=sites,
                **check_mismatches(g, mismatches, out))


def proof_store():
    override = os.environ.get("SSR_PROOF_STORE")
    if override:
        return Path(override).expanduser().resolve()
    # Read configuration from the caller's project, never from input circuits
    # or downloaded evidence directories supplied on the command line.
    cwd = Path.cwd()
    for root in (cwd, *cwd.parents):
        config = root / "pyproject.toml"
        if config.is_file():
            with config.open("rb") as stream:
                value = tomllib.load(stream).get("tool", {}).get("ssr", {}).get("proof-store")
            if value is None:
                return None
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"expected a nonempty path for tool.ssr.proof-store in {config}")
            return (root / Path(value).expanduser()).resolve()
    return None


def solve_mismatch(graph, mismatches, directory, executable, timeout, definitions=None):
    formula, proof = directory / "mismatch.cnf", directory / "mismatch.lrat"
    formula.write_text(encode(graph, mismatches, definitions))
    root = proof_store()
    if root is not None:
        # Place the solver's file outside the evidence tree before the first write.
        root.mkdir(parents=True, exist_ok=True)
        attempt = Path(tempfile.mkdtemp(prefix="lrat-", dir=root))
        raw = attempt / proof.name
        proof.symlink_to(os.path.relpath(raw, directory))
        origin = attempt / "origin.json"
        record = {
            "evidence_run": os.path.relpath(directory.parent if definitions is not None else directory, attempt),
            "attempt": "projected" if definitions is not None else "full",
            "formula_sha256": sha(formula),
            "purpose": "Raw CaDiCaL LRAT output. Only a successful Lean receipt certifies it.",
            "solver_status": "started",
        }
        origin.write_text(json.dumps(record, indent=2) + "\n")
        proof = raw
    status = "interrupted"
    try:
        with (directory / "solver.log").open("x") as log:
            result = subprocess.run([executable, "--lrat", "--binary", formula, proof],
                                    stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
        status = {20: "unsat", 10: "sat", 0: "unknown"}.get(result.returncode, "error")
        if root is not None:
            record["exit_code"] = result.returncode
    except subprocess.TimeoutExpired:
        status = "timed_out"
        raise
    finally:
        if root is not None:
            record.update(solver_status=status, proof_bytes=proof.stat().st_size if proof.is_file() else None)
            pending = origin.with_suffix(".tmp")
            pending.write_text(json.dumps(record, indent=2) + "\n")
            pending.replace(origin)
    return result.returncode


def check_mismatches(graph, mismatches, out, *, project_parity=True):
    """Prove that no translated site obligation has a reachable counterexample."""
    start = time.monotonic()
    executable = solver()
    if not executable:
        raise ValueError("LRAT-capable CaDiCaL required. Run ssr-rat doctor.")
    projection = "not_requested"
    if project_parity:
        from .cone import parity_definitions

        cut = out / "projected"
        cut.mkdir()
        definitions = parity_definitions(graph, mismatches)
        try:
            code = solve_mismatch(graph, mismatches, cut, executable, 10, definitions)
        except subprocess.TimeoutExpired:
            code = 0
        if code == 20:
            # Keep the established public artifact paths on every successful run.
            for name in ("mismatch.cnf", "mismatch.lrat", "solver.log"):
                source = cut / name
                if source.is_symlink():
                    (out / name).symlink_to(os.path.relpath(source.resolve(strict=True), out))
                    source.unlink()
                else:
                    source.rename(out / name)
            cut.rmdir()
            projection = "unsat"
        elif code in (0, 10):
            projection = "full_graph_after_inconclusive_cut"
        else:
            raise ValueError(f"projected solver failed (exit {code})")
    if projection != "unsat":
        code = solve_mismatch(graph, mismatches, out, executable, 300)
        if code != 20:
            raise ValueError(f"solver did not return UNSAT (exit {code})")
    formula, proof = out / "mismatch.cnf", out / "mismatch.lrat"
    solved = time.monotonic()
    checker = Path(__file__).with_name("CheckProductLRAT.lean")
    with (out / "lean.log").open("x") as log:
        subprocess.run(
            [
                *LEAN,
                "--run",
                checker,
                formula,
                proof,
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=300,
        )
    return dict(
        formula_sha256=sha(formula),
        formula_path=str(formula.relative_to(out)),
        proof_path=str(proof.relative_to(out)),
        projection=projection,
        proof_sha256=sha(proof),
        proof_format="binary LRAT",
        proof_bytes=proof.stat().st_size,
        solver_version=probe([executable, "--version"]),
        checker_sha256=sha(checker),
        solve_seconds=solved - start,
        lean_check_seconds=time.monotonic() - solved,
    )


def main():
    from .runner import certify

    p = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "child", "receipt", "out"):
        p.add_argument("--" + name, required=True, type=Path)
    args = p.parse_args()
    print(json.dumps(certify(args.source, args.child, args.receipt, args.out), indent=2))
