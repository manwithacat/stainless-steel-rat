# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Queryable exact-decision records (schema ``ssr-decision/1``).

Every exact search (SAT encoding, Dijkstra over a model, exhaustive census)
should leave one row saying what was asked and what was decided, so that an
agent can ask "is this closed?" before spending compute. A row holds:

``problem``    hash of the problem's identifying inputs (tables, prefixes, interface)
``grammar``    the gate/schedule grammar searched
``cut``        where in the circuit, or the scope of the search (free text or object)
``budget``     the resource bound searched (e.g. Toffolis), or ``None``
``status``     ``SAT`` | ``UNSAT`` | ``TIMEOUT`` | ``UNKNOWN``
``qualifier``  how far an UNSAT reaches: ``exact`` (the stated grammar and budget),
               ``scoped`` (only the stated scope), ``sampled`` (only sampled starts)
``witness``    path or inline witness for SAT, else ``None``
``receipt`` / ``receipt_sha256``   the run receipt the row came from
``solver`` / ``seconds``           backend and wall time, when known
``extra``      every other field of the source row, unchanged

Rows are appended to JSONL files and never rewritten. :func:`load` also reads
the pre-0.5 rows written by the R pathway's B1 driver
(``ssr_exact_b1_decisions.jsonl``) and normalises them; the original row stays
in ``extra``. A legacy row's problem hash covers its input hashes, row count,
rails, width, slots and ``mode`` (a perturbed control is a different problem).

Contract: a TIMEOUT closes nothing. UNSAT closes exactly its
(problem, grammar, cut, budget, qualifier); :func:`closed` additionally treats
an UNSAT at budget ``b`` as closing every budget below ``b``, which holds only
for "at most ``b``" budgets -- callers with other budget semantics must not use it.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
import hashlib
import json
from pathlib import Path

SCHEMA = "ssr-decision/1"
STATUSES = ("SAT", "UNSAT", "TIMEOUT", "UNKNOWN")
QUALIFIERS = ("exact", "scoped", "sampled")
_IDENTITY_KEYS = ("problem_sha256", "table_sha256", "signed_sha256", "prefix_sha256", "prefix_bank_sha256",
                  "cnf_sha256", "certificates_sha256")
_BUDGET_KEYS = ("budget_total_ccx", "budget", "suffix_ccx_budget", "suffix_CCX_budget", "budget_core_and")
_RAW_STATUS = {
    "sat": ("SAT", "exact"), "unsat": ("UNSAT", "exact"), "timeout": ("TIMEOUT", "exact"),
    "scoped_exact_refusal": ("UNSAT", "scoped"), "scoped_exact_lower_bound": ("UNSAT", "scoped"),
    "unsat_on_sampled_starts": ("UNSAT", "sampled"), "partial_exact": ("UNKNOWN", "scoped"),
    "unknown": ("UNKNOWN", "exact"),
}


@dataclass
class Decision:
    problem: str
    grammar: str
    status: str
    budget: int | None = None
    cut: object = None
    qualifier: str = "exact"
    witness: object = None
    receipt: str | None = None
    receipt_sha256: str | None = None
    solver: str | None = None
    seconds: float | None = None
    extra: dict = field(default_factory=dict)
    schema: str = SCHEMA

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}")
        if self.qualifier not in QUALIFIERS:
            raise ValueError(f"qualifier must be one of {QUALIFIERS}")
        if not self.problem or not self.grammar:
            raise ValueError("problem and grammar are required")
        if self.status == "SAT" and self.witness is None and self.receipt is None:
            raise ValueError("a SAT decision needs a witness or a receipt")

    def to_dict(self):
        return asdict(self)


def problem_hash(identity):
    """Stable SHA-256 of a JSON-serialisable problem identity."""
    text = json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode()).hexdigest()


def normalize(raw):
    """Turn one stored row (new schema or legacy R row) into a :class:`Decision`."""
    if raw.get("schema") == SCHEMA:
        fields = {k: raw[k] for k in Decision.__dataclass_fields__ if k in raw}
        return Decision(**fields)
    raw_status = str(raw.get("status", "unknown")).lower()
    if raw_status not in _RAW_STATUS:
        raise ValueError(f"unrecognised legacy status {raw.get('status')!r}")
    status, qualifier = _RAW_STATUS[raw_status]
    if raw.get("problem_sha256"):
        problem = raw["problem_sha256"]
    else:
        identity = {k: raw[k] for k in _IDENTITY_KEYS if raw.get(k)}
        for k in ("rows", "active_rails", "width", "slots", "mode"):
            if k in raw:
                identity[k] = raw[k]
        problem = problem_hash(identity) if identity else problem_hash({"receipt": raw.get("receipt")})
    budget = next((raw[k] for k in _BUDGET_KEYS if isinstance(raw.get(k), int)), None)
    cut = raw.get("scope")
    seconds = raw.get("solver_seconds", raw.get("wall_seconds"))
    taken = set(_BUDGET_KEYS) | {"grammar", "status", "witness", "receipt", "receipt_sha256", "solver",
                                 "solver_seconds", "wall_seconds", "problem_sha256"}
    extra = {k: v for k, v in raw.items() if k not in taken}
    extra["raw_status"] = raw.get("status")
    return Decision(problem=problem, grammar=str(raw["grammar"]), status=status, budget=budget, cut=cut,
                    qualifier=qualifier, witness=raw.get("witness"), receipt=raw.get("receipt"),
                    receipt_sha256=raw.get("receipt_sha256"),
                    solver=raw.get("solver") if isinstance(raw.get("solver"), str) else None,
                    seconds=seconds, extra=extra)


def load(paths):
    """Read and normalise every row of one or more JSONL files."""
    if isinstance(paths, (str, Path)):
        paths = [paths]
    out = []
    for path in paths:
        with open(path) as f:
            for number, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    out.append(normalize(json.loads(line)))
                except (ValueError, KeyError, TypeError) as exc:
                    raise ValueError(f"{path}:{number}: {exc}") from exc
    return out


def append(path, decision):
    """Append one decision to a JSONL file (never rewrites existing rows)."""
    if not isinstance(decision, Decision):
        decision = Decision(**decision)
    with open(path, "a") as f:
        f.write(json.dumps(decision.to_dict(), sort_keys=True, allow_nan=False) + "\n")
    return decision


def query(rows, *, status=None, grammar=None, problem=None, max_budget=None, qualifier=None):
    """Filter rows; ``grammar`` and ``problem`` match as substrings / prefixes."""
    out = []
    for r in rows:
        if status and r.status != status:
            continue
        if grammar and grammar not in r.grammar:
            continue
        if problem and not r.problem.startswith(problem):
            continue
        if max_budget is not None and (r.budget is None or r.budget > max_budget):
            continue
        if qualifier and r.qualifier != qualifier:
            continue
        out.append(r)
    return out


def summary(rows):
    """Counts per (problem prefix, grammar, status, qualifier)."""
    c = Counter((r.problem[:12], r.grammar, r.status, r.qualifier) for r in rows)
    return [dict(problem=p, grammar=g, status=s, qualifier=q, count=n) for (p, g, s, q), n in sorted(c.items())]


def closed(rows, problem, grammar, budget, cut=None):
    """The UNSAT row (exact or scoped to ``cut``) that closes this question, else ``None``.

    Assumes "at most ``budget``" semantics: UNSAT at budget b closes budgets <= b.
    A SAT row for the same question at a budget <= ``budget`` means it is open
    (solved), and is returned with status SAT.
    """
    best = None
    for r in rows:
        if r.problem != problem or r.grammar != grammar or r.budget is None:
            continue
        if r.qualifier == "sampled":
            continue
        if r.qualifier == "scoped" and (cut is None or r.cut != cut):
            continue
        if r.status == "SAT" and r.budget <= budget:
            return r
        if r.status == "UNSAT" and r.budget >= budget:
            best = r
    return best
