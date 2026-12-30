"""The continuation screen never edits a speaker or classifies a proposition."""

import pytest

from scripts.public_eval.round_headings import features, selected


@pytest.mark.parametrize(
    "value,markup,tag",
    [
        ("尚在试用。", "<p>尚在试用。</p>", "other"),
        ("后续问题“二期”", "<p><span>后续问题“二期”</span></p>", "unfinished"),
        ("原因是什么？", "<p><strong>原 因是什么？</strong></p>", "emphasis"),
        ("可以验收吗？", "<p>可以验收吗？</p>", "question"),
        ("A&B。", "<p style='text-align: center'>A&amp;B。</p>", "emphasis"),
        ("文" * 64 + "。", "<p><b>" + "文" * 64 + "。</b></p>", "other"),
    ],
)
def test_continuation_diagnostics(value, markup, tag):
    assert selected(features(value, markup)) == tag


def test_different_text_or_impossible_flags_do_not_pass():
    with pytest.raises(ValueError):
        features("同意。", "<p>不同意。</p>")
    with pytest.raises(ValueError):
        selected([5, True, False, True])
