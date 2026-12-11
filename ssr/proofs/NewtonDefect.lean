/-
  Independent integer formulation inspired by the Tau Ceti contributors'
  Matrix.one_sub_transpose_newtonSchulz_mul_self (jcguu95, Apache-2.0).
  It includes a signed discrepancy for an implemented fixed-point step.
-/
import Std

namespace Rat.Newton

/-- D scales the exact squared residual; Y and Z use a common fractional width. -/
def defect (D X Y : Int) : Int := D - X * Y * Y

/-- Signed discrepancy of the implemented next word Z from the exact update. -/
def discrepancy (D X Y Z : Int) : Int :=
  Y * (3*D - X*Y*Y) - 2*D*Z

theorem implemented_defect (D X Y Z : Int) :
    4 * D^2 * defect D X Z =
    (defect D X Y)^2 * (3*D + defect D X Y) +
    X * discrepancy D X Y Z * (2*Y*(3*D-X*Y*Y) - discrepancy D X Y Z) := by
  unfold defect discrepancy
  grind

/-- The exact-update formula alone already fails for rounded positive words. -/
example : 4 * (4 : Int)^2 * defect 4 1 1 ≠
    (defect 4 1 1)^2 * (3*4 + defect 4 1 1) := by decide

#print axioms implemented_defect
end Rat.Newton
