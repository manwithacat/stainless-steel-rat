"""DIMACS export and model replay for the signed synthesis encoding.

``solve_schedule`` builds its constraints through ``Equations``, whose
solver is CryptoMiniSat with native XOR clauses. This module swaps in a
recording solver so the identical encoding can be written as plain CNF
for an external proof-producing solver (CaDiCaL, kissat). XOR clauses
are split into chains of at most four variables with fresh auxiliary
variables numbered after the encoding's own variables, so a model's
values on the original variables decode unchanged.

Replay: build the same encoding again with ``model`` set. The recording
solver then answers ``solve`` with that assignment, and ``solve_schedule``
decodes frames, events, phases and exports exactly as for its own solver.
The CNF hash of both builds must agree.
"""

from contextlib import contextmanager
from hashlib import sha256
from itertools import product
import os
import tempfile

from ssr.components import signed_synthesis


def xor_cnf(variables, rhs, fresh, cut=4):
    """Yield CNF clauses for XOR(variables) == rhs; ``fresh()`` returns a new variable."""
    parity = bool(rhs)
    counts = {}
    for literal in variables:
        if literal < 0:
            parity = not parity
        var = abs(literal)
        counts[var] = counts.get(var, 0) ^ 1
    terms = [var for var, odd in counts.items() if odd]
    while len(terms) > cut:
        head, terms = terms[:cut - 1], terms[cut - 1:]
        link = fresh()
        yield from _small_xor([*head, link], False)
        terms.append(link)
    if not terms:
        if parity:
            yield []
        return
    yield from _small_xor(terms, parity)


def _small_xor(terms, parity):
    for signs in product((False, True), repeat=len(terms)):
        # Forbid each assignment with the wrong parity. signs[i] True means x_i = 1.
        if sum(signs) % 2 != parity:
            yield [-t if s else t for t, s in zip(terms, signs)]


class RecordingSolver:
    """Minimal pycryptosat stand-in that streams clauses to a temporary file."""

    def __init__(self, owner, model=None):
        self.owner = owner
        self.model = model
        self.clauses = 0
        self.xors = []
        handle, self.body_path = tempfile.mkstemp(suffix=".cnf.body")
        self.body = os.fdopen(handle, "w")

    def add_clause(self, literals):
        self.body.write(" ".join(map(str, literals)) + " 0\n")
        self.clauses += 1

    def add_xor_clause(self, variables, rhs):
        self.xors.append((tuple(variables), bool(rhs)))

    def solve(self, assumptions=None, time_limit=None):
        if assumptions:
            raise ValueError("the recording solver does not take assumptions")
        if self.model is None:
            return None, None
        return True, self.model

    def write(self, path):
        """Write DIMACS; return (variables, clauses, sha256)."""
        counter = [self.owner.variables]

        def fresh():
            counter[0] += 1
            return counter[0]

        for variables, rhs in self.xors:
            for clause in xor_cnf(variables, rhs, fresh):
                self.add_clause(clause)
        self.xors = []
        self.body.close()
        digest = sha256()
        header = f"p cnf {counter[0]} {self.clauses}\n".encode()
        digest.update(header)
        with open(path, "wb") as out, open(self.body_path, "rb") as body:
            out.write(header)
            while chunk := body.read(1 << 22):
                digest.update(chunk)
                out.write(chunk)
        os.unlink(self.body_path)
        return counter[0], self.clauses, digest.hexdigest()


def read_model(path, variables):
    """Read a SAT-competition solver output into a pycryptosat-style tuple."""
    values = [None] + [False] * variables
    status = None
    with open(path) as handle:
        for line in handle:
            if line.startswith("s "):
                status = line.split(None, 1)[1].strip()
            elif line.startswith("v "):
                for token in line.split()[1:]:
                    literal = int(token)
                    if literal and abs(literal) <= variables:
                        values[abs(literal)] = literal > 0
    return status, tuple(values)


@contextmanager
def recording(model=None):
    """Route ``signed_synthesis.Equations`` through a recording solver.

    Yields a list that receives each ``Equations`` instance built inside
    the context. Without a model every solve reports a timeout.
    """
    built = []
    original = signed_synthesis.Equations

    class Recorded(original):
        def __init__(self):
            self.variables = 0
            self.solver = RecordingSolver(self, model)
            built.append(self)

    signed_synthesis.Equations = Recorded
    try:
        yield built
    finally:
        signed_synthesis.Equations = original
