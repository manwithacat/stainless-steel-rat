# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Task-agnostic whole-circuit survey (schema ``ssr-survey/1``).

For any kickmix KMB, or a directory family of ``angle_k_*.kmb`` circuits, the
survey reports per region:

* static operation counts, Toffoli-like counts split into unguarded and guarded
  (inside a condition block or with an own ``if b``), Z_POW counts by angle
  class, measurement count  -- **static model**;
* width: maximum and minimum live width and the number of global binding-peak
  operations, from the conservative interval model of ``ssr.tasks.liveness``
  (pinned registers, retirement at unconditional top-level resets or last
  touch)  -- **static model**; not a lower bound for another encoding;
* charged cost on a replay: mean executed Toffoli-like gates per row and mean
  executed Z_POW per class, under the stated inputs and measurement model
  -- **local prescreen** (a replay of the circuit, not the official verifier);
* compute-once census: executed Toffoli-like operations; those whose product
  is zero on every replay row (deletable *on those rows*); distinct nonzero
  product functions (hashed over the replay rows), repeats (a product computed
  again, including compute/uncompute pairs) and the most repeated products
  with their operation indices  -- **local prescreen**;
* free-wire census: wires zero on every replay row at region entry and
  untouched in the region  -- **local prescreen**; on sampled rows a zero is
  a sampled fact, not a proof.

Regions are op ranges cut at condition depth zero, either supplied by the
caller or chosen automatically with roughly equal static Toffoli-like counts.
Task cost formulas (qubit factors, the DQI failure factor, chemistry
lambda_eff and modelled state preparation) are deliberately not applied.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
from pathlib import Path
import time

import numpy as np

from ssr.qhdl import kmb as K
from ssr.survey import engine as E

SCHEMA = "ssr-survey/1"
STATIC = "static model"
PRESCREEN = "local prescreen"
NAMES = dict(K.NAMES)
TOP_REPEATS = 8
MAX_LISTED_WIRES = 64


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def members(source):
    """``[(label, path)]`` for a KMB or a family directory of ``angle_k_*.kmb``."""
    p = Path(source)
    if p.is_file():
        return [(p.name, p)]
    if not p.is_dir():
        raise ValueError("source must be a KMB file or a directory of angle_k_*.kmb")
    found = []
    for f in p.glob("angle_k_*.kmb"):
        try:
            found.append((int(f.stem.removeprefix("angle_k_")), f))
        except ValueError:
            continue
    if not found:
        found = [(i, f) for i, f in enumerate(sorted(p.glob("*.kmb")))]
    if not found:
        raise ValueError("directory holds no KMB files")
    return [(f.name, f) for _, f in sorted(found)]


class _Static:
    """One chunked pass: per-region static counts, touched wires and cut candidates."""

    def __init__(self, k, chunk=1 << 22):
        self.k = k
        self.chunk = chunk

    def toffoli_prefix_at_depth0(self, targets):
        """For ascending static Toffoli-count targets, the first depth-0 cut reaching each."""
        t_all = self.k.op_types
        cuts, ti = [], 0
        depth, tcount = 0, 0
        for lo in range(0, len(t_all), self.chunk):
            if ti >= len(targets):
                break
            t = np.asarray(t_all[lo:lo + self.chunk], dtype=np.uint8)
            delta = (t == E.PUSH).astype(np.int32) - ((t & 0x7F) == E.POP).astype(np.int32) * (t != E.PUSH)
            before = depth + np.concatenate([[0], np.cumsum(delta)[:-1]])
            is_t = np.isin(t & 0x7F, E.TOFFOLI).astype(np.int64)
            prior = tcount + np.concatenate([[0], np.cumsum(is_t)[:-1]])
            while ti < len(targets):
                ok = np.flatnonzero((before == 0) & (prior >= targets[ti]))
                if not len(ok):
                    break
                cut = lo + int(ok[0])
                if not cuts or cut > cuts[-1]:
                    cuts.append(cut)
                ti += 1
            depth += int(delta.sum())
            tcount += int(is_t.sum())
        return cuts

    def depth_zero(self, cuts):
        """True for each cut index whose preceding condition depth is zero."""
        want = sorted(set(cuts))
        out = {}
        t_all = self.k.op_types
        depth, wi = 0, 0
        for lo in range(0, len(t_all) + 1, self.chunk):
            t = np.asarray(t_all[lo:lo + self.chunk], dtype=np.uint8)
            delta = (t == E.PUSH).astype(np.int32) - ((t & 0x7F) == E.POP).astype(np.int32) * (t != E.PUSH)
            before = depth + np.concatenate([[0], np.cumsum(delta)])
            while wi < len(want) and want[wi] <= lo + len(t):
                out[want[wi]] = int(before[want[wi] - lo]) == 0
                wi += 1
            depth += int(delta.sum())
            if not len(t):
                break
        return out

    def regions(self, bounds):
        """Static facts for consecutive regions ``bounds[i]:bounds[i+1]``."""
        k = self.k
        t_all = k.op_types
        nreg = len(bounds) - 1
        aclass = E.angle_classes(k)
        streams = {n: k.stream(n) for n in ("qqq0", "qqq1", "qqq2", "qq0", "qq1", "q0")}
        stats = [dict(ops=0, by_name=Counter(), toffoli_like=0, guarded_toffoli=0, zpow=[0, 0, 0], hmr=0,
                      touched=np.zeros(int(k.num_qubits), bool)) for _ in range(nreg)]
        c3 = c2 = c1 = ca = 0
        depth = 0
        for r in range(nreg):
            a, b = bounds[r], bounds[r + 1]
            for lo in range(a, b, self.chunk):
                hi = min(b, lo + self.chunk)
                t = np.asarray(t_all[lo:hi], dtype=np.uint8)
                base = np.where(t == E.PUSH, E.PUSH, t & 0x7F)
                delta = (t == E.PUSH).astype(np.int32) - (base == E.POP).astype(np.int32)
                before = depth + np.concatenate([[0], np.cumsum(delta)[:-1]])
                depth += int(delta.sum())
                s = stats[r]
                s["ops"] += len(t)
                values, counts = np.unique(base, return_counts=True)
                for v, c in zip(values.tolist(), counts.tolist()):
                    s["by_name"][NAMES.get(v, hex(v))] += c
                is_t = np.isin(base, E.TOFFOLI)
                s["toffoli_like"] += int(is_t.sum())
                s["guarded_toffoli"] += int((is_t & ((before > 0) | ((t & 0x80) > 0))).sum())
                s["hmr"] += int((base == E.HMR).sum())
                nz = int((base == E.ZPOW).sum())
                if nz:
                    cls = aclass[ca:ca + nz]
                    for j in range(3):
                        s["zpow"][j] += int((cls == j).sum())
                    ca += nz
                arity = t & 0x30
                n3, n2, n1 = int((arity == 0x30).sum()), int((arity == 0x20).sum()), int((arity == 0x10).sum())
                for name in ("qqq0", "qqq1", "qqq2"):
                    s["touched"][streams[name][c3:c3 + n3]] = True
                for name in ("qq0", "qq1"):
                    s["touched"][streams[name][c2:c2 + n2]] = True
                s["touched"][streams["q0"][c1:c1 + n1]] = True
                c3 += n3; c2 += n2; c1 += n1
        return stats


def _width_profile(path):
    from ssr.tasks.liveness import invoice
    inv = invoice(str(path))
    iv = inv["intervals"]
    nops = inv["num_ops"]
    base = len(inv["registers"])
    if not nops:
        return inv, np.array([0]), np.array([base])
    starts = np.asarray([v[1] for v in iv], dtype=np.int64)
    ends = np.asarray([v[2] + 1 for v in iv], dtype=np.int64)
    events = np.r_[starts, ends, 0, nops]
    delta = np.r_[np.ones(len(iv), np.int32), -np.ones(len(iv), np.int32), 0, 0]
    order = np.argsort(events, kind="stable")
    events, delta = events[order], delta[order]
    groups = np.r_[0, np.flatnonzero(events[1:] != events[:-1]) + 1]
    points = events[groups]
    width = np.cumsum(np.add.reduceat(delta, groups)) + base
    return inv, points, width


def _region_width(points, width, a, b, peak):
    """Max/min live width over ops [a, b) and the number of ops at the global peak."""
    i = max(0, int(np.searchsorted(points, a, side="right")) - 1)
    j = int(np.searchsorted(points, b, side="left"))
    seg_starts = np.maximum(points[i:j], a)
    seg_stops = np.minimum(np.r_[points[i + 1:j], b] if j > i else np.array([b]), b)
    w = width[i:j]
    if not len(w):
        return None
    span = np.maximum(seg_stops - seg_starts, 0)
    live = span > 0
    if not live.any():
        return None
    return dict(max=int(w[live].max()), min=int(w[live].min()), peak_ops=int(span[live & (w == peak)].sum()))


def _wires(mask_list):
    return mask_list if len(mask_list) <= MAX_LISTED_WIRES else mask_list[:MAX_LISTED_WIRES] + ["..."]


def survey_kmb(path, *, regions=None, region_count=16, inputs=("random", 256, 0), outcome="zero",
               products=True, width=True, rotation_eps=None):
    """Survey one KMB. ``inputs``: ``("zero", rows)``, ``("random", rows, seed)``,
    ``("range", register, lo, hi)`` or ``("arrays", {register: values})``."""
    started = time.monotonic()
    path = Path(path)
    digest = sha256(path)
    k = K.read(str(path))
    nops = len(k.op_types)
    st = _Static(k)
    if regions:
        bounds = sorted({0, nops, *[int(a) for a, _, _ in regions], *[int(b) for _, b, _ in regions]})
        flags = st.depth_zero(bounds)
        bad = [c for c in bounds if not flags.get(c, True)]
        if bad:
            raise ValueError(f"region cuts inside a condition block: {bad[:8]}")
        names = {(int(a), int(b)): name for a, b, name in regions}
    else:
        total = sum(int(np.isin(np.asarray(k.op_types[lo:lo + st.chunk]) & 0x7F, E.TOFFOLI).sum())
                    for lo in range(0, nops, st.chunk))
        count = max(1, int(region_count))
        targets = [total * i / count for i in range(1, count)] if total else []
        cuts = st.toffoli_prefix_at_depth0(targets) if targets else []
        bounds = sorted({0, nops, *cuts})
        names = {}
    static = st.regions(bounds)

    mode = inputs[0]
    if mode == "zero":
        rows, cols, input_basis = E.build_inputs(k, "zero", rows=inputs[1] if len(inputs) > 1 else 1)
    elif mode == "random":
        rows, cols, input_basis = E.build_inputs(k, "random", rows=inputs[1], seed=inputs[2])
    elif mode == "range":
        rows, cols, input_basis = E.build_inputs(k, "range", ranges=tuple(inputs[1:4]))
    elif mode == "arrays":
        rows, cols, input_basis = E.build_inputs(k, "arrays", arrays=inputs[1])
    else:
        raise ValueError(f"unknown input mode {mode!r}")
    replay_started = time.monotonic()
    rep = E.Replay(k, rows, cols, outcome=outcome, boundaries=bounds, products=products).run()
    replay_seconds = time.monotonic() - replay_started

    inv = points = widths = None
    if width:
        inv, points, widths = _width_profile(path)
    peak = int(widths[points < nops].max()) if width and nops else None

    product_regions = defaultdict(set)
    first_seen = {}
    region_rows = []
    total_mean = 0.0
    for r in range(len(bounds) - 1):
        a, b = bounds[r], bounds[r + 1]
        s = static[r]
        mean_t = rep.toffoli_rows[r] / rows
        total_mean += mean_t
        log = rep.product_log[r]
        groups = defaultdict(list)
        for index, h, kind in log:
            groups[h].append(index)
            product_regions[h].add(r)
            first_seen.setdefault(h, index)
        repeated = sorted(((len(v), v) for v in groups.values() if len(v) > 1), key=lambda x: (-x[0], x[1][0]))
        zero_entry = set(rep.entry_zero[r])
        touched = s["touched"]
        free = sorted(w for w in zero_entry if not touched[w])
        row = dict(
            index=r, name=names.get((a, b), f"r{r:02d}"), ops=[a, b],
            static=dict(tier=STATIC, ops=s["ops"], toffoli_like=s["toffoli_like"],
                        guarded_toffoli_like=s["guarded_toffoli"],
                        zpow=dict(zip(("clifford", "t_like", "rotation"), s["zpow"])), hmr=s["hmr"],
                        top_ops=dict(s["by_name"].most_common(6))),
            replay=dict(tier=PRESCREEN, mean_charged_toffolis=mean_t,
                        executed_toffoli_ops=rep.toffoli_executed_ops[r],
                        mean_zpow=dict(zip(("clifford", "t_like", "rotation"), [v / rows for v in rep.zpow_rows[r]])),
                        executed_hmr_ops=rep.hmr_ops[r]),
            free_wires=dict(tier=PRESCREEN, zero_at_entry=len(zero_entry), free_count=len(free), free=_wires(free),
                            touched=int(touched.sum())),
        )
        if products:
            row["compute_once"] = dict(
                tier=PRESCREEN, executed=len(log) + rep.zero_products[r], zero_product=rep.zero_products[r],
                nonzero=len(log), distinct=len(groups), repeats=len(log) - len(groups),
                top_repeated=[dict(count=c, ops=v[:12], op_range=[v[0], v[-1]]) for c, v in repeated[:TOP_REPEATS]])
        if width:
            row["width"] = dict(tier=STATIC, **(_region_width(points, widths, a, b, peak) or {}))
        region_rows.append(row)

    zpow_static = [sum(s["zpow"][j] for s in static) for j in range(3)]
    zpow_mean = [sum(rep.zpow_rows[r][j] for r in range(len(bounds) - 1)) / rows for j in range(3)]
    totals = dict(
        static=dict(tier=STATIC, ops=nops, toffoli_like=sum(s["toffoli_like"] for s in static),
                    guarded_toffoli_like=sum(s["guarded_toffoli"] for s in static),
                    zpow=dict(zip(("clifford", "t_like", "rotation"), zpow_static)),
                    hmr=sum(s["hmr"] for s in static)),
        replay=dict(tier=PRESCREEN, mean_charged_toffolis=total_mean,
                    mean_zpow=dict(zip(("clifford", "t_like", "rotation"), zpow_mean)),
                    dirty_reset_rows=rep.dirty, seconds=round(replay_seconds, 2)),
    )
    if rotation_eps:
        from ssr.qhdl.exec import rotation_toffoli_eq
        totals["replay"]["mean_toffoli_equivalent"] = total_mean + rotation_toffoli_eq(zpow_mean[2], zpow_mean[1], rotation_eps)
        totals["replay"]["rotation_eps"] = rotation_eps
    if products:
        cross = sum(1 for v in product_regions.values() if len(v) > 1)
        nonzero = sum(len(x) for x in rep.product_log)
        totals["compute_once"] = dict(tier=PRESCREEN, executed=nonzero + sum(rep.zero_products),
                                      zero_product=sum(rep.zero_products), nonzero=nonzero,
                                      distinct=len(product_regions), repeats=nonzero - len(product_regions),
                                      products_in_several_regions=cross)
    if width:
        totals["width"] = dict(tier=STATIC, header_qubits=int(k.num_qubits), pinned_register_qubits=len(inv["registers"]),
                               peak=peak, peak_operations=int(sum(
                                   max(0, min(int(points[i + 1]) if i + 1 < len(points) else nops, nops) - int(points[i]))
                                   for i in np.flatnonzero(widths == peak) if points[i] < nops)),
                               model=inv["model"], is_global_width_lower_bound=False)
    regs = E.register_qubits(k)
    result = dict(
        schema=SCHEMA, source=dict(name=path.name, sha256=digest, qubits=int(k.num_qubits), bits=int(k.num_bits),
                                   ops=nops, registers=len(k.registers),
                                   quantum_registers={n: len(q) for n, q in list(regs.items())[:24]},
                                   quantum_register_count=len(regs),
                                   quantum_register_qubits=sum(len(q) for q in regs.values())),
        basis=dict(inputs=input_basis, outcome=("zero-draw: every measurement returns 0" if outcome == "zero"
                                                else f"sampled: one fair outcome per row and measurement, seed {outcome}"),
                   rows=rows, product_hash=("exact integer bitset" if rows <= E.EXACT_PRODUCT_ROWS else
                                            "SHA-256 of minimal little-endian product bitset"),
                   regions="caller-supplied" if regions else f"automatic: {len(bounds) - 1} depth-0 cuts, equal static Toffoli-like share"),
        totals=totals, regions=region_rows,
        limits=[
            "Replay figures are local prescreens on the stated rows and measurement model, not official-verifier results.",
            "Zero-draw follows one deterministic history; the official charge is a mean over random measurement outcomes.",
            "Free-wire and compute-once facts hold on the replay rows; with sampled inputs they are not proofs.",
            "Width figures use the conservative interval model; they are not lower bounds for another encoding.",
            "No task cost formula (qubit factor, DQI failure factor, chemistry lambda_eff or modelled preparation) is applied.",
        ],
        seconds=round(time.monotonic() - started, 2),
    )
    if sha256(path) != digest:
        raise ValueError("source changed during survey")
    return result


def survey(source, **kw):
    """Survey a KMB or a family directory; a family gets per-member results and an aggregate."""
    items = members(source)
    if len(items) == 1 and Path(source).is_file():
        return survey_kmb(items[0][1], **kw)
    out = [survey_kmb(p, **kw) for _, p in items]
    agg = dict(
        members=len(out),
        max_qubits=max(r["source"]["qubits"] for r in out),
        sum_static_toffoli_like=sum(r["totals"]["static"]["toffoli_like"] for r in out),
        sum_mean_charged_toffolis=sum(r["totals"]["replay"]["mean_charged_toffolis"] for r in out),
        tiers=dict(static_toffoli_like=STATIC, mean_charged_toffolis=PRESCREEN),
    )
    return dict(schema=SCHEMA, family=Path(source).name, aggregate=agg, members=out)


def summary(result):
    """Short text summary with tiers."""
    if "members" in result:
        a = result["aggregate"]
        lines = [f"family {result['family']}: {a['members']} circuits, max {a['max_qubits']} qubits, "
                 f"static Toffoli-like {a['sum_static_toffoli_like']} [static model], "
                 f"mean charged {a['sum_mean_charged_toffolis']:.4f} [local prescreen]"]
        for r in result["members"]:
            lines.append(_member_line(r))
        return "\n".join(lines)
    return "\n".join([_member_line(result), _region_table(result)])


def _member_line(r):
    s, t = r["source"], r["totals"]
    w = t.get("width", {})
    co = t.get("compute_once", {})
    return (f"{s['name']} sha {s['sha256'][:12]} | {s['qubits']} qubits, {s['ops']} ops | "
            f"Toffoli-like static {t['static']['toffoli_like']} (guarded {t['static']['guarded_toffoli_like']}) [static model] | "
            f"mean charged {t['replay']['mean_charged_toffolis']:.4f} on {r['basis']['rows']} rows [local prescreen] | "
            f"rotations/shot {t['replay']['mean_zpow']['rotation']:.3f}, T-like/shot {t['replay']['mean_zpow']['t_like']:.3f} | "
            f"width peak {w.get('peak')} over {w.get('peak_operations')} ops [static model] | "
            f"Toffolis executed {co.get('executed')}, zero-product {co.get('zero_product')}, distinct nonzero {co.get('distinct')} [local prescreen]"
            + _small_sample_note(r))


# Rows below which a zero-product count is flagged: on rare-event circuits (DQI selectors fire on ~1% of shots)
# 64 rows overstated "dead" products about 500x against a 22,016-row census.
SMALL_SAMPLE_ROWS = 20000


def _small_sample_note(r):
    co = r["totals"].get("compute_once", {})
    rows = r["basis"].get("rows") or 0
    if co.get("zero_product") and rows < SMALL_SAMPLE_ROWS:
        return (f" | CAUTION: zero-product on {rows} rows is an upper bound on dead products; rare-event gates need "
                f">= {SMALL_SAMPLE_ROWS} rows from the task's own input distribution before any deletion")
    return ""


def _region_table(r):
    head = f"{'region':>7} {'ops':>23} {'static T':>9} {'mean T':>11} {'zeroP':>6} {'distinct':>9} {'repeats':>8} {'maxW':>5} {'free':>5}"
    lines = [head]
    for g in r["regions"]:
        co = g.get("compute_once", {})
        lines.append(f"{g['name']:>7} {str(g['ops']):>23} {g['static']['toffoli_like']:>9} "
                     f"{g['replay']['mean_charged_toffolis']:>11.4f} {co.get('zero_product', '-'):>6} {co.get('distinct', '-'):>9} {co.get('repeats', '-'):>8} "
                     f"{g.get('width', {}).get('max', '-'):>5} {g['free_wires']['free_count']:>5}")
    return "\n".join(lines)
