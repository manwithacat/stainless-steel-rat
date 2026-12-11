import Std

namespace Rat.AddressPolynomial

/-- Positive-polarity Boolean polynomial expansion, one address bit at a time. -/
def evaluate : List Bool → (List Bool → Bool) → Bool
  | [], f => f []
  | b :: xs, f =>
      xor (evaluate xs (fun t => f (false :: t)))
          (b && evaluate xs (fun t => xor (f (true :: t)) (f (false :: t))))

theorem reconstruct (xs : List Bool) (f : List Bool → Bool) : evaluate xs f = f xs := by
  induction xs generalizing f with
  | nil => rfl
  | cons b xs ih =>
    simp only [evaluate, ih]
    cases b <;> cases f (false :: xs) <;> cases f (true :: xs) <;> rfl

/-- A dropped coefficient outside the promised prefix never contributes at a legal address. -/
theorem outside_prefix (m a rows : Nat) (legal : a < rows) (outside : rows ≤ m) :
    (m &&& a) ≠ m := by
  have bound : m &&& a ≤ a := Nat.and_le_right
  omega

end Rat.AddressPolynomial
