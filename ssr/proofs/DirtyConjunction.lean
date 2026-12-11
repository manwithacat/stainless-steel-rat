/-
  Independently proved four-wire specialization of the dirty-predicate
  conjunction described in Lean-QuantumAlg. See docs/LEAN.md for provenance.
  X, CX and CCX act as exact basis permutations with zero added phase.
-/
namespace DirtyConjunction

def original (a b work target : Bool) :=
  let w := xor work a
  let t := xor target (w && b)
  let w := xor w a
  (w, xor t (w && b))

theorem correct (a b work target : Bool) :
    original a b work target = (work, xor target (a && b)) := by
  cases a <;> cases b <;> cases work <;> cases target <;> rfl

end DirtyConjunction
