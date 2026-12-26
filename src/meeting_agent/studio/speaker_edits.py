"""One explicit selection is one reversible edit. There is no inference of identity."""

import json

from pydantic import Field, field_validator

from meeting_agent.schemas import StrictModel
from meeting_agent.storage import Conflict


class SpeakerSelection(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    refs: list[str] = Field(min_length=2, max_length=50)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value):
        if len(value.splitlines()) != 1 or not value.isprintable():
            raise ValueError("invalid speaker")
        return value


def overlays(edits):
    """Resolve per-turn precedence and invalidate undo even for a later same-name edit."""
    fields = {}
    latest = {}
    assignments = {}
    for item in edits:
        kind = item["kind"]
        target = item["target"]
        if kind in {"text", "terms", "undo_terms"}:
            continue
        if kind in {"speakers", "undo_speakers"}:
            data = json.loads(item["value"])
            if kind == "speakers":
                assignments[item["revision"]] = data["refs"]
            for ref in data["refs"]:
                fields["speaker", ref] = data["name"] if kind == "speakers" else ""
                latest[ref] = item["revision"]
        else:
            fields[kind, target] = item["value"]
            if kind == "speaker":
                latest[target] = item["revision"]
    undoable = {
        rev for rev, refs in assignments.items() if all(latest.get(ref) == rev for ref in refs)
    }
    return fields, undoable


def speaker_payload(doc, edit):
    if edit.kind == "undo_speakers":
        prior = next(
            (
                item
                for item in doc["changes"]
                if item["kind"] == "speakers" and str(item["revision"]) == edit.target
            ),
            None,
        )
        if not prior or edit.value or not prior["undoable"]:
            raise Conflict("selection was changed", "speaker_group_changed")
        return prior["value"]
    choice = SpeakerSelection.model_validate_json(edit.value)
    targets = set(choice.refs)
    if len(targets) != len(choice.refs) or edit.target not in targets:
        raise ValueError("invalid speaker range")
    rows = [t for t in doc["turns"] if t["id"] in targets]
    if len(rows) != len(targets) or len({t["part"] for t in rows}) != 1:
        raise ValueError("invalid speaker range")
    if any(t["speaker"] or t["original_speaker"] for t in rows):
        raise Conflict("names already present", "speaker_group_changed")
    choice.refs = [t["id"] for t in rows]
    return choice.model_dump_json()
