import Std

namespace Rat.PartialAccumulator

/-- Hoist address-only terms of a truncated subtracting accumulator into a
lookup word. Each term already includes its own integer shift or truncation. -/
theorem hoist (start modulus : Int) (low high : List Int) :
    ((start - high.sum) % modulus - low.sum) % modulus =
    (start - (low ++ high).sum) % modulus := by
  have hs : (low ++ high).sum = low.sum + high.sum := by
    induction low with
    | nil => simp
    | cons a tail ih => simp [ih, Int.add_assoc]
  rw [Int.sub_emod ((start - high.sum) % modulus), Int.emod_emod, ← Int.sub_emod, hs]
  congr 1
  omega

end Rat.PartialAccumulator
