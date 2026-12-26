"""Finite scripted user interactions for journey evaluation, never model scoring.

Gold action references only identify an item the script explicitly edits/selects.
They never fill missing fields, infer approval, retry a model, or create tasks
directly. These operation counts are a scripted proxy, not human performance.
"""

from copy import deepcopy

from meeting_agent.schemas import ApprovalRequest, ProposalEditRequest


class InteractionFailure(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _gold_actions(case):
    return case.get("expected", {}).get("actions", [])


def _quotes(action):
    return [value for value in [action.get("source_quote"), *action.get("supporting_quotes", [])]
            if isinstance(value, str) and value]


def _match_action(actions, action_ref, case):
    gold = [action for action in _gold_actions(case) if action.get("id") == action_ref]
    if len(gold) != 1:
        raise InteractionFailure("unknown_action_ref", "action_ref must identify one frozen expected action")
    expected = gold[0]
    matched = []
    for action in actions:
        title_match = action.get("title") == expected.get("title")
        phrase = action.get("source_action_quote")
        quote_match = False
        if isinstance(phrase, str) and phrase and any(phrase in quote for quote in _quotes(expected)):
            possible_refs = [item.get("id") for item in _gold_actions(case)
                             if any(phrase in quote for quote in _quotes(item))]
            quote_match = possible_refs == [action_ref]
        if title_match or quote_match:
            matched.append(action)
    if len(matched) != 1:
        raise InteractionFailure("action_match_ambiguous" if matched else "action_match_missing",
                                 f"reference {action_ref} matched {len(matched)} proposal actions")
    return matched[0]


def run_interactions(store, flow, workspace, run, case, meetings_by_id,
                     *, actor_id="journey-evaluator") -> dict:
    """Execute reached interaction steps once; retain partial state on failure.

    ``meetings_by_id`` is accepted as the caller's dataset/import mapping. The
    authoritative source is read from Store using the supplied run's meeting ID.
    Multi-meeting setup is deliberately not synthesized by this runner; callers
    must report such a case not_run until a separately budgeted setup is present.
    """
    del meetings_by_id  # No source or identity is inferred from a dataset ID.
    run_id = run["run_id"]
    result = {
        "status": "passed", "initial_run": deepcopy(run), "final_run": deepcopy(run),
        "tasks_before_approval": [], "tasks_after_approval": [],
        "tasks_immediately_after_approval": [], "human_edits": [],
        "interaction_trace": [], "checks": [], "failure": None,
        "human_effort": {"kind": "scripted_proxy", "edits": 0, "approvals": 0,
                         "clarifications": 0, "retries": 0, "operations": 0},
    }
    approval_snapshot = None
    first_approval_task_ids = None
    matched_items = {}
    approved_relations = {}

    def tasks():
        return deepcopy(store.list_product_tasks(workspace))

    def check(identifier, passed, details=None):
        result["checks"].append({"id": identifier, "passed": bool(passed),
                                 "status": "passed" if passed else "failed",
                                 "details": details})
        if not passed:
            raise InteractionFailure(identifier, "scripted assertion failed")

    def current():
        refreshed = flow.get(workspace, run_id)
        result["final_run"] = deepcopy(refreshed)
        return refreshed, store.get_proposal(workspace, run_id)

    def require_proposal(*, approve=False, edit=False):
        refreshed, proposal = current()
        if not proposal or not proposal.get("revision"):
            raise InteractionFailure("no_versioned_proposal", "no current versioned proposal is available")
        if refreshed.get("status") not in {"needs_review", "awaiting_approval"}:
            raise InteractionFailure("run_not_reviewable", "run is not in a reviewable state")
        if proposal.get("status") not in {"needs_review", "awaiting_approval"}:
            raise InteractionFailure("proposal_not_reviewable", "current proposal is not reviewable")
        if edit and not refreshed.get("result", {}).get("can_edit_proposal", False):
            raise InteractionFailure("proposal_not_editable", "current run does not allow proposal edits")
        if approve and (proposal["status"] != "awaiting_approval" or
                        not refreshed.get("result", {}).get("can_request_approval", False)):
            raise InteractionFailure("proposal_not_approvable", "current run does not allow approval")
        source = store.get_meeting(workspace, refreshed["meeting_id"])
        if proposal.get("source_revision") != source.get("source_revision"):
            raise InteractionFailure("source_revision_mismatch", "proposal source is no longer current")
        for action in proposal["actions"]:
            citations = action.get("citations", [])
            if not citations:
                raise InteractionFailure("source_citation_missing", "proposal action has no source citation")
            for citation in citations:
                quote = citation.get("quote")
                start, end = citation.get("char_start"), citation.get("char_end")
                if (not isinstance(quote, str) or not quote or quote not in source["transcript"]
                        or (citation.get("source_revision") not in {None, source["source_revision"]})
                        or (start is not None and (not isinstance(start, int) or not isinstance(end, int)
                            or start < 0 or end <= start or source["transcript"][start:end] != quote))):
                    raise InteractionFailure("source_citation_invalid", "proposal citation is not current source text")
        return refreshed, proposal

    def count(kind):
        result["human_effort"][kind] += 1
        result["human_effort"]["operations"] += 1

    def resolve_task(action_ref):
        all_tasks = tasks()
        item_id = matched_items.get(action_ref)
        relation = approved_relations.get(item_id, {})
        candidates = [task for task in all_tasks if (
            (item_id and task.get("item_id") == item_id and task.get("run_id") == run_id)
            or (relation.get("task_id") and task["task_id"] == relation["task_id"])
            or (relation.get("source_action_id") and
                task.get("source_action_id") == relation["source_action_id"])
        )]
        if not candidates:
            candidates = [task for task in all_tasks if task.get("run_id") == run_id]
            return _match_action(candidates, action_ref, case)
        if len(candidates) != 1:
            raise InteractionFailure("task_match_ambiguous", "reference matches multiple local tasks")
        return candidates[0]

    try:
        result["tasks_before_approval"] = tasks()
        if case.get("setup_interaction"):
            result["status"] = "incomplete"
            result["failure"] = {"code": "setup_not_supported",
                                  "message": "multi-meeting setup requires a separately budgeted runner"}
            for step in case["setup_interaction"] + case.get("interaction", []):
                result["interaction_trace"].append({"step": deepcopy(step), "status": "not_run",
                                                    "reason": "setup_not_supported"})
            result["checks"].append({"id": "setup_supported", "passed": False,
                                     "status": "not_run", "details": "historical model calls were not performed"})
            return result
        stopped = False
        for index, step in enumerate(case.get("interaction", [])):
            trace = {"index": index, "step": deepcopy(step), "status": "not_run"}
            result["interaction_trace"].append(trace)
            if stopped:
                trace["reason"] = "prior_step_failed"
                continue
            try:
                kind = step.get("step")
                if kind in {"assert_no_tasks", "assert_no_tasks_for_current_run"}:
                    observed = tasks()
                    if kind == "assert_no_tasks_for_current_run":
                        observed = [task for task in observed if task.get("run_id") == run_id]
                    check(f"step_{index}_no_tasks", not observed,
                          {"task_ids": [task["task_id"] for task in observed]})
                elif kind == "inspect_current_proposal":
                    _, proposal = require_proposal()
                    trace["proposal"] = deepcopy(proposal)
                elif kind == "assert_proposal_state":
                    refreshed, proposal = require_proposal()
                    actual = {"status": proposal["status"],
                              "can_edit": refreshed.get("result", {}).get("can_edit_proposal", False),
                              "can_approve": refreshed.get("result", {}).get("can_request_approval", False)}
                    for field in ("status", "can_edit", "can_approve"):
                        if field in step:
                            check(f"step_{index}_{field}", actual[field] == step[field],
                                  {"expected": step[field], "actual": actual[field]})
                    trace["proposal_state"] = actual
                elif kind == "edit_proposal":
                    _, proposal = require_proposal(edit=True)
                    action = _match_action(proposal["actions"], step["action_ref"], case)
                    matched_items[step["action_ref"]] = action["item_id"]
                    request = ProposalEditRequest(
                        base_revision=proposal["revision"], base_hash=proposal["proposal_hash"],
                        patches={action["item_id"]: step["patch"]}, reason=step["reason"],
                    )
                    count("edits")
                    edited = flow.edit_proposal(workspace, run_id, request, actor_id=actor_id)
                    edit = {"kind": "proposal", "action_ref": step["action_ref"],
                            "patch": deepcopy(step["patch"]), "reason": step["reason"],
                            "before_revision": proposal["revision"], "after_revision": edited["revision"]}
                    result["human_edits"].append(edit)
                    trace["edit"] = edit
                elif kind == "approve_current":
                    # Resolve exactly the script's requested items before any
                    # selection mutation. Empty or duplicate refs are not consent.
                    _, proposal = require_proposal()
                    refs = step.get("selected_action_refs")
                    if not isinstance(refs, list) or not refs or len(set(refs)) != len(refs):
                        raise InteractionFailure("explicit_selection_required", "approval needs unique explicit action refs")
                    selected = [_match_action(proposal["actions"], ref, case) for ref in refs]
                    ids = [action["item_id"] for action in selected]
                    if len(set(ids)) != len(ids):
                        raise InteractionFailure("selection_match_ambiguous", "different refs resolved to the same proposal item")
                    for ref, action in zip(refs, selected, strict=True):
                        matched_items[ref] = action["item_id"]
                    if set(proposal.get("selected_item_ids", [])) != set(ids):
                        require_proposal(edit=True)
                        count("edits")
                        edited = flow.edit_proposal(workspace, run_id, ProposalEditRequest(
                            base_revision=proposal["revision"], base_hash=proposal["proposal_hash"],
                            selected_item_ids=ids, reason="评测脚本明确仅选择所列行动，其他行动不批准。",
                        ), actor_id=actor_id)
                        result["human_edits"].append({"kind": "selection", "selected_item_ids": ids,
                                                      "before_revision": proposal["revision"],
                                                      "after_revision": edited["revision"]})
                    _, proposal = require_proposal(approve=True)
                    if set(proposal["selected_item_ids"]) != set(ids):
                        raise InteractionFailure("selection_changed", "current selection differs from explicit script")
                    approval_snapshot = ApprovalRequest(
                        proposal_hash=proposal["proposal_hash"], revision=proposal["revision"], decision="approve",
                    )
                    approved_relations = deepcopy(proposal.get("source_relations", {}))
                    count("approvals")
                    result["final_run"] = flow.resume(workspace, run_id, approval_snapshot, actor_id=actor_id)
                    immediately = tasks()
                    result["tasks_immediately_after_approval"] = immediately
                    first_approval_task_ids = sorted(task["task_id"] for task in immediately)
                    trace["approval"] = approval_snapshot.model_dump()
                    trace["task_ids"] = first_approval_task_ids
                    check(f"step_{index}_approval_completed", result["final_run"]["status"] == "completed",
                          {"run_status": result["final_run"]["status"]})
                elif kind == "repeat_same_approval":
                    if approval_snapshot is None or first_approval_task_ids is None:
                        raise InteractionFailure("approval_not_reached", "no prior exact approval snapshot to repeat")
                    count("retries")
                    result["final_run"] = flow.resume(workspace, run_id, approval_snapshot, actor_id=actor_id)
                    ids = sorted(task["task_id"] for task in tasks())
                    trace["approval"] = approval_snapshot.model_dump()
                    trace["task_ids"] = ids
                    if step.get("assert_same_task_ids", True):
                        check(f"step_{index}_same_task_ids", ids == first_approval_task_ids,
                              {"first": first_approval_task_ids, "repeated": ids})
                elif kind == "update_task":
                    if step.get("meeting_id", case.get("meeting_id")) != case.get("meeting_id"):
                        raise InteractionFailure("history_not_supported", "historical task update was not prepared")
                    task = resolve_task(step["action_ref"])
                    count("edits")
                    updated = store.update_task_progress(workspace, task["task_id"], task["version"],
                                                         step["patch"], step["reason"], actor_id=actor_id)
                    edit = {"kind": "task", "action_ref": step["action_ref"], "task_id": task["task_id"],
                            "patch": deepcopy(step["patch"]), "reason": step["reason"],
                            "before_version": task["version"], "after_version": updated["version"]}
                    result["human_edits"].append(edit)
                    trace["edit"] = edit
                else:
                    raise InteractionFailure("unsupported_step", f"unsupported scripted step: {kind}")
                trace["status"] = "passed"
                current()
            except Exception as exc:
                failure = {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)}
                trace.update(status="failed", failure=failure)
                result.update(status="failed", failure=failure)
                result["checks"].append({"id": f"step_{index}_executed", "passed": False,
                                         "status": "failed", "details": failure})
                stopped = True
        if not stopped and "expected_task_states" in case:
            expected_states = case["expected_task_states"]
            observed = [task for task in tasks() if task.get("run_id") == run_id]
            check("final_task_count", len(observed) == len(expected_states),
                  {"expected": len(expected_states), "actual": len(observed)})
            for expected in expected_states:
                task = resolve_task(expected["action_ref"])
                for field in ("owner", "status", "condition_unresolved"):
                    if field in expected:
                        check(f"final_{expected['action_ref']}_{field}", task.get(field) == expected[field],
                              {"expected": expected[field], "actual": task.get(field)})
                if "approved_status" in expected:
                    check(f"final_{expected['action_ref']}_approved_status",
                          task.get("approved", {}).get("status") == expected["approved_status"])
                for field in expected.get("human_override_fields", []):
                    support = task.get("approved", task).get("field_support", {}).get(field, {})
                    check(f"final_{expected['action_ref']}_{field}_human_override",
                          support.get("origin") == "human_override" and bool(support.get("human_change_event_id")))
                if "minimum_task_history_entries" in expected:
                    check(f"final_{expected['action_ref']}_history",
                          len(task.get("history", [])) >= expected["minimum_task_history_entries"])
    except Exception as exc:
        result.update(status="failed", failure={"code": getattr(exc, "code", type(exc).__name__),
                                                  "message": str(exc)})
    finally:
        try:
            result["tasks_after_approval"] = tasks()
            result["final_run"] = deepcopy(flow.get(workspace, run_id))
        except Exception as exc:
            result["snapshot_error"] = {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)}
            if result["status"] == "passed":
                result["status"] = "failed"
    return result
