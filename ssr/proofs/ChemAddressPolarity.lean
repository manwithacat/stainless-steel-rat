import Std

namespace Rat.ChemAddressPolarity

/-- In f(x) = base ⊕ x·slope, complementing x adds slope to base.
    This preserves the full XOR load on an arbitrary incoming word bit. -/
theorem cofactor (x base slope incoming : Bool) :
    (incoming ^^ ((base ^^ slope) ^^ ((!x) && slope))) =
      (incoming ^^ (base ^^ (x && slope))) := by
  cases x <;> cases base <;> cases slope <;> cases incoming <;> decide

theorem restore (x : Bool) : !(!x) = x := by cases x <;> decide

end Rat.ChemAddressPolarity
#print axioms Rat.ChemAddressPolarity.cofactor
#print axioms Rat.ChemAddressPolarity.restore
