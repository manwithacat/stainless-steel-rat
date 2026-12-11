"""Elaborate the dirty-conjunction identity against the decoded operations."""
from pathlib import Path
from ssr.components import view
from ssr.components.common import sha
from ssr.rules.dirty_conjunction import interface, replacement
from .check_fanout import operations
from .local import require_child


def certificate(source, child, receipt):
    if (receipt["status"] != "constructed" or sha(source) != receipt["source_sha256"]
            or sha(child) != receipt["materialization"]["child_sha256"]):
        raise ValueError("dirty-conjunction receipt does not match the KMBs")
    start = receipt["start"]
    old = view.window(source, start, start + 4)["records"]
    if [row["code"] for row in old] != [0x21, 0x31, 0x21, 0x31]:
        raise ValueError("unexpected dirty-conjunction operations")
    wires = interface(*(row["q"] for row in old))
    if not wires:
        raise ValueError("invalid dirty-conjunction wiring")
    require_child(source, replacement(start, wires), sha(child))
    new = view.window(child, start, start + 1)["records"]
    a, b, work, target = names = [f"w{i}" for i in wires]
    params = " ".join(names)
    lines = [Path(__file__).with_name("DirtyConjunction.lean").read_text()]
    for name, rows in (("parent", old), ("emitted", new)):
        lines += [f"def {name} ({params} : Bool) : Bool × Bool :=", *operations(rows),
                  f"  ({work}, {target})"]
    # CCX controls may be swapped independently at either source occurrence.
    lines += [f"theorem concrete ({params} : Bool) : parent {params} = emitted {params} := by",
              f"  simpa [parent, emitted, DirtyConjunction.original, Bool.and_comm] using "
              f"(DirtyConjunction.correct {a} {b} {work} {target})", "#print axioms concrete"]
    return "\n".join(lines) + "\n"
