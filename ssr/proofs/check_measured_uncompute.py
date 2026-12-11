"""Bind the HMR branch theorem and independently checked entry predicates to KMB bytes."""
from pathlib import Path
import subprocess

from ssr.components.common import K, sha
from ssr.rules.measured_uncompute import scratch_record
from . import check_product_value as dataflow
from .toolchain import LEAN


def residual_terms(mode, witness, target, width, budget):
    """Literal toggles before and after HMR. None denotes a constant-one X."""
    if mode == "pure":
        return []
    if mode == "resident-residual":
        sources, inverted = [witness], False
    else:
        if not isinstance(witness, dict):
            raise ValueError("invalid affine witness")
        sources, inverted = witness["wires"], witness["inverted"]
        if type(inverted) is not bool or not isinstance(sources, list):
            raise ValueError("invalid affine terms")
    if any(type(w) is not int or not 0 <= w < width or w == target for w in sources):
        raise ValueError("invalid residual wire")
    if len(set(sources)) != len(sources) or not 1 <= len(sources) + inverted <= budget:
        raise ValueError("duplicate or out-of-budget residual terms")
    return [*sources, None] if inverted else sources


def check(source, child, record, out):
    if (record["status"] != "constructed" or record["source_sha256"] != sha(source)
            or record["materialization"]["child_sha256"] != sha(child)):
        raise ValueError("requires a constructed receipt bound to the KMB pair")
    mode = record.get("mode", "pure")
    if mode not in ("pure", "resident-residual", "affine-residual") or not isinstance(record["scratch"], dict):
        raise ValueError("unknown mode or invalid scratch record")
    budget = record["max_toggles"] if mode == "affine-residual" else int(mode != "pure")
    if type(budget) is not int or not 0 <= budget <= 16:
        raise ValueError("invalid toggle budget")
    old, new = K.read(str(source)), K.read(str(child))
    if len(old.op_types) > 2_000_000 or not 1 <= len(record["sites"]) <= 512:
        raise ValueError("measured-uncompute input or site cap exceeded")
    if not isinstance(record["sites"], list) or not all(
            isinstance(e, dict) and type(e.get("op")) is int for e in record["sites"]):
        raise ValueError("expected integer source sites")
    sites = {e["op"]: e for e in record["sites"]}
    # Earlier receipts only allocated untouched records or appended one.
    # Both policies restore a zero workspace bit after every selected gate.
    scratch = scratch_record(old, sites if record["scratch"].get("known_zero_at_sites") else ())
    if (record["scratch"] != scratch or old.registers != new.registers or old.num_qubits != new.num_qubits
            or new.num_bits != old.num_bits + int(scratch["appended"])):
        raise ValueError("incorrect private record or changed interface")
    bit = scratch["bit"]
    if len(sites) != len(record["sites"]):
        raise ValueError("duplicate erasure site")
    edits = dataflow.decoded_edits(old, new, child, sites, record["materialization"]["hunks"], 3 + 2 * budget)
    mismatches = []
    for pos, graph, wires, (a, b, target) in dataflow.queries(old, sites):
        actual = [(r["code"], r["q"], r["b0"], r["bc"], r["condition_depth"]) for r in edits[pos]]
        expected = [(K.HMR, [target], bit, None, 0), (0xa0, [a, b], None, bit, 0),
                    (0x40, [], bit, None, 0)]
        prod = graph.node("and", wires[a], wires[b])
        toggles = []
        for wire in residual_terms(mode, sites[pos].get("witness"), target, old.num_qubits, budget):
            if wire is None:
                toggles.append((0x11, [target], None, None, 0))
                prod = graph.node("xor", prod, 1)
            else:
                toggles.append((0x21, [wire, target], None, None, 0))
                prod = graph.node("xor", prod, wires[wire])
        expected = [*toggles, *expected, *toggles]
        if actual != expected:
            raise ValueError("emitted operations do not implement the checked HMR, repair and record clear")
        mismatches.append(graph.node("xor", wires[target], prod))
    if len(mismatches) != len(sites):
        raise ValueError("not every nominated site is a plain CCX")
    theorem = Path(__file__).with_name("MeasuredUncompute.lean")
    with (out / "branch.log").open("x") as log:
        subprocess.run([*LEAN, "-DwarningAsError=true", theorem], stdout=log,
                       stderr=subprocess.STDOUT, timeout=120, check=True)
    theorem_names = {"pure": "branches_on_pair", "resident-residual": "residual_pair", "affine-residual": "affine_pair"}
    return dict(backend="measured-uncompute", sites=sorted(sites), scratch=scratch,
                mode=mode, branch_theorem="MeasuredUncompute." + theorem_names[mode], branch_sha256=sha(theorem),
                translator_sha256=sha(__file__), dataflow_sha256=sha(dataflow.__file__),
                scope="Reachable conjunction after any certified residual toggle, with zero-initialized unnamed workspace. Both HMR outcomes preserve the normalized basis action and phase and restore the private record.",
                **dataflow.check_mismatches(graph, mismatches, out))
