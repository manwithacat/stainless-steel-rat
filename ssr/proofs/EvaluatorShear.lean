namespace Rat.DQIEvaluator

/-- An XOR update into an arbitrary incoming output is its own inverse when its
increment is independent of that output. The binary checker proves independence. -/
theorem shear (x delta : Bool) : xor (xor x delta) delta = x := by
  cases x <;> cases delta <;> rfl

/-- Run a list of verified self-inverse blocks backwards to restore the input. -/
theorem roundTrip {S : Type} (ops : List (S → S))
    (invol : ∀ op ∈ ops, ∀ s, op (op s) = s) (s : S) :
    ops.reverse.foldl (fun x op => op x) (ops.foldl (fun x op => op x) s) = s := by
  induction ops generalizing s with
  | nil => rfl
  | cons op ops ih =>
    simp only [List.reverse_cons, List.foldl_append, List.foldl_cons, List.foldl_nil]
    rw [ih (fun f hf => invol f (List.mem_cons_of_mem _ hf)), invol op (List.mem_cons_self)]

/-- A bit of any linear output projection can receive an increment through
an occupied accumulator. The caller establishes linearity for the chosen bit. -/
theorem scatter {A : Type} (add : A → A → A) (project : A → Bool)
    (linear : ∀ a b, project (add a b) = xor (project a) (project b))
    (old delta : A) (output : Bool) :
    xor (xor output (project old)) (project (add old delta)) = xor output (project delta) := by
  rw [linear]
  cases output <;> cases project old <;> cases project delta <;> rfl

end Rat.DQIEvaluator
