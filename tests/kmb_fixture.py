"""Kickmix-free helper: write an authored op list as a version-2 KMB (shared by 0.5 tests)."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ssr.qhdl import edit as EDIT
from ssr.qhdl import kmb as KMB


def write_kmb(path: Path, ops: list[str], num_qubits: int = 6, num_bits: int = 1,
              registers: tuple = ()) -> Path:
    records = [EDIT.parse_op(text) for text in ops]
    streams: dict[str, list[int]] = {name: [] for name in
                                     ("qqq0", "qqq1", "qqq2", "qq0", "qq1", "q0", "b0", "bc")}
    codes: list[int] = []
    angles = bytearray()
    for record in records:
        code = int(record["code"])
        codes.append(code)
        if "copy" in record:
            raise AssertionError("fixture helper accepts only explicit ops")
        cls = code & 0x30
        names = {0x30: ("qqq0", "qqq1", "qqq2"), 0x20: ("qq0", "qq1"), 0x10: ("q0",)}.get(cls, ())
        for name, q in zip(names, record.get("q", ())):
            streams[name].append(int(q))
        if code & 0x40:
            streams["b0"].append(int(record["b0"]))
        if code & 0x80:
            streams["bc"].append(int(record["bc"]))
        if (code & 0x7F) == 0x13:
            angles.extend(record["angle_literal"])
    KMB.write_kmb(
        str(path), np.asarray(codes, dtype=np.uint8),
        {name: np.asarray(values, dtype=np.uint32) for name, values in streams.items()},
        bytes(angles), registers=registers, num_qubits=num_qubits, num_bits=num_bits,
    )
    return path
