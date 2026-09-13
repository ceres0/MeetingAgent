import asyncio

import pytest

import meeting_agent.api as api
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel


@pytest.mark.parametrize("startup_failure", [False, True])
def test_lifespan_closes_successfully_constructed_resources_on_any_exit(tmp_path, monkeypatch, startup_failure):
    closed = []

    class Store:
        def __init__(self, *args, **kwargs):
            pass

        def close(self):
            closed.append("store")

    class Retriever(Store):
        def close(self):
            closed.append("retriever")

    class Workflow(Store):
        def __init__(self, *args, **kwargs):
            if startup_failure:
                raise RuntimeError("startup test failure")

        def close(self):
            closed.append("workflow")

    monkeypatch.setattr(api, "Store", Store)
    monkeypatch.setattr(api, "RetrievalService", Retriever)
    monkeypatch.setattr(api, "Workflow", Workflow)
    app = api.create_app(Settings(_env_file=None, data_dir=tmp_path), FakeModel())

    async def fail():
        async with app.router.lifespan_context(app):
            raise RuntimeError("runtime test failure")

    with pytest.raises(RuntimeError):
        asyncio.run(fail())
    assert closed == (["retriever", "store"] if startup_failure else ["workflow", "retriever", "store"])
