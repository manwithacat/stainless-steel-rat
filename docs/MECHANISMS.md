# Shared mechanisms (0.5)

These modules were promoted from research drivers that many one-off scripts
imported. Each keeps the general mechanism and drops the site constants (wire
numbers, record ids, block names). Each has a docstring contract and unit tests
whose known answers were produced by the original driver on the same inputs.

| Module | Mechanism | Contract in one line |
| --- | --- | --- |
| `ssr.core.gf2` | packed GF(2) bases, span keys, coordinate decoding, `tracked_remainder` | exact linear algebra on integer bit vectors |
| `ssr.core.finite` | packed rows, history replay checker, `wire_columns` | exact on the rows and histories supplied |
| `ssr.core.history` | phase payments under record conditions, edited tapes, measured-history replay, change flags, draw reduction | exact for the stated rows and draw function; samples are not an all-history proof |
| `ssr.core.panel` | snapshot panels and affine-plus-products fits | fits are exact on panel rows only |
| `ssr.crosscut.peak_cover` | minimum static park cover of width peaks | static; recovery and edit interaction are separate questions |
| `ssr.crosscut.interval_cover` | greedy minimum interval cover | optimal for intervals |
| `ssr.schedule.span_pebble` | Dijkstra over spans of scratch contents for an AND network on k wires, with drop arms and borrowed wires | exact optimum for the model and gate set only |
| `ssr.schedule.quadratic_rule` | exact Clifford-payability test of a phase function at a cut | exact relative to the supplied (complete) row set |
| `ssr.survey` | whole-circuit survey, see [SURVEY.md](SURVEY.md) | static model and local prescreen |
| `ssr.core.decisions` | queryable decision records, see below | TIMEOUT closes nothing |

## Schedule search in brief

A network is `{"gates": [[A, B], ...], "out": F, "s": s}`, each gate the AND of
two affine forms `{"x": inputs, "g": earlier gates, "c": constant}`. Inputs sit
on fixed wires. The scratch state is the span of the scratch wires' contents.
`plan(net, rule, nscratch=k)` returns the minimum expected Toffoli count to
leave the output, or `None` when nothing reaches it within `max_cost`. With
`rule="ops"` a measured vector is free when every gate in it has both
operands available; pass a `QuadraticPhaseRule` built from the live rows at the
cut for the exact quadratic rule. `virt` marks virtual gates for a borrowed
(dirty) wire.

## Decision records

Every exact search should append one `ssr-decision/1` row:
problem hash, grammar, cut or scope, budget, status
(`SAT`/`UNSAT`/`TIMEOUT`/`UNKNOWN`), qualifier (`exact`/`scoped`/`sampled`),
witness, receipt and receipt hash, solver and seconds.

```python
from ssr.core import decisions as D
D.append("decisions.jsonl", dict(problem=D.problem_hash(identity), grammar="g",
                                 status="UNSAT", budget=12, receipt="run/report.json"))
rows = D.load(["decisions.jsonl", "legacy_b1_decisions.jsonl"])
D.closed(rows, problem, "g", 11)      # the UNSAT row that closes it, a SAT row, or None
```

```sh
ssr-rat decisions --records decisions.jsonl --status UNSAT --summary
```

`load` also normalises the pre-0.5 B1 rows (legacy statuses such as
`scoped_exact_refusal` become `UNSAT` with qualifier `scoped`). `closed` assumes
"at most b" budgets: an UNSAT at b closes every smaller budget.

## Legacy names

`ssr.legacy` re-exports promoted helpers under their old module names
(`finite_coupled_fibers`, `v10_exchange_place`, `v10_retiring_wire_bind`,
`v10_candidate_gate`, `complete_peak_cover`, `phase_history_witness`,
`retimed_restore`, `genpeb3`). `ssr.legacy.ALIASES` maps each old name to its new
location; `ssr.legacy.NOT_PROMOTED` lists what stayed in research and why.
