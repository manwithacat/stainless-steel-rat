import Mathlib.Data.Matrix.Mul
import Mathlib.Tactic.Ring

namespace Rat.OneBodyProjector

variable {F I : Type*} [CommRing F] [Fintype I]

private theorem projector_pair (u v : I → F) :
    (∑ i, ∑ j, (u i * u j) * (v i * v j)) = (∑ i, u i * v i)^2 := by
  rw [pow_two, Finset.sum_mul]
  apply Finset.sum_congr rfl
  intro i _
  rw [Finset.mul_sum]
  apply Finset.sum_congr rfl
  intro j _
  ring

/-- Squared Frobenius residual after replacing a row projector, with a fixed
matched eigenvalue. Require both rows to be normalized in the real application. -/
theorem residual_after_move (E : I → I → F) (u v : I → F) (w : F)
    (hu : ∑ i, u i * u i = 1) (hv : ∑ i, v i * v i = 1) :
    (∑ i, ∑ j, (E i j + w * (u i * u j - v i * v j))^2) =
      (∑ i, ∑ j, (E i j)^2) +
      2*w*((∑ i, ∑ j, E i j * (u i*u j)) - (∑ i, ∑ j, E i j * (v i*v j))) +
      w^2*(2 - 2*(∑ i, u i*v i)^2) := by
  calc
    _ = ∑ i, ∑ j, ((E i j)^2 + 2*w*(E i j*(u i*u j) - E i j*(v i*v j)) +
        w^2*((u i*u j)*(u i*u j) + (v i*v j)*(v i*v j) - 2*((u i*u j)*(v i*v j)))) := by
          apply Finset.sum_congr rfl
          intro i _
          apply Finset.sum_congr rfl
          intro j _
          ring
    _ = _ := by
      simp only [Finset.sum_add_distrib, Finset.sum_sub_distrib, ← Finset.mul_sum]
      rw [projector_pair u u, projector_pair v v, projector_pair u v, hu, hv]
      ring

end Rat.OneBodyProjector
