import Std

namespace Rat.Newton

/-- Difference between squared errors before and after subtracting a scaled correction. -/
theorem offset_gain (scale word target offset : Int) :
    (scale * word - target)^2 - (scale * (word - offset) - target)^2 =
      (scale * offset) * (2 * (scale * word - target) - scale * offset) := by
  grind

/-- A positive preload correction helps precisely on the side indicated by the original error. -/
theorem offset_improves_iff (scale word target offset : Int) (h : 0 < scale * offset) :
    (scale * (word - offset) - target)^2 ≤ (scale * word - target)^2 ↔
      scale * offset ≤ 2 * (scale * word - target) := by
  have gain := offset_gain scale word target offset
  constructor
  · intro improved
    by_cases small : scale * offset ≤ 2 * (scale * word - target)
    · exact small
    · have neg := Int.mul_neg_of_pos_of_neg h (show 2 * (scale * word - target) - scale * offset < 0 by omega)
      omega
  · intro enough
    have pos := Int.mul_nonneg (Int.le_of_lt h) (show 0 ≤ 2 * (scale * word - target) - scale * offset by omega)
    omega

/-- A fixed offset on an already exact residual increases its squared error. -/
example : (1 * ((4 : Int) - 1) - 4)^2 > (1 * (4 : Int) - 4)^2 := by decide

#print axioms offset_improves_iff
end Rat.Newton
