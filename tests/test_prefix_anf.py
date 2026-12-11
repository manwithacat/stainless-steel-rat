import pytest
import numpy as np
from types import SimpleNamespace

from ssr.components.common import K
from ssr.components.materialize import materialize
from ssr.proofs.loader_table import check_child, decode
from ssr.workbench.prefix_anf import bounded_plan, polynomial, emit


def test_prefix_and_corruptions(tmp_path):
    # Six legal addresses, three selected bits, two dirty output bits.
    rows = 6
    columns = [0b101001, 0b011101]
    regs = [("selection", [0, 1, 2]), ("word_0", [3, 4])]
    coeff, needed = polynomial(columns, rows)
    src = tmp_path / "valid.kmb"
    emit(src, regs, [5], coeff, needed)
    decoded = decode(src, rows)
    assert decoded.columns == columns and decoded.measurements > 0
    k = K.read(str(src))
    types = k.op_types.tolist()
    for opcode, failure in ((0x11, "XOR table differs"), (0xa0, "unrepaired")):
        bad = tmp_path / f"missing-{opcode}.kmb"
        materialize(src, f"delete {types.index(opcode)}\n", bad)
        with pytest.raises(ValueError, match=failure):
            check_child(decoded, bad, rows)


def test_output_controls_and_range_rejected(tmp_path):
    src = tmp_path / "dirty.kmb"
    K.write_kmb(str(src), [33], dict(qq0=[1], qq1=[0]),
                registers=[("selection", [(True, 0)]), ("word_0", [(True, 1)])])
    with pytest.raises(ValueError, match="reads a dirty word"):
        decode(src, 2)
    with pytest.raises(ValueError, match="promised row count"):
        decode(src, 3)


def test_legal_prefix_can_change_the_unused_address(tmp_path):
    parent = tmp_path / "parent.kmb"
    regs = [("selection", [0, 1]), ("word_0", [2])]
    K.write_kmb(str(parent), [49], dict(qqq0=[0], qqq1=[1], qqq2=[2]),
                registers=[(name, [(True, q) for q in wires]) for name, wires in regs])
    legal = decode(parent, 3)
    coeff, needed = polynomial(legal.columns, 3)
    child = tmp_path / "child.kmb"
    emit(child, regs, [], coeff, needed)
    assert check_child(legal, child, 3).toffolis == 0
    with pytest.raises(ValueError, match="XOR table differs"):
        check_child(decode(parent, 4), child, 4)


def test_terminal_output_pivot_restores_dirty_words(tmp_path):
    regs = [("selection", [0, 1]), ("word_0", [2, 3])]
    # Both output bits toggle by x0*x1.
    coeff, needed = polynomial([0b1000, 0b1000], 4)
    old, new = tmp_path / "old.kmb", tmp_path / "pivot.kmb"
    emit(old, regs, [4], coeff, needed)
    emit(new, regs, [], coeff, needed, {3})
    parent = decode(old, 4)
    child = check_child(parent, new, 4)
    assert child.width == 4 and child.toffolis == 1 and child.measurements == 0
    # Omitting the first CX works on zero words but corrupts incoming pivot=1.
    wrong = tmp_path / "dirty-failure.kmb"
    materialize(new, "delete 0\n", wrong)
    with pytest.raises(ValueError, match="arbitrary incoming output"):
        check_child(parent, wrong, 4)


def test_recomputed_ancestor_with_all_inputs_and_outcomes(tmp_path):
    regs = [("selection", list(range(5))), ("word_0", [5, 6])]
    columns = [1 << 31, (1 << 31) | 1]
    coeff, needed = polynomial(columns, 32)
    depth, pivots, loans = bounded_plan(needed, 2)
    assert depth == 2 and pivots and loans
    source = tmp_path / "loan.kmb"
    emit(source, regs, [7, 8], coeff, needed, pivots, loans)
    actual = decode(source, 32)
    assert actual.columns == columns and actual.width == 9
    assert actual.toffolis == sum(m.bit_count() >= 2 for m in needed) + len(loans)
    circuit = K.read(str(source))
    decoder = K.Decoder(circuit)
    restores = [i for i, op in enumerate(circuit.op_types)
                if op == 0x31 and list(decoder.qubits(i)) == [0, 1, 7]]
    assert len(restores) == 2
    corrupt = tmp_path / "missing-restoration.kmb"
    materialize(source, f"delete {restores[-1]}\n", corrupt)
    with pytest.raises(ValueError, match="unrepaired"):
        decode(corrupt, 32)
    with pytest.raises(ValueError, match="extra AND level"):
        bounded_plan(needed, 1)


def test_word_family_pads_final_batch_and_loads_xor_deltas(tmp_path, monkeypatch):
    from ssr.workbench.word_loaders import run
    from ssr.proofs import literature

    words = np.array([[0, 1, 1], [1, 0, 0], [1, 1, 0], [0, 0, 1]])
    table, factors = tmp_path / "words.npz", tmp_path / "factor.npz"
    np.savez(table, angle_words=words)
    np.savez(factors, sample=np.ones(2))
    args = SimpleNamespace(words=table, factorization=factors, word_bits=1, batch_size=2,
                           census_only=True, out=tmp_path / "census")
    report = run(args)
    assert len(report["loaders"]) == 2 and not (args.out / "submission").exists()
    monkeypatch.setattr(literature, "check_companion", lambda path, theorem: {"theorem": theorem})
    args.out, args.census_only = tmp_path / "built", False
    run(args)
    dest = args.out / "submission" / "dfthcsos"
    assert (dest / "submission.npz").read_bytes() == factors.read_bytes()
    for i, columns in enumerate(([0b0110, 0b0101], [0b1111, 0b0101])):
        actual = decode(dest / f"angle_k_{i}.kmb", 4)
        assert actual.columns == columns
        assert actual.toffolis == report["loaders"][i]["toffolis"]
    args.word_bits = 63
    args.batch_size = 3
    with pytest.raises(ValueError, match="width cap"):
        run(args)


def test_resident_parities_fold_dirty_output_and_keep_direct_fallback(tmp_path, monkeypatch):
    from ssr.workbench.word_loaders import run
    from ssr.proofs import literature

    # The first loader needs two ANF products but only one parity-controlled
    # product. The second batch is identical, so the direct identity wins.
    xs = np.arange(8)
    target = ((xs >> 2) & 1) & ((xs ^ (xs >> 1)) & 1)
    table, factors = tmp_path / "words.npz", tmp_path / "factor.npz"
    np.savez(table, angle_words=np.column_stack((target, target)))
    np.savez(factors, sample=np.ones(2))
    args = SimpleNamespace(words=table, factorization=factors, word_bits=1, batch_size=1,
                           resident_parities=True, census_only=True, out=tmp_path / "census")
    census = run(args)
    args.out, args.census_only = tmp_path / "built", False
    monkeypatch.setattr(literature, "check_companion", lambda path, theorem: {"theorem": theorem})
    result = run(args)
    a, b = result["loaders"]
    assert a["direct_toffolis"] == 2 and a["toffolis"] == a["folded_products"] == 1
    assert b["toffolis"] == 0 and "resident_bank" not in b
    for planned, built in zip(census["loaders"], result["loaders"], strict=True):
        assert planned.items() <= built.items()
    load = decode(args.out / "submission/dfthcsos/angle_k_0.kmb", 8)
    assert load.columns == [sum(int(v) << i for i, v in enumerate(target))]
    assert load.width == 4


def test_resident_pairs_use_exact_stack_width():
    from ssr.workbench.resident_parities import plan

    # Resident pair 3 already lies on the only depth-three path. Preloading
    # it consumes one wire and reduces the later stack peak by one wire.
    coeff = [1] * 16
    d = plan(coeff, 8, 126, resident_pairs=[3])
    assert d["reserved"] == 129 and d["width"] == 128
    # Pair 5 is a sibling: preloading it leaves the deepest path intact.
    assert plan(coeff, 8, 126, resident_pairs=[5]) is None
    with pytest.raises(ValueError, match="outside the streamed address domain"):
        plan(coeff, 8, 126, resident_pairs=[9])


def test_terminal_parity_uses_dirty_pivot_and_rejects_lost_control(tmp_path):
    from ssr.workbench.resident_parities import terminal_plan

    # x2(x0+x1) toggles both dirty outputs. Use one banked parity and one CCX.
    coeff = [0] * 8
    coeff[5] = coeff[6] = 3
    needed = {0, 1, 2, 5, 6}
    remaining, depth, pivots, loans, parities, omitted = terminal_plan(coeff, needed, 3, 0)
    assert depth == 0 and omitted == {6} and parities == {5: [1]}
    regs = [("selection", [0, 1, 2]), ("word_0", [3, 4])]
    good = tmp_path / "good.kmb"
    emit(good, regs, [], coeff, remaining, pivots, loans, pivot_parities=parities)
    checked = decode(good, 8)
    assert checked.toffolis == 1 and checked.columns == [0b01100000] * 2
    bad = tmp_path / "bad.kmb"
    emit(bad, regs, [], coeff, remaining, pivots, loans)
    with pytest.raises(ValueError, match="XOR table differs"):
        check_child(checked, bad, 8)


def test_terminal_product_uses_live_prefix_as_a_control(tmp_path):
    from ssr.workbench.resident_parities import terminal_ancestor_plan

    coeff = [0] * 16
    coeff[11] = coeff[15] = 3
    needed = {0, 1, 3, 7, 11, 15}
    reduced, d, pivots, loans, parities, ancestors, removed, singles = terminal_ancestor_plan(
        coeff, needed, 4, 2)
    assert removed == {3} and not singles and ancestors == {15: [3]}
    regs = [("selection", [0, 1, 2, 3]), ("word_0", [4, 5])]
    path = tmp_path / "ancestor.kmb"
    emit(path, regs, list(range(6, 6+d)), coeff, reduced, pivots, loans,
         pivot_parities=parities, pivot_ancestors=ancestors)
    result = decode(path, 16)
    assert result.columns == [1 << 11] * 2 and result.toffolis == 3
    with pytest.raises(ValueError, match="proper live prefix"):
        emit(tmp_path / "wrong.kmb", regs, [6, 7], coeff, reduced, pivots, loans,
             pivot_ancestors={15: [5]})


def test_prefix_closed_cache_is_emitted_once_and_proved(tmp_path):
    from ssr.workbench import resident_parities
    from ssr.workbench.cache_search import optimize

    # Order is supplied by the caller. The emitter must prepare 3 before 7.
    coeff = [3] * 32
    d = resident_parities.plan(coeff, 24, 118, resident_products=[7, 3])
    assert d["cached_products"] == [3, 7] and d["pairs"] == [3]
    with pytest.raises(ValueError, match="immediate prefix"):
        resident_parities.plan(coeff, 24, 118, resident_products=[7])
    with pytest.raises(ValueError, match="outside the streamed"):
        resident_parities.plan(coeff, 24, 118, resident_products=[24])
    regs = [("selection", list(range(5))), ("word_0", [5, 6])]
    # Plan and emit with the same register layout.
    d = resident_parities.plan(coeff, 24, 7, resident_products=[7, 3])
    path = tmp_path / "cache.kmb"
    resident_parities.emit(path, regs, d)
    k = decode(path, 32)
    assert k.columns == [1, 1] and k.toffolis == d["charged"]
    choice, states = optimize(coeff, 24, 7, d["charged"] + 1, max_nodes=1)
    assert states == 1 and choice["charged"] <= d["charged"]


def test_reordered_cache_keeps_physical_word_and_selection_ports(tmp_path):
    from ssr.workbench import cache_search, resident_parities

    # The physical word is x0*x1. In this logical layout it is x1*x2.
    order = [2, 1, 0]
    masks = cache_search.physical_masks(order)
    coeff = [int(m == 3) for m in masks]
    design = resident_parities.plan(coeff, 2, 4, resident_products=[])
    regs = [("selection", [0, 1, 2]), ("word_0", [3])]
    path = tmp_path / "permuted.kmb"
    resident_parities.emit(path, regs, design, address_order=order)
    result = decode(path, 8)
    assert result.registers == regs and result.columns == [(1 << 3) | (1 << 7)]
    with pytest.raises(ValueError, match="permutation"):
        resident_parities.emit(tmp_path / "bad.kmb", regs, design, address_order=[1, 1, 2])


def test_address_translation_with_reordering_restores_physical_ports(tmp_path):
    from ssr.workbench import cache_search, resident_parities

    # x0*x1 translated on physical x0 becomes x0*x1 XOR x1.
    coeff = cache_search.translated_coefficients([0, 0, 0, 1], 1)
    assert coeff == [0, 0, 1, 1]
    order = [2, 1, 0]
    logical = [coeff[m] if m < len(coeff) else 0 for m in cache_search.physical_masks(order)]
    design = resident_parities.plan(logical, 2, 4, resident_products=[])
    regs = [("selection", [0, 1, 2]), ("word_0", [3])]
    child = tmp_path / "flipped.kmb"
    resident_parities.emit(child, regs, design, address_order=order, address_xor=1)
    assert decode(child, 8).columns == [(1 << 3) | (1 << 7)]
    with pytest.raises(ValueError, match="address XOR"):
        resident_parities.emit(child, regs, design, address_order=order, address_xor=8)


def test_controlled_address_flip_extends_polynomial_and_restores_ports(tmp_path):
    from ssr.workbench import cache_search, resident_parities

    # f=x0*x1. Translating x2 and then adding x2 into x0 produces a
    # degree-two term outside the original short coefficient array.
    coeff = cache_search.sheared_coefficients([0, 0, 0, 1], 2, 0, 3)
    assert coeff == [0, 0, 0, 1, 0, 0, 1, 0]
    regs = [("selection", [0, 1, 2]), ("word_0", [3])]
    design = resident_parities.plan(coeff, 2, 4, resident_products=[])
    child = tmp_path / "controlled.kmb"
    resident_parities.emit(child, regs, design, address_xor=4, address_cx=(2, 0))
    assert decode(child, 8).columns == [(1 << 3) | (1 << 7)]
    with pytest.raises(ValueError, match="distinct selection bits"):
        cache_search.sheared_coefficients(coeff, 1, 1, 3)


def test_bank_leaf_rebuild_and_phase_repair(tmp_path):
    from ssr.workbench import resident_parities
    from ssr.workbench.bank_loan import ordering, traversal_cost

    children = {0: [1, 2, 3, 4]}
    force = {1: True, 2: False, 3: True, 4: False}
    widths = {0: 127, 1: 127, 2: 128, 3: 127, 4: 128}
    assert traversal_cost(children, force, widths) == (2, 128)
    builds, reordered = ordering(children, force)
    assert builds == 1 and traversal_cost(reordered, force, widths) == (1, 128)

    coeff = [0] * 16
    coeff[3] = coeff[15] = 1
    regs = [("selection", [0, 1, 2, 3]), ("word_0", [4])]
    design = resident_parities.plan(coeff, 3, 5, resident_products=[])
    path = tmp_path / "leaf.kmb"
    resident_parities.emit(path, regs, design, lazy_bank=3)
    assert decode(path, 16).columns == [sum(1 << i for i in (3, 7, 11))]
    bad = tmp_path / "bad.kmb"
    resident_parities.emit(bad, regs, design, lazy_bank=3, omit_bank_repair=True)
    with pytest.raises(ValueError, match="phase"):
        decode(bad, 16)


def test_composite_factors_reduce_stack_depth_and_preserve_words(tmp_path):
    from ssr.workbench import resident_parities

    coeff = [1] * 16
    cache = [3, 12]
    assert resident_parities.plan(coeff, 16, 125, resident_products=cache) is None
    narrow = resident_parities.plan(coeff, 16, 125, resident_products=cache, factor_tree=True)
    assert narrow["width"] == 128 and set(narrow["factor_edges"][15]) == {3, 12}
    design = resident_parities.plan(coeff, 16, 6, resident_products=cache, factor_tree=True)
    regs = [("selection", list(range(5))), ("word_0", [5])]
    path = tmp_path / "factor.kmb"
    resident_parities.emit(path, regs, design)
    assert decode(path, 32).columns == [1 | (1 << 16)]
    # Sparse high support can omit the standalone top bit from the traversal.
    sparse = resident_parities.plan([0, 0, 0, 1], 4, 4, resident_products=[], factor_tree=True)
    assert sparse["factor_edges"][3] == (1, 2)


def test_factor_cache_price_matches_literal_sparse_and_dense_plans():
    from itertools import combinations
    from ssr.workbench.cache_search import parent
    from ssr.workbench.factor_blocks import cache_price
    from ssr.workbench.resident_parities import plan

    for coeff in ([0, 0, 0, 7, 0, 2, 0, 3] * 2, [1, 3, 2, 1, 5, 6, 7, 3] * 2):
        for bank in (1, 8):
            base = plan(coeff, bank, 100, resident_products=[])
            products = [m for m in base["high"] if m.bit_count() > 1]
            for first in (124, 125, 126, 127, 128):
                score = cache_price(base, first)
                for count in range(len(products) + 1):
                    for selected in combinations(products, count):
                        cache = set(selected)
                        if any(m.bit_count() > 2 and parent(m) not in cache for m in cache):
                            continue
                        d = plan(coeff, bank, first, resident_products=cache, factor_tree=True)
                        assert score(cache) == (d["charged"] if d else None)


def test_loan_pressure_follows_the_selected_factor_tree():
    from ssr.workbench.bank_loan import pressure, traversal_cost
    from ssr.workbench.resident_parities import plan

    # Bank mask 3 occurs only in the half omitting bit 32.
    coeff = [0 if (m & 3) == 3 and (m & 32) else (1 << (m % 7)) for m in range(64)]
    d = plan(coeff, 3, 120, resident_products=[12, 48], factor_tree=True, subtree_bit=32)
    children, force, widths = pressure(d, 120, leaf=3)
    for child, (ancestor, _) in d["factor_edges"].items():
        assert child in children[ancestor]
        if child & 32:
            assert ancestor & 32
    children[0].sort(key=lambda mask: bool(mask & 32))
    builds, peak = traversal_cost(children, force, widths)
    assert builds == 1 and peak <= 128


def test_transition_audit_rejects_one_way_word_change(tmp_path):
    from ssr.components.common import K, sha
    from ssr.proofs.loader_transition import audit

    # Increment (word_0 as two bits) with CX then X. From zero this
    # produces 1, but reapplying it advances to 2 instead of restoring 0.
    path = tmp_path / "angle_k_0.kmb"
    regs = [("selection", [(True, 0)]), ("word_0", [(True, 1), (True, 2)])]
    K.write_kmb(path, [0x21, 0x11], dict(qq0=[1], qq1=[2], q0=[1]), registers=regs)
    with pytest.raises(ValueError, match="reverse word batch"):
        audit([path], {path.name: sha(path), "submission.npz": "fixture"}, 2, 1)

    # Selection times a known-zero input bit yields an exact zero witness.
    K.write_kmb(path, [0x31], dict(qqq0=[0], qqq1=[1], qqq2=[2]), registers=regs)
    row = audit([path], {path.name: sha(path), "submission.npz": "fixture"}, 2, 1)["loaders"][0]
    assert row["counts"] == {"affine_on_live_wires": 1}
    assert row["examples"] == [{"op": 0, "wires": [], "inverted": False}]


def test_arbitrary_word_audit_finds_off_path_output_and_phase(tmp_path):
    from ssr.components.common import K, sha
    from ssr.proofs.loader_transition import audit

    path = tmp_path / "angle_k_0.kmb"
    regs = [("selection", [(True, 0)]), ("word_0", [(True, 1), (True, 2)])]
    def check():
        r = audit([path], {path.name: sha(path), "submission.npz": "fixture"},
                  2, 1, arbitrary_words=True)
        return r["loaders"][0]["arbitrary_words"]
    K.write_kmb(path, [0x31], dict(qqq0=[0], qqq1=[1], qqq2=[2]), registers=regs)
    assert check() == dict(status="counterexample", kind="output", wire=2,
                           address=1, incoming_word_mask=1, universally_correct_addresses=1,
                           failing_address_mask_hex="0x2")
    # Two failing targets on disjoint address sets. Count the union even
    # though the first witness already establishes a counterexample.
    regs[1][1].append((True, 3))
    K.write_kmb(path, [0x31, 0x11, 0x31, 0x11],
                dict(qqq0=[0, 0], qqq1=[1, 1], qqq2=[2, 3], q0=[0, 0]), registers=regs)
    profile = check()
    assert profile["universally_correct_addresses"] == 0
    assert profile["failing_address_mask_hex"] == "0x3"
    regs[1][1].pop()
    K.write_kmb(path, [0x31, K.HMR], dict(qqq0=[0], qqq1=[1], qqq2=[3], q0=[3],
                                          b0=[0]), registers=regs)
    assert check() == dict(status="counterexample", kind="private_phase", record=0,
                           address=1, incoming_word_mask=1, universally_correct_addresses=1,
                           failing_address_mask_hex="0x2")
    K.write_kmb(path, [0x31, K.HMR, 0xA0], dict(qqq0=[0], qqq1=[1], qqq2=[3],
                                               q0=[3], b0=[0], bc=[0], qq0=[0], qq1=[1]),
                registers=regs)
    assert check()["status"] == "exact"


def test_tensor_parity_factors_restore_both_address_groups(tmp_path):
    from ssr.workbench import resident_parities

    coeff = [int(mask in (5, 6, 9, 10)) for mask in range(16)]
    regs = [("selection", [0, 1, 2, 3]), ("word_0", [4])]
    design = resident_parities.plan(coeff, 3, 5, resident_products=[])
    design["tensor_terms"] = [([1, 2], [4, 8], 1)]
    target = sum(1 << address for address in (5, 6, 9, 10))
    path = tmp_path / "tensor.kmb"
    resident_parities.emit(path, regs, design)
    assert decode(path, 16).columns == [target]

    bad = tmp_path / "missing_gather.kmb"
    resident_parities.emit(bad, regs, design, omit_first_gather=True)
    with pytest.raises(ValueError, match="restored"):
        decode(bad, 16)


def test_in_place_affine_control_pivots():
    from ssr.core.gf2 import affine_control_pivots

    for left in range(16):
        for right in range(16):
            if left >> 1 == right >> 1 or min(left >> 1, right >> 1) == 0:
                with pytest.raises(ValueError):
                    affine_control_pivots(left, right)
                continue
            steps = affine_control_pivots(left, right)
            for assignment in range(8):
                original = (assignment << 1) | 1
                state = original
                for pivot, mask in steps:
                    state ^= ((state & mask).bit_count() % 2) << pivot
                for (pivot, _), control in zip(steps, (left, right), strict=True):
                    assert (state >> pivot) & 1 == (original & control).bit_count() % 2
                for pivot, mask in reversed(steps):
                    state ^= ((state & mask).bit_count() % 2) << pivot
                assert state == original


def test_product_span_relations_match_all_factor_assignments():
    from ssr.core.gf2 import product_span_relations

    def span(columns):
        result = {0}
        for column in columns:
            result.update([value ^ column for value in result])
        return result

    # Neither of the first two products belongs to span([3]) alone.
    assert product_span_relations(7, [1, 2], [3]) == [3]
    factors = [3, 5, 6, 0]
    for multiplier in range(8):
        for target in range(8):
            expected = set()
            for mask in range(1 << len(factors)):
                word = 0
                for bit, column in enumerate(factors):
                    if mask >> bit & 1:
                        word ^= column
                if multiplier & word in (0, target):
                    expected.add(mask)
            relations = product_span_relations(multiplier, factors, [target])
            assert span(relations) == expected
            assert 1 << len(relations) == len(expected)
