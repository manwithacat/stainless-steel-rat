# Portable component workbench

These tools work after installing the Rat with NumPy. They do not need
kickmix, the Rust engine, a competition verifier or the original research
checkout. They inspect KMB directly and also accept JSON lists of literal
operations. Use them for DQI, chemistry and invsqrt components; task-specific
whole-circuit acceptance and pricing are separate.

```sh
ssr-components capabilities
ssr-components compare --backend reversible \
  --source examples/reversible-source.json \
  --candidate examples/reversible-child.json --out runs/reversible.json
ssr-components compare --backend measured \
  --source examples/measured-source.json \
  --candidate examples/measured-child.json \
  --contract examples/measured-contract.json --out runs/measured.json
```

The examples are authored circuits. The first cancels two CCZs across a wire
permutation, removing two paid gates. The second replaces a CCX before phase
reads and HMR, preserving arbitrary dirty target values and every aligned
measurement outcome. Its static count ties; expected task cost is unavailable
until its actual guards and the whole circuit are evaluated.

For a real KMB, select the source window explicitly:

```sh
ssr-components inspect --source SOURCE.kmb --start 100 --stop 150 --out runs/window.json
ssr-components compare --backend measured --source SOURCE.kmb \
  --start 100 --stop 150 --candidate CHILD.kmb \
  --contract outcomes.json --out runs/proof.json
```

JSON programs are complete bounded local programs. KMB windows preserve the
actual inherited guard stack and every angle bit. Inherited guards are
refused by these local proofs; slicing the text and declaring depth zero
does not establish a caller contract. `--expected-sha256` is available on
inspection, comparison and reversible rewrite commands.

| Backend | Supported contract | Limits and refusals |
| --- | --- | --- |
| reversible | arbitrary dirty-entry Boolean values and exact128-bit phase, including global phase |512ops/128wires,512symbolic terms; no measurement/reset/conditions |
| quadratic | packed exact zero-phase quadratic output map on a fixed interface |2048ops/256wires; affine product controls or supported Boolean simplifications; no phase or records |
| measured | sufficient aligned-outcome instrument equality, immutable PUSH snapshots and mutable/versioned records |512ops/128variables/512terms; explicit outcome map, entry-zero and private-record assumptions; dirty resets refused |

Wire ids are bounded at65535 in the portable CLI. Symbolic growth stops with
`NOT_ENTERED`; it does not yield an inequivalence claim. Comparison exits0
for equivalence,1for a difference and2for unsupported input or an error.
The proof records assumptions, source/candidate hashes, backend hashes and
the separate pending task-admission gate.

A measured contract is:

```json
{
  "zero_qubits": [],
  "private_records": [],
  "outcomes": {"source": {"2": "retired"}, "child": {"2": "retired"}}
}
```

HMR indices are local operation indices in each compared program. Labels
identify independent uniform outcomes, not mutable bit addresses; every
HMR needs exactly one independent label. Shared labels align the two
programs. Extra labels are independent latent outcomes. Entry-zero and
private-record declarations are assumptions that a caller must discharge.
Passing this sufficient proof does not mean it handles every equivalent
measurement decomposition.

## Constructors and full-circuit assembly

Reversible rules emit a proved component:

```sh
ssr-components rewrite --source SOURCE.kmb --start 100 --stop 150 \
  --rule phase-fold --out runs/fold
```

Other supported rules are `conjugate` and `cancel`. The resulting child KMB
is a **component**, with an interface register, not a competition submission.

For a nominated pair of matching unconditional CCX, CCZ or CSWAP gates, give the zero-based half-open interval including both gates.

```sh
ssr-components corridor --source SOURCE.kmb --start 100 --stop 105 \
  --expected-sha256 SOURCE_SHA256 --out runs/decision.json --emit-child runs/new.kmb
```

The checker constructs the deletion and aligns each retained HMR by its original position. All input qubits may be dirty and every classical record is public. Read the JSON `decision` even when the command exits successfully.

| Decision | Operator action |
| --- | --- |
| `proved` | Use the source-index edit script or request the full binary child with `--emit-child` on the initial call. Run the whole-task gate before pricing. |
| `counterexample` | Replay `proof.counterexample` with the named bits set and all other inputs zero. Close this deletion under the stated exact phase and outcome contract. |
| `not_entered` | Read `reason` for a guard, dirty reset, symbolic cap or other limitation. |
| `ineligible` | Supply a different interval. Its endpoints must describe the same charged involution. |

A CLI error exits 2. Use fresh paths for both outputs. Full-child construction checks unchanged streams and register declarations. The interval limit is 512 operations. Source hashing and optional full-child emission also read the parent circuit.

The phase-demand rule has a source-bound discovery and construction path:

```sh
ssr-components phase-scan --source SOURCE.kmb --out runs/scan.json
ssr-components phase-construct --source SOURCE.kmb --scan runs/scan.json \
  --nominee 0 --out runs/constructed --emit-child runs/full-child.kmb
```

The scanner covers every quantum access and nominates an unconditional CCX,
up to8target Z/CZ phase reads and a matching unconditional HMR within512ops.
The constructor transports the original product through supported affine
control changes, generates the required phase repayment, then runs the exact
measured proof. Unsupported target use, guards, nonlinear transport and
capacity limits are explicit refusals. A static tie is retained only for the
conditional-repayment class; it is not assumed cheaper.

On equivalence it writes the component, outcome contract, `proof.json` and
`patch.qed`. Optional `--emit-child` streams those exact edits into the full
source. It preserves registers, declared widths, untouched operations and
the original angle/tag packets. This materializer supports same-width literal
non-angle edits; it refuses new widths and angle/tag rewrites. It does not
substitute for task verification. Consume the child only with its successful
proof/materialization receipt; partial files are preserved on failure.

For a nominated very long disjoint body:

```sh
ssr-components frame --source SOURCE.kmb --first 100 --hmr 250000 \
  --out runs/frame.json --emit-child runs/retimed.kmb
```

This streams body access checks, proves the small endpoint instrument and
applies the established HMR retiming/CZ repayment. It refuses any body access
to the retired wire or its outcome record, unknown operations and nonempty
endpoint guards. It does not scan for a site or assume that equal RNG seeds
give equal histories after measurement ordering changes.

Port provenance: these reusable cores and independent scalar controls come
from the R pathway's validated component/frame/phase-demand work. They use
the existing P/QHDL reader and serializer. Study-specific benchmarks,
competition data and remote controllers remain in the research repository.

## Shared-control Toffoli fanout

`ssr-components fanout --source PARENT.kmb --start A --stop B --out proof.json --emit-child NEW.kmb` finds the first eligible pair in a half-open tile of up to 512 operations. The two plain CCXs share both controls and have distinct targets. The second endpoint is at most 32 positions after the first. The checker admits flat X, CX, CCX and Z, CZ, CCZ or literal Z_POW gates between them. The body preserves both controls and the first target, and has no access to the second target. It may use the updated first target to control a gate or phase. The decision records the local measured comparison and source-index edits. Whole-task admission remains separate.

Check the emitted child with the installed Rat.

```sh
ssr-rat prove --source PARENT.kmb --child NEW.kmb --receipt proof.json --out FRESH
```

The proof directory retains the generated Lean theorem, its log and the receipt binding both binaries. The checker reconstructs the full edit and validates the decoded window. [Proof contracts](LEAN.md)

## Initialized CCX product reuse

```sh
ssr-rat investigate product-value --source PARENT.kmb --expected-sha256 PARENT_SHA256 \
  --out FRESH --rule reversible
```

Use `--rule implied-zero` for zeros beyond the reset/last-write baseline. The investigation checks up to 512 replacements in one shared LRAT proof. [Limits and assumptions](LEAN.md)

## Measured window replay

Run `ssr-components replay-measured --source parent.kmb --expected-sha256 HASH --template rule.json --out FRESH` to count placements. Add `--emit-child NEW.kmb` to stream a candidate to a separate file. The evidence directory contains the Lean program, checker log, placement map and decision. A failed proof leaves a failure receipt.

A template contains up to eight named variants. This example moves a measurement through private classical scratch while preserving the original output bit and its phase correction.

```json
{
  "schema": "rat-measured-window/1",
  "extra_records": 1,
  "variants": [{
    "name": "copy-measurement",
    "before": ["HMR q0 b0", "PUSH_CONDITION if b0", "Z q1", "POP_CONDITION"],
    "after": ["HMR q0 b1", "BIT_STORE0 b0", "PUSH_CONDITION if b1", "BIT_INVERT b0", "Z q1", "POP_CONDITION", "BIT_STORE0 b1"]
  }]
}
```

Number each variant's original qubits and bits densely from zero. Extra record numbers follow its original bits and bind to fresh classical storage above the parent circuit's width. Each side can use up to 512 gates on 24 original wires and 12 original bits. Up to four extra bits are supported. The accepted vocabulary is X, CX, CCX, Z, CZ, CCZ, unconditional HMR, PUSH_CONDITION, POP_CONDITION, BIT_INVERT and BIT_STORE0. Use balanced PUSH/POP blocks for conditional gates.

Lean checks arbitrary incoming quantum bits, sign and original records for all aligned HMR outcomes. The two windows must make the same number of unconditional HMRs, up to 24. PUSH snapshots its guard. Fresh records start at zero and the child must restore them. Placement checks match quantum and classical operands injectively. The emitter verifies the complete child interface, each replacement and every intervening KMB stream. A task-specific gate measures the cost of the resulting circuit.

## Borrow a clean qubit across an interval

`ssr-components compact-interval` takes a compiled KMB and its SHA-256. With no range it scans the six quantum operand streams for the highest wire, then widens the interval to include each enclosing classical guard. Supply `--start FIRST_OP --stop AFTER_LAST_OP` to use a specific half-open range. It finds the highest consecutive physical qubits used only in that range and pairs them with lower, unnamed qubits idle throughout the range. The initialized-state analysis must prove that each lender enters clean, and that each borrower enters and leaves clean. It treats an uncertain write conservatively. A zero finding can depend on the chosen range.

```sh
ssr-components compact-interval --source PARENT.kmb --expected-sha256 PARENT_SHA \
  --out decision.json --emit-child NEW.kmb
```

Omit `--emit-child` for a census. Use `--replay EXISTING.kmb` to check a stored result. Lean checks that swapping the physical coordinates of every operation in the interval preserves the final state and sign when the paired values agree at both ends. The source checker verifies these conditions and excludes named wires, simultaneous uses and external uses of removed wires. The binary checker lifts every rewritten operand to its original physical ID and checks all other bytes. The output records the achieved width, wire pairs and Lean axioms. Run the task verifier separately to price the result.

Add `--segments` to seek one fewer qubit when successive lifetimes of the highest temporary can use different lenders. Each unconditional reset of the temporary closes a lifetime. The decision lists the entry and exit checks, eligible lender count and chosen physical wire for every interval. A single uncovered interval blocks emission. With `--borrow-named`, a named lower qubit can lend its storage only after the analysis establishes its value is zero from arbitrary input. It must stay idle for the entire interval and be restored before its next use. The register interface is preserved.
