"""Bound single-signal reloads for a selected family of simultaneous read sets."""

from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path


def check(capacity, reads):
    if type(capacity) is not int or capacity < 0:
        raise ValueError("capacity must be a nonnegative integer")
    if not isinstance(reads, list):
        raise ValueError("reads must be a list of simultaneous signal-ID lists")
    positions = {}
    masks = []
    for signals in reads:
        if not isinstance(signals, list) or any(
            type(v) is not int or v < 0 for v in signals
        ):
            raise ValueError(
                "each read set must contain nonnegative integer signal IDs"
            )
        mask = 0
        for v in signals:
            mask |= 1 << positions.setdefault(v, len(positions))
        masks.append(mask)
    largest = max((v.bit_count() for v in masks), default=0)
    result = dict(
        capacity=capacity,
        read_sets=len(masks),
        distinct_signals=len(positions),
        largest_request=largest,
        evidence="static model",
    )
    if largest > capacity:
        return dict(result, status="request_exceeds_capacity")
    pair = min(((a | b).bit_count() for a, b in combinations(masks, 2)), default=0)
    triple = min(
        ((a | b | c).bit_count() for a, b, c in combinations(masks, 3)), default=0
    )
    gaps = max(0, len(masks) - 1)
    two, last = divmod(gaps, 2)
    pair_charge = max(0, pair - capacity)
    after_prefill = max(
        gaps * pair_charge, two * max(0, triple - capacity) + last * pair_charge
    )
    compulsory = max(0, len(positions) - capacity)
    return dict(
        result,
        status="bounded",
        min_pair_union=pair,
        min_triple_union=triple,
        loads_after_free_prefill_lower_bound=after_prefill,
        reload_lower_bound=max(0, after_prefill - compulsory),
    )


def run(args):
    from ssr.tasks.cli import write

    data = Path(args.reads).read_bytes()
    spec = json.loads(data)
    if not isinstance(spec, dict):
        raise ValueError("expected a cache model object")
    model = spec.get("model", "literal")
    if model == "linear-epochs":
        from ssr.workbench.linear_cache_bound import check_epochs

        result = check_epochs(spec.get("epochs"))
    elif model == "literal" and {"capacity", "reads"} <= spec.keys():
        result = check(spec["capacity"], spec["reads"])
    else:
        raise ValueError("expected literal capacity/reads or linear-epochs model")

    result["reads_sha256"] = sha256(data).hexdigest()
    write(args.out, result)
    return result
