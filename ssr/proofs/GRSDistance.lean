import TauCeti.InformationTheory.Coding.ReedSolomon
import TauCeti.RingTheory.Polynomial.DegreeLT

namespace Rat.GRS

variable {F : Type*} [Field F] [DecidableEq F] {a v : Fin 4095 → F}

/-- Uniqueness of a radius-35 decoding result in the DQI-sized evaluation code. -/
theorem unique35 (ha : Function.Injective a) (hv : ∀ i, v i ≠ 0)
    {x y received : Fin 4095 → F}
    (hx : x ∈ TauCeti.grsCode a v 4025) (hy : y ∈ TauCeti.grsCode a v 4025)
    (dx : hammingDist x received ≤ 35) (dy : hammingDist y received ≤ 35) : x = y := by
  by_contra hne
  have hmin : (TauCeti.grsCode a v 4025 : Set (Fin 4095 → F)).hammingMinDist = 71 := by
    rw [TauCeti.hammingMinDist_grsCode ha hv (by decide) (by simp)]
    simp
  have low := Set.hammingMinDist_le (C := (TauCeti.grsCode a v 4025 : Set (Fin 4095 → F)))
    hx hy hne
  rw [hmin] at low
  have high := hammingDist_triangle_right x y received
  omega

/-- The circuit-facing obligation is a same-syndrome difference in this code.
The received word is the first error, and the two codewords are zero and their difference. -/
theorem sameSyndrome35 {S : Type*} (syn : (Fin 4095 → F) → S)
    (ha : Function.Injective a) (hv : ∀ i, v i ≠ 0)
    (kernel : ∀ u w, syn u = syn w → u - w ∈ TauCeti.grsCode a v 4025)
    {e f : Fin 4095 → F} (eqSyn : syn e = syn f)
    (he : hammingNorm e ≤ 35) (hf : hammingNorm f ≤ 35) : e = f := by
  have d0 : hammingDist 0 e ≤ 35 := by simpa only [hammingDist_zero_left] using he
  have d1 : hammingDist (e - f) e ≤ 35 := by
    simpa only [hammingDist_eq_hammingNorm, neg_sub, sub_add_cancel] using hf
  have eq := unique35 ha hv (TauCeti.grsCode a v 4025).zero_mem (kernel e f eqSyn) d0 d1
  exact sub_eq_zero.mp eq.symm

/-- Power sums in the verifier's convention, starting at exponent one. -/
def powerPrefix (count : ℕ) (nodes word : Fin 4095 → F) (j : Fin count) : F :=
  ∑ i, nodes i ^ (j.val + 1) * word i

/-- The DQI interface supplies 70 consecutive power sums. -/
abbrev powerSyndrome (nodes word : Fin 4095 → F) := powerPrefix 70 nodes word

set_option maxRecDepth 16384 in
/-- Matching a prefix distinguishes two words when their weights sum to at most
the number of checked syndromes. The DQI input gives one of the two weight bounds. -/
theorem powerPrefix_unique (count : ℕ) (hc : count < 4095)
    (ha : Function.Injective a) (hn : ∀ i, a i ≠ 0)
    {e f : Fin 4095 → F} (hs : powerPrefix count a e = powerPrefix count a f)
    (bound : hammingNorm e + hammingNorm f ≤ count) : e = f := by
  classical
  let weights := fun i ↦ (a i)⁻¹ * Lagrange.nodalWeight Finset.univ a i
  have hw : ∀ i, weights i ≠ 0 := fun i ↦
    mul_ne_zero (inv_ne_zero (hn i)) (Lagrange.nodalWeight_ne_zero ha.injOn (Finset.mem_univ i))
  let C := TauCeti.grsCode a weights (4095 - count)
  suffices hker : e - f ∈ C by
    by_contra hne
    have hdist := TauCeti.hammingMinDist_grsCode ha hw
      (k := 4095 - count) (by omega) (by simp)
    have hd : (C : Set (Fin 4095 → F)).hammingMinDist = count + 1 := by
      change (TauCeti.grsCode a weights (4095 - count) : Set (Fin 4095 → F)).hammingMinDist = _
      rw [hdist, Fintype.card_fin]
      omega
    have lo := Set.hammingMinDist_le (C := (C : Set (Fin 4095 → F))) C.zero_mem hker
      (Ne.symm (sub_ne_zero.mpr hne))
    rw [hd, hammingDist_zero_left] at lo
    have hi := hammingDist_triangle_right (0 : Fin 4095 → F) (e - f) e
    rw [hammingDist_zero_left, hammingDist_eq_hammingNorm (e - f) e] at hi
    simp only [neg_sub, sub_add_cancel] at hi
    omega
  have dual := TauCeti.euclideanDual_grsCode ha hn count
  rw [Fintype.card_fin] at dual
  change (e - f) ∈ TauCeti.grsCode a (fun i ↦ (a i)⁻¹ * Lagrange.nodalWeight Finset.univ a i) (4095 - count)
  rw [← dual]
  apply Submodule.mem_euclideanDual.mpr
  intro x hx
  obtain ⟨p, hp, rfl⟩ := TauCeti.mem_grsCode_iff.mp hx
  let pairing : Polynomial F →ₗ[F] F :=
    ∑ i, (a i * (e i - f i)) • Polynomial.leval (a i)
  have pairing_apply (q : Polynomial F) :
      pairing q = ∑ i, a i * (e i - f i) * q.eval (a i) := by
    simp [pairing, LinearMap.sum_apply, Polynomial.leval_apply, smul_eq_mul]
  have monomials (j : ℕ) (hj : j < count) : pairing (Polynomial.X ^ j) = 0 := by
    have h := congrFun hs (⟨j, hj⟩ : Fin count)
    change (∑ i, a i ^ (j + 1) * e i) = ∑ i, a i ^ (j + 1) * f i at h
    rw [pairing_apply]
    simp only [Polynomial.eval_pow, Polynomial.eval_X]
    rw [← sub_eq_zero, ← Finset.sum_sub_distrib] at h
    convert h using 1
    apply Finset.sum_congr rfl
    intro i _
    rw [pow_succ]
    ring
  have hz := (LinearMap.forall_mem_degreeLT_map_eq_zero_iff pairing).mpr monomials p hp
  rw [pairing_apply] at hz
  simpa only [dotProduct, TauCeti.grsEval_apply, Pi.sub_apply, mul_assoc, mul_left_comm,
    mul_comm] using hz

/-- Two legal errors with all 70 syndromes equal coincide. -/
theorem powerSyndrome_unique35 (ha : Function.Injective a) (hn : ∀ i, a i ≠ 0)
    {e f : Fin 4095 → F} (hs : powerSyndrome a e = powerSyndrome a f)
    (he : hammingNorm e ≤ 35) (hf : hammingNorm f ≤ 35) : e = f :=
  powerPrefix_unique 70 (by decide) ha hn hs (by omega)

/-- The (j+1)-st syndrome of a word, without a fixed prefix length. -/
def moment (nodes word : Fin 4095 → F) (j : ℕ) : F :=
  ∑ i, nodes i ^ (j + 1) * word i

omit [DecidableEq F] in
/-- Multiplying each error symbol by the same locator polynomial computes the
convolution of its coefficients with consecutive syndromes. Coefficients are in
ascending powers of the evaluation node, the reverse of the BM representation. -/
theorem filteredMoment {d : ℕ} (coeff : Fin (d+1) → F) (word : Fin 4095 → F) (j : ℕ) :
    moment a (fun i ↦ word i * ∑ k, coeff k * a i ^ k.val) j =
      ∑ k, coeff k * moment a word (j + k.val) := by
  classical
  simp only [moment, Finset.mul_sum]
  rw [Finset.sum_comm]
  apply Finset.sum_congr rfl
  intro k _
  apply Finset.sum_congr rfl
  intro i _
  rw [show j + k.val + 1 = (j + 1) + k.val by omega, pow_add]
  ring

/-- Thirty-five zero discrepancies force the filtered word to vanish at every
position. The input syndrome must come from an error of weight at most 35. -/
theorem recurrence_support {d : ℕ} (coeff : Fin (d+1) → F) (word : Fin 4095 → F)
    (ha : Function.Injective a) (hn : ∀ i, a i ≠ 0) (weight : hammingNorm word ≤ 35)
    (checked : ∀ j : Fin 35, ∑ k, coeff k * moment a word (j.val + k.val) = 0) :
    ∀ i, word i ≠ 0 → ∑ k, coeff k * a i ^ k.val = 0 := by
  classical
  let filtered := fun i ↦ word i * ∑ k, coeff k * a i ^ k.val
  have norm : hammingNorm filtered ≤ hammingNorm word :=
    hammingNorm_comp_le_hammingNorm (fun i (x : F) ↦ x * ∑ k, coeff k * a i ^ k.val)
      (fun _ ↦ zero_mul _)
  have zeros : powerPrefix 35 a filtered = powerPrefix 35 a 0 := by
    funext j
    change moment a filtered j.val = _
    rw [show moment a filtered j.val = _ from filteredMoment coeff word j.val, checked j]
    simp [powerPrefix]
  have eq := powerPrefix_unique 35 (by decide) ha hn zeros (by simpa using norm.trans weight)
  intro i hi
  exact (mul_eq_zero.mp (congrFun eq i)).resolve_left hi

/-- A solver with this prefix recurrence may retain its locator for every later
syndrome. It needs only 35+d input sums to establish the premise. -/
theorem recurrence_continues {d : ℕ} (coeff : Fin (d+1) → F) (word : Fin 4095 → F)
    (ha : Function.Injective a) (hn : ∀ i, a i ≠ 0) (weight : hammingNorm word ≤ 35)
    (checked : ∀ j : Fin 35, ∑ k, coeff k * moment a word (j.val + k.val) = 0)
    (j : ℕ) : ∑ k, coeff k * moment a word (j + k.val) = 0 := by
  classical
  rw [← filteredMoment coeff word j]
  apply Finset.sum_eq_zero
  intro i _
  by_cases h : word i = 0
  · simp [h]
  · simp [recurrence_support coeff word ha hn weight checked i h]

end Rat.GRS
