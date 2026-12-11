"""Pinned external declarations for exploring an engineering question offline."""

import hashlib
import json
from pathlib import Path
import re
import subprocess

from .toolchain import LEAN, TOOLCHAIN

TAU = ("TauCetiProject/TauCeti", "4b0afec38df9a891055cdc71ed90fb7b11f0df51")
MATHLIB = ("leanprover-community/mathlib4", "9a422c5b432b4aff2bbb4f8c6a3dd49f0c778e52")
UPSTREAM_TOOLCHAIN = "leanprover/lean4:v4.37.0-rc1"

COMPANIONS = {
    "TauCeti.FiniteField.exists_apply_mul_self_eq": (
        ("DQIFourProduct.lean", "Rat.DQIFourProduct.contract"),
        ("DQIFourProduct.lean", "Rat.DQIFourProduct.noThreeForBase"),
        ("DQIFourProduct.lean", "Rat.DQIFourProduct.reciprocalHyperplane"),
    ),
    "TauCeti.euclideanDual_grsCode": (
        ("SyndromeProjection.lean", "Rat.SyndromeProjection.shift_phase"),
    ),
    "TauCeti.exists_exactlyRepresents_totalDegree_le_card": (
        ("AddressPolynomial.lean", "Rat.AddressPolynomial.reconstruct"),
        ("AddressPolynomial.lean", "Rat.AddressPolynomial.outside_prefix"),
        ("EncodedCache.lean", "Rat.EncodedCache.operand"),
        ("EncodedCache.lean", "Rat.EncodedCache.changeFactor"),
    ),
    "Matrix.one_sub_transpose_newtonSchulz_mul_self": (
        ("NewtonDefect.lean", "Rat.Newton.implemented_defect"),
        ("NewtonRounding.lean", "Rat.Newton.offset_improves_iff"),
        ("PartialAccumulator.lean", "Rat.PartialAccumulator.hoist"),
        ("SymmetricSquare.lean", "Rat.SymmetricSquare.truncated_square"),
    ),
}


def check_companion(path, theorem):
    """Check the shipped bytes, then ask Lean for this declaration's transitive axioms."""
    source = path.read_bytes()
    query = source + f"\n#print axioms {theorem}\n".encode()
    try:
        result = subprocess.run([*LEAN, "--stdin"], input=query, capture_output=True, timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Lean timed out checking {theorem}") from exc
    log = (result.stdout + result.stderr).decode(errors="replace")
    if result.returncode:
        raise RuntimeError(f"Lean could not check {theorem}: {log.strip()}")
    axioms = read_axioms(log, theorem)
    return dict(file=path.name, sha256=hashlib.sha256(source).hexdigest(),
                theorem=theorem, axioms=axioms, status="checked")


def read_axioms(log, theorem):
    name = re.escape(theorem)
    entries = re.findall(rf"^'{name}' depends on axioms: \[([^\]]*)\]", log, flags=re.MULTILINE)
    if entries:
        axioms = [token.strip() for token in entries[-1].split(",") if token.strip()]
    elif re.search(rf"^'{name}' does not depend on any axioms\s*$", log, flags=re.MULTILINE):
        axioms = []
    else:
        raise RuntimeError(f"Lean did not report the axioms of {theorem}")
    unexpected = set(axioms) - {"propext", "Classical.choice", "Quot.sound"}
    if unexpected:
        raise ValueError(f"{theorem} uses unexpected axioms: {', '.join(sorted(unexpected))}")
    return axioms


def replay_upstream_modules(root, modules):
    """Replay the selected compiled declarations into each module's imported environment."""
    results = []
    for module in sorted(modules):
        command = ["elan", "run", UPSTREAM_TOOLCHAIN, "lake", "env", "leanchecker", "--verbose", module]
        try:
            result = subprocess.run(command, cwd=root, text=True, capture_output=True, timeout=300)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"kernel replay timed out for {module}") from exc
        log = result.stdout + "\n" + result.stderr
        if result.returncode:
            raise RuntimeError(f"kernel replay failed for {module}: {log.strip()}")
        # leanchecker accepts module prefixes. Require the exact requested module too.
        checked = re.findall(r"^replaying ([\w.]+)$", log, flags=re.MULTILINE)
        if module not in checked:
            raise RuntimeError(f"kernel replay did not report {module}")
        results.append(dict(requested=module, replayed=checked))
    return dict(status="checked", modules=results,
                scope="Lean replayed these compiled modules against their imported environments.")


def check_upstream(checkout, rows, *, replay_modules=False):
    """Use prepared Lake modules. Check the locked source graph and elaborate the application."""
    root = Path(checkout).resolve(strict=True)

    def pinned(repo, expected):
        def git(*args):
            try:
                return subprocess.check_output(["git", "-C", str(repo), *args], text=True,
                                               stderr=subprocess.PIPE, timeout=60).strip()
            except subprocess.SubprocessError as exc:
                raise ValueError(f"could not verify pinned Git checkout {repo}") from exc

        if Path(git("rev-parse", "--show-toplevel")).resolve() != repo or git("rev-parse", "HEAD") != expected:
            raise ValueError(f"wrong source revision in {repo}")
        if git("status", "--porcelain", "--untracked-files=normal"):
            raise ValueError(f"changes in pinned source checkout {repo}")

    pinned(root, TAU[1])
    manifest = (root / "lake-manifest.json").read_bytes()
    lock = json.loads(manifest)
    packages = {p["name"]: p["rev"] for p in lock["packages"]}
    if packages["mathlib"] != MATHLIB[1] or (root / "lean-toolchain").read_text().strip() != UPSTREAM_TOOLCHAIN:
        raise ValueError("unexpected Mathlib or Lean version")
    for name, rev in packages.items():
        pinned(root / lock["packagesDir"] / name, rev)

    catalogue_modules = {row["module"].removesuffix(".lean").replace("/", ".") for row in rows}
    modules = catalogue_modules.copy()
    tasks = {row["task"] for row in rows}
    names = [r["declaration"] for r in rows]
    companions = []
    scope = ["Imported from the prepared Lake build."]
    if "dqi" in tasks:
        companions.append("GRSDistance.lean")
        names.extend(("Rat.GRS.unique35", "Rat.GRS.sameSyndrome35", "Rat.GRS.powerPrefix_unique",
                      "Rat.GRS.powerSyndrome_unique35", "Rat.GRS.filteredMoment",
                      "Rat.GRS.recurrence_support", "Rat.GRS.recurrence_continues"))
        scope.append("DQI uniqueness uses the sum of the two word weights to bound the syndrome prefix. A locator with 35 consecutive verified recurrence equations predicts every later syndrome of a legal word.")
    if "chemistry" in tasks:
        companions.extend(("ColumnGauge.lean", "OneBodyProjector.lean", "RowProjection.lean"))
        names.extend(("Rat.ColumnGauge.pair_dot", "Rat.ColumnGauge.row_gram",
                      "Rat.OneBodyProjector.residual_after_move", "Rat.RowProjection.delete_residual",
                      "Rat.RowProjection.least_squares"))
        scope.append("Chemistry column rotations preserve the augmented weight Gram matrix in exact arithmetic.")
        scope.append("Moving one unit row changes the squared Frobenius residual by the projector formula at a fixed eigenvalue assignment. Recheck the assignment on the stored words.")
        scope.append("Least-squares redistribution minimizes the change to a packed factor under its orthogonality hypothesis. Evaluate the resulting Hamiltonian separately.")
    bodies = []
    for file in companions:
        header, body = Path(__file__).with_name(file).read_text().split("\n\n", 1)
        modules.update(line.removeprefix("import ") for line in header.splitlines())
        bodies.append(body)
    program = "\n".join(f"import {module}" for module in sorted(modules)) + "\n" + "\n".join(bodies)
    program += "".join(f"\n#print axioms {name}\n" for name in names)
    # Ask the environment for the elaborated types, including implicit hypotheses.
    quoted_names = ", ".join("`" + name for name in names)
    program += f"""
run_cmd Lean.Elab.Command.liftTermElabM do
  let names := [{quoted_names}]
  let types ← names.mapM fun name => do
    let decl ← Lean.getConstInfo name
    let type ← Lean.Meta.ppExpr decl.type
    return (name.toString, type.pretty)
  IO.println ("RAT_LEAN_TYPES " ++ (Lean.toJson types).compress)
"""
    def lean(*options):
        args = ["elan", "run", UPSTREAM_TOOLCHAIN, "lake", "env", "lean", *options, "--stdin"]
        try:
            result = subprocess.run(args, input=program, cwd=root, text=True, capture_output=True, timeout=300)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("timed out checking the prepared Tau Ceti imports") from exc
        if result.returncode:
            raise RuntimeError(f"Lean import failed in the prepared Tau Ceti workspace: "
                               f"{result.stdout.strip()} {result.stderr.strip()}")
        return result.stdout

    resolved = {Path(s).resolve() for s in lean("--deps").splitlines() if s}
    artifacts = {}
    for imported in sorted(set(re.findall(r"^import ([\w.]+)$", program, flags=re.MULTILINE))):
        module = Path(*imported.split(".")).with_suffix(".lean")
        package = root if imported.startswith("TauCeti.") else root / lock["packagesDir"] / "mathlib"
        olean = (package / ".lake/build/lib/lean" / module.with_suffix(".olean")).resolve()
        if olean not in resolved:
            raise ValueError(f"Lean did not resolve the expected module for {module}")
        with olean.open("rb") as compiled:
            artifacts[str(module)] = dict(source_sha256=hashlib.sha256((package / module).read_bytes()).hexdigest(),
                                          olean_sha256=hashlib.file_digest(compiled, "sha256").hexdigest())
    log = lean()
    reports = [line.removeprefix("RAT_LEAN_TYPES ") for line in log.splitlines() if line.startswith("RAT_LEAN_TYPES ")]
    if len(reports) != 1:
        raise RuntimeError("Lean did not return a unique type report")
    types = json.loads(reports[0])
    if [name for name, _ in types] != names or not all(isinstance(t, str) and t.strip() for _, t in types):
        raise RuntimeError("Lean type report differs from the requested declarations")
    receipt = dict(status="checked", toolchain=UPSTREAM_TOOLCHAIN, tau_ceti=TAU[1], packages=packages,
                   manifest_sha256=hashlib.sha256(manifest).hexdigest(), modules=artifacts,
                   query_sha256=hashlib.sha256(program.encode()).hexdigest(),
                   checks=[dict(declaration=name, type=t, axioms=read_axioms(log, name)) for name, t in types],
                   scope=" ".join([*scope, "Check the numerical representation, circuit behavior and task price separately."]))
    if replay_modules:
        receipt["kernel_replay"] = replay_upstream_modules(root, catalogue_modules)
    return receipt


def sources(task=None, *, check_local=False, upstream_checkout=None, replay_modules=False):
    if replay_modules and upstream_checkout is None:
        raise ValueError("upstream module replay requires a prepared checkout")
    rows = [
        ("invsqrt", TAU, "Matrix.one_sub_transpose_newtonSchulz_mul_self",
         "TauCeti/LinearAlgebra/Matrix/NewtonSchulz.lean", 81,
         "The Gram defect of one cubic Newton–Schulz step over a commutative ring with invertible two.",
         "Account for every numerical truncation. Rat's NewtonDefect.lean independently checks a scalar integer identity with the implemented step's discrepancy."),
        ("dqi", TAU, "TauCeti.euclideanDual_grsCode",
         "TauCeti/InformationTheory/Coding/ReedSolomon.lean", 268,
         "Euclidean dual of a generalized Reed–Solomon evaluation code with distinct nodes and nonzero multipliers.",
         "On the full nonzero field, the dual of the unweighted evaluation code has multiplier x at node x. Match the primitive element, the x through x^70 syndrome rows, and the transpose in the binary phase pairing. Rat independently checks the phase shift for arbitrary binary matrices."),
        ("dqi", TAU, "TauCeti.hammingMinDist_grsCode",
         "TauCeti/InformationTheory/Coding/ReedSolomon.lean", 211,
         "A generalized Reed–Solomon code with distinct nodes, nonzero weights and 1 ≤ k ≤ n has minimum distance n − k + 1.",
         "At n=4095 and k=4025 the minimum distance is 71. With at most 35 source errors, a candidate of weight w is certified by the first 35+w power sums on distinct nonzero nodes. Check those coordinates, the candidate weight, phase and workspace."),
        ("dqi", TAU, "TauCeti.FiniteField.exists_apply_mul_self_eq",
         "TauCeti/FieldTheory/Finite/InvolutionNorm.lean", 52,
         "In a finite field with a nonidentity involution, every element fixed by the involution is the norm of some input.",
         "Identify the circuit conjugation and the fixed subfield in its actual bit basis. With unrestricted field inputs every subfield norm address is reachable. Any omitted address needs a stronger promise from the caller."),
        ("dqi", MATHLIB, "Lagrange.coeff_eq_sum", "Mathlib/LinearAlgebra/Lagrange.lean", 490,
         "Interpolation recovers the top coefficient on distinct nodes under a degree bound.",
         "Check the circuit's evaluation nodes and degree before using the coefficient identity for a syndrome."),
        ("chemistry", TAU, "TauCeti.exists_exactlyRepresents_totalDegree_le_card",
         "TauCeti/Combinatorics/BooleanFunction/Degree.lean", 154,
         "On a finite Boolean cube there exists a real representing polynomial of degree at most the number of variables.",
         "A reference by analogy. Reconstruct each loader plane using XOR and AND over GF(2) and check the caller's legal address prefix. Real polynomial degree cannot price Toffolis."),
        ("chemistry", MATHLIB, "Matrix.norm_apply_le_frobenius_norm",
         "Mathlib/Analysis/Matrix/Normed.lean", 621,
         "The norm of any entry is bounded by the matrix Frobenius norm.",
         "Check which residual matrix and units the task prices. Passing an entrywise bound alone gives no upper bound on the full residual."),
        ("chemistry", MATHLIB, "Matrix.transpose_mul", "Mathlib/Data/Matrix/Mul.lean", 1229,
         "Transposing a matrix product reverses the order of the transposed factors.",
         "The checked row_gram specialization needs an orthogonal column transformation shared by the weights and offsets. Check the stored floats, residuals and task cost after the rotation."),
    ]
    catalog = {
        "schema": "ssr-lean-sources/1",
        "certificate_toolchain": TOOLCHAIN,
        "library_toolchain_at_pins": UPSTREAM_TOOLCHAIN,
        "evidence": "Pinned source catalogue. Requested Lean checks are recorded below.",
        "declarations": [
            dict(task=t, repository=repo, revision=pin, declaration=decl, module=path,
                 source=f"https://github.com/{repo}/blob/{pin}/{path}#L{line}",
                 statement=statement, circuit_obligation=obligation)
            for t, (repo, pin), decl, path, line, statement, obligation in rows
            if task is None or t == task
        ],
    }
    if check_local:
        replay = []
        for row in catalog["declarations"]:
            for file, theorem in COMPANIONS.get(row["declaration"], ()):
                proof = check_companion(Path(__file__).with_name(file), theorem)
                replay.append(dict(source_declaration=row["declaration"], **proof))
        catalog["local_checks"] = dict(status="checked" if replay else "no_companions", proofs=replay)
    if upstream_checkout is not None:
        catalog["upstream_checks"] = check_upstream(upstream_checkout, catalog["declarations"],
                                                    replay_modules=replay_modules)
    return catalog
