# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Generator-level search (ssr.evolve) on a generic toy plugin: genomes, operators, ladder, queue, records, CLI."""
import json
from pathlib import Path
import shutil
import sys

import pytest

from ssr.core import decisions as D
from ssr.evolve import operators as O, patch as P, population as POP
from ssr.evolve.genome import Genome, Lineage, check_params, validate_schema
from ssr.evolve.plugin import load
from ssr.evolve.run import EvolveRun

TOY = Path(__file__).with_name("evolve_toy_plugin.py")
DIFF = (
    "--- a/src/gen.py\n"
    "+++ b/src/gen.py\n"
    "@@ -1,3 +1,3 @@\n"
    " def width():\n"
    "-    return 8\n"
    "+    return 7\n"
    " # end\n"
)


@pytest.fixture
def run(tmp_path):
    return EvolveRun.create(tmp_path / "run", TOY, seed=7)


def receipts(run_):
    return [e["payload"] for e in run_.store.read_events() if e["kind"] == "stage_evaluated"]


# ----------------------------------------------------------------------------- genomes, schema, operators


def test_genome_address_is_content_only():
    a = Genome({"x": 1.0, "n": 2})
    b = Genome({"n": 2, "x": 1.0})
    assert a.sha256 == b.sha256 and len(a.sha256) == 64
    assert Genome.from_bytes(a.to_bytes()) == a
    assert Genome({"x": 1.0, "n": 2}, patch={"format": "unified-diff", "text": DIFF}).sha256 != a.sha256
    assert "operator" not in a.content() and Lineage("seed").to_dict()["parents"] == []
    with pytest.raises(ValueError):
        Genome({"x": float("nan")}).to_bytes()
    with pytest.raises(ValueError):
        Genome.from_bytes(b'{"params":{},"patch":null,"schema":"ssr-evolve-genome/1"} ')


def test_schema_and_params_checks():
    schema = validate_schema({"k": {"type": "int", "min": 1, "max": 4}, "f": {"type": "float", "min": 0, "max": 1},
                              "c": {"type": "choice", "choices": ["p", "q"]}, "b": {"type": "bool"}})
    assert schema["k"]["step"] == 1 and schema["f"]["scale"] == "linear"
    assert check_params(schema, {"k": 2, "f": 0.5, "c": "p", "b": True}) == []
    errors = check_params(schema, {"k": 9, "f": True, "c": "z", "extra": 1})
    text = " ".join(errors)
    assert "missing" in text and "undeclared" in text and "outside" in text and "not one of" in text
    with pytest.raises(ValueError):
        validate_schema({"k": {"type": "int", "min": 3, "max": 3}})
    with pytest.raises(ValueError):
        validate_schema({"k": {"type": "float", "min": 0, "max": 1, "scale": "log"}})


def test_operators_are_deterministic_and_stay_in_bounds():
    plugin = load(TOY)
    parent = {"x": 9.9, "y": -9.9, "n": 20, "mode": "a"}
    other = {"x": -1.0, "y": 1.0, "n": 1, "mode": "c"}
    first = [O.mutate([parent, other], plugin.schema, O.rng_for(1, "t", i)) for i in range(50)]
    again = [O.mutate([parent, other], plugin.schema, O.rng_for(1, "t", i)) for i in range(50)]
    assert first == again
    assert {op for _, op, _ in first} == {"jitter", "categorical", "crossover"}
    for child, op, detail in first:
        assert check_params(plugin.schema, child) == []
        if op == "categorical":
            assert child["mode"] != parent["mode"]
        if op == "crossover":
            assert all(child[k] in (parent[k], other[k]) for k in child)
    assert O.mutate([parent, parent], plugin.schema, O.rng_for(0))[1] != "crossover"


def test_patch_validation_and_application():
    assert P.validate({"format": "unified-diff", "text": DIFF}, allowed_prefixes=["src/"]) == []
    files, errors = P.parse(DIFF)
    assert errors == [] and files[0].path == "src/gen.py"
    assert P.apply_text(files[0], "def width():\n    return 8\n# end\n") == "def width():\n    return 7\n# end\n"
    with pytest.raises(ValueError):
        P.apply_text(files[0], "def width():\n    return 9\n# end\n")
    assert P.validate({"format": "unified-diff", "text": DIFF}, allowed_prefixes=["lib/"])
    assert P.validate({"format": "unified-diff", "text": DIFF.replace("src/gen.py", "../gen.py")})
    assert P.validate({"format": "unified-diff", "text": DIFF.replace("src/gen.py", "/etc/gen.py")})
    assert P.validate({"format": "unified-diff", "text": DIFF.replace("-1,3 +1,3", "-1,4 +1,3")})
    assert P.validate({"format": "git", "text": DIFF}) and P.validate(None) == []
    new_file = "--- /dev/null\n+++ b/src/new.py\n@@ -0,0 +1,2 @@\n+a = 1\n+b = 2\n"
    files, errors = P.parse(new_file)
    assert errors == [] and P.apply_text(files[0], None) == "a = 1\nb = 2\n"


def test_pareto_front_and_islands():
    def member(sha, loss, n, mode, order):
        m = POP.Member(sha=sha, params={}, patch=None, order=order, features={"mode": mode})
        m.receipts["s"] = {"status": "pass", "objectives": {"loss": loss, "n": n}}
        return m

    objectives = [("loss", "min"), ("n", "max")]
    ms = [member("a", 1.0, 1, "x", 0), member("b", 2.0, 5, "x", 1), member("c", 3.0, 4, "y", 2),
          member("d", 0.5, 1, "y", 3), member("e", 2.0, 5, "y", 4)]
    front = POP.pareto_front(ms, "s", objectives)
    assert [m.sha for m in front] == ["d", "b"]                 # e ties b (same vector) and is folded into it
    assert POP.front_ties(ms, "s", objectives) == {"b": ["e"], "d": []}
    groups = POP.islands(ms, ["s"], "loss", "min")
    assert {k: g["elite"].sha for k, g in groups.items()} == {'{"mode":"x"}': "a", '{"mode":"y"}': "d"}


# ----------------------------------------------------------------------------- the run: init, step, ladder, records


def test_init_step_ladder_caching_and_records(run):
    assert len(run.members()) == 3
    summary = run.step(budget=6)
    assert summary["round"] == 0 and len(summary["children"]) == 6
    first = receipts(run)
    seeds = {m.sha: m for m in run.members() if m.lineage[0]["operator"] == "seed"}
    outside = [m for m in seeds.values() if m.params["x"] == 9.0][0]
    assert outside.receipts["screen"]["status"] == "fail" and "exact" not in outside.receipts
    inside = [m for m in seeds.values() if m.params["x"] == 0.0][0]
    assert inside.receipts["exact"]["status"] == "pass" and inside.receipts["exact"]["tier"] == "local prescreen"
    assert "stub" not in inside.receipts                       # DEFAULT_MAX_STAGE is exact
    # A second step re-evaluates nothing that is cached.
    run.step(budget=0)
    assert receipts(run) == first
    # The stub stage reports not_implemented once and is not retried without --retry-errors.
    run.step(budget=0, max_stage="stub")
    stubs = [r for r in receipts(run) if r["stage"] == "stub"]
    assert stubs and all(r["status"] == "not_implemented" for r in stubs)
    assert "no third stage" in stubs[0]["reason"]
    run.step(budget=0, max_stage="stub")
    assert len([r for r in receipts(run) if r["stage"] == "stub"]) == len(stubs)
    run.step(budget=0, max_stage="stub", retry_errors=True)
    assert len([r for r in receipts(run) if r["stage"] == "stub"]) == 2 * len(stubs)
    # Records: one ssr-decision/1 row per receipt, SAT/UNSAT/UNKNOWN by status.
    rows = D.load(run.root / "decisions.jsonl")
    assert len(rows) == len(receipts(run))
    by_status = {(r.extra["evolve_status"], r.status, r.qualifier) for r in rows}
    assert ("pass", "SAT", "scoped") in by_status and ("fail", "UNSAT", "scoped") in by_status
    assert ("not_implemented", "UNKNOWN", "scoped") in by_status
    assert all((run.root / r.receipt).is_file() for r in rows)
    assert all(r.grammar.startswith("ssr-evolve/toy-bowl/") for r in rows)


def test_children_respect_constraints_and_are_deterministic(tmp_path):
    a = EvolveRun.create(tmp_path / "a", TOY, seed=3)
    b = EvolveRun.create(tmp_path / "b", TOY, seed=3)
    for r in (a, b):
        r.step(budget=10)
        r.step(budget=10)
    assert sorted(m.sha for m in a.members()) == sorted(m.sha for m in b.members())
    assert all(m.params["n"] != 13 for m in a.members())
    report = a.report()
    assert report["rounds"] == 2 and report["genomes"] == len(a.members())
    assert set(report["fronts"]) == {"screen", "exact"}
    assert report["spend"]["evaluations"] == len(receipts(a))
    assert any(i["elite"] for i in report["islands"])


def test_mutable_params_limit_every_operator(tmp_path):
    run_ = EvolveRun.create(tmp_path / "run", TOY, seed=11, config={"mutable_params": ["x", "mode"]})
    run_.step(budget=12)
    run_.step(budget=12)
    seeds = {(m.params["y"], m.params["n"]) for m in run_.members() if m.lineage[0]["operator"] == "seed"}
    children = [m for m in run_.members() if m.lineage[0]["operator"] != "seed"]
    assert len(children) == 24
    assert all((m.params["y"], m.params["n"]) in seeds for m in children)
    assert len({m.params["mode"] for m in children}) > 1 and len({m.params["x"] for m in children}) > 3
    with pytest.raises(ValueError, match="mutable_params"):
        EvolveRun.create(tmp_path / "bad", TOY, config={"mutable_params": ["nope"]})


def test_reopen_refuses_changed_plugin_and_second_writer(tmp_path):
    plugin = tmp_path / "toy.py"
    shutil.copyfile(TOY, plugin)
    run_ = EvolveRun.create(tmp_path / "run", plugin)
    EvolveRun.open(run_.root)
    with pytest.raises(ValueError, match="exists"):
        EvolveRun.create(tmp_path / "run", plugin)
    with run_.locked():
        with pytest.raises(ValueError, match="one writer"):
            EvolveRun.open(run_.root).step(budget=1)
    plugin.write_text(plugin.read_text() + "\n# changed\n")
    with pytest.raises(ValueError, match="changed"):
        EvolveRun.open(run_.root)
    assert (run_.root / "plugin" / f"{run_.plugin.sha256}.py").read_bytes() == TOY.read_bytes()


def test_job_spec_scheduler_round_trip(run):
    run.step(budget=0, max_stage="screen")
    passing = [m for m in run.members() if m.receipts.get("screen", {}).get("status") == "pass"]
    out = run.step(budget=0, max_stage="exact", scheduler="job-spec")
    assert out["evaluations"] == len(passing)
    specs = sorted((run.root / "jobs" / "specs").glob("*.json"))
    assert len(specs) == len(passing)
    spec = json.loads(specs[0].read_text())
    assert spec["runner"] == "rat_evolve" and spec["gate"] == {"promote": False}
    assert spec["tier"] == ["local prescreen"] and spec["params"]["command"][2:5] == ["ssr.rat", "evolve", "work"]
    # Still pending: a repeated step records nothing new.
    n = len(receipts(run))
    run.step(budget=0, max_stage="exact", scheduler="job-spec")
    assert len(receipts(run)) == n
    # The worker writes only its result; the next step collects it.
    params = spec["params"]
    worker = EvolveRun.open(run.root)
    assert worker.work(params["genome_sha256"], "exact", params["result"])["status"] == "returned"
    run.step(budget=0, max_stage="exact", scheduler="job-spec")
    collected = [r for r in receipts(run) if r["stage"] == "exact" and r["status"] in ("pass", "fail")]
    assert len(collected) == 1 and collected[0]["genome_sha256"] == params["genome_sha256"]
    assert collected[0]["scheduler"] == "job-spec" and collected[0]["job"] == spec["id"]
    assert run.store.get_evaluation(params["genome_sha256"], "evolve-stage:exact") is not None


# ----------------------------------------------------------------------------- proposer queue


def answer(run_, rid, **fields):
    body = {"format": "ssr-evolve-proposal-answer/1", "request_id": rid, "proposer": "test agent",
            "rationale": "move x toward the bowl's centre"}
    body.update(fields)
    path = run_.root / "queue" / "answers" / f"{rid}.json"
    path.write_text(json.dumps(body))
    return path


def test_queue_round_trip(run):
    run.step(budget=2)
    written = run.propose(emit=6)["requests"]
    assert len(written) == 6
    request = json.loads(Path(written[0]).read_text())
    assert request["format"] == "ssr-evolve-proposal-request/1" and request["task"]["plugin"] == "toy-bowl"
    assert request["front"]["stage"] == "exact" and request["front"]["members"]
    assert request["answer"]["path"] == f"queue/answers/{request['id']}.json"
    assert "Toy bowl" in request["task"]["description"] and request["recent_failures"]
    ids = [Path(w).stem for w in written]
    parent = request["parent"]
    answer(run, ids[0], params_delta={"x": 2.5, "y": -0.5},
           patch={"format": "unified-diff", "text": DIFF})
    answer(run, ids[1], params_delta={"n": 13})                         # plugin constraint
    answer(run, ids[2], params=json.loads(Path(written[2]).read_text())["parent"]["params"])  # no change
    answer(run, ids[3], params_delta={"x": 1.0}, patch={"format": "unified-diff",
                                                         "text": DIFF.replace("src/", "etc/")})
    answer(run, ids[4], params_delta={"x": 1.0}, request_id="req-99999-000000000000")
    bad = run.root / "queue" / "answers" / f"{ids[5]}.json"
    bad.write_text("not json")
    result = run.ingest()
    assert [i["id"] for i in result["ingested"]] == [ids[0]]
    rejected = {r["id"]: " ".join(r["errors"]) for r in result["rejected"]}
    assert "constraint" in rejected[ids[1]] and "identical" in rejected[ids[2]]
    assert "patchable prefixes" in rejected[ids[3]] and "request_id" in rejected[ids[4]]
    assert "not JSON" in rejected[ids[5]]
    for rid in ids:
        assert (run.root / "queue" / ("ingested" if rid == ids[0] else "rejected") / f"{rid}.json").is_file()
        assert (run.root / "queue" / "answers" / f"{rid}.json").is_file()
    child = result["ingested"][0]["genome"]
    genome = run.store.get_genome(child)
    assert genome.params["x"] == 2.5 and genome.patch["text"] == DIFF
    lineage = [m for m in run.members() if m.sha == child][0].lineage[0]
    assert lineage["operator"] == "proposal" and lineage["proposer"] == "test agent"
    assert lineage["parents"] == [parent["sha256"]] and lineage["detail"]["patch_files"] == ["src/gen.py"]
    # Ingest is idempotent and the next step evaluates the proposal.
    again = run.ingest()
    assert again["skipped"] == 6 and not again["ingested"]
    run.step(budget=0)
    member = [m for m in run.members() if m.sha == child][0]
    assert member.receipts["exact"]["status"] == "pass"
    report = run.report()
    assert report["proposals"] == {"requested": 6, "answered": 6, "ingested": 1, "rejected": 5, "open": 0}


def test_plugin_patch_hook_rejects(run):
    rid = Path(run.propose(emit=1)["requests"][0]).stem
    answer(run, rid, patch={"format": "unified-diff", "text": DIFF.replace("# end", "# forbidden")})
    result = run.ingest()
    assert "forbidden" in result["rejected"][0]["errors"][0]


# ----------------------------------------------------------------------------- CLI


def cli(monkeypatch, capsys, *args):
    from ssr.rat import cli as rat_cli
    monkeypatch.setattr(sys, "argv", ["ssr-rat", *args])
    code = rat_cli.main()
    out = capsys.readouterr().out
    return code, out


def test_cli_end_to_end(tmp_path, monkeypatch, capsys):
    run_dir = tmp_path / "cli-run"
    code, out = cli(monkeypatch, capsys, "evolve", "init", "--task-plugin", str(TOY), "--out", str(run_dir),
                    "--seed", "5")
    assert code == 0 and json.loads(out)["status"] == "initialised" and len(json.loads(out)["seeds"]) == 3
    for _ in range(2):
        code, out = cli(monkeypatch, capsys, "evolve", "step", "--run", str(run_dir), "--budget", "3")
        assert code == 0 and len(json.loads(out)["children"]) == 3
    code, out = cli(monkeypatch, capsys, "evolve", "propose", "--run", str(run_dir), "--emit", "1")
    rid = Path(json.loads(out)["requests"][0]).stem
    (run_dir / "queue" / "answers" / f"{rid}.json").write_text(json.dumps(
        {"format": "ssr-evolve-proposal-answer/1", "request_id": rid, "proposer": "cli test",
         "rationale": "centre", "params_delta": {"x": 3.0, "y": -1.0}}))
    code, out = cli(monkeypatch, capsys, "evolve", "ingest", "--run", str(run_dir))
    assert code == 0 and len(json.loads(out)["ingested"]) == 1
    code, out = cli(monkeypatch, capsys, "evolve", "report", "--run", str(run_dir))
    assert code == 0 and json.loads(out)["proposals"]["ingested"] == 1
    code, out = cli(monkeypatch, capsys, "evolve", "report", "--run", str(run_dir), "--text")
    assert code == 0 and "Pareto front at exact" in out and "islands" in out
    code, out = cli(monkeypatch, capsys, "evolve", "step", "--run", str(tmp_path / "missing"))
    assert code == 2 and json.loads(out)["status"] == "error"
    code, out = cli(monkeypatch, capsys, "decisions", "--records", str(run_dir / "decisions.jsonl"), "--summary")
    assert code == 0 and "ssr-evolve/toy-bowl/screen" in out
