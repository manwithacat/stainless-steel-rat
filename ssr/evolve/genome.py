# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Content-addressed genomes and their parameter schema (``ssr-evolve-genome/1``).

A genome is the unit of generator-level search: a parameter dictionary plus,
optionally, a patch to a generator source tree. Its address is the SHA-256 of
its canonical JSON content (``schema``, ``params``, ``patch``). Lineage (parents,
operator, proposer, rationale) is *not* part of the address: two routes to the
same content are the same candidate, so evaluations are cached once per
address. Every birth is kept as a separate lineage event.

A task plugin declares a parameter schema, one entry per parameter:

``{"type": "int", "min": 1, "max": 64, "step": 1, "scale": "linear"|"log", "mutate": "jitter"|"redraw"}``
``{"type": "float", "min": 0.0, "max": 1.0, "sigma": 0.1, "scale": "linear"|"log"}``
``{"type": "choice", "choices": ["a", "b"]}``
``{"type": "bool"}``

Every genome must set every declared parameter and nothing else.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from typing import Any

from ssr.core.store import _canonical

SCHEMA_ID = "ssr-evolve-genome/1"
PARAM_TYPES = ("int", "float", "choice", "bool")
_JSON_SCALARS = (str, int, float, bool, type(None))


def canonical(value: Any) -> bytes:
    """Deterministic JSON bytes (sorted keys, no NaN or infinity); the store's encoding."""
    return _canonical(value)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Genome:
    """Parameters plus an optional source patch; addressed by content."""

    params: dict
    patch: dict | None = None

    def content(self) -> dict:
        return {"schema": SCHEMA_ID, "params": self.params, "patch": self.patch}

    def to_bytes(self) -> bytes:
        return canonical(self.content())

    @property
    def sha256(self) -> str:
        return sha256_bytes(self.to_bytes())

    def view(self) -> dict:
        """The plain dictionary handed to plugin stages."""
        return {"sha256": self.sha256, "params": json.loads(canonical(self.params)), "patch": self.patch}

    @classmethod
    def from_bytes(cls, data: bytes) -> "Genome":
        value = json.loads(data.decode("utf-8"))
        if not isinstance(value, dict) or value.get("schema") != SCHEMA_ID:
            raise ValueError(f"not an {SCHEMA_ID} record")
        if set(value) != {"schema", "params", "patch"} or not isinstance(value["params"], dict):
            raise ValueError("genome record must hold exactly schema, params and patch")
        genome = cls(params=value["params"], patch=value["patch"])
        if genome.to_bytes() != data:
            raise ValueError("genome bytes are not canonical")
        return genome


@dataclass
class Lineage:
    """How one genome was born. Stored as an event, never inside the address."""

    operator: str
    parents: list = field(default_factory=list)
    proposer: str | None = None
    rationale: str | None = None
    round: int = 0
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"operator": self.operator, "parents": list(self.parents), "proposer": self.proposer,
                "rationale": self.rationale, "round": int(self.round), "detail": dict(self.detail)}


def validate_schema(schema: Any) -> dict:
    """Check a plugin's parameter schema; return a normalised copy."""
    if not isinstance(schema, dict) or not schema:
        raise ValueError("parameter schema must be a non-empty dictionary")
    out = {}
    for name, spec in schema.items():
        if not isinstance(name, str) or not name:
            raise ValueError("parameter names must be non-empty strings")
        if not isinstance(spec, dict) or spec.get("type") not in PARAM_TYPES:
            raise ValueError(f"{name}: type must be one of {PARAM_TYPES}")
        spec = dict(spec)
        kind = spec["type"]
        if kind in ("int", "float"):
            lo, hi = spec.get("min"), spec.get("max")
            number = int if kind == "int" else (int, float)
            if not isinstance(lo, number) or not isinstance(hi, number) or isinstance(lo, bool) or isinstance(hi, bool):
                raise ValueError(f"{name}: numeric parameters need numeric min and max")
            if not lo < hi:
                raise ValueError(f"{name}: min must be below max")
            scale = spec.setdefault("scale", "linear")
            if scale not in ("linear", "log"):
                raise ValueError(f"{name}: scale must be linear or log")
            if scale == "log" and not lo > 0:
                raise ValueError(f"{name}: a log scale needs min > 0")
            if kind == "int":
                step = spec.setdefault("step", 1)
                if not isinstance(step, int) or isinstance(step, bool) or step < 1:
                    raise ValueError(f"{name}: step must be a positive integer")
                if spec.setdefault("mutate", "jitter") not in ("jitter", "redraw"):
                    raise ValueError(f"{name}: mutate must be jitter or redraw")
            else:
                sigma = spec.setdefault("sigma", 0.1)
                if not isinstance(sigma, (int, float)) or isinstance(sigma, bool) or not sigma > 0:
                    raise ValueError(f"{name}: sigma must be positive")
        elif kind == "choice":
            choices = spec.get("choices")
            if not isinstance(choices, list) or len(choices) < 1:
                raise ValueError(f"{name}: choice parameters need a non-empty choices list")
            if any(not isinstance(c, _JSON_SCALARS) for c in choices) or len(set(map(repr, choices))) != len(choices):
                raise ValueError(f"{name}: choices must be distinct JSON scalars")
        out[name] = spec
    canonical(out)
    return out


def check_params(schema: dict, params: Any) -> list[str]:
    """Every problem with ``params`` against ``schema``; an empty list means valid."""
    if not isinstance(params, dict):
        return ["params must be a dictionary"]
    errors = []
    missing = sorted(set(schema) - set(params))
    extra = sorted(set(params) - set(schema))
    if missing:
        errors.append(f"missing parameters: {missing}")
    if extra:
        errors.append(f"undeclared parameters: {extra}")
    for name in sorted(set(schema) & set(params)):
        spec, value = schema[name], params[name]
        kind = spec["type"]
        if kind == "int":
            if not isinstance(value, int) or isinstance(value, bool):
                errors.append(f"{name}: expected an integer")
            elif not spec["min"] <= value <= spec["max"]:
                errors.append(f"{name}: {value} outside [{spec['min']}, {spec['max']}]")
        elif kind == "float":
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                errors.append(f"{name}: expected a finite number")
            elif not spec["min"] <= value <= spec["max"]:
                errors.append(f"{name}: {value} outside [{spec['min']}, {spec['max']}]")
        elif kind == "bool":
            if not isinstance(value, bool):
                errors.append(f"{name}: expected true or false")
        elif kind == "choice":
            if not any(type(value) is type(c) and value == c for c in spec["choices"]):
                errors.append(f"{name}: {value!r} is not one of {spec['choices']}")
    return errors
