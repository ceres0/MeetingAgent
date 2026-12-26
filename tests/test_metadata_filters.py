"""Structured constraints must not mix the attribution of different turns."""

import pytest

from meeting_agent.metadata_filters import filter_chunks
from meeting_agent.schemas import Chunk, RetrievalFilters, TranscriptSegment


def source(**metadata):
    return Chunk(chunk_id="m:0", meeting_id="m", ordinal=0,
                 text="Alice: plan.\nBob: cost.\n", line_start=1, line_end=2,
                 char_start=0, char_end=23, **metadata)


def test_combined_constraints_must_match_the_same_segment():
    chunk = source(speakers=["Alice", "Bob"], timestamp_start=0, timestamp_end=30,
                   segments=[
                       TranscriptSegment(char_start=0, char_end=13, speaker="Alice",
                                         timestamp_start=0, timestamp_end=10, topic="plan"),
                       TranscriptSegment(char_start=13, char_end=23, speaker="Bob",
                                         timestamp_start=20, timestamp_end=30, topic="cost"),
                   ])
    assert filter_chunks([chunk], RetrievalFilters(speaker="Alice", topic="plan", timestamp_end=10)) == [chunk]
    assert filter_chunks([chunk], RetrievalFilters(speaker="Alice", timestamp_start=20)) == []
    assert filter_chunks([chunk], RetrievalFilters(speaker="Alice", topic="cost")) == []
    assert filter_chunks([chunk], RetrievalFilters(topic="plan", timestamp_start=20)) == []


@pytest.mark.parametrize("filters,expected", [
    ({"timestamp_start": 10}, True),
    ({"timestamp_end": 10}, True),
    ({"timestamp_start": 10, "timestamp_end": 10}, True),
    ({"timestamp_start": 10.01}, False),
    ({"timestamp_end": 9.99}, False),
])
def test_time_overlap_is_inclusive_and_missing_end_is_a_point(filters, expected):
    chunk = source(timestamp_start=10)
    assert bool(filter_chunks([chunk], RetrievalFilters(**filters))) is expected


@pytest.mark.parametrize("filters", [
    {"speaker": "Alice"}, {"topic": "cost"}, {"timestamp_start": 1}, {"timestamp_end": 10},
])
def test_unknown_metadata_cannot_satisfy_a_constraint(filters):
    assert filter_chunks([source()], RetrievalFilters(**filters)) == []


def test_legacy_chunk_fields_remain_filterable_with_exact_names():
    chunk = source(speaker="Alice", speakers=["Alice"], topic="plan",
                   timestamp_start=10, timestamp_end=20)
    assert filter_chunks([chunk], RetrievalFilters(speaker="Alice", topic="plan", timestamp_start=20)) == [chunk]
    assert filter_chunks([chunk], RetrievalFilters(speaker="Al")) == []
    assert filter_chunks([chunk], RetrievalFilters(topic="Plan")) == []


def test_known_segment_metadata_does_not_inherit_another_turns_chunk_summary():
    chunk = source(speaker="Alice", topic="plan", timestamp_start=10, timestamp_end=20,
                   segments=[TranscriptSegment(char_start=0, char_end=23)])
    assert filter_chunks([chunk], RetrievalFilters(speaker="Alice")) == []
    assert filter_chunks([chunk], RetrievalFilters(timestamp_start=0)) == []


def test_no_constraints_preserve_source_order():
    chunks = [source(), source().model_copy(update={"chunk_id": "m:1"})]
    assert filter_chunks(chunks, None) is chunks
    assert filter_chunks(chunks, RetrievalFilters()) == chunks
