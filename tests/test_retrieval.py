import pytest

from meeting_agent.retrieval import chunk_transcript, retrieve, tokenize


def test_chunking_keeps_speakers_newlines_and_exact_offsets():
    transcript = "  陈晨：上线日期为十月十日。\r\n王明：我负责性能压测。\n\n周莉：✅ 已记录。  "
    chunks = chunk_transcript("meeting", transcript, max_chars=30)
    assert "".join(chunk.text for chunk in chunks) == transcript
    assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))
    assert chunks[0].line_start == 1
    assert chunks[-1].line_end == 4
    assert len({chunk.chunk_id for chunk in chunks}) == len(chunks)
    for chunk in chunks:
        assert transcript[chunk.char_start:chunk.char_end] == chunk.text
        assert chunk.line_start <= chunk.line_end
    assert chunks == chunk_transcript("meeting", transcript, max_chars=30)
    assert chunks[0].chunk_id != chunk_transcript("other-meeting", transcript, max_chars=30)[0].chunk_id


def test_complete_speaker_lines_are_packed_to_a_useful_context_size():
    transcript = "".join(f"发言人{i}：这一行保留归属、内容和换行。\n" for i in range(100))
    chunks = chunk_transcript("meeting", transcript)
    assert 800 <= len(chunks[0].text) <= 900
    assert chunks[0].text.endswith("\n")
    assert chunks[1].line_start == chunks[0].line_end + 1
    assert chunks[0].line_end > chunks[0].line_start
    assert "".join(chunk.text for chunk in chunks) == transcript


def test_long_turns_remain_lossless_and_bounded_without_fabricated_prefixes():
    transcript = "周莉：" + "保留每一句原始发言。" * 37 + "\n陈晨：收到。"
    chunks = chunk_transcript("meeting", transcript, max_chars=53)
    assert all(len(chunk.text) <= 53 for chunk in chunks)
    assert "".join(chunk.text for chunk in chunks) == transcript
    assert sum("周莉：" in chunk.text for chunk in chunks) == 1
    for chunk in chunks:
        assert chunk.text == transcript[chunk.char_start:chunk.char_end]
    assert chunks[-1].line_end == 2
    with pytest.raises(ValueError):
        chunk_transcript("meeting", transcript, max_chars=0)


def test_chinese_bigram_english_casefold_and_no_stopword_only_queries():
    assert tokenize("性能压测 PostgreSQL API") == ["性能", "能压", "压测", "postgresql", "api"]
    chunks = chunk_transcript("meeting", "王明：负责 PostgreSQL performance 压测。\n周莉：准备宣传物料。")
    assert retrieve(chunks, ["postgresql PERFORMANCE"])[0] == chunks[0]
    assert retrieve(chunks, ["什么 the and"] ) == []


def test_chinese_query_finds_late_evidence_head_misses_at_same_budget():
    transcript = "主持人：先确认到场名单。\n小王：介绍项目背景。\n小李：当前暂无其他问题。\n周莉：由我负责性能压测，下周五提交报告。"
    chunks = chunk_transcript("meeting", transcript, max_chars=35)
    retrieved = retrieve(chunks, ["性能压测 谁负责"], top_k=1, max_chars=40)
    baseline = retrieve(chunks, ["性能压测 谁负责"], top_k=1, max_chars=40, strategy="head")
    assert retrieved[0].chunk_id == chunks[-1].chunk_id
    assert baseline[0].chunk_id == chunks[0].chunk_id
    assert sum(len(chunk.text) for chunk in retrieved) <= 40
    assert sum(len(chunk.text) for chunk in baseline) <= 40


def test_empty_unknown_and_very_low_overlap_are_explicitly_rejected():
    chunks = chunk_transcript("meeting", "\n".join(f"角色{i}：大家确认收到会议通知。" for i in range(30)), max_chars=25)
    assert retrieve(chunks, ["量子纠缠错误校正"]) == []
    # A corpus-wide common bigram has an IDF below the fixed minimum score.
    assert retrieve(chunks, ["确认"]) == []
    assert retrieve(chunks, []) == []
    assert retrieve([], ["确认"]) == []
    assert retrieve(chunks, ["确认"], top_k=0) == []
    assert retrieve(chunks, ["确认"], max_chars=0) == []
    with pytest.raises(ValueError):
        retrieve(chunks, ["确认"], strategy="unknown")
    with pytest.raises(ValueError):
        retrieve(chunks, ["确认"], max_chars=-1)


@pytest.mark.parametrize("strategy", ["bm25", "head"])
def test_context_budget_trimming_preserves_source_coordinates(strategy):
    transcript = "陈晨：负责网关开发，接口版本升级后进行压力测试。\n周莉：负责网关验收。"
    chunks = chunk_transcript("meeting", transcript)
    selected = retrieve(chunks, ["网关开发 网关验收"], top_k=2, max_chars=13, strategy=strategy)
    assert selected
    assert sum(len(chunk.text) for chunk in selected) == 13
    for chunk in selected:
        assert chunk.text == transcript[chunk.char_start:chunk.char_end]
        assert chunk.line_end >= chunk.line_start
    # Cropping a result must not mutate the stored source chunk object.
    assert "".join(chunk.text for chunk in chunks) == transcript


def test_multiple_queries_deduplicate_evidence_and_have_deterministic_order():
    chunks = chunk_transcript("meeting", "甲：开发网关。\n乙：开发网关。\n丙：准备演示。", max_chars=8)
    once = retrieve(chunks, ["开发网关"])
    repeated = retrieve(chunks, ["开发网关", "开发网关"])
    assert once == repeated
    assert [chunk.ordinal for chunk in once] == [0, 1]
    assert len({chunk.chunk_id for chunk in repeated}) == len(repeated)


def test_head_restores_document_order_even_when_given_shuffled_chunks():
    chunks = chunk_transcript("meeting", "甲：第一行。\n乙：第二行。\n丙：第三行。", max_chars=8)
    assert retrieve(list(reversed(chunks)), [], strategy="head") == chunks
