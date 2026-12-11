import Mathlib.Analysis.Matrix.Normed
import Mathlib.Tactic.Ring

namespace Rat.RowProjection

variable {I K : Type*} [Fintype I] [Fintype K]

/-- Moving one deleted row's weight to the retained rows leaves its weight
times the residual of the row approximation, in each packed coordinate. -/
theorem delete_residual (p w : ℝ) (original projection basis : K → ℝ) :
    w*p + (∑ k, original k * basis k) -
        (∑ k, (original k + w*projection k) * basis k) =
      w*(p - ∑ k, projection k * basis k) := by
  simp only [add_mul, Finset.sum_add_distrib, mul_assoc, ← Finset.mul_sum]
  ring

/-- Every other redistribution adds a nonnegative squared residual when the
deleted row's unexplained component is orthogonal to every retained row. -/
theorem least_squares (d : I → ℝ) (basis : K → I → ℝ) (w : ℝ) (delta : K → ℝ)
    (orth : ∀ k, ∑ i, d i * basis k i = 0) :
    w^2 * (∑ i, (d i)^2) ≤ ∑ i, (w*d i + ∑ k, delta k * basis k i)^2 := by
  have cross : (∑ i, d i * (∑ k, delta k * basis k i)) = 0 := by
    calc
      _ = ∑ i, ∑ k, delta k * (d i * basis k i) := by
        apply Finset.sum_congr rfl
        intro i _
        rw [Finset.mul_sum]
        apply Finset.sum_congr rfl
        intro k _
        ring
      _ = 0 := by
        rw [Finset.sum_comm]
        simp only [← Finset.mul_sum, orth, mul_zero, Finset.sum_const_zero]
  have expand : (∑ i, (w*d i + ∑ k, delta k*basis k i)^2) =
      w^2*(∑ i, (d i)^2) + (∑ i, (∑ k, delta k*basis k i)^2) := by
    calc
      _ = ∑ i, (w^2*(d i)^2 + 2*w*(d i*(∑ k,delta k*basis k i)) +
                (∑ k, delta k*basis k i)^2) := by
        apply Finset.sum_congr rfl
        intro i _
        ring
      _ = _ := by simp only [Finset.sum_add_distrib, ← Finset.mul_sum, cross, mul_zero, add_zero]
  rw [expand]
  exact le_add_of_nonneg_right (Finset.sum_nonneg fun i _ => sq_nonneg _)

end Rat.RowProjection
