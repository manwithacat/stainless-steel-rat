# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Parameter mutation operators: numeric jitter, categorical swap and uniform crossover.

All operators are deterministic functions of their inputs and a seeded
``random.Random``; the run derives that generator from its seed, the command and
the round, so a replayed step proposes the same children. Operators only move
parameters inside the declared schema. Task constraints that cross parameters
(for example ``C <= B``) are the plugin's ``validate`` and ``repair`` hooks.
"""
from __future__ import annotations

import hashlib
import math
import random

OPERATORS = ("jitter", "categorical", "crossover")
DEFAULT_WEIGHTS = {"jitter": 0.6, "categorical": 0.25, "crossover": 0.15}


def rng_for(*parts) -> random.Random:
    """A generator seeded from the SHA-256 of the parts (stable across Python versions)."""
    text = "|".join(str(p) for p in parts)
    return random.Random(int(hashlib.sha256(text.encode("utf-8")).hexdigest(), 16))


def _numeric(schema):
    return [k for k in sorted(schema) if schema[k]["type"] in ("int", "float")]


def _discrete(schema):
    return [k for k in sorted(schema)
            if schema[k]["type"] == "bool" or (schema[k]["type"] == "choice" and len(schema[k]["choices"]) > 1)]


def _jitter_value(spec, value, rng):
    lo, hi = spec["min"], spec["max"]
    if spec["type"] == "int":
        if spec.get("mutate") == "redraw":
            span = (hi - lo) // spec["step"]
            return min(hi, lo + spec["step"] * rng.randint(0, span))
        if spec.get("scale") == "log":
            moved = int(round(value * math.exp(rng.gauss(0.0, 0.25))))
            if moved == value:
                moved = value + rng.choice((-1, 1)) * spec["step"]
        else:
            size = spec["step"] * rng.choice((1, 1, 1, 2, 3))
            moved = value + rng.choice((-1, 1)) * size
        return max(lo, min(hi, moved))
    sigma = float(spec.get("sigma", 0.1))
    if spec.get("scale") == "log":
        moved = value * math.exp(rng.gauss(0.0, sigma))
    else:
        moved = value + rng.gauss(0.0, sigma * (hi - lo))
    return float(max(lo, min(hi, moved)))


def jitter(params, schema, rng, keys=None):
    """Move one or two numeric parameters; returns (child, detail)."""
    names = _numeric(schema)
    if not names:
        raise ValueError("no numeric parameters to jitter")
    count = 1 if len(names) == 1 or rng.random() < 0.7 else 2
    chosen = sorted(rng.sample(names, count)) if keys is None else list(keys)
    child = dict(params)
    for name in chosen:
        child[name] = _jitter_value(schema[name], params[name], rng)
    return child, {"keys": chosen}


def categorical(params, schema, rng):
    """Swap one choice or boolean parameter to a different value; returns (child, detail)."""
    names = _discrete(schema)
    if not names:
        raise ValueError("no categorical parameters to swap")
    name = rng.choice(names)
    spec = schema[name]
    child = dict(params)
    if spec["type"] == "bool":
        child[name] = not params[name]
    else:
        options = [c for c in spec["choices"] if not (type(c) is type(params[name]) and c == params[name])]
        child[name] = rng.choice(options)
    return child, {"keys": [name]}


def crossover(first, second, schema, rng):
    """Uniform crossover: each parameter from either parent; returns (child, detail)."""
    child, taken = {}, []
    for name in sorted(schema):
        if rng.random() < 0.5:
            child[name] = second[name]
            taken.append(name)
        else:
            child[name] = first[name]
    return child, {"from_second": taken}


def mutate(parents, schema, rng, weights=None, mutable=None):
    """Apply one operator chosen by weight. ``parents`` holds one or two params dicts.

    ``mutable`` (a list of parameter names, or ``None`` for all) limits which
    parameters any operator may change; the rest are copied from the first
    parent. Returns ``(child, operator, detail)``. Crossover needs two parents
    that differ on a mutable parameter and falls back otherwise; an operator
    with no eligible parameter falls back to the other unary operator.
    """
    weights = dict(DEFAULT_WEIGHTS if weights is None else weights)
    if mutable is not None:
        unknown = sorted(set(mutable) - set(schema))
        if unknown or not mutable:
            raise ValueError(f"mutable parameters must be a non-empty subset of the schema: {unknown}")
        schema = {k: schema[k] for k in mutable}
    if len(parents) < 2 or all(parents[0][k] == parents[1][k] for k in schema):
        weights.pop("crossover", None)
    if not _discrete(schema):
        weights.pop("categorical", None)
    if not _numeric(schema):
        weights.pop("jitter", None)
    if not weights:
        raise ValueError("no operator applies to this schema and parent set")
    names = sorted(weights)
    operator = rng.choices(names, [weights[n] for n in names])[0]
    if operator == "crossover":
        child, detail = crossover(parents[0], parents[1], schema, rng)
    elif operator == "categorical":
        child, detail = categorical(parents[0], schema, rng)
    else:
        child, detail = jitter(parents[0], schema, rng)
    return {**parents[0], **child}, operator, detail
