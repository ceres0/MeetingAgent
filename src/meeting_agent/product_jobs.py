"""Durable user-started analysis jobs for the local web workbench.

The single worker uses the existing Workflow and its persisted budgets. On
restart, unfinished jobs become interrupted; explicit retry reuses run keys.
Reading progress never waits for the Workflow's model-call lock.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from meeting_agent.producer import (
    READINESS_LABELS,
    MeetingProducer,
    ProducerPlan,
    StageArtifact,
    delivery_readiness,
    phase_readiness,
)
from meeting_agent.schemas import RunRequest
from meeting_agent.storage import Conflict, NotFound, _hash, _now

JOBS_SCHEMA = """
CREATE TABLE IF NOT EXISTS product_jobs (
    job_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL,
    kind TEXT NOT NULL, question TEXT NOT NULL, idempotency_key TEXT NOT NULL,
    input_hash TEXT NOT NULL, status TEXT NOT NULL, phase TEXT NOT NULL,
    error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    UNIQUE(workspace_id,idempotency_key),
    FOREIGN KEY(workspace_id,meeting_id) REFERENCES meetings(workspace_id,meeting_id)
);
CREATE TABLE IF NOT EXISTS product_job_plans (
    job_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL,
    root_job_id TEXT NOT NULL, parent_job_id TEXT, revision INTEGER NOT NULL,
    requirements_json TEXT NOT NULL, plan_json TEXT NOT NULL,
    configuration_json TEXT NOT NULL, reason TEXT,
    UNIQUE(root_job_id,revision),
    FOREIGN KEY(job_id) REFERENCES product_jobs(job_id)
);
CREATE TABLE IF NOT EXISTS product_job_artifacts (
    job_id TEXT NOT NULL, phase TEXT NOT NULL, artifact_json TEXT NOT NULL,
    PRIMARY KEY(job_id,phase), FOREIGN KEY(job_id) REFERENCES product_jobs(job_id)
);
"""


class ProductJobs:
    def __init__(self, store, workflow):
        self.store, self.workflow = store, workflow
        self.producer = MeetingProducer()
        with store._connection() as db:
            db.executescript(JOBS_SCHEMA)
        with store._connection(write=True) as db:
            db.execute("UPDATE product_jobs SET status='interrupted',error='PROCESS_INTERRUPTED',updated_at=? WHERE status IN ('queued','running')", (_now(),))
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="meeting-analysis")

    def close(self):
        self.executor.shutdown(wait=True)

    def start(self, workspace_id, meeting_id, kind, question, idempotency_key):
        meeting = self.store.get_meeting(workspace_id, meeting_id)
        requirements = self.producer.requirements(kind, question)
        configuration = self.producer.configuration(self.workflow)
        plan = self.producer.plan(kind, meeting, configuration, requirements)
        digest = _hash({"meeting_id": meeting_id, "kind": kind, "question": question})
        with self.store._connection(write=True) as db:
            existing = db.execute("SELECT * FROM product_jobs WHERE workspace_id=? AND idempotency_key=?", (workspace_id, idempotency_key)).fetchone()
            if existing:
                if existing["input_hash"] != digest:
                    raise Conflict("job key has different input", "job_idempotency_conflict")
                identifier, created = existing["job_id"], False
            else:
                self._check_queue(db, workspace_id, meeting_id)
                identifier, created = "job_" + uuid4().hex, True
                stamp = _now()
                db.execute("INSERT INTO product_jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
                    identifier, workspace_id, meeting_id, kind, question, idempotency_key,
                    digest, "queued", "queued", None, stamp, stamp,
                ))
                self._save_plan(db, workspace_id, identifier, identifier, None, 1,
                                requirements, plan, configuration, None)
                for task in plan.tasks:
                    self._save_artifact(db, identifier, self.producer.artifact(identifier, task, plan))
        if created:
            self.executor.submit(self._work, workspace_id, identifier)
        return self.get(workspace_id, identifier)

    def _run_key(self, identifier, phase):
        return f"product:{identifier}:{phase}"

    @staticmethod
    def _check_queue(db, workspace_id, meeting_id):
        if db.execute("SELECT 1 FROM product_jobs WHERE workspace_id=? AND meeting_id=? AND status IN ('queued','running')", (workspace_id, meeting_id)).fetchone():
            raise Conflict("meeting analysis already running", "meeting_analysis_busy")
        if db.execute("SELECT COUNT(*) FROM product_jobs WHERE status IN ('queued','running')").fetchone()[0] >= 16:
            raise Conflict("local analysis queue is full", "analysis_queue_full")

    @staticmethod
    def _save_plan(db, workspace_id, identifier, root_id, parent_id, revision, requirements,
                   plan, configuration, reason):
        db.execute("INSERT INTO product_job_plans VALUES(?,?,?,?,?,?,?,?,?)", (
            identifier, workspace_id, root_id, parent_id, revision,
            json.dumps(requirements, ensure_ascii=False), plan.model_dump_json(),
            json.dumps(configuration, ensure_ascii=False), reason,
        ))

    @staticmethod
    def _save_artifact(db, identifier, artifact):
        db.execute("INSERT INTO product_job_artifacts VALUES(?,?,?) ON CONFLICT(job_id,phase) "
                   "DO UPDATE SET artifact_json=excluded.artifact_json",
                   (identifier, artifact.phase, artifact.model_dump_json()))

    def get(self, workspace_id, identifier):
        with self.store._connection() as db:
            row = db.execute("SELECT * FROM product_jobs WHERE workspace_id=? AND job_id=?", (workspace_id, identifier)).fetchone()
            if row is None:
                raise NotFound("analysis job not found")
            result = dict(row)
            saved = db.execute("SELECT * FROM product_job_plans WHERE workspace_id=? AND job_id=?",
                               (workspace_id, identifier)).fetchone()
            artifacts = {row["phase"]: json.loads(row["artifact_json"]) for row in db.execute(
                "SELECT * FROM product_job_artifacts WHERE job_id=?", (identifier,))}
            if saved:
                plan = ProducerPlan.model_validate_json(saved["plan_json"])
                result.update(root_job_id=saved["root_job_id"], parent_job_id=saved["parent_job_id"],
                              revision=saved["revision"], requirements=json.loads(saved["requirements_json"]),
                              revision_reason=saved["reason"], producer_plan=plan.model_dump())
            else:
                # Legacy jobs remain readable/retryable. Their unfrozen config is
                # never presented as a reusable, verified new-format artifact.
                requirements = self.producer.requirements(result["kind"], result["question"])
                meeting = self.store.get_meeting(workspace_id, result["meeting_id"])
                plan = self.producer.plan(result["kind"], meeting, {}, requirements)
                result.update(root_job_id=identifier, parent_job_id=None, revision=1,
                              requirements=requirements, producer_plan=plan.model_dump(), legacy_plan=True)
            phases = []
            live_artifacts = []
            for task in plan.tasks:
                artifact = artifacts.get(task.phase) or self.producer.artifact(identifier, task, plan).model_dump()
                run_id = artifact.get("run_id")
                found = (db.execute("SELECT * FROM runs WHERE workspace_id=? AND run_id=?", (workspace_id, run_id)).fetchone()
                         if run_id else db.execute("SELECT * FROM runs WHERE workspace_id=? AND idempotency_key=?",
                                                   (workspace_id, self._run_key(identifier, task.phase))).fetchone())
                run = self.store._decode(found) if found else None
                proposal = self.store.get_proposal(workspace_id, run["run_id"]) if run else None
                if run:
                    field = "summary_run" if task.phase == "summary" else "run"
                    result[field], result[field + "_id"] = run, run["run_id"]
                    artifact = {**artifact, "run_id": run["run_id"], "state": run["status"]}
                readiness = phase_readiness(task.phase, run, proposal)
                phases.append({"phase": task.phase, "label": task.label, "readiness": readiness,
                               "readiness_label": READINESS_LABELS[readiness],
                               "run_id": run["run_id"] if run else None,
                               "proposal_hash": proposal.get("proposal_hash") if proposal else None,
                               "proposal_revision": proposal.get("revision") if proposal else None,
                               "reused_from_job_id": artifact.get("reused_from_job_id")})
                live_artifacts.append(artifact)
        # Do not call Workflow.get(): progress must remain readable while a
        # model call owns its lock. Approval readiness uses the live business DB.
        meeting = self.store.get_meeting(workspace_id, result["meeting_id"])
        source_changed = plan.source_fingerprint != self.producer.source_fingerprint(meeting)
        config_changed = bool(saved) and plan.config_fingerprint != _hash(self.producer.configuration(self.workflow))
        if source_changed or config_changed:
            reason = "source_changed" if source_changed else "configuration_changed"
            for item in phases:
                item.update(readiness="incomplete", readiness_label=READINESS_LABELS["incomplete"], reason=reason)
        result.update(artifacts=live_artifacts, delivery=delivery_readiness(phases),
                      source_changed=source_changed, config_changed=config_changed)
        return result

    def list(self, workspace_id, meeting_id):
        self.store.get_meeting(workspace_id, meeting_id)
        with self.store._connection() as db:
            identifiers = [row[0] for row in db.execute(
                "SELECT job_id FROM product_jobs WHERE workspace_id=? AND meeting_id=? ORDER BY created_at DESC,rowid DESC",
                (workspace_id, meeting_id))]
        return [self.get(workspace_id, identifier) for identifier in identifiers]

    def _revision_plan(self, workspace_id, identifier, base_revision, requirements):
        parent = self.get(workspace_id, identifier)
        if parent["revision"] != base_revision:
            raise Conflict("job revision changed", "stale_job_revision")
        updated = self.producer.update_requirements(parent["kind"], parent["requirements"], requirements)
        meeting = self.store.get_meeting(workspace_id, parent["meeting_id"])
        configuration = self.producer.configuration(self.workflow)
        plan = self.producer.plan(parent["kind"], meeting, configuration, updated)
        previous = {item["phase"]: item for item in parent["artifacts"]}
        source_changed = plan.source_fingerprint != parent["producer_plan"]["source_fingerprint"]
        config_changed = bool(parent.get("legacy_plan")) or plan.config_fingerprint != parent["producer_plan"]["config_fingerprint"]
        phases = []
        for task in plan.tasks:
            artifact = previous.get(task.phase, {})
            reason = ("source_changed" if source_changed else "configuration_changed" if config_changed
                      else "requirement_changed" if artifact.get("input_fingerprint") != task.input_fingerprint
                      else "not_materialized" if not artifact.get("run_id") else "dependencies_unchanged")
            phases.append({"phase": task.phase, "label": task.label,
                           "action": "reuse" if reason == "dependencies_unchanged" else "rerun",
                           "reason": reason, "run_id": artifact.get("run_id")})
        preview = {"base_job_id": identifier, "base_revision": base_revision,
                   "source_changed": source_changed, "config_changed": config_changed,
                   "phases": phases, "reuse_phases": [item["phase"] for item in phases if item["action"] == "reuse"],
                   "rerun_phases": [item["phase"] for item in phases if item["action"] == "rerun"]}
        return parent, updated, configuration, plan, preview

    def revision_preview(self, workspace_id, identifier, base_revision, requirements):
        return self._revision_plan(workspace_id, identifier, base_revision, requirements)[-1]

    def revise(self, workspace_id, identifier, base_revision, requirements, reason, idempotency_key):
        if not isinstance(reason, str) or not 0 < len(reason.strip()) <= 2000:
            raise ValueError("revision reason must be nonblank text")
        # Check idempotency before stale-base validation: replay remains safe
        # after the new revision has completed or another revision was created.
        self.get(workspace_id, identifier)
        digest = _hash({"parent_job_id": identifier, "base_revision": base_revision,
                        "requirements": requirements, "reason": reason})
        with self.store._connection() as db:
            existing = db.execute("SELECT * FROM product_jobs WHERE workspace_id=? AND idempotency_key=?",
                                  (workspace_id, idempotency_key)).fetchone()
        if existing:
            if existing["input_hash"] != digest:
                raise Conflict("job key has different input", "job_idempotency_conflict")
            return self.get(workspace_id, existing["job_id"])
        parent, updated, configuration, plan, preview = self._revision_plan(
            workspace_id, identifier, base_revision, requirements)
        if updated == parent["requirements"] and not (preview["source_changed"] or preview["config_changed"]):
            raise Conflict("no requirement, source, or configuration changed; retry the existing job", "job_revision_no_change")
        created = "job_" + uuid4().hex
        with self.store._connection(write=True) as db:
            # Recheck the key and latest lineage revision under the write lock.
            replay = db.execute("SELECT * FROM product_jobs WHERE workspace_id=? AND idempotency_key=?",
                                (workspace_id, idempotency_key)).fetchone()
            if replay:
                if replay["input_hash"] != digest:
                    raise Conflict("job key has different input", "job_idempotency_conflict")
                created, is_new = replay["job_id"], False
            else:
                latest = db.execute("SELECT MAX(revision) FROM product_job_plans WHERE workspace_id=? AND root_job_id=?",
                                    (workspace_id, parent["root_job_id"])).fetchone()[0] or 1
                if latest != base_revision:
                    raise Conflict("a newer job revision exists", "stale_job_revision")
                self._check_queue(db, workspace_id, parent["meeting_id"])
                stamp = _now()
                db.execute("INSERT INTO product_jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
                    created, workspace_id, parent["meeting_id"], parent["kind"], updated.get("question", ""),
                    idempotency_key, digest, "queued", "queued", None, stamp, stamp))
                self._save_plan(db, workspace_id, created, parent["root_job_id"], identifier, latest + 1,
                                updated, plan, configuration, reason.strip())
                previous = {item["phase"]: item for item in parent["artifacts"]}
                for task in plan.tasks:
                    reuse = task.phase in preview["reuse_phases"]
                    artifact = self.producer.artifact(created, task, plan, previous=previous.get(task.phase),
                                                      reused_from_job_id=identifier if reuse else None)
                    self._save_artifact(db, created, artifact)
                is_new = True
        if is_new:
            self.executor.submit(self._work, workspace_id, created)
        return self.get(workspace_id, created)

    def retry(self, workspace_id, identifier):
        with self.store._connection(write=True) as db:
            row = db.execute("SELECT * FROM product_jobs WHERE workspace_id=? AND job_id=?", (workspace_id, identifier)).fetchone()
            if row is None:
                raise NotFound("analysis job not found")
            if row["status"] in {"queued", "running", "completed"}:
                should_run = False
            else:
                db.execute("UPDATE product_jobs SET status='queued',error=NULL,updated_at=? WHERE job_id=?", (_now(), identifier))
                should_run = True
        if should_run:
            self.executor.submit(self._work, workspace_id, identifier, True)
        return self.get(workspace_id, identifier)

    def _update(self, workspace_id, identifier, status, phase, error=None):
        with self.store._connection(write=True) as db:
            db.execute("UPDATE product_jobs SET status=?,phase=?,error=?,updated_at=? WHERE workspace_id=? AND job_id=?", (status, phase, error, _now(), workspace_id, identifier))

    def _work(self, workspace_id, identifier, retry=False):
        job = self.get(workspace_id, identifier)
        plan = ProducerPlan.model_validate(job["producer_plan"])
        artifacts = {item["phase"]: StageArtifact.model_validate(item) for item in job["artifacts"]}
        failed = False
        try:
            for task in plan.tasks:
                self._update(workspace_id, identifier, "running", task.phase)
                if not job.get("legacy_plan"):
                    meeting = self.store.get_meeting(workspace_id, job["meeting_id"])
                    if (plan.source_fingerprint != self.producer.source_fingerprint(meeting)
                            or plan.config_fingerprint != _hash(self.producer.configuration(self.workflow))):
                        self._update(workspace_id, identifier, "failed", task.phase, "JOB_INPUT_CHANGED")
                        return
                artifact = artifacts[task.phase]
                if artifact.reused_from_job_id and artifact.run_id:
                    # Reuse the same run, authority and budget. This is a link to
                    # an existing artifact, never a new proposal or approval.
                    run = self.store.get_run(workspace_id, artifact.run_id)
                else:
                    request = RunRequest(meeting_id=job["meeting_id"], question=task.objective,
                        mode=task.mode, scope=task.scope, idempotency_key=self._run_key(identifier, task.phase))
                    run = self.workflow.start(workspace_id, request)
                if retry and run["status"] in {"failed", "running"}:
                    # Explicit user retry resumes the same persisted run.
                    run = self.workflow.retry(workspace_id, run["run_id"])
                failed = failed or run["status"] in {"failed", "needs_migration", "budget_exhausted"}
                artifact.run_id, artifact.state = run["run_id"], run["status"]
                result = run.get("result") or {}
                artifact.result_fingerprint = _hash({key: result.get(key) for key in (
                    "draft", "response", "coverage", "validation_errors", "evidence_gaps", "terminal_reason")})
                with self.store._connection(write=True) as db:
                    self._save_artifact(db, identifier, artifact)
            self._update(workspace_id, identifier, "failed" if failed else "completed", "finished", "ANALYSIS_FAILED" if failed else None)
        except Exception:
            self._update(workspace_id, identifier, "failed", job.get("phase", "analysis"), "ANALYSIS_FAILED")
