import Std.Tactic.BVDecide.LRAT

open Std.Sat
open Std.Tactic.BVDecide

-- The pilot emits one clause per line in canonical DIMACS format.
def parseFormula (input : String) : Except String (CNF Nat) := do
  let lines := input.trim.splitOn "\n"
  let some header := lines.head? | throw "missing header"
  let ["p", "cnf", n, m] := header.splitOn " " | throw "invalid header"
  let some variables := n.toNat? | throw "invalid variable count"
  let some count := m.toNat? | throw "invalid clause count"
  if lines.tail.length != count then throw "clause count mismatch"
  lines.tail.mapM fun line => do
    let tokens := line.splitOn " "
    if tokens.getLast? != some "0" then throw "unterminated clause"
    tokens.dropLast.mapM fun token => do
      let some lit := token.toInt? | throw "invalid signed literal"
      if lit == 0 || lit.natAbs > variables then throw "out of range"
      return (lit.natAbs - 1, lit > 0)

def main (args : List String) : IO Unit := do
  let [formula, proof] := args | throw (IO.userError "expected DIMACS and LRAT paths")
  let cnf ← IO.ofExcept (parseFormula (← IO.FS.readFile formula))
  let steps ← IO.ofExcept (LRAT.parseLRATProof (← IO.FS.readBinFile proof))
  unless LRAT.check steps cnf do throw (IO.userError "LRAT check failed")
  IO.println s!"Verified {cnf.length} clauses with {steps.size} LRAT actions"

#check LRAT.check_sound
