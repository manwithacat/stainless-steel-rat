/- An interval may use the lender's coordinates in place of the borrower's.
   The rest of the state includes the sign, records and fixed branch outcomes. -/
namespace Rat.IntervalLoan

structure State (word rest : Type) where
  borrower : word
  lender : word
  other : rest

def swap (s : State w r) : State w r := ⟨s.lender, s.borrower, s.other⟩

theorem twice (s : State w r) : swap (swap s) = s := rfl

theorem fixed (s : State w r) (h : s.borrower = s.lender) : swap s = s := by
  cases s with
  | mk a b c => cases h; rfl

def renamed (gate : State w r → State w r) (s : State w r) := swap (gate (swap s))

def run (gates : List (State w r → State w r)) (s : State w r) : State w r :=
  gates.foldl (fun st gate => gate st) s

theorem transport (gates : List (State w r → State w r)) (s : State w r) :
    run (gates.map renamed) (swap s) = swap (run gates s) := by
  induction gates generalizing s with
  | nil => rfl
  | cons g gs ih => exact ih (g s)

theorem borrow (gates : List (State w r → State w r)) (s : State w r)
    (entry : s.borrower = s.lender)
    (exitEq : (run gates s).borrower = (run gates s).lender) :
    run (gates.map renamed) s = run gates s := by
  have h := transport gates s
  rw [fixed s entry, fixed _ exitEq] at h
  exact h

end Rat.IntervalLoan
