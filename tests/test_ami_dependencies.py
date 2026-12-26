"""Human adjacency annotations are scoring references, never inference inputs."""

from copy import deepcopy
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from meeting_agent.ami_dependencies import align_ami_dependencies, measure_dependency_context
from meeting_agent.ami_topics import align_ami_topics
from meeting_agent.schemas import Chunk, SourceContextSpan

NITE = "http://nite.sourceforge.net/"
NID = f"{{{NITE}}}id"


def _write(path, root):
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def _fixture(tmp_path):
    raw = tmp_path / "raw"
    meetings = ET.Element("root")
    meeting = ET.SubElement(meetings, "meeting", observation="DEMO")
    topic_root = ET.Element("root")
    topic = ET.SubElement(topic_root, "topic", {NID: "DEMO.topic1"})
    for agent, role, words in [("A", "PM", ["Budget", "ten", "."]),
                               ("B", "ID", ["Yes", "."])]:
        ET.SubElement(meeting, "speaker", nxt_agent=agent, role=role)
        word_root = ET.Element("root")
        for index, word in enumerate(words):
            ET.SubElement(word_root, "w", {NID: f"DEMO.{agent}.words{index}",
                          "starttime": str(1 if agent == "A" else 2),
                          "endtime": str(1.5 if agent == "A" else 2.5),
                          "punc": str(word == ".").lower()}).text = word
        _write(raw / f"words/DEMO.{agent}.words.xml", word_root)
        href = f"DEMO.{agent}.words.xml#id(DEMO.{agent}.words0)..id(DEMO.{agent}.words{len(words) - 1})"
        act_root = ET.Element("root")
        act = ET.SubElement(act_root, "dact", {NID: f"DEMO.{agent}.act1"})
        ET.SubElement(act, f"{{{NITE}}}child", href=href)
        _write(raw / f"dialogueActs/DEMO.{agent}.dialog-act.xml", act_root)
        ET.SubElement(topic, f"{{{NITE}}}child", href=href)
    _write(raw / "corpusResources/meetings.xml", meetings)
    _write(raw / "topics/DEMO.topic.xml", topic_root)
    ontology = ET.Element("ap-type", {NID: "apt_0", "name": "root"})
    ET.SubElement(ontology, "ap-type", {NID: "apt_1", "name": "POS", "gloss": "Support"})
    _write(raw / "ontologies/ap-types.xml", ontology)
    root = ET.Element("root")
    pair = ET.SubElement(root, "adjacency-pair", {NID: "DEMO.pair1"})
    for role, href in [("source", "DEMO.A.dialog-act.xml#id(DEMO.A.act1)"),
                       ("target", "DEMO.B.dialog-act.xml#id(DEMO.B.act1)"),
                       ("type", "ap-types.xml#id(apt_1)")]:
        ET.SubElement(pair, f"{{{NITE}}}pointer", role=role, href=href)
    _write(raw / "dialogueActs/DEMO.adjacency-pairs.xml", root)
    transcript = "[00:00:01] Project Manager: Budget ten.\n[00:00:02] Industrial Designer: Yes.\n"
    return raw, transcript


def test_pairs_are_exact_source_spans_with_the_original_other_speaker(tmp_path):
    raw, transcript = _fixture(tmp_path)
    _, alignment = align_ami_topics(raw, "DEMO", transcript)
    pairs, audit = align_ami_dependencies(raw, "DEMO", transcript, alignment_audit=alignment)
    assert audit["total_source_pairs"] == audit["eligible_pairs"] == 1
    assert audit["skipped_pairs"] == 0
    assert pairs[0]["type"] == "POS" and pairs[0]["type_id"] == "apt_1"
    assert pairs[0]["source_act_id"] == "DEMO.A.act1"
    assert pairs[0]["target_act_id"] == "DEMO.B.act1"
    assert [transcript[span["char_start"]:span["char_end"]]
            for span in pairs[0]["source_spans"]] == ["Budget", "ten", "."]
    assert {span["speaker"] for span in pairs[0]["source_spans"]} == {"Project Manager"}
    assert {span["speaker"] for span in pairs[0]["target_spans"]} == {"Industrial Designer"}
    assert pairs[0]["source_spans"][0]["timestamp_start"] == 1
    assert "ontologies/ap-types.xml" in audit["source_files_sha256"]


@pytest.mark.parametrize("change", ["source", "target", "duplicate_source", "invalid_path",
                                   "invalid_type", "duplicate_id"])
def test_missing_ambiguous_and_invalid_links_fail_closed(tmp_path, change):
    raw, transcript = _fixture(tmp_path)
    path = raw / "dialogueActs/DEMO.adjacency-pairs.xml"
    root = ET.parse(path).getroot()
    pair = root[0]
    reasons = {"source": "missing_source", "target": "missing_target",
               "duplicate_source": "ambiguous_source", "invalid_path": "invalid_endpoint_reference",
               "invalid_type": "invalid_type_reference", "duplicate_id": "ambiguous_pair_id"}
    if change in {"source", "target"}:
        pair.remove(pair[0 if change == "source" else 1])
    elif change == "duplicate_source":
        pair.append(deepcopy(pair[0]))
    elif change == "invalid_path":
        pair[0].set("href", "../other.xml#id(DEMO.A.act1)")
    elif change == "invalid_type":
        pair[2].set("href", "../ap-types.xml#id(apt_1)")
    else:
        root.append(deepcopy(pair))
    _write(path, root)
    pairs, audit = align_ami_dependencies(raw, "DEMO", transcript)
    assert pairs == []
    assert audit["skipped_by_reason"] == {reasons[change]: len(root)}


def test_changed_transcript_omits_unaligned_link(tmp_path):
    raw, transcript = _fixture(tmp_path)
    pairs, audit = align_ami_dependencies(raw, "DEMO", transcript.replace("Budget", "Money"))
    assert pairs == []
    assert audit["skipped_by_reason"] == {"unaligned_endpoint": 1}


@pytest.mark.parametrize("kind", ["coordinate", "hash", "source"])
def test_cached_alignment_requires_current_words_coordinates_and_hashes(tmp_path, kind):
    raw, transcript = _fixture(tmp_path)
    _, alignment = align_ami_topics(raw, "DEMO", transcript)
    if kind == "coordinate":
        alignment["word_alignments"][0]["char_start"] += 1
    elif kind == "hash":
        alignment["transcript_sha256"] = "forged"
    else:
        path = raw / "words/DEMO.A.words.xml"
        path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="stale or invalid"):
        align_ami_dependencies(raw, "DEMO", transcript, alignment_audit=alignment)


def test_adjacency_symlink_cannot_escape_source_root(tmp_path):
    raw, transcript = _fixture(tmp_path)
    path = raw / "dialogueActs/DEMO.adjacency-pairs.xml"
    external = tmp_path / "outside.xml"
    external.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(external)
    with pytest.raises(ValueError, match="leaves raw root"):
        align_ami_dependencies(raw, "DEMO", transcript)


def _hierarchy(*, context_end=0, split_parent=False, split_target=False):
    transcript = "Budget ten.\nYes indeed.\n"

    def chunk(id_, left, right, parent=None, speaker=None, context=None):
        return Chunk(chunk_id=id_, meeting_id="meeting", ordinal=0,
                     char_start=left, char_end=right, text=transcript[left:right],
                     line_start=1, line_end=1, parent_id=parent, speaker=speaker,
                     search_context_spans=context or [])

    context = ([SourceContextSpan(char_start=0, char_end=context_end, role="antecedent")]
               if context_end else [])
    split = transcript.index("Yes")
    children = [chunk("source", 0, split, "p1", "A"),
                chunk("target", split, len(transcript) if not split_target else split + 4,
                      "p2" if split_parent else "p1", "B", context)]
    if split_target:
        children.append(chunk("target2", split + 4, len(transcript), "p1", "B"))
    parents = [chunk("p1", 0, split if split_parent else len(transcript))]
    if split_parent:
        parents.append(chunk("p2", split, len(transcript)))
    hierarchy = SimpleNamespace(transcript=transcript, children=children, parents=parents)
    pairs = [{"pair_id": "pair1", "type": "POS", "source_spans": [
        {"char_start": 0, "char_end": 6}, {"char_start": 7, "char_end": 11}],
        "target_spans": [{"char_start": split, "char_end": len(transcript) - 1}]}]
    return hierarchy, pairs


@pytest.mark.parametrize(("context_end", "expected"), [(0, "none"), (6, "partial"), (11, "full")])
def test_raw_vs_context_coverage_and_parent_split(context_end, expected):
    hierarchy, pairs = _hierarchy(context_end=context_end, split_parent=True)
    metrics = measure_dependency_context(hierarchy, pairs)
    assert metrics["target_child_observations"] == 1
    assert metrics["raw"]["none"] == 1
    assert metrics["context"][expected] == 1
    assert metrics["split_parent_count"] == 1
    assert metrics["split_parent_rate"] == 1
    assert hierarchy.children[1].speaker == "B"  # antecedent never changes child metadata
    if expected == "full":
        assert metrics["newly_full_context"] == 1
        assert metrics["context"]["source_char_recall"] == 1


def test_partial_target_children_keep_shared_denominator_and_any_all_counts():
    hierarchy, pairs = _hierarchy(context_end=11, split_target=True)
    metrics = measure_dependency_context(hierarchy, pairs)
    assert metrics["matched_pairs"] == 1
    assert metrics["pairs_with_multiple_target_children"] == 1
    assert metrics["target_child_observations"] == 2
    assert metrics["context"]["full_rate"] == 0.5
    assert metrics["pair_level"]["context_any_child_full"] == 1
    assert metrics["pair_level"]["context_all_child_full"] == 0
    assert metrics["split_parent_rate"] == 0


def test_overlapping_context_spans_never_double_count_source_characters():
    hierarchy, pairs = _hierarchy(context_end=11)
    hierarchy.children[1].search_context_spans.append(
        SourceContextSpan(char_start=1, char_end=6, role="previous_clause"))
    metrics = measure_dependency_context(hierarchy, pairs)
    assert metrics["context"]["full"] == 1
    assert metrics["context"]["source_char_recall"] == 1


def test_invalid_intervals_or_nonverbatim_body_are_rejected():
    hierarchy, pairs = _hierarchy()
    pairs[0]["source_spans"][0]["char_start"] = 0.5
    with pytest.raises(ValueError, match="must be integers"):
        measure_dependency_context(hierarchy, pairs)
    hierarchy, pairs = _hierarchy()
    hierarchy.children[1].text = "generated paraphrase"
    with pytest.raises(ValueError, match="exact source"):
        measure_dependency_context(hierarchy, pairs)


def test_empty_denominator_is_unavailable_not_zero_success():
    hierarchy, _ = _hierarchy()
    metrics = measure_dependency_context(hierarchy, [])
    assert metrics["raw"]["full_rate"] is None
    assert metrics["split_parent_rate"] is None
