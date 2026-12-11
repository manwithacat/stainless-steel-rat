/-
  Shared-product fanout on two arbitrary dirty targets. α contains everything
  outside the four named wires, including accumulated phase. For a fixed body,
  both controls and the pivot are read-only and the second target is invisible.
  A gate using the pivot as a control therefore sees its post-CCX value.
-/
namespace SharedFanout

def source (body : Bool → Bool → Bool → α → α) (a b t u : Bool) (s : α) :=
  let p := a && b
  let t' := xor t p
  (t', xor u p, body a b t' s)

def child (body : Bool → Bool → Bool → α → α) (a b t u : Bool) (s : α) :=
  let u' := xor u t
  let t' := xor t (a && b)
  (t', xor u' t', body a b t' s)

theorem correct (body : Bool → Bool → Bool → α → α) (a b t u : Bool) (s : α) :
    child body a b t u s = source body a b t u s := by
  cases a <;> cases b <;> cases t <;> cases u <;> rfl

#print axioms correct
end SharedFanout
