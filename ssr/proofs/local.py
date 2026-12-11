"""Bind local theorems to full emitted KMBs."""
from pathlib import Path
from tempfile import TemporaryDirectory

from ssr.components.common import K, sha
from ssr.components.materialize import stream_edits


def require_child(source, script, child_sha256):
    with TemporaryDirectory() as tmp:
        expected = Path(tmp) / "expected.kmb"
        stream_edits(K.read(str(source)), script, expected)
        if sha(expected) != child_sha256:
            raise ValueError("child differs from the reconstructed edit")
