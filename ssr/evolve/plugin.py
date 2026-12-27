# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Task plugins: the task-specific half of a generator-level search, loaded from a file path.

The Rat ships no task plugin. A plugin is a Python module the caller owns and
names with ``--task-plugin PATH``; the run binds its SHA-256 into the run
context, so a changed plugin needs a new run. The module provides:

Required
    ``NAME``          short task name (string)
    ``SCHEMA``        parameter schema (see :mod:`ssr.evolve.genome`)
    ``STAGES``        ordered evaluator ladder: each item a mapping (or object) with
                      ``name``, ``tier`` (evidence words), ``cost_seconds`` (declared
                      cost) and ``run(genome, ctx) -> dict``
    ``OBJECTIVES``    exactly two ``(name, "min" | "max")`` pairs, for the Pareto front
    ``seeds()``       initial parameter dictionaries
    ``features(params)``  feature descriptor (a dict of JSON scalars) naming the island

Optional
    ``VERSION``, ``PRIMARY`` (objective used for island elites; default the first),
    ``DEFAULT_MAX_STAGE``, ``PATCH_PREFIXES`` (paths a patch may touch),
    ``validate(params) -> list[str]``, ``repair(params) -> params``,
    ``check_patch(patch) -> list[str]``, ``describe() -> str`` (task text for proposal requests).

A stage returns ``{"passed": bool, "objectives": {...}, "metrics": {...}, "reason": str}``.
Raising ``NotImplementedError`` marks the stage as not implemented (a stub), not
as a failure of the candidate. Any other exception is recorded as an error.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import importlib.util
from pathlib import Path
import sys
from typing import Any, Callable

from .genome import validate_schema

SENSES = ("min", "max")


@dataclass(frozen=True)
class Stage:
    name: str
    tier: str
    cost_seconds: float
    run: Callable
    description: str = ""

    def declared(self) -> dict:
        return {"name": self.name, "tier": self.tier, "cost_seconds": float(self.cost_seconds),
                "description": self.description}


def _field(item, key, default=None):
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def _stage(item) -> Stage:
    name, tier, cost, run = (_field(item, k) for k in ("name", "tier", "cost_seconds", "run"))
    if not isinstance(name, str) or not name or "/" in name or "\x00" in name:
        raise ValueError("each stage needs a plain non-empty name")
    if not isinstance(tier, str) or not tier.strip():
        raise ValueError(f"stage {name}: tier must name the evidence words")
    if not isinstance(cost, (int, float)) or isinstance(cost, bool) or not cost >= 0:
        raise ValueError(f"stage {name}: cost_seconds must be a non-negative number")
    if not callable(run):
        raise ValueError(f"stage {name}: run must be callable")
    return Stage(name, tier, float(cost), run, str(_field(item, "description", "") or ""))


class Plugin:
    """A validated task plugin module."""

    def __init__(self, module, path: Path, sha256: str):
        self.module, self.path, self.sha256 = module, path, sha256
        self.name = getattr(module, "NAME", None)
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("plugin NAME must be a non-empty string")
        self.version = str(getattr(module, "VERSION", "0"))
        self.schema = validate_schema(getattr(module, "SCHEMA", None))
        stages = getattr(module, "STAGES", None)
        if not isinstance(stages, (list, tuple)) or not stages:
            raise ValueError("plugin STAGES must be a non-empty list")
        self.stages = [_stage(s) for s in stages]
        if len({s.name for s in self.stages}) != len(self.stages):
            raise ValueError("stage names must be distinct")
        objectives = getattr(module, "OBJECTIVES", None)
        if (not isinstance(objectives, (list, tuple)) or len(objectives) != 2
                or any(len(o) != 2 or not isinstance(o[0], str) or o[1] not in SENSES for o in objectives)
                or objectives[0][0] == objectives[1][0]):
            raise ValueError('plugin OBJECTIVES must be two distinct (name, "min"|"max") pairs')
        self.objectives = [(str(n), str(s)) for n, s in objectives]
        self.primary = getattr(module, "PRIMARY", self.objectives[0][0])
        if self.primary not in dict(self.objectives):
            raise ValueError("PRIMARY must name one of the objectives")
        for hook in ("seeds", "features"):
            if not callable(getattr(module, hook, None)):
                raise ValueError(f"plugin must define {hook}()")
        default = getattr(module, "DEFAULT_MAX_STAGE", self.stages[-1].name)
        self.default_max_stage = self.stage_index(default)
        prefixes = getattr(module, "PATCH_PREFIXES", None)
        if prefixes is not None and (not isinstance(prefixes, (list, tuple))
                                     or not all(isinstance(p, str) and p for p in prefixes)):
            raise ValueError("PATCH_PREFIXES must be a list of path prefixes")
        self.patch_prefixes = list(prefixes) if prefixes is not None else None

    def stage_index(self, name: str) -> int:
        for i, stage in enumerate(self.stages):
            if stage.name == name:
                return i
        raise ValueError(f"unknown stage {name!r}; stages are {[s.name for s in self.stages]}")

    def seeds(self) -> list:
        seeds = list(self.module.seeds())
        if not seeds:
            raise ValueError("plugin seeds() returned nothing")
        return seeds

    def features(self, params: dict) -> dict:
        value = self.module.features(params)
        if not isinstance(value, dict) or not value or not all(
                isinstance(k, str) and isinstance(v, (str, int, float, bool, type(None))) for k, v in value.items()):
            raise ValueError("features(params) must return a non-empty dict of JSON scalars")
        return value

    def validate(self, params: dict) -> list:
        hook = getattr(self.module, "validate", None)
        return list(hook(params)) if callable(hook) else []

    def repair(self, params: dict) -> dict:
        hook = getattr(self.module, "repair", None)
        return hook(dict(params)) if callable(hook) else params

    def check_patch(self, patch: Any) -> list:
        hook = getattr(self.module, "check_patch", None)
        return list(hook(patch)) if callable(hook) else []

    def describe(self) -> str:
        hook = getattr(self.module, "describe", None)
        return str(hook()) if callable(hook) else ""

    def declared(self) -> dict:
        return {"name": self.name, "version": self.version, "path": str(self.path), "sha256": self.sha256,
                "schema": self.schema, "stages": [s.declared() for s in self.stages],
                "objectives": [list(o) for o in self.objectives], "primary": self.primary,
                "patch_prefixes": self.patch_prefixes}


def file_sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(path, expected_sha256: str | None = None) -> Plugin:
    """Import a plugin module from ``path``; refuse it if its bytes differ from ``expected_sha256``."""
    path = Path(path).resolve()
    if not path.is_file() or path.suffix != ".py":
        raise ValueError(f"task plugin must be an existing .py file: {path}")
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError("task plugin changed since this run was initialised; start a new run")
    name = f"ssr_evolve_plugin_{digest[:16]}"
    if name in sys.modules:
        return Plugin(sys.modules[name], path, digest)
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ValueError(f"cannot import task plugin: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        return Plugin(module, path, digest)
    except BaseException:
        sys.modules.pop(name, None)
        raise
