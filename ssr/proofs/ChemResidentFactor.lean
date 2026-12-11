import Std

namespace Rat.ChemResidentFactor

/-- Grouping address factors into a reusable conjunction preserves its value. -/
theorem regroup (left right : List Bool) :
    (left ++ right).all id = (left.all id && right.all id) := by
  simp

/-- In either measurement branch the correction made with the two live
    factors cancels the sign introduced by measuring their conjunction. -/
theorem release (left right : List Bool) (outcome sign : Bool) :
    ((sign ^^ (outcome && (left ++ right).all id)) ^^
       (outcome && (left.all id && right.all id))) = sign := by
  rw [regroup]
  cases sign <;> cases outcome <;> cases left.all id <;> cases right.all id <;> decide

end Rat.ChemResidentFactor
#print axioms Rat.ChemResidentFactor.regroup
#print axioms Rat.ChemResidentFactor.release
