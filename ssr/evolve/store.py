# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""The Rat's append-only store, holding genomes instead of KMB states.

:class:`GenomeStore` is :class:`ssr.core.store.StateStore` with one change of
object kind: objects are canonical genome JSON files ``objects/<sha>.json``
instead of ``objects/<sha>.kmb``. Context binding, evaluation receipts
(``evaluations/``, keyed by object, context and level) and the event journal
(``events/``) are inherited unchanged, as are their format strings.
``StateStore`` names the ``.kmb`` suffix inline in ``add_state`` and
``get_state``, so those two methods are overridden here, and ``append_event``
starts from the next free sequence (same records). No existing Rat behaviour
changes; a ``suffix`` argument on ``StateStore`` would make the first two
overrides unnecessary.
"""
from __future__ import annotations

import json
from pathlib import Path

from ssr.core.store import StateStore, _canonical, _require_regular_nonsymlink, _sha256

from .genome import Genome


class GenomeStore(StateStore):
    """Content-addressed genomes, evaluation receipts and an append-only journal."""

    SUFFIX = ".json"

    def _object_path(self, digest: str) -> Path:
        return self.objects / f"{self._validate_sha(digest)}{self.SUFFIX}"

    def put_bytes(self, data: bytes) -> dict:
        """Store canonical genome bytes under their SHA-256; existing objects are verified."""
        Genome.from_bytes(data)
        digest = _sha256(data)
        target = self._object_path(digest)
        created = True
        try:
            with target.open("xb") as stream:
                stream.write(data)
        except FileExistsError:
            created = False
            _require_regular_nonsymlink(target)
            if target.read_bytes() != data:
                raise ValueError("content-addressed genome is tampered")
        return {"sha256": digest, "path": str(target), "nbytes": len(data), "created": created}

    def add_state(self, path):
        """Store a genome file (canonical JSON) read from ``path``."""
        source = Path(path).absolute()
        _require_regular_nonsymlink(source)
        return self.put_bytes(source.read_bytes())

    def get_state(self, state_sha: str) -> bytes:
        path = self._object_path(state_sha)
        _require_regular_nonsymlink(path)
        data = path.read_bytes()
        if _sha256(data) != state_sha:
            raise ValueError("content-addressed genome failed SHA-256 verification")
        return data

    def get_genome(self, state_sha: str) -> Genome:
        return Genome.from_bytes(self.get_state(state_sha))

    def has(self, state_sha: str) -> bool:
        return self._object_path(state_sha).exists()

    def append_event(self, kind: str, payload: dict) -> dict:
        """The base journal append, started from the next free sequence instead of zero.

        ``StateStore.append_event`` probes every earlier sequence number on each
        append (quadratic over a long run). This keeps its record format and its
        exclusive-create retry, so an event is still never overwritten.
        """
        if not isinstance(kind, str) or not kind or "\x00" in kind:
            raise ValueError("kind must be a non-empty string")
        if not isinstance(payload, dict):
            raise TypeError("payload must be a JSON object")
        payload = json.loads(_canonical(payload).decode("utf-8"))
        sequence = getattr(self, "_next_event", None)
        if sequence is None:
            sequence = sum(1 for _ in self.events.glob("*.json"))
        while True:
            path = self.events / f"{sequence:020d}.json"
            event = {"format": "qhdl-circuit-mouse-event-v1", "sequence": sequence,
                     "context_sha256": self.context_sha256, "kind": kind, "payload": payload}
            try:
                with path.open("xb") as stream:
                    stream.write(_canonical(event))
                self._next_event = sequence + 1
                return event
            except FileExistsError:
                sequence += 1

    def evaluation_path(self, state_sha: str, level: str) -> Path:
        return self._evaluation_path(state_sha, self._level(level))

    def event_path(self, sequence: int) -> Path:
        return self.events / f"{int(sequence):020d}.json"
