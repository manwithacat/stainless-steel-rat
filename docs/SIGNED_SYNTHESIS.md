# Finite signed synthesis

The portable certificate helpers live in `ssr.core`.
`gf2` operates on packed binary words and returns canonical
span keys or coefficient masks in the original column order.
`finite.packed_columns` keeps bit and row positions literal.
`finite.first_history_failure` reports the first failed row
and raw record assignment. Its affine-history mode requires
the caller to prove that data and phase are affine in those
outcomes. Use exhaustive replay for other grammars.

Static width accounting can use
`ssr.crosscut.interval_cover.minimum_interval_cover`.
It returns a minimum cover of the attainable peak sites.
The circuit verifier still decides whether the chosen edits
work together.

The experimental `ssr.components.signed_synthesis` module
solves Boolean care tables for measured reversible circuits.
Install PyCryptoSAT in the synthesis environment. The rest of
SSR does not import that backend.

Supply equal-width input and output rows, a chronological list
of `Event` objects, the incoming records, and the desired
binary phase word for every raw record. The solver chooses
invertible affine frames between events and conditioned
Clifford polynomials over the live bits. An HMR clears its
target and contributes its input bit to the sign of that
record. The ordinary CCX budget and conditional CCZ are
priced separately. The compiler using the result is responsible
for lowering matrices, record cleanup and circuit replay.

The fixed-order entry accepts optional pinned affine frames
for calibrating against a known circuit. In unordered mode,
each slot can hold a CCX, HMR, one guarded CCZ across the
schedule, or only the affine frame. Each required raw draw
occurs once. Phases and guards read only records available
at their date. The direct-export grammar leaves raw record
identities fixed. Use separate evaluation when a circuit
needs a change of classical record basis.

Only SAT with an emitted and replayed tape admits a circuit.
UNSAT is relative to the specified active rails, slot count,
record grammar and care rows. A timeout is an open result.

`refine_schedule` starts with explicit care-row indices and
replays every SAT candidate on the full table with
`verify_schedule`. It can also learn invertibility constraints
from singular frames. Only an invertible, fully signed replay
can return SAT from the refinement entry point. Its log includes
the selected rows, failed rows and kernel counterexamples.

With `incremental=True`, refinement keeps the solver while
adding care rows and newly learned frame-kernel exclusions.
The report records `new_rows` and `reused_solver` at each
round. A data-first run starts a fresh solver if it switches
to phase constraints.

When the data tape is known, `fit_signed_phases` solves the
complete dated Clifford dictionary directly. Private records
can XOR into the explicitly named export set. The map remains
linear in the raw outcomes and the original named draws keep
their identities. Emitting the model must apply these XORs
before clearing the private records. Data-first refinement
uses this phase check once the full data table passes.

For a seeded suffix, the caller supplies its live care rows and
phase residuals. Set `export_words` to the complete named phase
coefficients when a later private draw exports into an already
available record. The residual word is the amount still owed by
that record. The complete word is the amount a new raw outcome
must carry when it contributes to the final export.

The `rank_one` option conjugates each operation in an unordered
schedule into the same data coordinates. Toffolis update a
nonzero direction orthogonal to both affine controls. An HMR
resets along a direction on which its linear part is one.
A conditional CCZ adds the product of three affine controls
to the named phase and leaves the data unchanged. Clifford
payments use the current conjugated coordinates directly.
Only the last affine frame is symbolic. Lower the returned
`actions` and any `cube_controls` before signed circuit verification.

Set `order_controls=True` in an unrestricted conjugated
schedule to select a sorted representative of each
commuting Toffoli or CCZ control tuple. Leave it off
when supplying preselected physical control masks.

`merge_constraints` exposes a consequence of a single new
measurement. Two distinct entry states that must have the same
exit data must coincide immediately after that HMR. Their raw
measurement sign must differ by one. These conditions price the
export basis without reading any reference operation.

With several draws, `merge_constraints` chooses a witness
draw for each distinct-input pair with equal exit data. Use
`phase_merge_witnesses=True` to require the pair to differ
before that draw and agree after it. The first merging draw's
intrinsic phase differs by one. The named export map determines
the required difference for that raw record. Incremental
refinement adds witnesses when both rows of a pair are present.

`fixed_draw_slot` sets the date of the only fresh record in an
unordered suffix. `early_merge_geometry` takes the full contract and
prices slots zero and one. For distinct pair differences, slot zero
refuses and slot one fixes the preceding Toffoli's update direction.
The method enumerates all admissible control planes, rejects every
wrong output collision and applies the reversible tail's forward and
reverse affine-rank bounds. For a surviving slot-one family, the
rank-one solver can bind this exact finite menu to canonical affine
representatives. Removing Toffoli control offsets changes an affine
shear. Changing the reset control changes the post-reset affine
frame and adds a Clifford payment under the new raw record. The menu
records physical candidates, with complete signed verification and
caller replay as separate gates.

For a reset in slot two, `early_merge_directions` binds the two
ordered Toffoli updates and the erased direction to a supplied
finite menu. Both preceding slots are charged Toffolis. The solver
still chooses affine controls, Clifford payments and record exports.
An exclusion from a reduced menu has the scope of that menu and the
proofs that removed any other direction triples.

For a reset in slot three, `early_merge_invariants` supplies dual
parity masks of allowed subspaces for the three updates and the
erase direction. Each entry sets whether the four directions must
also be independent. Forming the menu is separate from the SAT
solver and requires a task-specific proof for discarded spaces.
