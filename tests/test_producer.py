"""Code-owned planning contracts; no model or external service is available."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from meeting_agent.producer import MeetingProducer, RequirementsPatch, StageArtifact, TaskBrief


def source(**changes):
    return {"workspace_id": "alpha", "meeting_id": "m1", "source_revision": "s1",
            "transcript": "会议决定先核验结果。", "meeting_date": "2026-10-17", **changes}


def test_producer_has_independent_typed_stages_and_no_content_generation():
    class ForbiddenModel:
        def complete(self, *_args):
            pytest.fail("producer must never invoke a model")

    producer = MeetingProducer()
    config = producer.configuration(SimpleNamespace(model=ForbiddenModel(), refactor_options={}))
    requirements = producer.requirements("analysis")
    plan = producer.plan("analysis", source(), config, requirements)
    assert [(task.phase, task.mode, task.scope) for task in plan.tasks] == [
        ("summary", "qa", "targeted"), ("actions", "actions", "full")]
    assert plan.tasks[1].dependencies == ["source", "configuration", "requirement:actions"]
    assert "summary" not in plan.tasks[1].dependencies
    assert all(task.acceptance_criteria for task in plan.tasks)
    with pytest.raises(ValidationError):
        TaskBrief.model_validate({**plan.tasks[0].model_dump(), "mode": "execute"})


def test_phase_input_fingerprints_only_change_with_their_requirement():
    producer = MeetingProducer()
    requirements = producer.requirements("analysis")
    first = producer.plan("analysis", source(), {"model": "offline"}, requirements)
    changed = producer.update_requirements("analysis", requirements, {"summary": "只概括最终决定。"})
    second = producer.plan("analysis", source(), {"model": "offline"}, changed)
    assert first.tasks[0].input_fingerprint != second.tasks[0].input_fingerprint
    assert first.tasks[1].input_fingerprint == second.tasks[1].input_fingerprint
    assert first.source_fingerprint == second.source_fingerprint
    assert first.config_fingerprint == second.config_fingerprint
    assert producer.plan("analysis", source(), {"model": "offline"}, requirements) == first


@pytest.mark.parametrize("patch", [{}, {"summary": " "}, {"summary": None}, {"unknown": "x"}])
def test_invalid_requirements_cannot_produce_a_plan(patch):
    with pytest.raises(ValidationError):
        RequirementsPatch.model_validate(patch)


def test_kind_boundary_source_and_configuration_are_explicit_dependencies():
    producer = MeetingProducer()
    with pytest.raises(ValueError):
        producer.update_requirements("question", {"question": "谁负责？"}, {"actions": "全部行动"})
    base = producer.plan("question", source(), {"model": "A"}, {"question": "谁负责？"})
    source_change = producer.plan("question", source(meeting_date="2026-10-18"), {"model": "A"}, {"question": "谁负责？"})
    config_change = producer.plan("question", source(), {"model": "B"}, {"question": "谁负责？"})
    assert base.source_fingerprint != source_change.source_fingerprint
    assert base.config_fingerprint != config_change.config_fingerprint
    assert base.tasks[0].input_fingerprint == config_change.tasks[0].input_fingerprint


def test_new_artifact_only_links_lineage_and_cannot_copy_approval():
    producer = MeetingProducer()
    plan = producer.plan("question", source(), {}, {"question": "谁负责？"})
    previous = {"run_id": "old-run", "state": "completed", "result_fingerprint": "old-output"}
    fresh = producer.artifact("new-job", plan.tasks[0], plan, previous=previous)
    assert fresh.parent_run_id == "old-run" and fresh.run_id is None
    assert fresh.result_fingerprint is None and fresh.reused_from_job_id is None
    reused = producer.artifact("new-job", plan.tasks[0], plan, previous=previous,
                               reused_from_job_id="old-job")
    assert reused.run_id == "old-run" and reused.result_fingerprint == "old-output"
    with pytest.raises(ValidationError):
        StageArtifact.model_validate({**fresh.model_dump(), "approved": True})


def test_enabled_specialist_protocol_version_is_a_configuration_dependency(monkeypatch):
    from meeting_agent import specialist_review

    producer = MeetingProducer()
    workflow = SimpleNamespace(model=None, refactor_options={"specialist_review_enabled": True})
    first = producer.configuration(workflow)
    monkeypatch.setattr(specialist_review, "SPECIALIST_REVIEW_VERSION", "changed-offline-protocol")
    second = producer.configuration(workflow)
    assert first["specialist_review_version"] != second["specialist_review_version"]
    assert first != second
