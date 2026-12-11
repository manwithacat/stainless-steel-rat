"""Check the two promised word batches, including private phases, at each loader."""

from collections import Counter
from hashlib import sha256
from ssr.components.common import K
from ssr.proofs.loader_table import read_layout
from ssr.rules.address_affine import expression
from ssr.workbench.cache_search import insert


def trace(k, selection, words, rows, incoming, paired=False, limit=0):
    """Pack the reverse batch above the forward batch when paired."""
    lanes = 2 if paired else 1
    mask = (1 << (rows * lanes)) - 1
    values = [0] * k.num_qubits
    for i, q in enumerate(selection):
        column = sum(1 << a for a in range(rows) if (a >> i) & 1)
        values[q] = column | (column << rows) if paired else column
    initial = values.copy()
    for q, column in zip(words, incoming, strict=True):
        values[q] = column
    history = {}
    if paired:
        for v in [mask, *values]:
            insert(history, v)
    dec = K.Decoder(k)
    signs = {}
    counts = Counter()
    examples = []
    for pos, op in enumerate(k.op_types.tolist()):
        qs = dec.qubits(pos)
        if len(set(qs)) != len(qs) or any(q >= k.num_qubits for q in qs):
            raise ValueError(f"invalid operand at {pos}")
        if op == K.INFO_TAG:
            continue
        if op in (0x11, 0x21, 0x31):
            toggle = mask
            for q in qs[:-1]:
                toggle &= values[q]
            if op == 0x31 and paired:
                # Independent even with every earlier toggle retained implies
                # independence on the smaller set of currently available wires.
                if insert(history, toggle):
                    counts["new_independent_product"] += 1
                else:
                    controls = expression(values, qs[-1], toggle, mask)
                    if controls is None:
                        counts["dependent_on_history_only"] += 1
                    else:
                        counts["affine_on_live_wires"] += 1
                        if len(examples) < limit:
                            examples.append(
                                dict(
                                    op=pos,
                                    wires=[q for q in controls if q != k.num_qubits],
                                    inverted=k.num_qubits in controls,
                                )
                            )
            values[qs[-1]] ^= toggle
        elif op == K.HMR:
            record = int(dec.s["b0"][dec.cb[pos]])
            if record >= k.num_bits or signs.get(record, 0):
                raise ValueError(f"invalid measurement or unrepaired phase at {pos}")
            signs[record] = values[qs[0]]
            values[qs[0]] = 0
        elif op == 0xA0:
            record = int(dec.s["bc"][dec.cc[pos]])
            if record not in signs:
                raise ValueError(f"uninitialised correction at {pos}")
            signs[record] ^= values[qs[0]] & values[qs[1]]
        else:
            raise ValueError(f"unsupported transition instruction {op:#x} at {pos}")
    if any(signs.values()):
        raise ValueError("unrepaired private phase at loader exit")
    if any(v != initial[q] for q, v in enumerate(values) if q not in words):
        raise ValueError("selection or scratch was not restored")
    return [values[q] for q in words], counts, examples


def audit(paths, hashes, rows, limit, *, arbitrary_words=False):
    previous = None
    reports = []
    layout = None
    for path in paths:
        k, regs, selection, words = read_layout(path, rows)
        if len({len(w) for name, w in regs if name.startswith("word_")}) != 1:
            raise ValueError("all word registers must have the same width")
        if layout is None:
            layout = dict(regs)
            previous = [0] * len(words)
        if layout != dict(regs):
            raise ValueError(f"public layout changed in {path.name}")
        current, _, _ = trace(k, selection, words, rows, previous)
        input_batch = [a | (b << rows) for a, b in zip(previous, current)]
        doubled, counts, examples = trace(
            k, selection, words, rows, input_batch, True, limit
        )
        if doubled != [b | (a << rows) for a, b in zip(previous, current)]:
            raise ValueError(f"reverse word batch differs in {path.name}")
        digest = sha256(
            b"".join(v.to_bytes((rows + 7) // 8, "little") for v in current)
        ).hexdigest()
        reports.append(
            dict(
                file=path.name,
                source_sha256=hashes[path.name],
                counts=dict(counts),
                examples=examples,
                forward_columns_sha256=digest,
            )
        )
        if arbitrary_words:
            from .word_oracle import check
            result = check(k, selection, words, rows, [a ^ b for a, b in zip(previous, current)])
            reports[-1]["arbitrary_words"] = result
        previous = current
    return dict(
        schema="ssr-loader-transitions/1",
        rows=rows,
        loaders=reports,
        registers=layout,
        npz_sha256=hashes["submission.npz"],
        task_admission="NOT_RUN",
        scope="Forward batch from zero and its reverse at every legal address, with independent private measurement signs.",
    )
