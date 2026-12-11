namespace Rat.RecomputeLoan

/-- Measuring a known conjunction, paying its sign, running a clean-to-clean
body on its wire and recomputing the conjunction preserves every branch. The
body may act on the incoming sign and the remaining state. Its two controls
are unchanged while the wire is on loan. -/
theorem branch (a b sign outcome : Bool) (s : α)
    (body : Bool → Bool → α → Bool × Bool × α)
    (clean : (body false sign s).1 = false) :
    (let p := a && b
     let paid := xor (xor sign (outcome && p)) (outcome && (a && b))
     let r := body false paid s
     (xor r.1 p, r.2)) =
    (a && b, (body false sign s).2) := by
  cases a <;> cases b <;> cases sign <;> cases outcome <;> simp_all

end Rat.RecomputeLoan
