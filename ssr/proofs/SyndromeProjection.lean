import Std

namespace Rat.SyndromeProjection

/-- Parity of the first n entries of a binary row. -/
def parity : Nat → (Nat → Bool) → Bool
  | 0, _ => false
  | n+1, f => xor (parity n f) (f n)

theorem split (n : Nat) (f g : Nat → Bool) :
    parity n (fun i => xor (f i) (g i)) = xor (parity n f) (parity n g) := by
  induction n with
  | zero => rfl
  | succ n ih =>
    simp only [parity, ih]
    generalize parity n f = a
    generalize parity n g = b
    cases a <;> cases b <;> cases f n <;> cases g n <;> rfl

theorem scalar (n : Nat) (b : Bool) (f : Nat → Bool) :
    parity n (fun i => b && f i) = (b && parity n f) := by
  cases b
  · induction n with
    | zero => rfl
    | succ n ih => simpa [parity] using ih
  · simp

theorem swap (rows cols : Nat) (f : Nat → Nat → Bool) :
    parity rows (fun k => parity cols (f k)) = parity cols (fun i => parity rows (fun k => f k i)) := by
  induction rows with
  | zero =>
    induction cols with
    | zero => rfl
    | succ n ih => simpa [parity] using ih
  | succ n ih => simp only [parity, ih, split]

/-- Adding a transposed syndrome mask to the error mask and paying for it on the syndrome
    preserves the binary phase. All dimensions, matrices, error vectors and masks are arbitrary. -/
theorem shift_phase (rows cols : Nat) (H : Nat → Nat → Bool) (err mask lam : Nat → Bool) :
    xor (parity rows (fun k => lam k && parity cols (fun i => err i && H k i)))
        (parity cols (fun i => err i && xor (mask i) (parity rows (fun k => lam k && H k i)))) =
    parity cols (fun i => err i && mask i) := by
  have distribute (a b c : Bool) : (a && xor b c) = xor (a && b) (a && c) := by
    cases a <;> cases b <;> cases c <;> rfl
  have commute (a b c : Bool) : (a && (b && c)) = (b && (a && c)) := by
    cases a <;> cases b <;> cases c <;> rfl
  have transpose :
      parity rows (fun k => lam k && parity cols (fun i => err i && H k i)) =
      parity cols (fun i => err i && parity rows (fun k => lam k && H k i)) := by
    simp only [← scalar]
    rw [swap]
    simp only [commute (lam _) (err _)]
  rw [transpose]
  simp only [distribute, split]
  generalize parity cols (fun i => err i && mask i) = a
  generalize parity cols (fun i => err i && parity rows (fun k => lam k && H k i)) = b
  cases a <;> cases b <;> rfl

end Rat.SyndromeProjection
