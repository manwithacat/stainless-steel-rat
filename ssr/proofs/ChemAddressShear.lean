import Std

namespace Rat.ChemAddressShear

/-- The slope of the target cofactor also contributes at the control bit.
    The identity holds for arbitrary incoming word values. -/
theorem cofactor (x c base slope incoming : Bool) :
    (incoming ^^ ((base ^^ (c && slope)) ^^ ((x ^^ c) && slope))) =
    (incoming ^^ (base ^^ (x && slope))) := by
  cases x <;> cases c <;> cases base <;> cases slope <;> cases incoming <;> decide

theorem restore (x c : Bool) : ((x ^^ c) ^^ c) = x := by
  cases x <;> cases c <;> decide

end Rat.ChemAddressShear
#print axioms Rat.ChemAddressShear.cofactor
#print axioms Rat.ChemAddressShear.restore
