"""Legacy alias: research ``v10_candidate_gate.decode`` (operation text -> parsed records with indices)."""
from ssr.components import view


def decode(lines):
    return [view.parse(line) | {"op": i} for i, line in enumerate(lines)]
