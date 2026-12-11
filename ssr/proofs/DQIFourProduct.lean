import Std
namespace Rat.DQIFourProduct

def base (u : BitVec 3) (flag : Bool) : BitVec 3 :=
  let x := u.getLsbD 0
  let y := u.getLsbD 1
  let z := u.getLsbD 2
  let a := y && x
  let b := (a ^^ z) && flag
  let c := (b ^^ y) && (flag ^^ x)
  let d := (b ^^ x) && (flag ^^ x ^^ y)
  BitVec.ofBool (c ^^ a) ++ BitVec.ofBool b ++ BitVec.ofBool (d ^^ c ^^ b ^^ x)

def xtime (x : BitVec 3) := (x <<< 1) ^^^ (if x.getLsbD 2 then 3 else 0)
def mul (x y : BitVec 3) :=
  (if y.getLsbD 0 then x else 0) ^^^
  (if y.getLsbD 1 then xtime x else 0) ^^^
  (if y.getLsbD 2 then xtime (xtime x) else 0)

theorem contract : ∀ (x : BitVec 3) (m : Bool),
    (if m && (x != 0) then mul x (base x m) = 1 else base x m = 0) := by decide

-- Boolean Möbius transform of the four-input truth column in packed order.
def step (t : BitVec 16) (n : Nat) (mask : BitVec 16) := t ^^^ ((t <<< n) &&& mask)

def anf (t : BitVec 16) :=
  step (step (step (step t 1 0xaaaa) 2 0xcccc) 4 0xf0f0) 8 0xff00

theorem andDistributes (x y mask : BitVec 16) :
    (x ^^^ y) &&& mask = (x &&& mask) ^^^ (y &&& mask) := by
  ext i
  simp [Bool.and_xor_distrib_right]

theorem stepLinear (x y : BitVec 16) (n : Nat) (m : BitVec 16) :
    step (x ^^^ y) n m = step x n m ^^^ step y n m := by
  simp only [step, BitVec.shiftLeft_xor_distrib, andDistributes]
  ac_rfl

def cubic (t : BitVec 16) := anf t &&& (0x6880 : BitVec 16)

def affine (v : BitVec 5) : BitVec 16 :=
  (if v.getLsbD 0 then 0xffff else 0) ^^^ (if v.getLsbD 1 then 0xaaaa else 0) ^^^
  (if v.getLsbD 2 then 0xcccc else 0) ^^^ (if v.getLsbD 3 then 0xf0f0 else 0) ^^^
  (if v.getLsbD 4 then 0xff00 else 0)

theorem cubicLinear (x y : BitVec 16) : cubic (x ^^^ y) = cubic x ^^^ cubic y := by
  simp only [cubic, anf, stepLinear, andDistributes]

set_option maxRecDepth 8192 in
theorem firstProduct : ∀ (x y : BitVec 5), cubic (affine x &&& affine y) = 0 := by decide

theorem targetSignatures :
    cubic 22016 = 0x4000 ∧ cubic 30720 = 0x0800 ∧ cubic 39936 = 0x2000 := by decide

-- Pack the three cubic coefficients that distinguish the output bits.
def project (t : BitVec 16) : BitVec 3 :=
  BitVec.ofBool (t.getLsbD 14) ++ BitVec.ofBool (t.getLsbD 13) ++ BitVec.ofBool (t.getLsbD 11)

def signature (t : BitVec 16) := project (cubic t)

theorem signatureLinear (x y : BitVec 16) :
    signature (x ^^^ y) = signature x ^^^ signature y := by
  simp only [signature, cubicLinear, project, BitVec.getLsbD_xor]
  cases (cubic x).getLsbD 14 <;> cases (cubic x).getLsbD 13 <;> cases (cubic x).getLsbD 11 <;>
    cases (cubic y).getLsbD 14 <;> cases (cubic y).getLsbD 13 <;> cases (cubic y).getLsbD 11 <;> decide

theorem affineZero : ∀ f : BitVec 5, signature (affine f) = 0 := by decide

def choose (m : Bool) (c : BitVec n) := if m then c else 0

def linearTwo (a b : BitVec 3) (m : BitVec 2) :=
  choose (m.getLsbD 0) a ^^^ choose (m.getLsbD 1) b

theorem twoCannotCover : ∀ a b : BitVec 3, ∀ i j k : BitVec 2,
    ¬ (linearTwo a b i = 4 ∧ linearTwo a b j = 1 ∧ linearTwo a b k = 2) := by decide

def output (f : BitVec 5) (p g h : BitVec 16) (useP : Bool) (m : BitVec 2) :=
  affine f ^^^ choose useP p ^^^ choose (m.getLsbD 0) g ^^^ choose (m.getLsbD 1) h

theorem outputSignature (f x y : BitVec 5) (g h : BitVec 16) (useP : Bool) (m : BitVec 2) :
    signature (output f (affine x &&& affine y) g h useP m) =
      linearTwo (signature g) (signature h) m := by
  have hp : signature (affine x &&& affine y) = 0 := by
    simp only [signature, firstProduct]
    decide
  have hz : signature 0 = 0 := by decide
  have comm (c : Bool) (t : BitVec 16) : signature (choose c t) = choose c (signature t) := by
    cases c
    · exact hz
    · rfl
  unfold output linearTwo
  simp only [signatureLinear, affineZero, comm, hp]
  cases useP <;> simp [choose]

-- g and h can even be arbitrary truth tables. In particular this covers
-- serial ANDs depending on earlier intermediates and any final affine fanout.
theorem noThree (x y f₀ f₁ f₂ : BitVec 5) (g h : BitVec 16)
    (p₀ p₁ p₂ : Bool) (i j k : BitVec 2) :
    ¬ (output f₀ (affine x &&& affine y) g h p₀ i = 22016 ∧
       output f₁ (affine x &&& affine y) g h p₁ j = 30720 ∧
       output f₂ (affine x &&& affine y) g h p₂ k = 39936) := by
  intro ⟨h₀,h₁,h₂⟩
  apply twoCannotCover (signature g) (signature h) i j k
  have e₀ := congrArg signature h₀
  have e₁ := congrArg signature h₁
  have e₂ := congrArg signature h₂
  simp only [outputSignature] at e₀ e₁ e₂
  exact ⟨e₀,e₁,e₂⟩

def truth (bit : Nat) : BitVec 16 :=
  (List.range 16).foldl (fun acc i =>
    if (base (BitVec.ofNat 3 i) (decide (8 ≤ i))).getLsbD bit then
      acc ||| ((1 : BitVec 16) <<< i) else acc) 0

theorem outputTables : truth 0 = 22016 ∧ truth 1 = 30720 ∧ truth 2 = 39936 := by decide

theorem noThreeForBase (x y f₀ f₁ f₂ : BitVec 5) (g h : BitVec 16)
    (p₀ p₁ p₂ : Bool) (i j k : BitVec 2) :
    ¬ (output f₀ (affine x &&& affine y) g h p₀ i = truth 0 ∧
       output f₁ (affine x &&& affine y) g h p₁ j = truth 1 ∧
       output f₂ (affine x &&& affine y) g h p₂ k = truth 2) := by
  rw [outputTables.1, outputTables.2.1, outputTables.2.2]
  exact noThree x y f₀ f₁ f₂ g h p₀ p₁ p₂ i j k

/-- In the concrete GF(8) basis, no coordinate functional of the reciprocal
    stays one on all four scalars selected by a nonzero binary linear form. -/
def dot3 (a b : BitVec 3) : Bool :=
  let w := a &&& b
  w.getLsbD 0 ^^ w.getLsbD 1 ^^ w.getLsbD 2

theorem reciprocalHyperplane : ∀ (mask functional : BitVec 3), mask ≠ 0 →
    ∃ x : BitVec 3, dot3 mask x = true ∧ dot3 functional (base x true) = false := by
  decide

end Rat.DQIFourProduct
