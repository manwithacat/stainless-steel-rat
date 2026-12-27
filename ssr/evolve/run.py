# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""An evolve run directory: init, step, propose, ingest, report and the job worker.

Layout of ``RUN/``::

    context.json            frozen run context (plugin SHA-256, Rat evolve code, seed, config)
    objects/<sha>.json      every genome ever created (content-addressed, append-only)
    evaluations/            cached pass/fail stage receipts (keyed by genome, context and stage)
    events/                 append-only journal: births, stage receipts, steps, proposals
    decisions.jsonl         one ssr-decision/1 row per stage receipt
    plugin/<sha>.py         a copy of the task plugin source, kept as evidence (never imported)
    queue/requests|answers|ingested|rejected/   the proposer queue
    jobs/specs|results/     job-spec scheduler files
    lock                    advisory single-writer lock

Every mutating command holds an exclusive ``flock`` on ``RUN/lock``. Reopening a
run checks that the plugin and the evolve code are unchanged; a change of code or
configuration needs a new run (the Rat's usual rule).
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
import fcntl
import hashlib
import json
from pathlib import Path

from . import ladder, operators, patch as P, plugin as PL, population as POP, queue as Q, records
from .genome import Genome, Lineage, canonical, check_params, sha256_bytes
from .scheduler import StageContext, call_stage, make as make_scheduler
from .store import GenomeStore

RUN_FORMAT = "ssr-evolve-run/1"
JOB_RESULT_FORMAT = "ssr-evolve-job-result/1"
DEFAULT_CONFIG = {"budget": 8, "max_attempts": 32, "operator_weights": operators.DEFAULT_WEIGHTS,
                  "mutable_params": None, "front_sample": 8, "island_sample": 16, "recent_failures": 8}
_HERE = Path(__file__).resolve().parent


def code_fingerprint() -> dict:
    """SHA-256 of the evolve package and the core modules it builds on."""
    files = sorted(_HERE.glob("*.py")) + [_HERE.parent / "core" / "store.py", _HERE.parent / "core" / "decisions.py"]
    return {f"ssr/{p.parent.name}/{p.name}": hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def _write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def _pretty(value) -> bytes:
    canonical(value)
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


class EvolveRun:
    def __init__(self, root: Path, plugin: PL.Plugin, context: dict):
        self.root = Path(root).absolute()
        self.plugin = plugin
        self.store = GenomeStore(self.root, context)
        self.context = self.store.context
        self.context_sha256 = self.store.context_sha256
        self.config = dict(self.context["config"])
        self.seed = self.context["seed"]
        self.stage_names = [s.name for s in plugin.stages]
        self._events = None

    # ------------------------------------------------------------------ opening

    @classmethod
    def create(cls, out, plugin_path, seed: int = 0, config: dict | None = None) -> "EvolveRun":
        out = Path(out).absolute()
        if out.exists():
            raise ValueError(f"run directory exists; choose a fresh path: {out}")
        plugin = PL.load(plugin_path)
        merged = dict(DEFAULT_CONFIG)
        merged.update(config or {})
        if not isinstance(seed, int) or isinstance(seed, bool):
            raise ValueError("seed must be an integer")
        mutable = merged["mutable_params"]
        if mutable is not None and (not isinstance(mutable, list) or not mutable
                                    or sorted(set(mutable) - set(plugin.schema))):
            raise ValueError("config mutable_params must be null or a non-empty list of schema parameters")
        context = {"format": RUN_FORMAT, "plugin": plugin.declared(), "evolve_code": code_fingerprint(),
                   "seed": seed, "config": merged}
        canonical(context)
        out.mkdir(parents=True)
        run = cls(out, plugin, context)
        _write_new(out / "plugin" / f"{plugin.sha256}.py", plugin.path.read_bytes())
        with run.locked():
            run.store.append_event("run_initialised", {"plugin": plugin.declared(), "seed": seed, "config": merged})
            seeds = []
            for params in plugin.seeds():
                errors = check_params(plugin.schema, params) + plugin.validate(params)
                if errors:
                    raise ValueError(f"plugin seed is invalid: {errors}")
                sha, _ = run.add(Genome(params=dict(params)), Lineage(operator="seed"))
                seeds.append(sha)
        return run

    @classmethod
    def open(cls, root, plugin_path=None) -> "EvolveRun":
        root = Path(root).absolute()
        path = root / "context.json"
        if not path.is_file():
            raise ValueError(f"not an evolve run (no context.json): {root}")
        record = json.loads(path.read_text(encoding="utf-8"))
        context = record.get("context", {})
        if context.get("format") != RUN_FORMAT:
            raise ValueError(f"not an {RUN_FORMAT} run: {root}")
        declared = context["plugin"]
        plugin = PL.load(plugin_path or declared["path"], expected_sha256=declared["sha256"])
        if context["evolve_code"] != code_fingerprint():
            raise ValueError("the Rat's evolve code changed since this run was initialised; start a new run")
        return cls(root, plugin, context)

    @contextmanager
    def locked(self):
        with (self.root / "lock").open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("another process is writing this run (one writer per run)") from exc
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    # ------------------------------------------------------------------ journal and population

    def events(self) -> list:
        if self._events is None:
            self._events = self.store.read_events()
        return self._events

    def _append(self, kind: str, payload: dict) -> dict:
        event = self.store.append_event(kind, payload)
        if self._events is not None:
            self._events.append(event)
        return event

    def add(self, genome: Genome, lineage: Lineage) -> tuple[str, bool]:
        stored = self.store.put_bytes(genome.to_bytes())
        self._append("genome_added", {"sha256": stored["sha256"], "new": stored["created"],
                                      "lineage": lineage.to_dict()})
        return stored["sha256"], stored["created"]

    def members(self) -> list:
        out: dict = {}
        for event in self.events():
            kind, payload = event["kind"], event["payload"]
            if kind == "genome_added":
                sha = payload["sha256"]
                if sha not in out:
                    genome = self.store.get_genome(sha)
                    out[sha] = POP.Member(sha=sha, params=genome.params, patch=genome.patch,
                                          order=event["sequence"], features=self.plugin.features(genome.params))
                out[sha].lineage.append(payload["lineage"])
            elif kind == "stage_evaluated" and payload["genome_sha256"] in out:
                out[payload["genome_sha256"]].receipts[payload["stage"]] = payload
        return list(out.values())

    def _cached(self, sha: str, stage: str):
        envelope = self.store.get_evaluation(sha, ladder.level(stage))
        return None if envelope is None else envelope["receipt"]

    def _record(self, rec: dict) -> dict:
        event = self._append("stage_evaluated", rec)
        if rec["status"] in ladder.CACHED:
            self.store.record_evaluation(rec["genome_sha256"], ladder.level(rec["stage"]), rec)
        event_path = self.store.event_path(event["sequence"])
        records.append(self.root / "decisions.jsonl", rec, self.plugin.name, self.context_sha256,
                       str(event_path.relative_to(self.root)), sha256_bytes(event_path.read_bytes()))
        return rec

    def climb(self, member: POP.Member, max_index: int, scheduler, retry_errors=False) -> list:
        """Evaluate ``member`` up the ladder to ``max_index``; returns the new receipts."""
        new, prior = [], {}
        for stage in self.plugin.stages[:max_index + 1]:
            cached = self._cached(member.sha, stage.name)
            if cached is not None:
                prior[stage.name] = cached
                if cached["status"] != "pass":
                    return new
                continue
            last = member.receipts.get(stage.name)
            if last and last["status"] in ("error", "not_implemented") and not retry_errors:
                return new
            attempts = sum(1 for e in self.events() if e["kind"] == "stage_evaluated"
                           and e["payload"]["genome_sha256"] == member.sha and e["payload"]["stage"] == stage.name)
            ctx = StageContext(run_dir=self.root, work_dir=self.root / "work" / member.sha[:16] / f"{stage.name}-{attempts}",
                               stage=stage.name, prior=dict(prior), config=dict(self.config))
            genome = self.store.get_genome(member.sha)
            raw = scheduler.run(stage, genome.view(), ctx)
            if raw["status"] == "pending" and last and last["status"] == "pending":
                return new
            rec = ladder.receipt(stage, self.plugin.objectives, raw, member.sha, self.plugin.sha256, scheduler.name)
            self._record(rec)
            member.receipts[stage.name] = rec
            new.append(rec)
            if rec["status"] != "pass":
                return new
            prior[stage.name] = rec
        return new

    # ------------------------------------------------------------------ commands

    def _rounds(self, kind: str) -> int:
        return sum(1 for e in self.events() if e["kind"] == kind)

    def step(self, budget=None, max_stage=None, scheduler="in-process", retry_errors=False) -> dict:
        budget = self.config["budget"] if budget is None else int(budget)
        if budget < 0:
            raise ValueError("budget must be non-negative")
        max_index = self.plugin.default_max_stage if max_stage is None else self.plugin.stage_index(max_stage)
        sched = make_scheduler(scheduler, self.root, self.plugin, self.context_sha256)
        with self.locked():
            self._events = None
            round_ = self._rounds("step_started")
            self._append("step_started", {"round": round_, "budget": budget, "max_stage": self.stage_names[max_index],
                                          "scheduler": sched.name})
            rng = operators.rng_for(self.seed, "step", round_)
            members = self.members()
            receipts = []
            for member in members:
                receipts += self.climb(member, max_index, sched, retry_errors)
            children, duplicates, refusals, exhausted = [], 0, 0, 0
            schema = self.plugin.schema
            for _ in range(budget):
                for _attempt in range(int(self.config["max_attempts"])):
                    parents = POP.select_parents(members, self.stage_names, self.plugin.objectives,
                                                 self.plugin.primary, rng, count=2)
                    params, op, detail = operators.mutate([parents[0].params, parents[1].params], schema, rng,
                                                          self.config["operator_weights"],
                                                          self.config.get("mutable_params"))
                    if op != "crossover":
                        parents = parents[:1]
                    params = self.plugin.repair(params)
                    errors = check_params(schema, params)
                    errors = errors or self.plugin.validate(params)
                    if errors:
                        refusals += 1
                        self._append("operator_refused", {"round": round_, "operator": op, "detail": detail,
                                                          "parents": [p.sha for p in parents], "errors": errors})
                        continue
                    genome = Genome(params=params, patch=parents[0].patch)
                    if self.store.has(genome.sha256):
                        duplicates += 1
                        continue
                    sha, _ = self.add(genome, Lineage(operator=op, parents=[p.sha for p in parents],
                                                      proposer="rat-evolve", round=round_, detail=detail))
                    member = POP.Member(sha=sha, params=genome.params, patch=genome.patch,
                                        order=self.events()[-1]["sequence"], features=self.plugin.features(params),
                                        lineage=[{"operator": op}])
                    members.append(member)
                    receipts += self.climb(member, max_index, sched, retry_errors)
                    children.append(sha)
                    break
                else:
                    exhausted += 1
            counts = Counter((r["stage"], r["status"]) for r in receipts)
            stage_name, front = POP.deepest_front(members, self.stage_names, self.plugin.objectives)
            summary = {"round": round_, "children": children, "duplicates": duplicates, "refusals": refusals,
                       "exhausted": exhausted, "evaluations": len(receipts),
                       "outcomes": {f"{s}:{st}": n for (s, st), n in sorted(counts.items())},
                       "front_stage": stage_name, "front": [m.sha for m in front],
                       "seconds": round(sum(r["seconds"] for r in receipts), 6)}
            self._append("step_finished", summary)
        return summary

    def _request(self, rid: str, parent: POP.Member, members: list) -> dict:
        sense = dict(self.plugin.objectives)[self.plugin.primary]
        stage_name, front = POP.deepest_front(members, self.stage_names, self.plugin.objectives)
        groups = POP.islands(members, self.stage_names, self.plugin.primary, sense)
        elites = []
        for key, group in sorted(groups.items()):
            elite = group["elite"]
            if elite is not None:
                deepest = self.stage_names[elite.deepest_pass(self.stage_names)]
                elites.append({"features": group["features"], "members": len(group["members"]), "elite": elite.sha,
                               "stage": deepest, "objectives": elite.receipts[deepest]["objectives"]})
        elites = sorted(elites, key=lambda e: (-self.stage_names.index(e["stage"]),
                                               e["objectives"].get(self.plugin.primary, 0.0)
                                               * (1 if sense == "min" else -1)))[:int(self.config["island_sample"])]
        failures = []
        for event in reversed(self.events()):
            p = event["payload"]
            if event["kind"] == "stage_evaluated" and p["status"] in ("fail", "error"):
                genome = self.store.get_genome(p["genome_sha256"])
                failures.append({"sha256": p["genome_sha256"], "stage": p["stage"], "status": p["status"],
                                 "reason": p["reason"], "params": genome.params})
                if len(failures) >= int(self.config["recent_failures"]):
                    break
        return {
            "format": Q.REQUEST_FORMAT, "id": rid, "run": str(self.root), "context_sha256": self.context_sha256,
            "task": {"plugin": self.plugin.name, "version": self.plugin.version, "sha256": self.plugin.sha256,
                     "description": self.plugin.describe()},
            "schema": self.plugin.schema, "objectives": [list(o) for o in self.plugin.objectives],
            "primary": self.plugin.primary, "stages": [s.declared() for s in self.plugin.stages],
            "patch_prefixes": self.plugin.patch_prefixes,
            "parent": {"sha256": parent.sha, "params": parent.params, "patch": parent.patch,
                       "features": parent.features, "lineage": parent.lineage,
                       "evaluations": {k: {f: v.get(f) for f in ("status", "tier", "objectives", "metrics", "reason")}
                                       for k, v in parent.receipts.items()}},
            "front": {"stage": stage_name,
                      "members": [{"sha256": m.sha, "params": m.params, "objectives": m.receipts[stage_name]["objectives"]}
                                  for m in front[:int(self.config["front_sample"])]]},
            "islands": elites,
            "recent_failures": failures,
            "answer": Q.answer_spec(rid),
        }

    def propose(self, emit: int) -> dict:
        if emit < 1:
            raise ValueError("emit must be at least 1")
        with self.locked():
            self._events = None
            members = self.members()
            done = self._rounds("proposal_requested")
            rng = operators.rng_for(self.seed, "propose", done)
            written = []
            for i in range(emit):
                parent = POP.select_parents(members, self.stage_names, self.plugin.objectives, self.plugin.primary,
                                            rng, count=1)[0]
                rid = f"req-{done + i:05d}-{parent.sha[:12]}"
                path = self.root / "queue" / "requests" / f"{rid}.json"
                data = _pretty(self._request(rid, parent, members))
                _write_new(path, data)
                (self.root / "queue" / "answers").mkdir(parents=True, exist_ok=True)
                self._append("proposal_requested", {"id": rid, "parent": parent.sha,
                                                    "path": str(path.relative_to(self.root)),
                                                    "sha256": sha256_bytes(data)})
                written.append(str(path))
        return {"requests": written}

    def ingest(self) -> dict:
        with self.locked():
            self._events = None
            requested = {e["payload"]["id"]: e["payload"] for e in self.events() if e["kind"] == "proposal_requested"}
            answers = sorted((self.root / "queue" / "answers").glob("*.json"))
            result = {"ingested": [], "duplicates": [], "rejected": [], "skipped": 0}
            for path in answers:
                rid = path.stem
                done = [self.root / "queue" / d / f"{rid}.json" for d in ("ingested", "rejected")]
                if any(p.exists() for p in done):
                    result["skipped"] += 1
                    continue
                raw = path.read_bytes()
                digest = Q.answer_sha(raw)
                meta = requested.get(rid)
                parent = self.store.get_genome(meta["parent"]) if meta else None
                errors, child, answer = Q.validate_answer(raw, rid, meta, parent, self.plugin)
                if errors:
                    rec = Q.receipt(rid, "rejected", digest, errors=errors)
                    _write_new(done[1], _pretty(rec))
                    self._append("proposal_rejected", rec)
                    result["rejected"].append({"id": rid, "errors": errors})
                    continue
                lineage = Lineage(operator="proposal", parents=[meta["parent"]], proposer=answer["proposer"],
                                  rationale=answer["rationale"], round=self._rounds("step_started"),
                                  detail={"request_id": rid, "answer_sha256": digest,
                                          "patch_files": [f.path for f in P.parse(child.patch["text"])[0]]
                                          if child.patch else []})
                sha, created = self.add(child, lineage)
                rec = Q.receipt(rid, "ingested" if created else "duplicate", digest, genome_sha256=sha,
                                parent_sha256=meta["parent"])
                _write_new(done[0], _pretty(rec))
                self._append("proposal_ingested", rec)
                result["ingested" if created else "duplicates"].append({"id": rid, "genome": sha})
        return result

    def work(self, genome_sha: str, stage_name: str, out) -> dict:
        """Run one stage outside the writer (job-spec worker); write the outcome to ``out`` only."""
        out = Path(out)
        if out.exists():
            raise ValueError("output exists; choose a fresh path")
        index = self.plugin.stage_index(stage_name)
        stage = self.plugin.stages[index]
        prior = {}
        for earlier in self.plugin.stages[:index]:
            cached = self._cached(genome_sha, earlier.name)
            if cached is None or cached["status"] != "pass":
                raise ValueError(f"genome has not passed stage {earlier.name}")
            prior[earlier.name] = cached
        genome = self.store.get_genome(genome_sha)
        ctx = StageContext(run_dir=self.root, work_dir=out.parent / f"{out.stem}-work", stage=stage.name,
                           prior=prior, config=dict(self.config))
        outcome = call_stage(stage, genome.view(), ctx)
        try:
            canonical(outcome)
        except ValueError:
            outcome = {"status": "error", "output": None, "seconds": outcome["seconds"],
                       "error": "stage output is not finite JSON data"}
        record = {"format": JOB_RESULT_FORMAT, "genome_sha256": genome_sha, "stage": stage.name,
                  "context_sha256": self.context_sha256, "outcome": outcome}
        _write_new(out, _pretty(record))
        return {"result": str(out), "status": outcome["status"]}

    def report(self) -> dict:
        self._events = None
        members = self.members()
        sense = dict(self.plugin.objectives)[self.plugin.primary]
        stages = []
        evaluations = [e["payload"] for e in self.events() if e["kind"] == "stage_evaluated"]
        for stage in self.plugin.stages:
            mine = [r for r in evaluations if r["stage"] == stage.name]
            latest = Counter(m.receipts[stage.name]["status"] for m in members if stage.name in m.receipts)
            stages.append({"name": stage.name, "tier": stage.tier, "declared_cost_seconds": stage.cost_seconds,
                           "receipts": len(mine), "latest": dict(sorted(latest.items())),
                           "measured_seconds": round(sum(r["seconds"] for r in mine), 6),
                           "declared_spend_seconds": round(stage.cost_seconds * sum(
                               1 for r in mine if r["status"] in ("pass", "fail")), 6)})
        fronts = {}
        for stage in self.plugin.stages:
            front = POP.pareto_front(members, stage.name, self.plugin.objectives)
            ties = POP.front_ties(members, stage.name, self.plugin.objectives)
            if front:
                fronts[stage.name] = [{"sha256": m.sha, "objectives": m.receipts[stage.name]["objectives"],
                                       "features": m.features, "params": m.params, "ties": ties[m.sha]}
                                      for m in front]
        groups = POP.islands(members, self.stage_names, self.plugin.primary, sense)
        islands = []
        for key, group in sorted(groups.items()):
            elite = group["elite"]
            entry = {"features": group["features"], "members": len(group["members"]), "elite": None}
            if elite is not None:
                deepest = self.stage_names[elite.deepest_pass(self.stage_names)]
                entry["elite"] = {"sha256": elite.sha, "stage": deepest,
                                  "tier": self.plugin.stages[self.stage_names.index(deepest)].tier,
                                  "objectives": elite.receipts[deepest]["objectives"]}
            islands.append(entry)
        kinds = Counter(e["kind"] for e in self.events())
        answers = list((self.root / "queue" / "answers").glob("*.json"))
        operators_used = Counter(m.lineage[0]["operator"] for m in members)
        return {
            "run": str(self.root), "context_sha256": self.context_sha256,
            "plugin": {"name": self.plugin.name, "version": self.plugin.version, "sha256": self.plugin.sha256},
            "rounds": kinds.get("step_finished", 0), "genomes": len(members),
            "births_by_operator": dict(sorted(operators_used.items())),
            "operator_refusals": kinds.get("operator_refused", 0),
            "stages": stages, "objectives": [list(o) for o in self.plugin.objectives], "fronts": fronts,
            "islands": islands,
            "proposals": {"requested": kinds.get("proposal_requested", 0), "answered": len(answers),
                          "ingested": kinds.get("proposal_ingested", 0),
                          "rejected": kinds.get("proposal_rejected", 0),
                          "open": kinds.get("proposal_requested", 0) - kinds.get("proposal_ingested", 0)
                          - kinds.get("proposal_rejected", 0)},
            "spend": {"evaluations": len(evaluations),
                      "measured_seconds": round(sum(r["seconds"] for r in evaluations), 6),
                      "declared_seconds": round(sum(s["declared_spend_seconds"] for s in stages), 6),
                      "by_scheduler": dict(sorted(Counter(r["scheduler"] for r in evaluations).items()))},
            "decisions": str(self.root / "decisions.jsonl"),
        }


def report_text(report: dict) -> str:
    """A short human-readable rendering of :meth:`EvolveRun.report`."""
    lines = [f"run {report['run']}", f"plugin {report['plugin']['name']} {report['plugin']['version']} "
             f"({report['plugin']['sha256'][:12]}), context {report['context_sha256'][:12]}",
             f"rounds {report['rounds']}, genomes {report['genomes']}, births {report['births_by_operator']}, "
             f"refused children {report['operator_refusals']}", "", "stages:"]
    for s in report["stages"]:
        lines.append(f"  {s['name']:<6} [{s['tier']}] receipts {s['receipts']}, latest {s['latest']}, "
                     f"measured {s['measured_seconds']:.3f} s, declared {s['declared_spend_seconds']:.1f} s")
    names = [o[0] for o in report["objectives"]]
    for stage, front in report["fronts"].items():
        lines += ["", f"Pareto front at {stage} ({' / '.join(f'{n} {s}' for n, s in report['objectives'])}):"]
        for m in front:
            lines.append(f"  {m['sha256'][:12]}  " + "  ".join(f"{n}={m['objectives'][n]:.6g}" for n in names)
                         + f"  {m['features']}" + (f"  (+{len(m['ties'])} tied)" if m["ties"] else ""))
    lines += ["", "islands (elite = deepest stage, then primary objective):"]
    for i in report["islands"]:
        e = i["elite"]
        best = ("none passed" if e is None else f"{e['sha256'][:12]} at {e['stage']} "
                + " ".join(f"{n}={e['objectives'][n]:.6g}" for n in names if n in e["objectives"]))
        lines.append(f"  {i['features']}  members {i['members']}  elite {best}")
    p, s = report["proposals"], report["spend"]
    lines += ["", f"proposals: requested {p['requested']}, answered {p['answered']}, ingested {p['ingested']}, "
              f"rejected {p['rejected']}, open {p['open']}",
              f"spend: {s['evaluations']} evaluations, measured {s['measured_seconds']:.3f} s, "
              f"declared {s['declared_seconds']:.1f} s, by scheduler {s['by_scheduler']}"]
    return "\n".join(lines)
