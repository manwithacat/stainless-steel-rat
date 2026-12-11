/- Each list element is the evaluated conjunction of two address monomials.
   A recorded X-basis outcome controls every sign correction for this word bit. -/
namespace Rat.LookupPhase

def parity : List Bool → Bool
  | [] => false
  | x :: xs => xor x (parity xs)

def repair (outcome : Bool) : Bool → List Bool → Bool
  | sign, [] => sign
  | sign, x :: xs => repair outcome (xor sign (outcome && x)) xs

theorem repair_eq (terms : List Bool) (outcome sign : Bool) :
    repair outcome sign terms = xor sign (outcome && parity terms) := by
  induction terms generalizing sign with
  | nil => cases sign <;> cases outcome <;> rfl
  | cons x xs ih =>
    rw [repair, ih, parity]
    cases sign <;> cases outcome <;> cases x <;> cases parity xs <;> rfl

theorem erase (terms : List Bool) (value outcome sign : Bool) (h : value = parity terms) :
    repair outcome (xor sign (outcome && value)) terms = sign := by
  rw [repair_eq, h]
  cases sign <;> cases outcome <;> cases parity terms <;> rfl

theorem erase_pair (left right : List Bool) (x y outcome sx sy : Bool)
    (hx : x = parity left) (hy : y = parity right) :
    (repair outcome (xor sx (outcome && x)) left,
     repair outcome (xor sy (outcome && y)) right) = (sx, sy) := by
  rw [erase left x outcome sx hx, erase right y outcome sy hy]

/-- Conditional CZs sharing a caller wire contribute that wire times the
    parity of their other operands. If those operands cancel on every row with
    a variable caller value, either value gives the same correction. -/
theorem partial_control (terms : List Bool) (actual representative varies : Bool)
    (hfixed : varies = false → actual = representative)
    (hcancel : varies = true → parity terms = false) :
    parity (terms.map (fun x => actual && x)) = (representative && parity terms) := by
  have distribute (xs : List Bool) :
      parity (xs.map (fun x => actual && x)) = (actual && parity xs) := by
    induction xs with
    | nil => cases actual <;> rfl
    | cons x xs ih =>
      simp only [List.map_cons, parity, ih]
      cases actual <;> cases x <;> cases parity xs <;> rfl
  rw [distribute]
  cases varies with
  | false => rw [hfixed rfl]
  | true => rw [hcancel rfl]; cases actual <;> cases representative <;> rfl

end Rat.LookupPhase
