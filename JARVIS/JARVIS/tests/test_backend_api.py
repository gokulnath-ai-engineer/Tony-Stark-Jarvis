import sys
from pathlib import Path

from fastapi.testclient import TestClient

JARVIS_ROOT = Path(__file__).resolve().parent.parent
if str(JARVIS_ROOT) not in sys.path:
    sys.path.insert(0, str(JARVIS_ROOT))

from backend.main import app  # noqa: E402
from brain import BrainOrchestrator  # noqa: E402
from intent_parser import IntentParser  # noqa: E402


client = TestClient(app)
TEST_USER = "pytest_verification_user"


def test_root_and_health():
    home = client.get("/")
    assert home.status_code == 200
    assert "JARVIS" in home.json()["message"]

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    data = health.json()
    assert data["status"] == "online"
    assert data["database"] == "online"
    assert "uptime_seconds" in data
    assert "llm_backend" in data
    assert "stt_available" in data


def test_chat_command_history_and_clear():
    client.delete(f"/api/v1/history/{TEST_USER}")

    time_res = client.post(
        "/api/v1/chat",
        json={"text": "what time is it", "user_id": TEST_USER},
    )
    assert time_res.status_code == 200
    time_data = time_res.json()
    assert time_data["status"] == "success"
    assert time_data["intent"] == "get_time"
    assert "time is" in time_data["response"].lower()

    cmd_res = client.post(
        "/api/v1/command",
        json={"command": "system info", "user_id": TEST_USER},
    )
    assert cmd_res.status_code == 200
    cmd_data = cmd_res.json()
    assert cmd_data["intent"] == "system_info"
    assert "cpu" in cmd_data["response"].lower()

    history_res = client.get(f"/api/v1/history/{TEST_USER}")
    assert history_res.status_code == 200
    rows = history_res.json()
    assert len(rows) == 2
    assert rows[0]["message"] == "what time is it"
    assert rows[1]["message"] == "system info"

    clear_res = client.delete(f"/api/v1/history/{TEST_USER}")
    assert clear_res.status_code == 200
    assert clear_res.json()["deleted"] == 2


def test_empty_chat_rejected():
    res = client.post("/api/v1/chat", json={"text": "   ", "user_id": TEST_USER})
    assert res.status_code == 400


def test_intent_parser_and_brain_retry():
    parser = IntentParser()
    hi_intent = parser.parse("hi")
    assert hi_intent.intent == "llm_chat"
    assert hi_intent.confidence >= 0.9

    compound = parser.parse_multi("what time is it and what is the date")
    assert [i.intent for i in compound] == ["get_time", "get_date"]

    brain = BrainOrchestrator()
    assert brain._llm is None
    assert brain._llm_init_attempted is False
