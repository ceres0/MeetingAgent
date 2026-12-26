"""Calendar parsing does not authorize facts or loosen verbatim provenance."""

import hashlib
from copy import deepcopy
from datetime import date, datetime

import pytest

from meeting_agent.evidence_units import build_evidence_units, resolve_model_draft
from meeting_agent.schemas import Chunk
from meeting_agent.semantic_dates import derive_due_date, normalize_action_due_date
from meeting_agent.validation import validate_draft

ANCHOR = "2026-10-09"
ZONE = "Asia/Shanghai"


@pytest.mark.parametrize("raw,expected", [
    ("10月12日前", "2026-10-12"),
    ("10 月 12 日前", "2026-10-12"),
    ("最晚 10 月 14 日完成联系", "2026-10-14"),
    ("必须在10月14日前完成核对", "2026-10-14"),
    ("截止日期为10月14日", "2026-10-14"),
    ("截至2026年10月14日", "2026-10-14"),
    ("  最迟在 10 月 14 日之前提交记录。  ", "2026-10-14"),
    ("十月十四号前", "2026-10-14"),
    ("二〇二六年十一月二十一日", "2026-11-21"),
    ("二零二六 年 十 月 十三 日", "2026-10-13"),
    ("2026年10月13日", "2026-10-13"),
    ("2026-10-13前", "2026-10-13"),
    ("下周二就是10月13日", "2026-10-13"),
    ("下周二（10 月 13 日）前", "2026-10-13"),
    ("2026年10月13日（下周二）", "2026-10-13"),
    ("下周二，即2026年10月13日", "2026-10-13"),
    ("下周二也就是10月13日", "2026-10-13"),
    ("最晚下周二完成联系", "2026-10-13"),
])
def test_unique_calendar_expressions_resolve_without_rewriting_raw(raw, expected):
    result = derive_due_date(raw, ANCHOR, ZONE)
    assert result["due_date"] == expected
    assert result["due_raw"] == raw
    assert result["due_date_ambiguous"] is False
    assert result["due_date_derivation"]


@pytest.mark.parametrize("raw", [
    "10月12日至14日", "10月12日—10月14日", "10月12日/10月13日", "10月12日或13日",
    "10月12日和10月13日", "10月12日、10月13日", "10月12日到10月14日",
    "不是10月12日，是10月14日", "不要定在10月12日", "10月12日取消", "未确定10月12日",
    "10月14日完成并非最终承诺", "10月14日完成仅为备选方案",
    "大约10月12日", "10月12日前后", "10月12日以后", "10月12日17点前", "10月12日左右",
    "下周二就是10月14日", "明天（10月12日）", "下周二或10月13日", "下周二10月13日",
    "下周二（10月13日", "10月13日就是10月13日", "2026年2月29日", "4月31日", "十三月一日",
    "二〇二六年一一月二一日", "两月十二日", "26年10月12日", "2026年10月0日",
    "下周二至下周五", "周五", "今年十月十二日", "到时候再确认",
])
def test_negation_ranges_alternatives_conflicts_and_unsupported_forms_remain_unknown(raw):
    result = derive_due_date(raw, ANCHOR, ZONE)
    assert result == {"due_raw": raw, "due_date": None, "due_date_ambiguous": True,
                      "due_date_derivation": None}


@pytest.mark.parametrize("anchor,zone", [(None, ZONE), (ANCHOR, None), ("invalid-date", ZONE),
                                        (ANCHOR, "Mars/Moon"), (datetime(2026, 10, 9), ZONE)])
def test_missing_or_invalid_calendar_context_cannot_supply_year_or_relative_date(anchor, zone):
    for raw in ("10月12日前", "下周二", "下周二就是10月13日"):
        assert derive_due_date(raw, anchor, zone)["due_date"] is None


def test_explicit_year_needs_no_current_day_and_invalid_supplied_timezone_is_rejected():
    for raw in ("2028年2月29日", "二〇二八年二月二十九日"):
        assert derive_due_date(raw, None, None)["due_date"] == "2028-02-29"
        assert derive_due_date(raw, None, "Mars/Moon")["due_date"] is None
    assert derive_due_date("2028-02-29", None, None)["due_date"] == "2028-02-29"
    assert derive_due_date("2028-02-29", ANCHOR, "Mars/Moon")["due_date"] is None


def test_yearless_dates_never_roll_forward_and_boundary_ambiguity_is_preserved():
    assert derive_due_date("9月30日", ANCHOR, ZONE)["due_date"] == "2026-09-30"
    assert derive_due_date("1月2日", "2026-12-31", ZONE)["due_date"] is None
    assert derive_due_date("12月30日", "2027-01-01", ZONE)["due_date"] is None
    assert derive_due_date("明天", "2026-12-31", ZONE)["due_date"] == "2027-01-01"
    assert derive_due_date("2027年1月2日", "2026-12-31", ZONE)["due_date"] == "2027-01-02"
    assert derive_due_date("下周二就是2027年1月5日", "2026-12-31", ZONE)["due_date"] == "2027-01-05"
    assert derive_due_date("下周二就是1月5日", "2026-12-31", ZONE)["due_date"] is None
    assert derive_due_date("明天", date.max, ZONE)["due_date"] is None
    assert derive_due_date("下周二", date.max, ZONE)["due_date"] is None


def test_leap_dates_use_the_meeting_year_without_searching_a_future_leap_year():
    assert derive_due_date("2月29日", "2028-02-01", ZONE)["due_date"] == "2028-02-29"
    assert derive_due_date("2月29日", "2026-02-01", ZONE)["due_date"] is None


def test_existing_iso_and_weekday_derivation_strings_are_unchanged():
    for raw in ("2026-10-13", "20261013", "2026-W42-2"):
        result = derive_due_date(raw, None, None)
        assert result["due_date"] == "2026-10-13" and result["due_date_derivation"] == "explicit_iso_date"
    for raw, expected in (("下周五", "2026-10-16"), ("下周五前", "2026-10-16"),
                          ("本周日", "2026-10-11"), ("这周一", "2026-10-05"), ("明天", "2026-10-08")):
        result = derive_due_date(raw, "2026-10-07", "Asia/Tokyo")
        assert result["due_date"] == expected
        assert result["due_date_derivation"] == f"calendar_week_monday_v1;meeting_date=2026-10-07;timezone=Asia/Tokyo;raw={raw}"


def supported_action(source_raw, *, due_raw=None, support="supported"):
    transcript = f"小王：我负责联系搬运车辆，{source_raw}。"
    revision = hashlib.sha256(transcript.encode()).hexdigest()
    chunk = Chunk(chunk_id="c1", meeting_id="m1", workspace_id="local", source_revision=revision,
                  ordinal=0, text=transcript, char_start=0, char_end=len(transcript), line_start=1, line_end=1)
    units = build_evidence_units([chunk])
    identifier = units[0]["unit_id"]
    raw = {"item_id": "transport", "title": "联系搬运车辆", "owner": "小王", "due_date": None,
           "due_raw": source_raw if due_raw is None else due_raw, "source_action_quote": "联系搬运车辆",
           "evidence_ids": [identifier], "field_support": {
               "title": {"supporting_evidence_ids": [identifier]},
               "owner": {"supporting_evidence_ids": [identifier]},
               "due_date": {"support": support, "origin": "meeting_explicit",
                            "supporting_evidence_ids": [identifier], "raw_value": source_raw,
                            "derivation": "stale model statement: due_date is empty"},
           }}
    draft = resolve_model_draft({"actions": [raw]}, units)
    options = {"workspace_id": "local", "meeting_id": "m1", "source_revision": revision,
               "transcript": transcript, "evidence_units": units, "meeting_date": ANCHOR, "meeting_timezone": ZONE}
    return draft, [chunk], options


def test_new_date_flows_through_real_source_validator_without_changing_evidence():
    draft, chunks, options = supported_action("最晚 10 月 14 日完成联系")
    action = draft["actions"][0]
    before = deepcopy(action)
    normalize_action_due_date(action, ANCHOR, ZONE)
    assert action["due_date"] == "2026-10-14"
    assert action["due_raw"] == before["due_raw"]
    assert action["citations"] == before["citations"]
    support = action["field_support"]["due_date"]
    assert support["supporting_evidence_ids"] == before["field_support"]["due_date"]["supporting_evidence_ids"]
    assert support["raw_value"] == before["field_support"]["due_date"]["raw_value"]
    assert support["origin"] == "meeting_inferred"
    assert support["derivation"] == action["due_date_derivation"]
    assert validate_draft(draft, chunks, mode="actions", strict_semantics=True, **options) == []


def test_recognition_whitespace_does_not_relax_verbatim_date_source_binding():
    draft, chunks, options = supported_action("最晚 10 月 14 日完成联系", due_raw="10月14日")
    normalize_action_due_date(draft["actions"][0], ANCHOR, ZONE)
    assert draft["actions"][0]["due_date"] == "2026-10-14"
    errors = validate_draft(draft, chunks, mode="actions", strict_semantics=True, **options)
    assert "actions[0].due_raw_not_in_own_evidence" in errors
    assert "actions[0].due_date_not_in_own_evidence" in errors


@pytest.mark.parametrize("status", ["insufficient", "ambiguous", "contradicted"])
def test_calendar_success_never_upgrades_semantic_support(status):
    draft, chunks, options = supported_action("10 月 14 日前", support=status)
    normalize_action_due_date(draft["actions"][0], ANCHOR, ZONE)
    action = draft["actions"][0]
    assert action["due_date"] == "2026-10-14"
    assert action["field_support"]["due_date"]["support"] == status
    errors = validate_draft(draft, chunks, mode="actions", strict_semantics=True, **options)
    assert any(error.endswith(f"field_support.due_date.{status}") for error in errors)


@pytest.mark.parametrize("origin", ["meeting_explicit", "meeting_inferred"])
def test_unresolved_date_removes_stale_resolution_without_fabricating_support(origin):
    action = {"due_raw": "10月12日或13日", "due_date": "2026-10-12", "due_date_derivation": "stale ISO claim",
              "field_support": {"due_date": {"origin": origin, "support": "ambiguous",
                                              "supporting_evidence_ids": ["provided"], "derivation": "stale ISO claim"}}}
    normalize_action_due_date(action, ANCHOR, ZONE)
    assert action["due_date"] is None and action["due_date_ambiguous"] is True
    assert action["due_date_derivation"] is None
    support = action["field_support"]["due_date"]
    assert support["origin"] == origin and support["support"] == "ambiguous"
    assert support["supporting_evidence_ids"] == ["provided"]
    assert support["derivation"] == ("calendar_unresolved_v1;due_date=null" if origin == "meeting_inferred" else None)


def test_normalization_does_not_modify_authorized_human_date_or_invent_field_support():
    action = {"due_raw": "10月12日", "due_date": "2026-10-20", "field_support": {
        "due_date": {"origin": "human_override", "support": "supported", "human_change_event_id": "edited"},
    }}
    before = deepcopy(action)
    normalize_action_due_date(action, ANCHOR, ZONE)
    assert action == before
    unsupported = {"due_raw": "10月12日", "field_support": {}}
    normalize_action_due_date(unsupported, ANCHOR, ZONE)
    assert unsupported["due_date"] == "2026-10-12" and unsupported["field_support"] == {}
