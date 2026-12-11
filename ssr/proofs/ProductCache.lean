/- A clean private wire is toggled by the first target after its Toffoli.
   The intervening source circuit has no access to the new wire. At the
   second gate, two CXs deliver its value and return it to zero. -/
namespace ProductCache

def save (firstTarget p scratch : Bool) :=
  let t := xor firstTarget p
  (t, xor scratch t)

def finish (target scratch : Bool) :=
  let t := xor target scratch
  (t, xor scratch t)

theorem correct (a b c d : Bool) (same : (a && b) = (c && d)) :
    save false (a && b) false = (a && b, a && b) ∧
    finish false (a && b) = (xor false (c && d), false) := by
  rw [← same]
  cases a <;> cases b <;> decide

#print axioms correct
end ProductCache
