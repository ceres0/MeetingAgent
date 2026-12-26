"""Source alignment tests, independent of retrieval answers and model output."""

from xml.etree import ElementTree as ET

import pytest

from meeting_agent.ami_topics import align_ami_topics
from meeting_agent.schemas import MeetingInput

NITE = "http://nite.sourceforge.net/"
NID = f"{{{NITE}}}id"


def _write_xml(path, root):
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def _source(tmp_path, *, repeated=False):
    """A source turn crosses topics; another speaker overlaps it in time."""
    raw = tmp_path / "raw"
    meetings = ET.Element("root")
    meeting = ET.SubElement(meetings, "meeting", observation="TEST1")
    for agent, role in [("A", "PM"), ("B", "ID")]:
        ET.SubElement(meeting, "speaker", nxt_agent=agent, role=role)
    _write_xml(raw / "corpusResources/meetings.xml", meetings)
    words = {"A": [("Battery", 1.1, 1.3, False), ("lasts", 1.3, 1.5, False),
                   ("long", 1.5, 1.8, False), (".", 1.8, 1.8, True),
                   ("Pricing", 2.1, 2.4, False), ("next", 2.4, 2.6, False),
                   (".", 2.6, 2.6, True)],
             "B": [("Yes", 1.7, 1.9, False), (".", 1.9, 1.9, True)]}
    if repeated:
        words["B"] += [("Yes", 1.7, 1.9, False), (".", 1.9, 1.9, True)]
    for agent, tokens in words.items():
        root = ET.Element("root")
        for index, (word, start, end, punc) in enumerate(tokens):
            ET.SubElement(root, "w", {NID: f"TEST1.{agent}.words{index}",
                                      "starttime": str(start), "endtime": str(end),
                                      "punc": str(punc).lower()}).text = word
        _write_xml(raw / f"words/TEST1.{agent}.words.xml", root)
        acts = ET.Element("root")
        ranges = [(0, 6)] if agent == "A" else [(0, 1)]
        if repeated and agent == "B":
            ranges.append((2, 3))
        for index, (start, end) in enumerate(ranges):
            act = ET.SubElement(acts, "dact", {NID: f"TEST1.{agent}.act{index}"})
            ET.SubElement(act, f"{{{NITE}}}child", href=_href(agent, start, end))
        _write_xml(raw / f"dialogueActs/TEST1.{agent}.dialog-act.xml", acts)
    topics = ET.Element("root")
    battery = ET.SubElement(topics, "topic", {NID: "TEST1.topic.battery"})
    ET.SubElement(battery, f"{{{NITE}}}pointer", role="scenario_topic_type",
                  href="default-topics.xml#id(top.1)")
    ET.SubElement(battery, f"{{{NITE}}}child", href=_href("A", 0, 3))
    ET.SubElement(battery, f"{{{NITE}}}child", href=_href("B", 0, len(words["B"]) - 1))
    pricing = ET.SubElement(topics, "topic", {NID: "TEST1.topic.pricing"})
    ET.SubElement(pricing, f"{{{NITE}}}child", href=_href("A", 4, 6))
    _write_xml(raw / "topics/TEST1.topic.xml", topics)
    transcript = ("[00:00:01] Project Manager: Battery lasts long. Pricing next.\n"
                  "[00:00:01] Industrial Designer: Yes.\n")
    if repeated:
        transcript += "[00:00:01] Industrial Designer: Yes.\n"
    return raw, transcript


def _href(agent, start, end):
    return f"TEST1.{agent}.words.xml#id(TEST1.{agent}.words{start})..id(TEST1.{agent}.words{end})"


def test_exact_source_words_split_long_act_and_preserve_interleaved_regions(tmp_path):
    raw, transcript = _source(tmp_path)
    segments, audit = align_ami_topics(raw, "TEST1", transcript)
    assert audit["alignment_method"] == "exact-source-render"
    assert audit["confidence"] == "exact"
    assert audit["matched_source_words"] == audit["total_source_words"] == 9
    assert audit["unaligned_transcript_chars"] == 0
    assert audit["errors"] == []
    assert [segment.topic for segment in segments] == [
        "TEST1.topic.battery", "TEST1.topic.pricing", "TEST1.topic.battery"]
    assert transcript[segments[1].char_start:segments[1].char_end] == "Pricing next.\n"
    assert segments[1].speaker == "Project Manager"
    assert segments[1].timestamp_start == 2.1
    assert segments[1].timestamp_end == 2.6
    assert segments[2].timestamp_start == 1.7  # speech overlaps; source order is retained
    assert len(audit["reference_regions"]) == 3
    assert [boundary["char_offset"] for boundary in audit["reference_boundaries"]] == [
        transcript.index("Pricing"), transcript.index("[00:00:01] Industrial")]
    MeetingInput(title="test", transcript=transcript, segments=segments)
    for word in audit["word_alignments"]:
        assert transcript[word["char_start"]:word["char_end"]].strip()
    assert audit["topics"][0]["type_ids"] == ["top.1"]
    assert all("abstractive" not in name and "extractive" not in name
               for name in audit["source_files_sha256"])


def test_repeated_exact_lines_have_source_order_proof(tmp_path):
    raw, transcript = _source(tmp_path, repeated=True)
    segments, audit = align_ami_topics(raw, "TEST1", transcript)
    assert len(segments) == 4
    assert audit["ambiguous_transcript_lines"] == 0
    assert audit["matched_source_words"] == 11
    yes = [word for word in audit["word_alignments"]
           if transcript[word["char_start"]:word["char_end"]] == "Yes"]
    assert [word["word_id"] for word in yes] == ["TEST1.B.words0", "TEST1.B.words2"]
    assert yes[0]["char_start"] != yes[1]["char_start"]


def test_removed_repeated_line_is_ambiguous_and_never_guessed(tmp_path):
    raw, transcript = _source(tmp_path, repeated=True)
    transcript = "\n".join(transcript.splitlines()[:2]) + "\n"
    segments, audit = align_ami_topics(raw, "TEST1", transcript)
    assert audit["alignment_method"] == "unique-exact-lines"
    assert audit["ambiguous_transcript_lines"] == 1
    assert audit["unaligned_transcript_lines"] == 1
    assert all(segment.speaker == "Project Manager" for segment in segments)
    assert audit["unaligned_rendered_source_words"] == 4


def test_same_time_and_speaker_do_not_override_changed_words(tmp_path):
    raw, transcript = _source(tmp_path)
    transcript = transcript.replace("Battery", "Solar")
    segments, audit = align_ami_topics(raw, "TEST1", transcript)
    assert len(segments) == 1
    assert segments[0].speaker == "Industrial Designer"
    assert audit["matched_source_words"] == 2
    assert audit["unaligned_transcript_lines"] == 1
    assert audit["reference_boundaries"] == []


def test_no_matching_words_returns_no_annotations_or_reference_boundaries(tmp_path):
    raw, _ = _source(tmp_path)
    segments, audit = align_ami_topics(raw, "TEST1", "[00:00:01] Project Manager: Invented.\n")
    assert segments == []
    assert audit["confidence"] == "none"
    assert audit["matched_source_words"] == 0
    assert audit["reference_boundaries"] == []
    assert audit["reference_regions"] == []


def test_crlf_and_missing_final_newline_preserve_real_character_coordinates(tmp_path):
    raw, transcript = _source(tmp_path)
    transcript = transcript.rstrip("\n").replace("\n", "\r\n")
    segments, audit = align_ami_topics(raw, "TEST1", transcript)
    assert audit["alignment_method"] == "exact-source-render"
    assert audit["unaligned_transcript_chars"] == 0
    assert segments[-1].char_end == len(transcript)
    assert transcript[segments[-1].char_start:].startswith("[00:00:01]")
    assert transcript[audit["word_alignments"][-1]["char_start"]:] == "."


def test_nested_topics_use_explicit_level_without_guessing(tmp_path):
    raw, transcript = _source(tmp_path)
    path = raw / "topics/TEST1.topic.xml"
    topics = ET.parse(path).getroot()
    battery = topics[0]
    # Words are referenced in nested topic; ancestors inherit this coverage.
    battery.remove(battery[1])
    nested = ET.SubElement(battery, "topic", {NID: "TEST1.topic.battery.lifetime"})
    ET.SubElement(nested, f"{{{NITE}}}child", href=_href("A", 0, 3))
    _write_xml(path, topics)
    outer, audit = align_ami_topics(raw, "TEST1", transcript)
    inner, inner_audit = align_ami_topics(raw, "TEST1", transcript, topic_level=1)
    assert outer[0].topic == "TEST1.topic.battery"
    assert inner[0].topic == "TEST1.topic.battery.lifetime"
    assert inner[1].topic is None and inner[2].topic is None
    assert audit["topics"][1] == {
        "id": "TEST1.topic.battery.lifetime", "type_ids": [], "level": 1,
        "parent_id": "TEST1.topic.battery"}
    assert inner_audit["topic_level"] == 1
    assert inner_audit["unlabeled_aligned_word_occurrences"] == 5


def test_conflicting_source_topics_fail_closed_per_word_region(tmp_path):
    raw, transcript = _source(tmp_path)
    path = raw / "topics/TEST1.topic.xml"
    topics = ET.parse(path).getroot()
    ET.SubElement(topics[1], f"{{{NITE}}}child", href=_href("A", 0, 0))
    _write_xml(path, topics)
    segments, audit = align_ami_topics(raw, "TEST1", transcript)
    assert segments[0].topic is None
    assert segments[1].topic == "TEST1.topic.battery"
    assert audit["ambiguous_topic_words"] == 1
    assert audit["confidence"] == "partial-exact"
    assert audit["unaligned_transcript_chars"] == 0


@pytest.mark.parametrize("href", [
    "../../secret.xml#id(x)", "OTHER.A.words.xml#id(TEST1.A.words0)",
    _href("A", 0, 999), _href("A", 3, 0), "nonsense",
])
def test_bad_topic_references_are_audited_without_guessing(tmp_path, href):
    raw, transcript = _source(tmp_path)
    path = raw / "topics/TEST1.topic.xml"
    topics = ET.parse(path).getroot()
    topics[0][1].set("href", href)
    _write_xml(path, topics)
    segments, audit = align_ami_topics(raw, "TEST1", transcript)
    assert segments[0].topic is None
    assert audit["errors"][0]["kind"] == "invalid_topic_reference"
    assert audit["unlabeled_aligned_word_occurrences"] == 4


def test_bad_act_reference_omits_only_affected_transcript_region(tmp_path):
    raw, transcript = _source(tmp_path)
    path = raw / "dialogueActs/TEST1.A.dialog-act.xml"
    root = ET.parse(path).getroot()
    root[0][0].set("href", _href("B", 0, 1))
    _write_xml(path, root)
    segments, audit = align_ami_topics(raw, "TEST1", transcript)
    assert len(segments) == 1 and segments[0].speaker == "Industrial Designer"
    assert audit["errors"][0]["kind"] == "invalid_act_reference"


def test_identifier_and_symlink_cannot_escape_source_root(tmp_path):
    raw, transcript = _source(tmp_path)
    with pytest.raises(ValueError, match="simple AMI identifier"):
        align_ami_topics(raw, "../TEST1", transcript)
    path = raw / "topics/TEST1.topic.xml"
    external = tmp_path / "external.xml"
    external.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(external)
    with pytest.raises(ValueError, match="leaves raw root"):
        align_ami_topics(raw, "TEST1", transcript)


def test_source_hash_changes_with_topics_and_never_reads_label_files(tmp_path):
    raw, transcript = _source(tmp_path)
    _, before = align_ami_topics(raw, "TEST1", transcript)
    labels = raw / "abstractive"
    labels.mkdir()
    (labels / "TEST1.abssumm.xml").write_text("INVALID SECRET ANSWERS")
    _, with_labels = align_ami_topics(raw, "TEST1", transcript)
    assert with_labels["raw_source_sha256"] == before["raw_source_sha256"]
    path = raw / "topics/TEST1.topic.xml"
    path.write_bytes(path.read_bytes() + b"\n")
    _, changed = align_ami_topics(raw, "TEST1", transcript)
    assert changed["raw_source_sha256"] != before["raw_source_sha256"]


def test_raw_words_missing_from_dialogue_acts_are_counted_separately(tmp_path):
    raw, transcript = _source(tmp_path)
    path = raw / "words/TEST1.A.words.xml"
    root = ET.parse(path).getroot()
    ET.SubElement(root, "w", {NID: "TEST1.A.words7", "starttime": "5.0",
                              "endtime": "5.1"}).text = "omitted"
    _write_xml(path, root)
    _, audit = align_ami_topics(raw, "TEST1", transcript)
    assert audit["alignment_method"] == "exact-source-render"
    assert audit["source_words_without_rendered_act"] == 1
    assert audit["unaligned_rendered_source_words"] == 0
    assert audit["unaligned_source_words"] == 1
    assert audit["unaligned_transcript_chars"] == 0
