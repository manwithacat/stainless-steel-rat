namespace Rat.EncodedCache

def parity : List Bool → Bool
  | [] => false
  | x :: xs => xor x (parity xs)

/-- An operand reads the selected retained wires; its parity picks up the
    omitted predicate exactly when its coefficient has odd overlap with the update. -/
theorem operand (selected : List (Bool × Bool)) (omitted : Bool) :
    parity (selected.map (fun (value, shift) => xor value (shift && omitted))) =
      xor (parity (selected.map Prod.fst)) (parity (selected.map Prod.snd) && omitted) := by
  induction selected with
  | nil => cases omitted <;> rfl
  | cons h tail ih =>
    obtain ⟨v,s⟩ := h
    simp only [List.map_cons, parity, ih]
    cases v <;> cases s <;> cases omitted <;> cases parity (tail.map Prod.fst) <;>
      cases parity (tail.map Prod.snd) <;> rfl

/-- Modifying one input of an AND leaves the gate unchanged precisely when
    the modification vanishes everywhere its partner is set. -/
theorem changeFactor {α : Type} (a b delta : α → Bool) :
    (∀ x, (a x && xor (b x) (delta x)) = (a x && b x)) ↔
    (∀ x, (a x && delta x) = false) := by
  constructor <;> intro h x <;> specialize h x <;>
    cases ha : a x <;> cases hb : b x <;> cases hd : delta x <;>
    simp_all

end Rat.EncodedCache
