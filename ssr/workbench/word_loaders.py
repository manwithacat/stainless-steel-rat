"""Construct and decode an entire XOR-loader family from its integer words."""
from pathlib import Path
import hashlib
import shutil
import sys

import numpy as np

from ssr.components.common import sha
from ssr.proofs import literature
from ssr.proofs.loader_table import decode
from ssr.proofs.toolchain import lean_skip_reason
from ssr.tasks.source import word_table
from ssr.workbench import bank_loan, cache_search, factor_blocks, resident_parities
from ssr.workbench.prefix_anf import bounded_plan, emit, polynomial


def run(args):
    from ssr.tasks.cli import write

    out, source = Path(args.out), Path(args.factorization)
    table, receipt = word_table(args.words)
    rows, angles = table.shape
    bits, batch = args.word_bits, args.batch_size
    address_bits = (rows - 1).bit_length()
    if not 2 <= rows <= 4096 or not angles:
        raise ValueError("expected 2..4096 addresses and at least one word")
    if not 1 <= bits <= 63 or table.min() < 0 or int(table.max()).bit_length() > bits:
        raise ValueError("rotation words must fit the specified 1..63 bits")
    if batch < 1 or address_bits + bits * batch > 128:
        raise ValueError("named registers exceed the loader width cap")
    banks = sorted(set(getattr(args, "cache_bank", ())))
    if getattr(args, "loan_bank_wire", False) and not (banks or getattr(args, "resident_parities", False)):
        raise ValueError("loan-bank-wire requires a cache bank or resident parities")
    partition_limit = getattr(args, "factor_partitions", 0)
    if partition_limit < 0 or (partition_limit and not (banks or getattr(args, "resident_parities", False))):
        raise ValueError("factor-partitions requires a nonnegative limit and a bank or resident parities")
    node_limit = getattr(args, "cache_nodes", 10000)
    if any(not 0 < bank < (1 << address_bits) for bank in banks) or node_limit < 1:
        raise ValueError("cache-bank must select address bits and cache-nodes must be positive")
    order = getattr(args, "cache_order", None)
    identity = list(range(address_bits))
    layouts = [(bank, identity) for bank in banks]
    if order is not None:
        if sorted(order) != identity or not banks:
            raise ValueError("cache-order requires a cache-bank and a permutation of all address bits")
        for bank in banks:
            streamed = iter(i for i in order if not (bank >> i) & 1)
            layout = [i if (bank >> i) & 1 else next(streamed) for i in identity]
            if layout != identity:
                layouts.append((bank, layout))
    shifts = sorted(set(getattr(args, "cache_xor", ())))
    if shifts and (not banks or any(not 0 <= m < 1 << address_bits for m in shifts)):
        raise ValueError("cache-xor requires a cache-bank and an address-width mask")
    cx = getattr(args, "cache_cx", None)
    if cx and (not banks or len(set(cx)) != 2 or not all(0 <= i < address_bits for i in cx)):
        raise ValueError("cache-cx requires a bank and two distinct selection bits")
    trials = [(bank, layout, shift, gate) for gate in ([None, cx] if cx else [None])
              for shift in sorted({0, *shifts}) for bank, layout in layouts]
    factor_hash = sha(source)
    out.mkdir(parents=True, exist_ok=False)
    regs = [("selection", list(range(address_bits)))]
    for i in range(batch):
        start = address_bits + i * bits
        regs.append((f"word_{i}", list(range(start, start + bits))))
    first_spare = address_bits + batch * bits
    previous = np.zeros((rows, batch), dtype=np.int64)
    plans = []
    for offset in range(0, angles, batch):
        current = np.zeros_like(previous)
        chunk = table[:, offset:offset + batch]
        current[:, :chunk.shape[1]] = chunk
        delta = previous ^ current
        previous = current
        columns = [
            int.from_bytes(np.packbits((slot >> j) & 1, bitorder="little").tobytes(), "little")
            for slot in delta.T for j in range(bits)
        ]
        coeff, needed = polynomial(columns, rows)
        design = None
        parities = {}
        ancestors = {}
        omitted = set()
        folding = getattr(args, "resident_parities", False)
        if folding:
            design = min(resident_parities.candidates(coeff, address_bits, first_spare),
                         key=resident_parities.priority, default=None)
        searches = []
        for bank, layout, shift, gate in trials:
            physical_coeff = cache_search.translated_coefficients(coeff, shift) if shift else coeff
            if gate:
                physical_coeff = cache_search.sheared_coefficients(physical_coeff, *gate, address_bits)
            logical_coeff = physical_coeff
            if layout != identity:
                masks = cache_search.physical_masks(layout)
                logical_coeff = [physical_coeff[m] if m < len(physical_coeff) else 0 for m in masks]
            candidate, nodes = cache_search.optimize(logical_coeff, bank, first_spare,
                design["charged"] if design is not None else float("inf"), max_nodes=node_limit)
            searches.append(dict(bank=bank, nodes=nodes, node_limit=node_limit,
                                 status="limit_reached" if nodes >= node_limit else "exhausted"))
            transform = {}
            if shift:
                transform["address_xor"] = shift
            if gate:
                transform["address_cx"] = gate
            if layout != identity:
                transform["address_order"] = layout
            searches[-1].update(transform)
            if candidate is not None:
                candidate.update(transform)
                design = candidate
        if getattr(args, "loan_bank_wire", False) and design is not None:
            design = bank_loan.extend(design, first_spare)
        factor_search = None
        if partition_limit and design is not None:
            design, factor_search = factor_blocks.search(design, first_spare, partition_limit)
            if getattr(args, "loan_bank_wire", False):
                design, count = factor_blocks.regional_loan(design, first_spare, partition_limit)
                factor_search["regional_loan_trials"] = count
        try:
            depth, pivots, loans = bounded_plan(needed, 128 - first_spare)
        except ValueError:
            if design is None:
                raise
            depth, pivots, loans = 0, set(), set()
            direct_cost = None
        else:
            direct_cost = sum(m.bit_count() >= 2 for m in needed) + len(loans)
            if design is not None and design["charged"] >= direct_cost:
                design = None
            if folding:
                term = resident_parities.terminal_plan(coeff, needed, address_bits, 128 - first_spare)
                remaining, term_depth, term_pivots, term_loans, changes, removed = term
                extended = resident_parities.terminal_ancestor_plan(coeff, needed, address_bits, 128 - first_spare)
                rem, dep, piv, loan, parity, anc, prefixes, singles = extended
                if prefixes and (len(rem) + len(loan) < len(remaining) + len(term_loans)):
                    remaining, term_depth, term_pivots, term_loans = rem, dep, piv, loan
                    changes, ancestors = parity, anc
                    removed = {(1 << (address_bits-1)) | m for m in prefixes | singles}
                cost = sum(m.bit_count() >= 2 for m in remaining) + len(term_loans)
                if cost < (design["charged"] if design is not None else direct_cost):
                    design = None
                    needed, depth, pivots, loans = remaining, term_depth, term_pivots, term_loans
                    parities, omitted = changes, removed
        row = dict(file=f"angle_k_{len(plans)}.kmb", width=first_spare + depth, scratch=depth,
                   toffolis=direct_cost,
                   pivot_products=len(pivots), recomputed_products=len(loans))
        if design is not None:
            row.update(width=design["width"], scratch=design["width"] - first_spare,
                       toffolis=design["charged"], pivot_products=0, recomputed_products=0,
                       resident_bank=design["bank"], folded_products=design["saved"],
                       direct_toffolis=direct_cost)
            if "lazy_bank" in design:
                physical = cache_search.physical_masks(design.get("address_order", identity))
                if design.get("subtree_bit"):
                    row["loan_subtree_bitmask"] = physical[design["subtree_bit"]]
                row.update(loaned_bank_product=physical[design["lazy_bank"]], bank_product_builds=design["leaf_builds"])
        elif omitted:
            row.update(toffolis=cost, terminal_bank=1 << (address_bits-1),
                       folded_products=len(omitted), direct_toffolis=direct_cost)
            if ancestors:
                row["folded_ancestors"] = len(prefixes)
        if factor_search is not None:
            row["factor_search"] = factor_search
            if design is not None and design.get("factor_edges"):
                row["composite_factor_edges"] = sum(f.bit_count() > 1 for _, f in design["factor_edges"].values())
        if searches:
            row["cache_searches"] = searches
            if design is not None:
                if "address_cx" in design:
                    row["address_cx"] = design["address_cx"]
                if "address_xor" in design:
                    row["address_xor"] = design["address_xor"]
                row["cached_products"] = design["cached_products"]
                if "address_order" in design:
                    row["address_order"] = design["address_order"]
                    physical = cache_search.physical_masks(design["address_order"])
                    row["cached_products"] = [physical[m] for m in design["cached_products"]]
        plans.append((row, columns, coeff, needed, pivots, loans, design, parities, ancestors if omitted else {}))

    report = dict(schema="ssr-word-loader-family/1", words=receipt, factorization_sha256=factor_hash,
                  legal_rows=rows, word_bits=bits, batch_size=batch, angles=angles,
                  loaders=[item[0] for item in plans], task_admission="NOT_RUN")
    if not args.census_only:
        claims = [("AddressPolynomial.lean", "Rat.AddressPolynomial.reconstruct"),
                  ("AddressPolynomial.lean", "Rat.AddressPolynomial.outside_prefix"),
                  ("MeasuredUncompute.lean", "MeasuredUncompute.branch")]
        if any(row.get("address_xor") for row in report["loaders"]):
            claims.extend([("ChemAddressPolarity.lean", "Rat.ChemAddressPolarity." + name)
                           for name in ("cofactor", "restore")])
        if any(row.get("address_cx") for row in report["loaders"]):
            claims.extend([("ChemAddressShear.lean", "Rat.ChemAddressShear." + name)
                           for name in ("cofactor", "restore")])
        if any(row.get("composite_factor_edges") for row in report["loaders"]):
            claims.extend([("ChemResidentFactor.lean", "Rat.ChemResidentFactor." + name)
                           for name in ("regroup", "release")])
        if banks:
            claims.extend([("CacheWidth.lean", "Rat.CacheWidth." + name)
                           for name in ("mandatory", "minimum", "first_cached")])
        if any("folded_products" in row for row in report["loaders"]):
            claims.extend([("ChemResidentParity.lean", "Rat.ChemResidentParity.fold"),
                           ("ChemResidentParity.lean", "Rat.ChemResidentParity.restore")])
        if any("resident_bank" in row for row in report["loaders"]) or any(row["pivot_products"] for row in report["loaders"]):
            claims.append(("SharedFanout.lean", "SharedFanout.correct"))
        if any(row["recomputed_products"] or row.get("loaned_bank_product") for row in report["loaders"]):
            claims.append(("RecomputeLoan.lean", "Rat.RecomputeLoan.branch"))
        skip = lean_skip_reason(getattr(args, "skip_lean", False))
        if skip is None:
            report["lean"] = "checked"
            report["lean_checks"] = [literature.check_companion(Path(literature.__file__).with_name(f), name)
                                     for f, name in claims]
        else:
            # The pure-Python decode below still checks every loader against its words.
            level = "warning" if skip.endswith("not found on PATH") else "note"
            print(f"ssr build-loaders {level}: Lean companion-theorem checks skipped ({skip}); "
                  "every loader is still decoded and checked against its words in Python.", file=sys.stderr)
            report["lean"] = "skipped"
            report["lean_skip_reason"] = skip
            report["lean_checks"] = [dict(file=f, theorem=name, status="skipped", sha256=hashlib.sha256(
                Path(literature.__file__).with_name(f).read_bytes()).hexdigest()) for f, name in claims]
        dest = out / "submission/dfthcsos"
        dest.mkdir(parents=True)
        for row, columns, coeff, needed, pivots, loans, design, parities, ancestors in plans:
            child = dest / row["file"]
            if design is None:
                emit(child, regs, list(range(first_spare, row["width"])), coeff, needed, pivots, loans,
                     pivot_parities=parities, pivot_ancestors=ancestors)
            else:
                resident_parities.emit(child, regs, design, address_order=design.get("address_order"),
                                       address_xor=design.get("address_xor", 0), address_cx=design.get("address_cx"),
                                       lazy_bank=design.get("lazy_bank"))
            actual = decode(child, rows)
            if actual.registers != regs or actual.columns != columns:
                raise ValueError(f"decoded word map differs in {child.name}")
            if (actual.toffolis, actual.width) != (row["toffolis"], row["width"]):
                raise ValueError(f"decoded cost or width differs in {child.name}")
            row.update(sha256=sha(child), measurements=actual.measurements)
        shutil.copyfile(source, dest / "submission.npz")
        if sha(dest / "submission.npz") != factor_hash:
            raise ValueError("copied factorization changed")
        report.update(submission="submission", task_admission="PENDING")
    if sha(source) != factor_hash or sha(args.words) != receipt["sha256"]:
        raise ValueError("source changed during construction")
    write(out / "decision.json", report)
    return report
