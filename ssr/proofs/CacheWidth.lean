import Std
namespace Rat.CacheWidth

-- The traversal uses a cache of c qubits and d-h uncached products on a path.
-- If h of the path's products are cached, they must cover its width excess.
theorem mandatory (c d h capacity : Nat) (valid : c + (d - h) ≤ capacity) :
    c + d - capacity ≤ h := by omega

-- Adding c residents can release at most c stack positions on any path.
theorem minimum (c d h : Nat) (distinct : h ≤ c) :
    d ≤ c + (d - h) := by omega

-- Prefix closure makes that width inequality actionable: any cached member
-- of a path entails all earlier nontrivial products along that path.
theorem first_cached {n : Nat} (live : Nat → Prop)
    (closed : ∀ i, live (i+1) → live i) (hn : live n) :
    ∀ i, i ≤ n → live i := by
  induction n with
  | zero =>
    intro i hi
    have : i = 0 := by omega
    simpa [this] using hn
  | succ n ih =>
    intro i hi
    by_cases h : i = n + 1
    · simpa [h] using hn
    · exact ih (closed n hn) i (by omega)

end Rat.CacheWidth
