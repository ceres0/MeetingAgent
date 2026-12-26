"""Use invented fragments to verify source separation without shipping the corpus."""

import pytest

from scripts.public_eval.briefing import pairs
from scripts.public_eval.field_archive import path_for
from scripts.public_eval.field_numbers import edits
from scripts.public_eval.field_qa import paired
from scripts.public_eval.hk import exchanges


def test_role_handoff_excludes_intro_invitation_and_keeps_speakers_separate():
    headers = [
        "主任：开场前欢迎今天的发言人。",
        "田华：开始。",
        "晨报记者：仓库何时交付？",
        "田华：请小金主任为大家解答。",
        "陈小金：七月第一周。",
        "晚报记者：多少座？",
        "田华：三座。",
        "日报记者：谁验收？",
        "田华：业主。",
    ]
    labels = pairs([(True, t) for t in headers], extended=True)
    assert len(labels) == 3
    assert labels[0][1] == [("发言人2", "七月第一周。")]
    assert labels[-1][1] == [("发言人", "业主。")]
    headers[3] = "田华：我没有邀请其他人。"
    with pytest.raises(ValueError, match="handoff"):
        pairs([(True, t) for t in headers], extended=True)


def test_traditional_transcript_uses_body_and_skips_photo_and_language_links():
    assert exchanges(
        '記者：標題<span id="pressrelease">行政長官：開場。<br/> 記者：何時開始？<br/>行政長官：下星期。<br/>（請同時參閱英文部分）<div>圖說</div></span>'
    ) == [("何時開始？", ["下星期。"])]
    with pytest.raises(ValueError):
        exchanges('<span id="pressrelease">記者：問題？</span>')


@pytest.mark.parametrize(
    "url",
    [
        "https://www.w3.org.evil.invalid/2021/02/01-i18n-minutes.html",
        "http://www.w3.org/2021/02/01-i18n-minutes.html",
        "https://www.w3.org/2021/02/01-i18n-minutes.html?data=local",
        "file:///unknown",
    ],
)
def test_replay_restricts_inputs_to_registered_public_documents(url):
    with pytest.raises(ValueError):
        path_for("i18n", url)


def test_group_pairing_rejects_new_denominators():
    obs = {"1": {"n": 1, "first": 1}}
    assert paired(obs, obs, "first", "n")["delta"] == 0
    with pytest.raises(ValueError):
        paired(obs, {"1": {"n": 2, "first": 1}}, "first", "n")


def test_quantitative_probe_edits_are_distinct_and_do_not_change_context():
    variants = dict(edits("南区增长5%，北区下降7%。"))
    assert variants == {
        "digit": "南区增长6%，北区下降7%。",
        "unit": "南区增长5‰，北区下降7%。",
        "swap": "南区增长7%，北区下降5%。",
        "direction": "南区下降5%，北区下降7%。",
    }
