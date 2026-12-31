"""Standalone loopback fixture for the disclosure browser test. No HTTP gateway."""

import json
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel


class ParagraphFixture:
    def complete(self, text):
        if text == "评审结论是不批准上线，继续内部测试。":
            return json.dumps({"items": [{"text": "不批准上线，继续内部测试。", "refs": ["t1"]}]})
        if text == "采购价格下降。":
            return json.dumps({"items": [{"text": "采购价格上升了90%。", "refs": ["t1"]}]})
        if text == "公司本月计提存货跌价准备约2亿元，完整说明请参阅后续材料。":
            return json.dumps({"items": [{"text": "公司计提存货跌价准备2亿元。", "refs": ["t1"]}]})
        if text == "🧱公司去年归母净利润为8亿元，完整说明请参阅正式报告。":
            return json.dumps({"items": [{"text": "公司去年净利润8亿元。", "refs": ["t1"]}]})
        raise AssertionError("only the selected passage should reach the local rewriter")


class LocalFixture:
    provider = "PreviewFixture"
    endpoint = "https://fixture.invalid/v1"
    available = True
    models = ["demo", "alternate"]

    def info(self):
        return {
            "available": True,
            "provider": self.provider,
            "endpoint": self.endpoint,
            "models": self.models,
        }

    def complete(self, _model, _system, payload, _max):
        raw = json.dumps(payload, ensure_ascii=False)
        assert all(
            s not in raw for s in ("林悦", "周航", "拾光", "example.test", "13800123456", "项目甲")
        )
        ref, alias, _ = payload["turns"][0]
        if "多轮原句演练" in (payload.get("question") or ""):
            if '"ids"' in _system:
                ids = [
                    int(number)
                    for _, _, text in payload["turns"]
                    for number in re.findall(r"【([0-9]+)】采购小组已开始确认到货时间。", text)
                ]
                assert len(ids) == 1
                return {"ids": ids}, 9
            assert '"actor"' in _system and '"evidence"' in _system
            return {
                "items": [
                    {
                        "refs": ["t7"],
                        "actor": "凭空补出的负责人",
                        "action": "采购报价导致产品通过检验。",
                        "evidence": "研发小组已经完成产品检验",
                    }
                ]
            }, 32
        if "格式失败演练" in (payload.get("question") or ""):
            return {"fragment": "不可作为答案的半行内容"}, 20
        if "空回答演练" in (payload.get("question") or ""):
            return {"items": []}, 8
        if "分开看检验与预算" in (payload.get("question") or ""):
            return {
                "items": [
                    {"text": "无依据的预算是714081元。", "refs": ["t8"]},
                    {"text": "研发小组已经完成产品检验。", "refs": ["t7"]},
                    {"text": "待定的金额不会写入。", "refs": ["t2"]},
                ]
            }, 30
        if "查一下新预算" in (payload.get("question") or ""):
            return {
                "items": [
                    {"text": "隐藏数字错误735188元。", "refs": ["t8", "t2"]},
                    {"text": "隐藏的邻项改写。", "refs": ["t2", "t1"]},
                ]
            }, 17
        if "清点八个来源" in (payload.get("question") or ""):
            return {
                "items": [
                    {
                        "refs": [r[0] for r in reversed(payload["turns"])],
                        "text": "不应出现的超限改述",
                    }
                ]
            }, 27
        if "财务摘要" in (payload.get("question") or ""):
            return {
                "items": [
                    {"text": "公司去年净利润8亿元。", "refs": ["t5"]},
                    {"text": "公司计提存货跌价准备2亿元。", "refs": ["t4"]},
                ]
            }, 20
        if "评审结论是不批准上线" in raw:
            return {
                "items": [
                    {"text": "评审批准上线。", "refs": [ref]},
                    {"text": "继续内部测试。", "refs": [ref]},
                    {"text": "采购价格下降导致项目组选择年度订购。", "refs": ["t2", "t3"]},
                    {"text": "价格导致项目组选择年度订购。", "refs": ["t2", "t3"]},
                ]
            }, 21
        assert alias.startswith("〔成员") and "〔已遮盖〕" in payload["question"]
        return {"items": [{"text": alias + "说明了试点范围。", "refs": [ref]}]}, 25


if __name__ == "__main__":
    if sys.argv[2:] in (["--recovery-experiment"], ["--whole-response"]):
        # Test process only. With no argument exercise the packaged default.
        from meeting_agent.studio import clause_policy

        clause_policy.RECOVER = sys.argv[2] == "--recovery-experiment"

    app = create_app(
        Settings(_env_file=None, provider="fake", data_dir=Path.cwd()), FakeModel(), offline=True
    )
    previous = app.router.lifespan_context

    @asynccontextmanager
    async def fixture(app):
        async with previous(app):
            app.state.studio.gateway = LocalFixture()
            app.state.rewriter = ParagraphFixture()
            yield

    app.router.lifespan_context = fixture
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="error", access_log=False)
