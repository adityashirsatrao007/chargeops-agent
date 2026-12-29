import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from chargeops import app as web
from chargeops.agent import ChargeAgent
from tests.conftest import call, scripted

ORDER = {"charger_id": "PUN-3", "kind": "connector_replacement", "reason": "worn connector"}


@pytest.fixture
def client(db_path, monkeypatch):
    # No client is passed, so this also tests the real stdio connection to the MCP server.
    model = scripted(call("create_work_order", **ORDER), AIMessage("Order created."))
    monkeypatch.setattr(web, "ChargeAgent", lambda: ChargeAgent(llm=model))
    with TestClient(web.app) as c:
        yield c


def test_chat_approve_and_metrics(client):
    paused = client.post("/chat", json={"message": "Replace the connector on PUN-3"}).json()
    assert paused["status"] == "needs_approval"
    thread = {"thread_id": paused["thread_id"]}
    assert client.post("/chat", json={"message": "hi", **thread}).status_code == 409
    done = client.post("/approve", json={**thread, "approved": True}).json()
    assert done["answer"] == "Order created."
    assert client.post("/approve", json={**thread, "approved": True}).status_code == 409
    text = client.get("/metrics").text
    assert 'agent_steps_total{kind="tool",name="create_work_order",status="ok"}' in text


def test_password_protects_the_api(client, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "open-sesame")
    assert client.get("/health").status_code == 200
    assert client.post("/chat", json={"message": "hi"}).status_code == 401
    assert client.get("/metrics").status_code == 401
    good = {"X-App-Password": "open-sesame"}
    assert client.post("/chat", json={"message": "hi"}, headers=good).status_code == 200
