"""The eighth sampler must identify every end boundary in each independent parse."""

from scripts.public_eval import (
    anchor_panels,
    balance_context,
    balance_inputs,
    balance_panels,
    balance_wire,
)
from scripts.public_eval import balance_boundaries as boundaries
from scripts.public_eval.enterprise_archive import load


def test_the_next_page_cannot_be_the_other_half_of_an_answer():
    last = "阶段验收已经通过。"
    pages = ["销售环节答：" + last, "此外，下一批还需要另行验收。"]
    off = [[1, 3], [["问", "当前进度？"], ["答", last]]]
    assert balance_inputs.signed_end(pages, 1, last) is None
    ok = [pages[0], "4、后续进展如何？答：将在下月汇报。"]
    assert balance_inputs.signed_end(ok, 1, last) == "page_question"
    assert list(balance_inputs.eligible(pages, ok, [off])) == []
    assert list(balance_inputs.eligible(ok, ok, [off])) == [tuple(off)]
    assert balance_inputs.signed_end([last + last], 1, last) is None
    assert balance_inputs.signed_end([last] * 18, 18, last) is None


def test_reject_silent_audience_switches_even_in_a_new_paragraph():
    for title in ("现场提问2：", "記者提問：", "现场提问：", "观众二："):
        raw = [([2, 4], [["发言人甲", "我介绍一下。" + title + "最近情况如何？"]])]
        assert not list(balance_inputs.clean(raw))


def test_original_and_new_rosters_do_not_overlap_or_mutate():
    old = anchor_panels.urls()
    now = balance_panels.urls()
    assert len(now) == 360 and not set(now).intersection(old)
    with balance_panels.reader() as pages:
        assert pages.urls() == now
        assert pages.PROGRESS == balance_panels.PROGRESS
    assert anchor_panels.urls() == old
    assert len(balance_panels.archive()) == 360
    assert len(balance_inputs.pdf.urls()) == 222
    assert len(boundaries.verify()) == 10
    assert load(balance_wire.BIND)["input"] == load(balance_inputs.SAMPLE)["material"]


def test_extra_reader_is_not_given_a_vote_or_action():
    questions = list(balance_context.traps())
    assert len(questions) == 24
    for plain, edited in zip(questions[::2], questions[1::2], strict=True):
        assert plain["refs"] == edited["refs"] == [2]
        assert plain["turns"] == edited["turns"]
        code = balance_context.prompt(
            plain | {"decision": "SECRET_ACTION", "vote": "SECRET_VOTE"}, False
        )
        assert "背景1" in code and "证据2" in code and "背景4" in code and "SECRET" not in code
        assert code != balance_context.prompt(plain, True)
        assert plain["turns"][3][1] not in balance_context.cross_reader.prompt(plain, False)
