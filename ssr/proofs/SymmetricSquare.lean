import Std

namespace Rat.SymmetricSquare

private def row (f : Nat → Nat → Nat) (i : Nat) (xs : List Nat) : Nat :=
  (xs.map (f i)).sum

private def rows (f : Nat → Nat → Nat) (xs ys : List Nat) : Nat :=
  (xs.map (fun i => row f i ys)).sum

private theorem extend (f : Nat → Nat → Nat) (sym : ∀ i j, f i j = f j i)
    (xs : List Nat) (j : Nat) (ys : List Nat) :
    rows f xs (j :: ys) = row f j xs + rows f xs ys := by
  induction xs with
  | nil => simp [row, rows]
  | cons i xs ih =>
    change (f i j + row f i ys) + rows f xs (j :: ys) =
      (f j i + row f j xs) + (row f i ys + rows f xs ys)
    rw [ih, sym i j]
    omega

/-- Accumulate each diagonal once, and each unordered off-diagonal pair twice. -/
def triangular (f : Nat → Nat → Nat) : List Nat → Nat
  | [] => 0
  | i :: xs => f i i + 2 * row f i xs + triangular f xs

private theorem ordered_eq (f : Nat → Nat → Nat) (sym : ∀ i j, f i j = f j i)
    (xs : List Nat) : rows f xs xs = triangular f xs := by
  induction xs with
  | nil => rfl
  | cons i xs ih =>
    change (f i i + row f i xs) + rows f xs (i :: xs) =
      f i i + 2 * row f i xs + triangular f xs
    rw [extend f sym, ih]
    omega

/-- Both copies of a bit product are discarded when its column lies below the cutoff.
Above the cutoff both copies have the same weight in the retained integer word. -/
def term (bits : Nat → Bool) (drop i j : Nat) : Nat :=
  if bits i && bits j && decide (drop ≤ i+j) then 2^(i+j-drop) else 0

theorem truncated_square (bits : Nat → Bool) (drop : Nat) (xs : List Nat) :
    (xs.map (fun i => (xs.map (term bits drop i)).sum)).sum =
      triangular (term bits drop) xs := by
  apply ordered_eq
  intro i j
  simp only [term, Bool.and_comm (bits i) (bits j), Nat.add_comm i j]

end Rat.SymmetricSquare
