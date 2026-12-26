from dataclasses import dataclass

from meeting_agent.chunking import ChunkingConfig, build_hierarchy
from meeting_agent.topic_boundaries import protect_dialogue_boundaries


@dataclass
class Turn:
    start: int
    end: int


def spans(*lines):
    offset, turns = 0, []
    for line in lines:
        turns.append(Turn(offset, offset + len(line)))
        offset += len(line)
    return "".join(lines), turns


def test_question_and_its_following_turn_are_not_split():
    text, turns = spans("[00:01:00] A: Why this design?\r\n", "B: It avoids extra purchases.\r\n",
                        "C: Next issue.\r\n")
    kept, trace = protect_dialogue_boundaries(text, [turns[1].start, turns[2].start], turns)
    assert kept == [turns[2].start]
    assert trace["protected_boundary_count"] == 1
    assert trace["protected_boundaries"][0]["reason"] == "adjacent_question_reply"


def test_explicit_correction_is_protected_but_plain_topic_change_is_not():
    text, turns = spans("甲：成本暂定五元。\n", "乙：更正，成本是六元。\n", "丙：接着讨论人员安排。\n")
    kept, trace = protect_dialogue_boundaries(text, [turns[1].start, turns[2].start], turns)
    assert kept == [turns[2].start]
    assert trace["protected_boundaries"][0]["reason"] == "explicit_correction_reply"


def test_only_adjacent_complete_turn_boundaries_are_modified():
    text, turns = spans("A: Question?\n", "B: Answer.\n")
    kept, trace = protect_dialogue_boundaries(text, [0, 4], turns)
    assert kept == [0, 4]
    assert trace["protected_boundary_count"] == 0


def test_empty_cut_set_never_invents_boundaries():
    text, turns = spans("甲：为什么？\n", "乙：理由如下。\n")
    assert protect_dialogue_boundaries(text, [], turns)[0] == []


def test_guard_changes_parents_only_and_explicit_topics_still_win():
    text = ("Alice: Why do we need the rubber cover for everyday handling?\n"
            "Bob: It reduces slipping and makes batteries easier to replace.\n")
    original = build_hierarchy("m", text, config=ChunkingConfig(child_strategy="turn", min_semantic_chars=5))
    guarded = build_hierarchy("m", text, config=ChunkingConfig(child_strategy="turn", min_semantic_chars=5,
                                                               protect_dialogue_pairs=True))
    assert [c.model_dump(exclude={"parent_id"}) for c in original.children] == [
        c.model_dump(exclude={"parent_id"}) for c in guarded.children]
    assert len(guarded.parents) == 1
    assert guarded.diagnostics["protected_dialogue_boundary_count"] == 1
    explicit = "Topic: Design\n" + text.splitlines(keepends=True)[0] + "Topic: Battery\n" + text.splitlines(keepends=True)[1]
    result = build_hierarchy("m", explicit, config=ChunkingConfig(protect_dialogue_pairs=True))
    assert len(result.parents) == 2
    assert result.diagnostics["protected_dialogue_boundary_count"] == 0


def test_safety_cap_still_applies_with_guard():
    text = "Alice: " + "Why this choice? " * 12 + "?\nBob: " + "A long answer. " * 30
    hierarchy = build_hierarchy("m", text, config=ChunkingConfig(protect_dialogue_pairs=True,
                                max_parent_chars=80, min_semantic_chars=5))
    assert all(len(parent.text) <= 80 for parent in hierarchy.parents)
