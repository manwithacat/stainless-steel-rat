# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Thin aliases for research helpers promoted into the Rat in 0.5.

Research drivers import these helpers by their old module names. Each module
here re-exports only the general mechanism under the old names, so a research
module can be reduced to ``from ssr.legacy.<name> import *`` (or its import
line pointed here) without changing call sites. Site constants (wire numbers,
record ids, block names) were never promoted and stay with their callers.

``ALIASES`` maps ``old_module.name`` to the promoted ``ssr`` location.
"""

ALIASES = {
    "finite_coupled_fibers.pivot_basis": "ssr.core.gf2.pivot_basis",
    "finite_coupled_fibers.remainder": "ssr.core.gf2.remainder",
    "v10_exchange_place.span_key": "ssr.core.gf2.span_key",
    "v10_exchange_place.row_basis": "ssr.core.gf2.coordinate_basis",
    "v10_exchange_place.decode": "ssr.core.gf2.decode_coordinates",
    "v10_retiring_wire_bind.columns": "ssr.core.finite.wire_columns",
    "v10_candidate_gate.decode": "ssr.legacy.v10_candidate_gate.decode (ssr.components.view.parse per line)",
    "complete_peak_cover.collect": "ssr.crosscut.peak_cover.collect",
    "complete_peak_cover.scan": "ssr.crosscut.peak_cover.scan",
    "complete_peak_cover.minimum_cover": "ssr.crosscut.interval_cover.minimum_interval_cover",
    "complete_peak_cover.nearest_lifetimes": "ssr.crosscut.peak_cover.nearest_lifetimes",
    "complete_peak_cover.MAX_GAPS": "ssr.crosscut.peak_cover.MAX_GAPS",
    "phase_history_witness.payment_lines": "ssr.core.history.payment_lines",
    "phase_history_witness.edited_tape": "ssr.core.history.edited_tape",
    "phase_history_witness.replay": "ssr.core.history.replay",
    "phase_history_witness.changed": "ssr.core.history.changed",
    "phase_history_witness.reduce_draws": "ssr.core.history.reduce_draws",
    "phase_history_witness.B": "ssr.qhdl.bitsim",
    "phase_history_witness.rule": "ssr.crosscut.rule",
    "retimed_restore.proof_panel": "ssr.core.panel.proof_panel",
    "retimed_restore.packed": "ssr.core.panel.packed",
    "retimed_restore.remainder": "ssr.core.gf2.tracked_remainder",
    "retimed_restore.fit": "ssr.core.panel.affine_product_fit",
    "finite_care_table/finite rows": "ssr.core.finite.packed_columns, first_history_failure",
    "genpeb3.canon": "ssr.schedule.span_pebble.canon",
    "genpeb3.elems": "ssr.schedule.span_pebble.elems",
    "genpeb3.hyperplanes": "ssr.schedule.span_pebble.hyperplanes",
    "genpeb3.plan": "ssr.schedule.span_pebble.plan",
    "quadgen.QuadRule": "ssr.schedule.quadratic_rule.QuadraticPhaseRule (takes unpacked (wires, rows) state; "
                        "the caller trims rows to the task domain)",
}

NOT_PROMOTED = {
    "v10_first_joint.FIRST": "a B1 site label; no general mechanism",
    "v10_first_joint.project / phase_shell / phase_reuse": "B1 signed-table specific",
    "v10_retiring_wire_bind.lower / verify / candidates": "fixed V10 wires and records",
    "v10_exchange_place.lower / terminal": "36Q exchange-frame specific",
    "v10_candidate_gate.gate": "V10 first-block admission with fixed incoming/outgoing records",
    "complete_peak_cover.information": "depends on research-only joint_restore_information",
    "span_rows.solve_row": "needs the R row-object interface; schedule for a later release",
}
