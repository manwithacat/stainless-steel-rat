# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""A generic toy task plugin for the evolve tests: minimise a quadratic bowl.

loss(x, y) = (x - 3)^2 + (y + 1)^2, with an integer ``n`` traded against it on
the second objective and a categorical ``mode`` naming the island. Three
stages: a cheap bounds screen, an exact evaluation and a stub.
"""

NAME = "toy-bowl"
VERSION = "1"
SCHEMA = {
    "x": {"type": "float", "min": -10.0, "max": 10.0, "sigma": 0.08},
    "y": {"type": "float", "min": -10.0, "max": 10.0, "sigma": 0.08},
    "n": {"type": "int", "min": 1, "max": 20},
    "mode": {"type": "choice", "choices": ["a", "b", "c"]},
}
OBJECTIVES = [("loss", "min"), ("n", "max")]
PATCH_PREFIXES = ["src/"]


def loss(p):
    return (p["x"] - 3.0) ** 2 + (p["y"] + 1.0) ** 2


def screen(genome, ctx):
    p = genome["params"]
    ok = abs(p["x"]) <= 8.0
    return {"passed": ok, "objectives": {"loss": loss(p) + 1.0, "n": p["n"]},
            "metrics": {"x": p["x"]}, "reason": "inside |x| <= 8" if ok else "outside |x| <= 8"}


def exact(genome, ctx):
    p = genome["params"]
    assert "screen" in ctx.prior and ctx.prior["screen"]["status"] == "pass"
    value = loss(p) + 0.05 * p["n"]
    return {"passed": value < 60.0, "objectives": {"loss": value, "n": p["n"]}, "metrics": {"loss": value},
            "reason": "below 60" if value < 60.0 else "at or above 60"}


def stub(genome, ctx):
    raise NotImplementedError("the toy plugin has no third stage")


STAGES = [
    {"name": "screen", "tier": "static model / projection", "cost_seconds": 0.001, "run": screen},
    {"name": "exact", "tier": "local prescreen", "cost_seconds": 0.01, "run": exact},
    {"name": "stub", "tier": "local official verifier", "cost_seconds": 60.0, "run": stub},
]
DEFAULT_MAX_STAGE = "exact"


def seeds():
    return [{"x": 0.0, "y": 0.0, "n": 4, "mode": "a"},
            {"x": 9.0, "y": 2.0, "n": 10, "mode": "b"},
            {"x": -5.0, "y": 5.0, "n": 16, "mode": "c"}]


def features(params):
    return {"mode": params["mode"], "n_band": params["n"] // 8}


def validate(params):
    return ["n must not be 13"] if params["n"] == 13 else []


def repair(params):
    params["x"] = round(params["x"], 6)
    params["y"] = round(params["y"], 6)
    return params


def check_patch(patch):
    return ["patch mentions a forbidden word"] if "forbidden" in patch["text"] else []


def describe():
    return "Toy bowl: minimise (x-3)^2 + (y+1)^2; n trades against loss on the second objective."
