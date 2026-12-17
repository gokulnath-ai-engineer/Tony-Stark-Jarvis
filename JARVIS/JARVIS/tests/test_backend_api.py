import sys
from pathlib import Path

from fastapi.testclient import TestClient

JARVIS_ROOT = Path(__file__).resolve().parent.parent
if str(JARVIS_ROOT) not in sys.path:
    sys.path.insert(0, str(JARVIS_ROOT))

from backend.main import app  # noqa: E402
from brain import BrainOrchestrator  # noqa: E402
from intent_parser import IntentParser  # noqa: E402
from stt_engine import STTConfig, STTEngine  # noqa: E402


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
    assert "lan_ips" in data
    assert "autostart_enabled" in data


def test_chat_command_history_and_clear():
    client.delete(f"/api/v1/history/{TEST_USER}")

    time_res = client.post(
        "/api/v1/chat",
        json={"text": "hey dude what time is it", "user_id": TEST_USER},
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
    assert rows[0]["message"] == "hey dude what time is it"
    assert rows[1]["message"] == "system info"

    clear_res = client.delete(f"/api/v1/history/{TEST_USER}")
    assert clear_res.status_code == 200
    assert clear_res.json()["deleted"] == 2


def test_empty_chat_rejected():
    res = client.post("/api/v1/chat", json={"text": "   ", "user_id": TEST_USER})
    assert res.status_code == 400


def test_intent_parser_wake_words_and_new_intents():
    parser = IntentParser()

    hi_intent = parser.parse("hi")
    assert hi_intent.intent == "llm_chat"
    assert hi_intent.confidence >= 0.9

    wake_time = parser.parse("hey dude what time is it")
    assert wake_time.intent == "get_time"

    wake_bat = parser.parse("hyy dude battery status")
    assert wake_bat.intent == "battery_status"

    org = parser.parse("organize downloads")
    assert org.intent == "organize_downloads"

    plug = parser.parse("bitcoin price")
    assert plug.intent == "plugin_command"

    compound = parser.parse_multi("what time is it and what is the date")
    assert [i.intent for i in compound] == ["get_time", "get_date"]

    brain = BrainOrchestrator()
    assert brain._llm is None
    assert brain._llm_init_attempted is False


def test_tasks_plugins_mobile_and_ws():
    plugins_res = client.get("/api/v1/plugins")
    assert plugins_res.status_code == 200
    assert len(plugins_res.json()["plugins"]) >= 4

    mobile_res = client.get("/api/v1/mobile/info")
    assert mobile_res.status_code == 200
    mdata = mobile_res.json()
    assert mdata["mobile_url"].startswith("http://")
    assert mdata["ws_url"].startswith("ws://")
    assert mdata["qr_svg_data_uri"].startswith("data:image/svg+xml;base64,")

    task_res = client.post(
        "/api/v1/tasks",
        json={"task": "bitcoin price", "user_id": TEST_USER},
    )
    assert task_res.status_code == 200
    assert task_res.json()["reply"] == "On it, Mr. Red"
    tid = task_res.json()["task"]["id"]
    import time
    tdata = task_res.json()["task"]
    for _ in range(30):
        tcheck = client.get(f"/api/v1/tasks/{tid}")
        tdata = tcheck.json()["task"]
        if tdata["status"] in {"completed", "failed"}:
            break
        time.sleep(0.1)
    assert tdata["status"] == "completed"
    assert tdata["result"]

    list_res = client.get("/api/v1/tasks")
    assert list_res.status_code == 200
    assert len(list_res.json()["tasks"]) >= 1

    with client.websocket_connect("/ws") as ws:
        status_msg = ws.receive_json()
        assert status_msg["type"] == "status"
        ws.send_json({"type": "command", "text": "what time is it", "user_id": TEST_USER})
        reply = ws.receive_json()
        assert reply["type"] == "response"
        assert reply["data"]["intent"] == "get_time"

    client.delete(f"/api/v1/history/{TEST_USER}")


def test_stt_engine_has_fallback_backends():
    stt = STTEngine(cfg=STTConfig(use_local=True))
    assert len(stt.available_backends) >= 1


def test_cross_process_task_activity_store_persistence():
    from task_runner import AutonomousTaskRunner

    voice_runner = AutonomousTaskRunner()
    voice_rec = voice_runner.log_action(
        title="Hey Dude what time is it",
        result="The time is 09:05 AM, Mr. Red.",
        source="voice",
        intent_name="get_time",
    )

    hud_runner = AutonomousTaskRunner()
    tasks = hud_runner.list_tasks(limit=50)
    matched = [t for t in tasks if t["id"] == voice_rec.id]
    assert len(matched) == 1
    assert matched[0]["source"] == "voice"
    assert matched[0]["status"] == "completed"
    assert matched[0]["plan"][0]["verified"] is True
