import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from chargeops import server
from chargeops.data import build


class ScriptedModel(GenericFakeChatModel):
    """Replays fixed replies, so the loop is tested without a real model."""

    def bind_tools(self, tools, **kwargs):
        return self


def scripted(*replies: AIMessage) -> ScriptedModel:
    return ScriptedModel(messages=iter(replies))


def call(name: str, **args) -> AIMessage:
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"{name}-{args}"}])


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    build(path)
    monkeypatch.setattr(server, "DB_PATH", path)
    monkeypatch.setenv("CHARGEOPS_DB", str(path))
    return path
