"""Care-row, signed-coefficient and chronology tests for the SAT backend."""

import json
import pytest

from ssr.components.signed_synthesis import (
    Equations, Event, event_choices, frame_kernel, refine_schedule, solve_schedule, verify_schedule,
)

pytest.importorskip("pycryptosat")


def test_pinned_frames_reject_wrong_signed_contract():
    inputs = [[row >> i & 1 for i in range(3)] for row in range(8)]
    outputs = [[a, b, 0] for a, b, _ in inputs]
    identity = [2, 4, 8]
    event = Event("hmr", (2,), 11)
    correct = solve_schedule(inputs, outputs, [event], [], {11: 240}, 0, 2,
                             frames=[identity, identity])
    wrong = solve_schedule(inputs, outputs, [event], [], {11: 240 ^ 128}, 0, 2,
                           frames=[identity, identity])
    assert correct["status"] == "sat"
    assert wrong["status"] == "unsat"


def test_compact_unordered_synthesis_pays_a_cubic_without_changing_data():
    inputs = [[row >> i & 1 for i in range(3)] for row in range(8)]
    events = [Event("none", ())]
    desired = {11: 1 << 7}
    kwargs = dict(unordered=True, rank_one=True, order_controls=True)
    wrong = solve_schedule(inputs, inputs, events, [11], desired, 0, 3,
                           conditional_ccz=False, **kwargs)
    assert wrong["status"] == "unsat"
    model = solve_schedule(inputs, inputs, events, [11], desired, 0, 3,
                           conditional_ccz=True, **kwargs)
    assert model["status"] == "sat"
    assert [event["kind"] for event in model["events"]] == ["ccz"]
    left, right, _, _ = model["actions"][0]
    assert left <= right <= model["cube_controls"][0][0]
    assert not verify_schedule(inputs, inputs, events, desired, model)["rows"]
    assert verify_schedule(inputs, inputs, events, {11: 0}, model)["phase"][11] == 1 << 7


def test_single_spare_slot_may_be_a_conditional_ccz_but_not_a_toffoli():
    equations = Equations()
    stages = event_choices(equations, slots=3, incoming=[5], desired={5: 0, 9: 0}, budget=1)
    gates = [ccx for ccx, _, _, _ in stages]
    assert equations.solver.solve(assumptions=gates[:2])[0] is False
    paid_slot = stages[1][2][5]
    assert equations.solver.solve(assumptions=[gates[0], paid_slot])[0] is True


def test_free_event_order_uses_exactly_one_product_for_output():
    inputs = [[0, row >> 1, row & 1, 0] for row in range(4)]
    outputs = [[0, a, b, a & b] for _, a, b, _ in inputs]
    # Two free slots. The labels on these placeholder events do not fix chronology.
    events = [Event("hmr", (0,), 11), Event("ccx", (1, 2, 3))]
    lower = solve_schedule(inputs, outputs, events, [], {11: 0}, 0, 3, unordered=True)
    upper = solve_schedule(inputs, outputs, events, [], {11: 0}, 1, 3, unordered=True)
    assert lower["status"] == "unsat"
    assert upper["status"] == "sat"
    assert len(upper["enabled"]) == 1
    assert [event["kind"] for event in upper["events"]].count("hmr") == 1


def test_pinned_affine_maps_must_be_invertible():
    with pytest.raises(ValueError, match="singular"):
        solve_schedule([[0, 0, 0]], [[0, 0, 0]], [], [], {}, 0, 2, frames=[[2, 2, 8]])


@pytest.mark.parametrize("incremental", [False, True])
def test_refinement_carries_a_failed_held_out_data_row_back_to_sat(incremental):
    inputs = [[0, 0, 0], [0, 0, 1]]
    outputs = [[0, 0, 0], [0, 1, 0]]
    report = refine_schedule(inputs, outputs, [], [], {}, 0, 3,
                             initial_rows=[0], frames=[[2, 4, 8]], incremental=incremental)
    assert report["status"] == "unsat"
    assert report["refinement"][0]["failed_rows"] == [1]
    assert report["refinement"][1]["row_indices"] == [0, 1]
    if incremental:
        assert [entry["reused_solver"] for entry in report["refinement"]] == [False, True]
        assert [entry["new_rows"] for entry in report["refinement"]] == [1, 1]


def test_incremental_refinement_rebuilds_when_phase_is_switched_on():
    rows = [[0, 0, 0], [1, 0, 0]]
    desired = {11: 2}
    model = refine_schedule(rows, rows, [], [11], desired, 0, 3, frames=[[2, 4, 8]],
                            initial_rows=[0], data_first=True, incremental=True)
    assert model["status"] == "sat"
    assert model["full_rows_verified"] == 2
    assert [entry["phase_constrained"] for entry in model["refinement"]] == [False, True]
    assert [entry["reused_solver"] for entry in model["refinement"]] == [False, False]
    assert not verify_schedule(rows, rows, [], desired, model)["rows"]


@pytest.mark.parametrize("unordered", [False, True])
@pytest.mark.parametrize("phase_witnesses", [False, True])
def test_multiple_draws_add_merge_witnesses_for_new_pairs(unordered, phase_witnesses):
    inputs = [[0, 0, 0], [1, 0, 0], [0, 1, 1], [1, 1, 1]]
    outputs = [[0, 0, row[-1]] for row in inputs]
    events = [Event("hmr", (0,), 11), Event("hmr", (1,), 12)]
    desired = {11: 10, 12: 12}
    options = dict(merge_constraints=True, phase_merge_witnesses=phase_witnesses,
                   conditional_ccz=False, unordered=unordered)
    if unordered:
        options["rank_one"] = True
    else:
        options["frames"] = [[2, 4, 8]] * 3
    session = {}
    first = solve_schedule(inputs, outputs, events, [], desired, 0, 3,
                           care=[0, 1, 2], _session=session, **options)
    final = solve_schedule(inputs, outputs, events, [], desired, 0, 3,
                           care=[0, 1, 2, 3], _session=session, **options)
    assert first["status"] == final["status"] == "sat"
    assert first["required_merge_pairs"] == 1
    assert final["required_merge_pairs"] == 2
    assert final["reused_solver"] and final["new_rows"] == 1
    assert not verify_schedule(inputs, outputs, events, desired, final)["rows"]


def test_private_export_changes_raw_phase_and_full_replay():
    inputs = [[0, 0, 0], [0, 0, 1]]
    outputs = [[0, 0, 0], [0, 0, 0]]
    events = [Event("hmr", (0,), 11), Event("hmr", (2,), 12)]
    desired = {11: 2, 12: 0}
    frames = [[2, 4, 8]] * 3
    negative = solve_schedule(inputs, outputs, events, [], desired, 0, 3, frames=frames)
    positive = refine_schedule(inputs, outputs, events, [], desired, 0, 3, frames=frames,
                               initial_rows=[0], exportable=[11])
    assert negative["status"] == "unsat"
    assert positive["status"] == "sat"
    assert positive["full_rows_verified"] == 2
    assert positive["record_xors"] == {12: [11]}
    assert not verify_schedule(inputs, outputs, events, desired, positive)["rows"]
    persisted = json.loads(json.dumps(positive))
    assert not verify_schedule(inputs, outputs, events, desired, persisted)["rows"]
    assert verify_schedule(inputs, outputs, events, desired, positive | {"record_xors": {}})["phase"][12] == 2
    lifted = refine_schedule(inputs, outputs, events, [], desired, 0, 3, frames=frames,
                             initial_rows=[0], exportable=[11], data_first=True, lift_phases=True)
    assert lifted["status"] == "sat"
    assert lifted["record_xors"] == {12: [11]}
    assert not lifted["refinement"][0]["phase_constrained"]


@pytest.mark.parametrize("incremental", [False, True])
def test_lazy_invertibility_requires_a_full_rank_frame(incremental):
    assert frame_kernel([2, 2, 8]) == [2]
    assert frame_kernel([6, 2, 8]) == []
    report = refine_schedule([[0, 0, 0]], [[0, 0, 0]], [], [], {}, 0, 3,
                             initial_rows=[0], lazy_invertibility=True, incremental=incremental)
    assert report["status"] == "sat"
    assert frame_kernel(report["frames"][0]) == []
    point = solve_schedule([[0, 0, 0]], [[0, 0, 0]], [], [], {}, 0, 3, kernel_constraints={0: [1]})
    assert point["status"] == "sat"
    assert any(code & 2 for code in point["frames"][0])


def test_seeded_export_uses_complete_phase_not_the_residual():
    inputs = [[0, 0, 0], [0, 0, 1]]
    outputs = [[0, 0, 0], [0, 0, 0]]
    events = [Event("hmr", (2,), 12)]
    desired = {11: 0, 12: 0}
    # Named record 11 was fully paid in the prefix. The new raw record
    # still needs the original coefficient when its outcome is exported.
    full = {11: 2}
    model = solve_schedule(inputs, outputs, events, [11], desired, 0, 3,
                           frames=[[2, 4, 8]] * 2, exportable=[11], export_words=full,
                           conditional_ccz=False, merge_constraints=True)
    assert model["status"] == "sat"
    assert model["record_xors"] == {12: [11]}
    assert not verify_schedule(inputs, outputs, events, desired, model, export_words=full)["rows"]


def test_no_measurement_cannot_identify_distinct_data_rows():
    result = solve_schedule([[0, 0, 0], [0, 0, 1]], [[0, 0, 0], [0, 0, 0]], [], [], {}, 2, 2,
                            unordered=True)
    assert result["status"] == "unsat"
    assert result["reason"] == "measurement_partition_bound"
    assert result["max_output_fibre"] == 2


def test_rank_one_suffix_preserves_affine_hmr_phase():
    inputs = [[0, 0, 0], [0, 0, 1]]
    outputs = [[0, 0, 0], [0, 0, 0]]
    events = [Event("none", ())]
    desired = {11: 0, 12: 0}
    full = {11: 2}
    model = solve_schedule(inputs, outputs, events, [11], desired, 0, 3, unordered=True,
                           rank_one=True, exportable=[11], export_words=full,
                           conditional_ccz=False, merge_constraints=True)
    assert model["status"] == "sat"
    assert model["record_xors"] == {12: [11]}
    assert not verify_schedule(inputs, outputs, events, desired, model, export_words=full)["rows"]


def test_rank_one_toffoli_schedules_data_and_a_private_reset():
    inputs = [[0, 0, row >> 1, row & 1] for row in range(4)]
    outputs = [[a & b, 0, a, b] for _, _, a, b in inputs]
    events = [Event("none", ())] * 2
    model = solve_schedule(inputs, outputs, events, [], {12: 0}, 1, 5, unordered=True,
                           rank_one=True, conditional_ccz=False)
    assert model["status"] == "sat"
    assert len(model["enabled"]) == 1
    assert not verify_schedule(inputs, outputs, events, {12: 0}, model)["rows"]


def test_fixed_merge_date_geometry_matches_a_toffoli_then_reset():
    from ssr.components.signed_synthesis import early_merge_geometry

    inputs = [[row >> q & 1 for q in range(3)] for row in range(8)]
    outputs = [[0, b, c ^ (a & b)] for a, b, c in inputs]
    assert early_merge_geometry(inputs, outputs, 0, 1)["reason"] == "distinct_entry_merge_directions"
    geometry = early_merge_geometry(inputs, outputs, 1, 1)
    assert geometry["update_direction"] == 4
    assert geometry["control_planes"] == 1
    assert geometry["exact_partition_fits"] == geometry["tail_rank_fits"] == 1
    assert geometry["minimum_tail_rank"] == 0
    assert geometry["witness"]["controls"] == [1, 2]
    # Export the erased q0 value as the named phase coefficient.
    desired = {11: 0b10101010}
    events = [Event("none", ())] * 2
    model = solve_schedule(inputs, outputs, events, [], desired, 1, 5,
                           unordered=True, rank_one=True, conditional_ccz=False,
                           fixed_draw_slot=1, merge_geometry=geometry, merge_constraints=True)
    assert model["status"] == "sat"
    assert [event["kind"] for event in model["events"]] == ["ccx", "hmr"]
    assert not verify_schedule(inputs, outputs, events, desired, model)["rows"]


def test_distinct_early_direction_menu_recovers_both_merges():
    inputs = [[word >> q & 1 for q in range(3)] for word in (0, 2, 1, 6)]
    outputs = [[0, 0, 0], [0, 0, 0], [1, 0, 0], [1, 0, 0]]
    events = [Event("none", ())] * 3
    desired = {11: 0b1010}
    result = solve_schedule(inputs, outputs, events, [], desired, 2, 5,
                            unordered=True, rank_one=True, conditional_ccz=False,
                            fixed_draw_slot=2, early_merge_directions=[(1, 4, 2)],
                            merge_constraints=True)
    assert result["status"] == "sat"
    assert [action[2] for action in result["actions"]] == [1, 4, 2]
    assert not verify_schedule(inputs, outputs, events, desired, result)["rows"]


def test_three_preparations_invariant_menu_allows_independent_directions():
    inputs = [[word >> q & 1 for q in range(4)] for word in range(16)]
    outputs, record = [], 0
    for i, (a, b, c, d) in enumerate(inputs):
        a ^= b & c
        c ^= a & b
        d ^= a & c
        outputs.append([a, 0, c, d])
        record |= b << i
    events = [Event("none", ())] * 4
    result = solve_schedule(inputs, outputs, events, [], {11: record}, 3, 5,
                            unordered=True, rank_one=True, conditional_ccz=False,
                            fixed_draw_slot=3, early_merge_invariants=[([], True)],
                            merge_constraints=True)
    assert result["status"] == "sat"
    assert not verify_schedule(inputs, outputs, events, {11: record}, result)["rows"]
