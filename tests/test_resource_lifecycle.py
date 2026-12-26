import asyncio
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import meeting_agent.api as api
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel


@pytest.mark.parametrize("failure_stage", [None, "workflow", "feishu", "jobs", "studio"])
def test_lifespan_closes_successfully_constructed_resources_on_any_exit(tmp_path, monkeypatch, failure_stage):
    closed = []

    class Store:
        def __init__(self, *args, **kwargs):
            pass

        def close(self):
            closed.append("store")

        @contextmanager
        def _connection(self):
            yield SimpleNamespace(executescript=lambda _: None)

    class Retriever(Store):
        def close(self):
            closed.append("retriever")

    class Workflow(Store):
        def __init__(self, *args, **kwargs):
            if failure_stage == "workflow":
                raise RuntimeError("startup test failure")

        def close(self):
            closed.append("workflow")

    class Feishu(Store):
        def __init__(self, *args, **kwargs):
            if failure_stage == "feishu":
                raise RuntimeError("startup test failure")

        def close(self):
            closed.append("feishu")

    class Jobs(Store):
        def __init__(self, *args, **kwargs):
            if failure_stage == "jobs":
                raise RuntimeError("startup test failure")

        def close(self):
            closed.append("jobs")

    class StudioJobs(Store):
        def __init__(self, *args, **kwargs):
            if failure_stage == "studio":
                raise RuntimeError("startup test failure")

        def close(self):
            closed.append("studio")

    monkeypatch.setattr(api, "Store", Store)
    monkeypatch.setattr(api, "RetrievalService", Retriever)
    monkeypatch.setattr(api, "Workflow", Workflow)
    monkeypatch.setattr(api, "FeishuDeliveryService", Feishu)
    monkeypatch.setattr(api, "ProductJobs", Jobs)
    monkeypatch.setattr(api, "StudioJobs", StudioJobs)
    app = api.create_app(Settings(_env_file=None, data_dir=tmp_path), FakeModel())

    async def fail():
        async with app.router.lifespan_context(app):
            raise RuntimeError("runtime test failure")

    with pytest.raises(RuntimeError):
        asyncio.run(fail())
    order = ["store", "retriever", "workflow", "feishu", "jobs", "studio"]
    constructed = order if failure_stage is None else order[:order.index(failure_stage)]
    assert closed == list(reversed(constructed))
