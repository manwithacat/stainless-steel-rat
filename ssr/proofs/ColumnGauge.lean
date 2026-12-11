import Mathlib.Data.Matrix.Mul
import Mathlib.Tactic.Ring

namespace Rat.ColumnGauge

/-- A single plane rotation preserves a bilinear pairing between two rows. -/
theorem pair_dot {F : Type*} [CommRing F] (c s x y u v : F) (unit : c*c + s*s = 1) :
    (c*x - s*y)*(c*u - s*v) + (s*x + c*y)*(s*u + c*v) = x*u + y*v := by
  calc
    _ = (c*c + s*s) * (x*u + y*v) := by ring
    _ = _ := by rw [unit, one_mul]

/-- Include the offset as another row of A. The same orthogonal transformation
then preserves its norm and its cross terms with every physical weight row. -/
theorem row_gram {F i j : Type*} [CommRing F] [Fintype j] [DecidableEq j]
    (A : Matrix i j F) (O : Matrix j j F) (orth : O * O.transpose = 1) :
    (A * O) * (A * O).transpose = A * A.transpose := by
  calc
    _ = A * (O * O.transpose) * A.transpose := by
      rw [Matrix.transpose_mul]
      simp only [Matrix.mul_assoc]
    _ = _ := by rw [orth, Matrix.mul_one]

end Rat.ColumnGauge
