import Std

namespace Rat.ChemResidentParity

/-- Moving a resident bit into a streamed control adds its gated contribution
    to precisely the same output fanout, for either incoming output value. -/
theorem fold (bank stream resident incoming : Bool) :
    (incoming ^^ (bank && (stream ^^ resident))) =
      ((incoming ^^ (bank && stream)) ^^ (bank && resident)) := by
  cases bank <;> cases stream <;> cases resident <;> cases incoming <;> decide

theorem restore (stream resident : Bool) : ((stream ^^ resident) ^^ resident) = stream := by
  cases stream <;> cases resident <;> decide

end Rat.ChemResidentParity
#print axioms Rat.ChemResidentParity.fold
#print axioms Rat.ChemResidentParity.restore
