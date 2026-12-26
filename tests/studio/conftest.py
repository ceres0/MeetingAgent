import pytest
from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel

ALPHA = {"X-API-Key": "test-workspace-alpha-key"}
BETA = {"X-API-Key": "test-workspace-beta-key"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ["FEISHU_APP_ID", "FEISHU_APP_SECRET", "FEISHU_TASKLIST_GUID", "BOHRIUM_API_KEY"]:
        monkeypatch.delenv(name, raising=False)
    settings = Settings(
        _env_file=None,
        provider="fake",
        data_dir=tmp_path,
        api_tokens={
            "a": ALPHA["X-API-Key"],
            "b": BETA["X-API-Key"],
        },
    )
    with TestClient(create_app(settings, FakeModel()), headers=ALPHA) as opened:
        yield opened
