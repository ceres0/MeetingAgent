"""Standalone loopback fixture for the disclosure browser test. No HTTP gateway."""

import json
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
        if text == "🧱工厂规划业务包括总装、维修与巡检，详细安排将在下周交流。":
            return json.dumps(
                {"items": [{"text": "工厂业务包括总装、维修与巡检。", "refs": ["t1"]}]}
            )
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
        if "评审结论是不批准上线" in raw:
            return {
                "items": [
                    {"text": "评审批准上线。", "refs": [ref]},
                    {"text": "继续内部测试。", "refs": [ref]},
                    {"text": "采购价格下降导致项目组选择年度订购。", "refs": ["t2", "t3"]},
                ]
            }, 21
        assert alias.startswith("〔成员") and "〔已遮盖〕" in payload["question"]
        return {"items": [{"text": alias + "说明了试点范围。", "refs": [ref]}]}, 25


if __name__ == "__main__":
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
