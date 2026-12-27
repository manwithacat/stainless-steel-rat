# Changelog

## Unreleased (local; not pushed)

- Add the evolve mode (`ssr.evolve`, `ssr-rat evolve init|step|propose|ingest|report|work`): generator-level
  search with content-addressed genomes (parameters plus an optional unified-diff patch, lineage kept as
  events), parameter jitter, categorical and crossover operators, an evaluator ladder of plugin stages with
  declared cost and evidence tier (pass/fail receipts cached by genome hash in the Rat store), islands keyed
  by a feature descriptor with a per-stage Pareto front on two objectives, a proposer queue for model-written
  patches (the harness never calls a model), in-process and job-spec scheduler adapters, and one
  `ssr-decision/1` row per stage receipt. Task plugins are loaded by path; none ships with the package.
  [Agent guide](docs/AGENT_GUIDE.md#evolve-mode-generator-level-search)

## 0.6.1 — 11 December 2026

- Add `ssr-rat build-loaders` (`ssr.workbench.word_loaders`): compile a chemistry table of integer
  rotation words into width-bounded XOR loaders (prefix ANF, resident parities, cache and bank-loan
  searches, factor blocks) and decode every loader back against its words. [Lean guide](docs/LEAN.md)
- Add a Lean-free build mode: `build-loaders --skip-lean` or `SSR_SKIP_LEAN=1` skips the companion-theorem
  checks; the build also skips them, with a warning, when `elan` is not on PATH. The receipt records
  `"lean": "skipped"` with the reason. The Python decode acceptance check always runs.
- Ship the Lean companion sources (`ssr/proofs/*.lean`) as package data so installed wheels find them.
- Add Lean-backed rewrites (product value, dirty conjunction, measured uncompute, shared fanout,
  address cache, interval and segmented loans) and their tests. [Lean guide](docs/LEAN.md)

## 0.6.0 — 10 December 2026

- Add `ssr-components corridor` for a nominated charged pair, an aligned-outcome decision and an optional full KMB child. [Component guide](docs/COMPONENTS.md)

- Add `investigate width|quick|zero-batch` for source-bound decisions, raw receipts,
  peak coverage and deterministic candidate construction. [Task guide](docs/TASK_ENTRY.md)
- Reprove saved disjoint-involution handles across the JSON round trip. Test CCX, CCZ
  and CSWAP pairs with adjacent and separated endpoints.
- Fix sparse product-pattern collisions in the survey. The old integer hash merged
  singleton replay rows 0 and 61. Recheck older repeat counts before using them.

- `ssr-rat survey` summaries flag a zero-product count measured on fewer than
  20,000 rows as an upper bound. On a DQI circuit a 64-row census overstated
  products that never fire about 500 times against 22,016 rows; rare-event
  gates are not dead gates.

## 0.5.0 — 6 December 2026

Consolidation release: shared mechanisms move out of one-off research drivers
into versioned, tested, task-agnostic modules, and a whole-circuit survey gives
every task the same starting point.

- Add `ssr-rat survey` (`ssr.survey`): for any KMB or `angle_k_*.kmb` family,
  per-region static Toffoli-like counts (unguarded/guarded), Z_POW by angle
  class, width from the interval model (static model); mean charged Toffolis,
  compute-once census (zero-product, distinct and repeated products) and
  free-wire census on a streaming bitset replay (local prescreen). Inputs:
  zero, uniform, an exhaustive register range, or caller rows for quantum and
  classical registers; zero-draw or seeded measurement histories. No task cost
  formula is applied. [Survey guide](docs/SURVEY.md)
- Add queryable decision records (`ssr.core.decisions`, `ssr-rat decisions`,
  schema `ssr-decision/1`): problem hash, grammar, cut, budget, status,
  qualifier, witness and receipt, with a reader that normalises the pre-0.5 B1
  decision rows and a `closed` query. TIMEOUT closes nothing.
- Promote shared research helpers with stated contracts and known-answer
  tests: measured-history replay of edited tapes (`ssr.core.history`, from
  `phase_history_witness`), snapshot panels and affine-plus-product fits
  (`ssr.core.panel`, from `retimed_restore`), complete static peak cover
  (`ssr.crosscut.peak_cover`, from `complete_peak_cover`), `tracked_remainder`
  and `wire_columns`. Thin aliases under the old names live in `ssr.legacy`.
  [Mechanisms](docs/MECHANISMS.md)
- Add exact schedule search (`ssr.schedule`): span-state Dijkstra for an AND
  network on k scratch wires with drop arms and borrowed wires, and an exact
  quadratic phase-payment rule built from the live rows at a cut. Promoted from
  the Claude/P pathway's OB-I6/OB-I7 searches; it reproduces their recorded
  optima.
- Credit R (Claude/R pathway) for the signed exact-synthesis backend
  (`ssr.components.signed_*`: CNF, CEGAR, incremental refinement, compact
  single-spare-slot charge bound), the finite-certificate primitives
  (`ssr.core.finite`, `ssr.core.gf2`, `ssr.crosscut.interval_cover`) and the
  decision-row format the new reader builds on. [Signed synthesis](docs/SIGNED_SYNTHESIS.md)
- No public competition code or circuit bytes were imported. Validation ran
  locally on public Apache-2.0 circuits that do not ship with the package.

## 0.4.0 — 20 November 2026

- Add source-bound `tools`, `context`, `scan` and `construct` entry points.
  The chemistry supplied-function constructor derives word widths from
  registers, checks both actual endpoints and preserves prior phase/history.
- Add bounded-memory width invoices and exact single-product loan censuses.
  The latter does not construct a joint schedule or a narrower KMB.
- Add an exact typed chemistry constraint checker for mask/F/B/composed-G
  targets, including the optional low-address table. Keep optimization
  runtimes and whole-task admission external.
- Add a bounded exact affine-atom value core and controls; it is not a
  standalone phase or whole-task prover. Credit team ThemBones' published
  algebra and relation contracts; no source data ships in the package.
- Stream hashes and preserve charged candidates beyond free-operation noise.
  Refusals retain receipts without overwriting existing output directories.
- Add `inverse-channel` to compare initialized GF(64) inverse components across
  all 64 inputs, including phase repayment, clean scratch and the joint
  distribution of three returned classical bits. The receipt reports the
  component cost. Whole-circuit DQI admission is a separate step.

## 0.3.0 — 18 November 2026

- Rat admission v2 combines all-legal-input bit-sliced checks under zero/7/101,
  cumulative dirty-reset accounting, parent-bound activating-subspace checks,
  and engine reproduction of the default-salt official cost schedule. Skipped,
  unknown or unactivated changed guards cannot pass the transition screen.
  Outcomes remain finite samples; this is not an all-history proof. Existing
  streaming diagnostics keep their original semantics. New acceptance contexts
  require fresh run directories.
- `census` and `rank_liveness` expose source-bound live-value GF(2) ranks, with
  the constant column included for affine dependence. Full rank filters free
  affine recovery; it does not exclude a paid nonlinear rebuild. Sampled
  relations require validation before construction.
- Credit crackercoder (Sazzad) for suggesting stronger admission and a rank
  liveness census in Kaggle discussion 755075. No code from that team was
  imported. The activating-subspace helper is vendored from this project's
  Claude/P pathway (`scripts/qhdl_alloutcome.py`), with R additions for dirty
  reset counts, task audits and conservative coverage handling.

Real-circuit calibration and limits: [admission and census](docs/ADMISSION_AND_CENSUS.md).

- Publish the validated portable component workbench: reversible, dense quadratic
  and measured proofs, disjoint-body retiming, phase-demand construction and
  bounded same-width assembly. Package-relative imports replace research paths;
  independent scalar and fault controls ship with the code.
- Add `ssr-components`, authored examples and a discoverable component guide.
  Generic component support does not imply DQI/chemistry task verification.
- Add dependency-light `ssr-rat doctor` and help, actionable native dependency
  failures, NumPy>=2 requirement, synchronized package versions, hashed uv
  development dependencies and public portable-test CI.
