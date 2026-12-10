# Whole-circuit survey

`ssr-rat survey` is the starting point for a fresh look at any kickmix
circuit. It needs NumPy only (no kickmix, engine or verifier) and works on a
single KMB or on a directory family of `angle_k_*.kmb` circuits.

```sh
ssr-rat survey --source circuit.kmb --out runs/survey-1 \
    --inputs range:x:1:3133452 --outcome zero --regions 16
ssr-rat survey --source circuit.kmb --out runs/survey-2 \
    --inputs npz:task_inputs.npz --outcome 1 --regions 24
ssr-rat survey --source family/ --out runs/survey-3 --inputs range:selection:0:2047
```

The output directory must be new. It receives `survey.json`
(schema `ssr-survey/1`) and `summary.txt`.

## What it reports, and at which tier

| Figure | Tier | Meaning |
| --- | --- | --- |
| Static op counts, Toffoli-like (CCX, CCZ, CSWAP) split into unguarded and guarded, Z_POW by angle class, HMR count | static model | Counted from the file. A guarded gate is inside a condition block or has its own `if b`. Static counts of guarded gates are upper bounds on what is charged. |
| Width: max/min live width per region, global peak, ops at the peak | static model | The conservative interval model of `ssr-rat width` (pinned registers; retirement at unconditional top-level resets or last touch). Not a lower bound for another encoding. |
| Mean charged Toffolis and mean executed Z_POW per class, per region | local prescreen | A replay of the circuit on the stated rows and measurement model. Not the official verifier. |
| Compute-once census | local prescreen | Executed Toffoli-like ops; those whose product is zero on every replay row; distinct nonzero product functions; repeats (a product computed again, including compute/uncompute pairs); the most repeated products with op indices; products seen in several regions. |
| Free-wire census | local prescreen | Wires zero on every replay row at region entry and untouched in the region. |

Task cost formulas are not applied: no qubit factor, no DQI failure factor,
no chemistry lambda_eff or modelled state preparation. `--rotation-eps`
prices rotations as Toffoli equivalents (charge = Toffolis + T/4, rotation
T-count 0.56 log2(1/eps) + 5.3) when you supply the synthesis error.

## Inputs and measurement model

* `--inputs zero[:ROWS]`: every named register zero. With `ROWS > 1` the rows
  differ only in measurement draws.
* `--inputs random:ROWS:SEED`: every named quantum register uniform. This is
  not a task input distribution.
* `--inputs range:REGISTER:LO:HI`: exhaustive over one register's integer range
  (at most 2^23 values), other registers zero.
* `--inputs npz:PATH`: caller rows, one array per register name (quantum or
  classical), integers or `(rows, width)` booleans. Use this for task
  distributions, for example DQI syndromes and outcome records drawn with the
  task's own sampler. The NPZ hash is recorded.
* `--outcome zero`: every measurement returns 0, one deterministic history.
  `--outcome SEED`: an independent fair outcome per row and measurement, so the
  mean over rows estimates the mean over histories.

A zero or a repeated product found on sampled rows is a sampled fact. Only an
exhaustive input range with an exhaustive set of histories turns it into a
proof, and the survey never enumerates histories.

## Regions

`--regions N` cuts the op stream at condition depth zero into about `N`
regions with equal static Toffoli-like counts. `--regions-file` takes a JSON
list of `[start, stop, name]` op ranges; cuts inside a condition block are
refused. Use named regions once you know the circuit's stages.

## Engine and limits

The replay decodes the KMB streams in chunks and keeps every wire and record
as a Python integer bitset over the rows, so memory does not grow with the op
count. Throughput is roughly 2-3 million operations a second on one core at
64 rows. Wide rows (millions) cost proportionally more per operation. A
97-million-operation, 900-qubit decoder surveyed in about 40 seconds at 64 rows;
a 35,000-operation circuit over 3.1 million exhaustive inputs takes a few
seconds. The engine does not track phase; use the component and admission
tools for equivalence.

The compute-once census compares full product bitsets for panels up to 256 rows.
Larger panels use a SHA-256 digest of each bitset to bound the memory per logged
operation. The key method is recorded in `basis.product_hash`. Older surveys
that say `Python hash` can merge different sparse products. Rerun one before
using its distinct or repeat counts to select a region. These counts group the
operand functions across all rows for gates active on at least one row.
