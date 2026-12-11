/-
  A reachable-state CCX substitution. The hypothesis is checked for the
  specific parent dataflow at the nominated site. The target is arbitrary.
  All four replacement forms are Boolean toggles with zero added phase.
-/
import Std.Tactic.BVDecide

namespace ProductReuse
theorem correct (a b replacement t : Bool) (h : (a && b) = replacement) :
    xor t (a && b) = xor t replacement := by rw [h]
#print axioms correct
end ProductReuse
