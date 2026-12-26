"""Non-executable human handoff artifacts, separate from approved proposals."""

import json
from copy import deepcopy
from typing import Literal
from uuid import uuid4

from pydantic import Field, field_validator

from meeting_agent.schemas import Action, StrictModel

REVIEW_PACKET_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_packets (
 workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, packet_hash TEXT NOT NULL,
 snapshot TEXT NOT NULL, status TEXT NOT NULL, resolution TEXT,
 request_key TEXT, request_hash TEXT, created_at TEXT NOT NULL,
 PRIMARY KEY(workspace_id,run_id),
 FOREIGN KEY(workspace_id,run_id) REFERENCES runs(workspace_id,run_id)
);
"""


class ReviewResolutionRequest(StrictModel):
    packet_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected_item_ids: list[str] = Field(max_length=256)
    patches: dict[str, dict] = Field(default_factory=dict, max_length=256)
    merged_into: dict[str, str] = Field(default_factory=dict, max_length=256)
    source_reviewed: Literal[True]
    reason: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=1, max_length=128)

    @field_validator("selected_item_ids")
    @classmethod
    def unique_selection(cls, value):
        if len(set(value)) != len(value) or any(not item for item in value):
            raise ValueError("selection must have unique nonempty identifiers")
        return value

    @field_validator("patches")
    @classmethod
    def supported_patches(cls, value):
        allowed = {"title", "owner", "due_date", "condition", "semantic_status",
                   "condition_status", "duplicate_resolution"}
        for identifier, patch in value.items():
            if not identifier or not isinstance(patch, dict) or not patch or set(patch) - allowed:
                raise ValueError("unsupported review patch")
            # Apply Action's actual field types and bounds even when a field is null.
            for name, updated in patch.items():
                if name in {"title", "semantic_status", "condition_status", "duplicate_resolution"} and updated is None:
                    raise ValueError("required action field cannot be null")
                if name == "duplicate_resolution" and updated != "confirmed_distinct":
                    raise ValueError("identity confirmation must be explicit")
        return value


def handoff_actions(state):
    """Account for raw candidates as well as retained/changed draft items."""
    actions = {}
    for raw in [*state.get("candidate_preview", []), *state.get("draft", {}).get("actions", [])]:
        action = Action.model_validate(raw).model_dump(mode="json")
        identifier = action.get("item_id") or "review_" + str(len(actions) + 1)
        action["item_id"] = identifier
        actions[identifier] = action
    return list(actions.values())


class ReviewPacketMixin:
    def save_review_packet(self, workspace_id, run_id, snapshot):
        from meeting_agent.storage import _hash, _json, _now

        digest = _hash(snapshot)
        with self._connection(write=True) as db:
            self._require(db, "runs", workspace_id, run_id)
            db.execute("INSERT OR IGNORE INTO review_packets VALUES(?,?,?,?,?,NULL,NULL,NULL,?)", (
                workspace_id, run_id, digest, _json(snapshot), "pending", _now(),
            ))
        return self.get_review_packet(workspace_id, run_id)

    def get_review_packet(self, workspace_id, run_id):
        from meeting_agent.storage import NotFound

        with self._connection() as db:
            self._require(db, "runs", workspace_id, run_id)
            row = db.execute("SELECT * FROM review_packets WHERE workspace_id=? AND run_id=?", (workspace_id, run_id)).fetchone()
            if row is None:
                raise NotFound("review packet not found")
            return {**json.loads(row["snapshot"]), "packet_hash": row["packet_hash"],
                    "status": row["status"], "resolution": json.loads(row["resolution"]) if row["resolution"] else None}

    def resolve_review_packet(self, workspace_id, run_id, request, actor_id):
        """Publish a human-reviewed revision transactionally; never approve it.

        The entire immutable packet is accounted for by retention, exclusion or
        explicit merge. Only authenticated field changes acquire human provenance;
        unchanged meeting assertions still pass the existing source validator.
        """
        from meeting_agent.storage import Conflict, Forbidden, _hash, _json, _now

        if not actor_id or not request.reason.strip():
            raise Forbidden("human resolution requires actor and reason", "actor_required")
        request_hash = _hash({**request.model_dump(), "actor_id": actor_id})
        with self._connection(write=True) as db:
            run = self._require(db, "runs", workspace_id, run_id)
            row = db.execute("SELECT * FROM review_packets WHERE workspace_id=? AND run_id=?", (workspace_id, run_id)).fetchone()
            if row is None or row["packet_hash"] != request.packet_hash or _hash(json.loads(row["snapshot"])) != request.packet_hash:
                raise Conflict("review packet changed", "review_packet_conflict")
            if row["status"] == "resolved":
                if row["request_key"] != request.idempotency_key or row["request_hash"] != request_hash:
                    raise Conflict("review packet was already resolved", "review_resolution_conflict")
                resolution = json.loads(row["resolution"])
                revision = db.execute("SELECT * FROM proposal_revisions WHERE workspace_id=? AND run_id=? AND revision=?", (
                    workspace_id, run_id, resolution["proposal_revision"],
                )).fetchone()
                return self._revision_result(db, revision)
            packet = json.loads(row["snapshot"])
            if not packet["can_resolve"] or run["status"] != "needs_review":
                raise Conflict("incomplete or terminal run cannot be resolved", "review_packet_not_resolvable")
            if self._current_revision(db, workspace_id, run_id):
                raise Conflict("edit the existing proposal", "proposal_state_conflict")
            source = self._source_snapshot(db, workspace_id, run["meeting_id"])
            if source["source_revision"] != packet["source_revision"]:
                raise Conflict("source changed", "source_revision_conflict")
            originals = {item["item_id"]: item for item in packet["actions"]}
            selected = set(request.selected_item_ids)
            if selected - originals.keys() or request.patches.keys() - selected:
                raise Conflict("resolution item outside packet selection", "invalid_selection")
            for excluded, target in request.merged_into.items():
                if excluded not in originals or excluded in selected or target not in selected or excluded == target:
                    raise Conflict("merge must point from an excluded item to a retained item", "invalid_review_merge")
            changes, authorized, actions = [], {}, []
            for identifier in request.selected_item_ids:
                action = deepcopy(originals[identifier])
                # A merge is a human scope judgment, never a silent source rewrite.
                # Keep the selected source anchor; additional citations retain the
                # provenance of every merged candidate and the ledger retains IDs.
                for excluded, target in request.merged_into.items():
                    if target == identifier:
                        for cite in originals[excluded]["citations"]:
                            if cite not in action["citations"]:
                                action["citations"].append(deepcopy(cite))
                for field, value in request.patches.get(identifier, {}).items():
                    event_id = "hc_" + uuid4().hex
                    changes.append({"event_id": event_id, "item_id": identifier, "field": field,
                                    "before": action.get(field), "after": value})
                    authorized[event_id] = {"item_id": identifier, "field": field, "value": value}
                    action[field] = value
                    action.setdefault("field_support", {})[field] = {
                        "origin": "human_override", "support": "supported", "supporting_evidence_ids": [],
                        "contradicting_evidence_ids": [], "human_change_event_id": event_id,
                    }
                    if field == "due_date":
                        action.update(due_raw=None, due_date_derivation=None, due_date_ambiguous=False)
                try:
                    actions.append(Action.model_validate(action).model_dump(mode="json"))
                except ValueError:
                    raise Conflict("invalid corrected action", "invalid_review_patch") from None
            self._validate_action_sources(db, workspace_id, run, actions, source,
                                          allow_human=True, human_changes=authorized, allow_missing_owner=True)
            handoff_decision = {"kind": "human_review_packet", "packet_hash": request.packet_hash,
                "selected_item_ids": request.selected_item_ids, "merged_into": request.merged_into,
                "source_reviewed": True, "reason": request.reason}
            proposal = self._insert_revision(db, workspace_id, run_id, 1, actions, source["source_revision"],
                actor_id, request.selected_item_ids, "local_tasks", diff=[handoff_decision, *changes])
            if not actions:
                # An explicitly reviewed empty set has no execution to approve.
                # Keep its signed revision and disposition ledger as a receipt.
                db.execute("UPDATE proposal_revisions SET status='no_actions' WHERE workspace_id=? AND run_id=? AND revision=1",
                           (workspace_id, run_id))
                # The compatibility table has a fixed historical status CHECK.
                # Its non-executable marker is superseded by the signed revision.
                db.execute("UPDATE proposals SET status='rejected' WHERE workspace_id=? AND run_id=?", (workspace_id, run_id))
            for change in changes:
                db.execute("INSERT INTO human_change_events VALUES(?,?,?,?,?,?,?,?)", (
                    change["event_id"], workspace_id, run_id, 1, actor_id, request.reason, _json([change]), _now(),
                ))
            resolution = {"packet_hash": request.packet_hash, "actor_id": actor_id, "reason": request.reason,
                "source_reviewed": True, "proposal_revision": 1, "proposal_hash": proposal["proposal_hash"],
                "dispositions": [{"item_id": identifier, "disposition": "retained" if identifier in selected else
                    "merged" if identifier in request.merged_into else "excluded",
                    "target_item_id": request.merged_into.get(identifier)} for identifier in originals]}
            db.execute("UPDATE review_packets SET status='resolved',resolution=?,request_key=?,request_hash=? WHERE workspace_id=? AND run_id=?", (
                _json(resolution), request.idempotency_key, request_hash, workspace_id, run_id,
            ))
            self._refactor_event(db, workspace_id, run_id, "review_packet_resolved", resolution)
            return self._revision_result(db, self._current_revision(db, workspace_id, run_id))
