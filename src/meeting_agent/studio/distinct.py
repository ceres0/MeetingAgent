"""A person may explicitly distinguish equally titled, independently filed work."""

import json
import re
from collections import defaultdict

from meeting_agent.storage import Conflict, _hash
from meeting_agent.studio.records import without_locator


def _proof(item):
    receipt = item.get("source_record") or {}
    if receipt.get("state") not in {"created", "reopened"} or len(item["refs"]) != 1:
        return None
    source = item["sources"][0]
    if source.get("edited"):
        return None
    content = without_locator(source["text"])
    m = re.fullmatch(
        r"(?:#?action(?: item)?[\s:：]+)@?([\w.-]+)[\s,:：]+(?:(?:to|will|shall)\s+)?(.+)",
        content,
        re.I,
    )
    if (
        not m
        or m[2].strip() != item["title"]
        or item["owner"].casefold() not in {m[1].casefold(), receipt["assignee"].casefold()}
    ):
        return None
    return {
        "record": receipt["id"],
        "person": receipt["assignee"],
        "owner": item["owner"],
        "ref": source["id"],
    }


def separate_review(db, workspace, meeting_id, preview):
    """Only exact, distinct evidence with independent assignees is eligible.

    Existing receipts matter even if the user handles two rows separately.
    Bind that set to confirmation, so a concurrent creation invalidates it.
    """
    planned = preview["items"]
    if not any(x.get("source_record") for x in planned):
        return None
    selected = defaultdict(list)
    existing = defaultdict(dict)
    for i, item in enumerate(planned):
        selected[item["title"]].append(i)
    for prior in db.execute(
        """SELECT selected_json,result_json FROM studio_task_receipts
        WHERE workspace_id=? AND meeting_id=? ORDER BY created_at,preview_hash""",
        (workspace, meeting_id),
    ):
        rows = json.loads(prior["selected_json"])
        ids = json.loads(prior["result_json"])["task_ids"]
        for tid, item in zip(ids, rows, strict=True):
            if item["title"] in selected:
                existing[item["title"]][tid] = item
    groups = []
    indexes = []
    for title, selection in selected.items():
        prior = list(existing[title].values())
        items = prior + [planned[i] for i in selection]
        if len(items) < 2:
            continue
        proofs = [_proof(a) for a in items]
        if not all(proofs):
            continue
        if any(
            len({p[k].casefold() for p in proofs}) != len(items)
            for k in ("record", "person", "owner", "ref")
        ):
            continue
        groups.append({"title": title, "records": proofs, "existing": len(prior)})
        indexes.extend(selection if prior else selection[1:])
    if not groups:
        return None
    return {
        "groups": groups,
        "indexes": indexes,
        "token": _hash([preview["preview_hash"], groups, indexes]),
    }


def bind_evidence(db, workspace, task):
    """A separate human identity must not allow recreating the same file anchor."""
    anchor = task.get("candidate_source_action_id")
    if task.get("identity_origin") != "human_declared_distinct" or not anchor:
        raise Conflict("unresolved source", "possible_duplicate")
    key = (workspace, anchor, task["execution_target"])
    current = db.execute(
        "SELECT task_id FROM source_task_links WHERE workspace_id=? AND source_action_id=? AND execution_target=?",
        key,
    ).fetchone()
    if current and current[0] != task["task_id"]:
        raise Conflict("source already assigned", "task_already_created")
    if not current:
        db.execute("INSERT INTO source_task_links VALUES(?,?,?,?)", (*key, task["task_id"]))
