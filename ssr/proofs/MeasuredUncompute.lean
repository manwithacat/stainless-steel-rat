/- HMR resets the measured wire, writes a fair outcome, and flips the sign
   by outcome AND its old value. CZ_IF adds the same sign on the product.
   'sign' is the accumulated half-turn parity on top of any incoming phase. -/
namespace MeasuredUncompute

structure State where
  a : Bool
  b : Bool
  target : Bool
  sign : Bool
  record : Bool
  deriving DecidableEq

def parent (s : State) : State :=
  { s with target := xor s.target (s.a && s.b) }

def hmr (s : State) (outcome : Bool) : State :=
  { s with target := false, record := outcome, sign := xor s.sign (outcome && s.target) }

def repair (s : State) : State :=
  { s with sign := xor s.sign (s.record && (s.a && s.b)) }

def emitted (s : State) (outcome : Bool) : State :=
  { repair (hmr s outcome) with record := false }

theorem branch (s : State) (value : s.target = (s.a && s.b))
    (scratch : s.record = false) (outcome : Bool) : emitted s outcome = parent s := by
  obtain ⟨a, b, t, p, r⟩ := s
  change t = (a && b) at value
  change r = false at scratch
  subst t
  subst r
  cases a <;> cases b <;> cases p <;> cases outcome <;> rfl

-- Each fair outcome has the same normalized branch action, including sign.
-- Pairing ket and bra tracks off-diagonal terms with a shared outcome.
theorem branches_on_pair (s v : State)
    (hs : s.target = (s.a && s.b)) (hv : v.target = (v.a && v.b))
    (rs : s.record = false) (rv : v.record = false) (m : Bool) :
    (emitted s m, emitted v m) = (parent s, parent v) := by
  rw [branch s hs rs, branch v hv rv]

def toggle (s : State) (w : Bool) : State := { s with target := xor s.target w }

def withResidual (s : State) (w m : Bool) : State := toggle (emitted (toggle s w) m) w

-- w is a distinct unchanged wire. It can itself be a control.
theorem residual_branch (s : State) (w m : Bool)
    (value : s.target = xor (s.a && s.b) w) (scratch : s.record = false) :
    withResidual s w m = parent s := by
  obtain ⟨a, b, t, p, r⟩ := s
  change t = xor (a && b) w at value
  change r = false at scratch
  subst t
  subst r
  cases a <;> cases b <;> cases w <;> cases p <;> cases m <;> rfl

theorem residual_pair (s v : State) (w u m : Bool)
    (hs : s.target = xor (s.a && s.b) w) (hv : v.target = xor (v.a && v.b) u)
    (rs : s.record = false) (rv : v.record = false) :
    (withResidual s w m, withResidual v u m) = (parent s, parent v) := by
  rw [residual_branch s w m hs rs, residual_branch v u m hv rv]

def terms (s : State) : List Bool → State
  | [] => s
  | w :: rest => terms (toggle s w) rest

def parity : List Bool → Bool
  | [] => false
  | w :: rest => xor w (parity rest)

theorem combine (s : State) (x y : Bool) : toggle (toggle s x) y = toggle s (xor x y) := by
  obtain ⟨a, b, t, p, r⟩ := s
  cases t <;> cases x <;> cases y <;> rfl

theorem terms_eq (ws : List Bool) (s : State) : terms s ws = toggle s (parity ws) := by
  induction ws generalizing s with
  | nil =>
    obtain ⟨a,b,t,p,r⟩ := s
    cases t <;> rfl
  | cons w rest ih =>
    exact (ih (toggle s w)).trans (combine s w (parity rest))

def withTerms (s : State) (ws : List Bool) (m : Bool) : State := terms (emitted (terms s ws) m) ws

theorem affine_pair (s v : State) (ws us : List Bool) (m : Bool)
    (hs : s.target = xor (s.a && s.b) (parity ws)) (hv : v.target = xor (v.a && v.b) (parity us))
    (rs : s.record = false) (rv : v.record = false) :
    (withTerms s ws m, withTerms v us m) = (parent s, parent v) := by
  simpa only [withTerms, terms_eq, withResidual] using
    (residual_pair s v (parity ws) (parity us) m hs hv rs rv)

#print axioms affine_pair
#print axioms residual_pair
#print axioms branches_on_pair
end MeasuredUncompute
