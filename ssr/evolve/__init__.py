# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Generator-level search ("evolve" mode): genomes, an evaluator ladder and a proposer queue.

The rest of the Rat mutates finished circuits and accepts by exact checks. This
mode moves the mutation space up a level, to the parameters and source of a
generator, and keeps the same bookkeeping: every genome is content-addressed and
permanent, every evaluation leaves a receipt with its evidence tier, and the
records are ``ssr-decision/1`` rows.

Modules
    :mod:`.genome`      content-addressed genomes, lineage and the parameter schema
    :mod:`.operators`   parameter jitter, categorical swap and crossover
    :mod:`.patch`       structural validation and application of unified-diff patches
    :mod:`.plugin`      task plugins loaded by path (the Rat ships none)
    :mod:`.ladder`      the evaluator ladder protocol and stage receipts
    :mod:`.population`  islands by feature descriptor, Pareto fronts, parent selection
    :mod:`.scheduler`   in-process and job-spec scheduler adapters
    :mod:`.queue`       proposal requests and answer validation
    :mod:`.records`     ``ssr-decision/1`` rows
    :mod:`.store`       the Rat store holding genomes
    :mod:`.run`         a run directory and its commands
    :mod:`.cli`         ``ssr-rat evolve ...``

The harness never calls a model, never submits, publishes or pushes, and holds
no task data. A task plugin supplies the schema, seeds, features and stages.
"""
from .genome import Genome, Lineage
from .plugin import Stage

__all__ = ["Genome", "Lineage", "Stage"]
