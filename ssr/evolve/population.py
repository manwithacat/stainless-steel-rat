# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Population view: members, islands keyed by a feature descriptor, Pareto fronts and parent selection.

The population is rebuilt from the run journal on every command (nothing is
kept in a mutable state file). For each stage there is a separate Pareto front
over the members that passed it, using that stage's two objectives, so a
projection and a measurement are never ranked against each other. Members
with identical objective vectors at a stage form one front point (the
earliest represents it; the others are its ties).

Islands (MAP-Elites style) group members by ``plugin.features(params)``. An
island's elite is the member with the deepest passed stage, ties broken by the
primary objective at that stage. Parent selection draws half the time from the
front of the deepest stage that has members, and half the time from a
uniformly chosen island (its elite, or now and then another passing member),
so small islands are sampled as often as large ones.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json


@dataclass
class Member:
    sha: str
    params: dict
    patch: object
    order: int
    features: dict
    lineage: list = field(default_factory=list)
    receipts: dict = field(default_factory=dict)   # stage name -> latest receipt

    @property
    def island(self) -> str:
        return island_key(self.features)

    def deepest_pass(self, stage_names) -> int:
        deepest = -1
        for i, name in enumerate(stage_names):
            if self.receipts.get(name, {}).get("status") == "pass":
                deepest = i
            else:
                break
        return deepest


def island_key(features: dict) -> str:
    return json.dumps(features, sort_keys=True, separators=(",", ":"))


def _oriented(value: float, sense: str) -> float:
    return value if sense == "min" else -value


def dominates(a: dict, b: dict, objectives) -> bool:
    """``a`` is no worse on both objectives and strictly better on one."""
    better = False
    for name, sense in objectives:
        x, y = _oriented(a[name], sense), _oriented(b[name], sense)
        if x > y:
            return False
        if x < y:
            better = True
    return better


def _vector(member, stage, objectives):
    values = member.receipts[stage]["objectives"]
    return tuple(values[name] for name, _ in objectives)


def front_ties(members, stage: str, objectives) -> dict:
    """``{representative sha: [tied shas]}`` for the front of ``stage``.

    Distinct genomes can share an objective vector when the stage cannot see
    the parameters they differ in (a cheap projection that ignores fit
    controls, say). At that stage's evidence they are one point: the earliest
    member represents it and the rest are its ties.
    """
    passed = [m for m in members if m.receipts.get(stage, {}).get("status") == "pass"]
    groups: dict = {}
    for m in sorted(passed, key=lambda m: m.order):
        groups.setdefault(_vector(m, stage, objectives), []).append(m)
    reps = {vec: group[0] for vec, group in groups.items()}
    out = {}
    for vec, rep in reps.items():
        mine = rep.receipts[stage]["objectives"]
        if not any(dominates(o.receipts[stage]["objectives"], mine, objectives) for v, o in reps.items() if v != vec):
            out[rep.sha] = [m.sha for m in groups[vec][1:]]
    return out


def pareto_front(members, stage: str, objectives) -> list:
    """Non-dominated points among members that passed ``stage``, one representative per objective vector
    (see :func:`front_ties`), sorted by the first objective."""
    keep = front_ties(members, stage, objectives)
    front = [m for m in members if m.sha in keep]
    first, sense = objectives[0]
    front.sort(key=lambda m: (_oriented(m.receipts[stage]["objectives"][first], sense), m.order))
    return front


def rank_key(member: Member, stage_names, primary: str, sense: str):
    deepest = member.deepest_pass(stage_names)
    if deepest < 0:
        return (1, 0, 0.0, member.order)
    value = member.receipts[stage_names[deepest]]["objectives"].get(primary)
    value = float("inf") if value is None else _oriented(value, sense)
    return (0, -deepest, value, member.order)


def islands(members, stage_names, primary: str, sense: str) -> dict:
    """``{island key: {"features", "members", "elite"}}``; the elite is ``None`` if nothing passed."""
    out: dict = {}
    for m in members:
        entry = out.setdefault(m.island, {"features": m.features, "members": [], "elite": None})
        entry["members"].append(m)
    for entry in out.values():
        passing = [m for m in entry["members"] if m.deepest_pass(stage_names) >= 0]
        if passing:
            entry["elite"] = min(passing, key=lambda m: rank_key(m, stage_names, primary, sense))
    return out


def deepest_front(members, stage_names, objectives):
    """(stage name, front) for the deepest stage with at least one passing member, else (None, [])."""
    for name in reversed(stage_names):
        front = pareto_front(members, name, objectives)
        if front:
            return name, front
    return None, []


def select_parents(members, stage_names, objectives, primary, rng, count=2) -> list:
    """Choose ``count`` parents (not necessarily distinct) from the front and the islands."""
    members = list(members)
    if not members:
        raise ValueError("the population is empty")
    sense = dict(objectives)[primary]
    _, front = deepest_front(members, stage_names, objectives)
    groups = islands(members, stage_names, primary, sense)
    elites = [g for _, g in sorted(groups.items()) if g["elite"] is not None]
    chosen = []
    for _ in range(count):
        if not front and not elites:
            chosen.append(rng.choice(members))
        elif front and (not elites or rng.random() < 0.5):
            chosen.append(rng.choice(front))
        else:
            group = rng.choice(elites)
            passing = [m for m in group["members"] if m.deepest_pass(stage_names) >= 0]
            chosen.append(group["elite"] if rng.random() < 0.75 or len(passing) < 2 else rng.choice(passing))
    return chosen
