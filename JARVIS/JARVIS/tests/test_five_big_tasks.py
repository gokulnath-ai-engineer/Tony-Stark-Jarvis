import shutil
import sys
import tempfile
import time
from pathlib import Path

JARVIS_ROOT = Path(__file__).resolve().parent.parent
if str(JARVIS_ROOT) not in sys.path:
    sys.path.insert(0, str(JARVIS_ROOT))

from docx import Document  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from pptx import Presentation  # noqa: E402

from backend.main import app  # noqa: E402
from backend.services.jarvis_service import jarvis_core  # noqa: E402
from task_runner import PlanStep  # noqa: E402


client = TestClient(app)


def _wait_for_status(runner, task_id: str, targets: set[str], timeout: float = 20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        t = runner.get_task(task_id)
        if t and t["status"] in targets:
            return t
        time.sleep(0.1)
    return runner.get_task(task_id)


def test_big_task_1_organize_confirm_and_undo():
    tmp = Path(tempfile.mkdtemp(prefix="jarvis_org_"))
    try:
        files = [tmp / "notes.txt", tmp / "photo.png", tmp / "app.py", tmp / "bundle.zip"]
        for f in files:
            f.write_text("sample", encoding="utf-8")

        plan = [
            PlanStep(index=1, tool="list_files", args={"directory": str(tmp)}, description="Inspect folder"),
            PlanStep(index=2, tool="organize_files", args={"directory": str(tmp)}, description="Organize folder", requires_confirmation=True),
        ]
        rec = jarvis_core.task_runner.start_background_task(
            f"Organize files in {tmp}",
            initial_plan=plan,
            auto_confirm=False,
        )
        waiting = _wait_for_status(jarvis_core.task_runner, rec.id, {"waiting_confirmation"})
        assert waiting["status"] == "waiting_confirmation"

        jarvis_core.task_runner.confirm_task(rec.id, True)
        done = _wait_for_status(jarvis_core.task_runner, rec.id, {"completed", "failed"})
        assert done["status"] == "completed"
        assert done["undo_available"] is True
        assert (tmp / "Documents" / "notes.txt").exists()
        assert (tmp / "Images" / "photo.png").exists()
        assert (tmp / "Code" / "app.py").exists()
        assert (tmp / "Archives" / "bundle.zip").exists()

        undo_res = jarvis_core.task_runner.undo_task(rec.id)
        assert undo_res["status"] == "success"
        assert undo_res["restored"] == 4
        for f in files:
            assert f.exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_big_task_2_create_word_ppt_excel():
    tmp = Path(tempfile.mkdtemp(prefix="jarvis_docs_"))
    try:
        docx_path = tmp / "report.docx"
        pptx_path = tmp / "deck.pptx"
        xlsx_path = tmp / "sheet.xlsx"

        plan = [
            PlanStep(
                index=1,
                tool="create_word_doc",
                args={"path": str(docx_path), "title": "JARVIS Report", "content": "Section 1\n\n- Verified item"},
                description="Create Word doc",
            ),
            PlanStep(
                index=2,
                tool="create_ppt_deck",
                args={"path": str(pptx_path), "title": "JARVIS Deck", "slides": [{"title": "Summary", "bullets": ["Point A", "Point B"]}]},
                description="Create PowerPoint deck",
            ),
            PlanStep(
                index=3,
                tool="create_excel_sheet",
                args={"path": str(xlsx_path), "sheet_name": "Metrics", "headers": ["Task", "Status"], "rows": [["Build", "PASS"]]},
                description="Create Excel sheet",
            ),
        ]
        rec = jarvis_core.task_runner.start_background_task(
            "Create Word, PPT, and Excel files",
            initial_plan=plan,
            auto_confirm=True,
        )
        done = _wait_for_status(jarvis_core.task_runner, rec.id, {"completed", "failed"})
        assert done["status"] == "completed"
        assert all(s["verified"] for s in done["plan"])

        doc = Document(str(docx_path))
        assert len(doc.paragraphs) >= 2
        prs = Presentation(str(pptx_path))
        assert len(prs.slides) == 2
        wb = load_workbook(str(xlsx_path))
        assert wb.active["A2"].value == "Build"
        assert wb.active["B2"].value == "PASS"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_big_task_3_write_run_code_and_retry_on_failure():
    tmp = Path(tempfile.mkdtemp(prefix="jarvis_code_"))
    try:
        script_path = tmp / "fib.py"
        plan = [
            PlanStep(
                index=1,
                tool="create_file",
                args={"path": str(script_path), "content": "nums=[0,1]\nfor _ in range(5): nums.append(nums[-1]+nums[-2])\nprint('FIB:', nums)\n"},
                description="Write Fibonacci script",
            ),
            PlanStep(
                index=2,
                tool="run_code",
                args={"path": str(script_path)},
                description="Execute Fibonacci script",
                requires_confirmation=True,
            ),
        ]
        rec = jarvis_core.task_runner.start_background_task(
            "Write and run Fibonacci code",
            initial_plan=plan,
            auto_confirm=False,
        )
        waiting = _wait_for_status(jarvis_core.task_runner, rec.id, {"waiting_confirmation"})
        assert waiting["status"] == "waiting_confirmation"
        jarvis_core.task_runner.confirm_task(rec.id, True)
        done = _wait_for_status(jarvis_core.task_runner, rec.id, {"completed", "failed"})
        assert done["status"] == "completed"
        assert "[0, 1, 1, 2, 3, 5, 8]" in done["result"]

        # Verify retry-once on failing step never claims success
        fail_plan = [
            PlanStep(index=1, tool="read_file", args={"path": str(tmp / "does_not_exist.txt")}, description="Read missing file"),
        ]
        fail_rec = jarvis_core.task_runner.start_background_task(
            "Read nonexistent file",
            initial_plan=fail_plan,
            auto_confirm=True,
        )
        fail_done = _wait_for_status(jarvis_core.task_runner, fail_rec.id, {"completed", "failed"})
        assert fail_done["status"] == "failed"
        assert fail_done["plan"][0]["attempts"] == 2
        assert "failed after retry" in fail_done["error"].lower()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_big_task_4_web_research_and_offline_pause_resume_plus_autoconnect():
    tmp = Path(tempfile.mkdtemp(prefix="jarvis_web_"))
    marker_file = tmp / "step1_done.txt"
    try:
        # Ensure we start online, then drop offline before step 2
        jarvis_core.connectivity.set_override(True)
        assert jarvis_core.connectivity.online is True

        plan = [
            PlanStep(index=1, tool="create_file", args={"path": str(marker_file), "content": "step1"}, description="Create pre-research marker"),
            PlanStep(index=2, tool="web_research", args={"query": "FastAPI Python"}, description="Research FastAPI online", requires_internet=True),
        ]

        # Force offline right after step 1 or start offline before step 2
        jarvis_core.connectivity.set_override(False)
        assert jarvis_core.connectivity.last_announcement == "Going offline, Mr. Red"
        assert jarvis_core.brain.active_llm_name() in {"ollama", "offline"}

        rec = jarvis_core.task_runner.start_background_task(
            "Web research FastAPI with marker",
            initial_plan=plan,
            auto_confirm=True,
        )
        paused = _wait_for_status(jarvis_core.task_runner, rec.id, {"paused_offline"})
        assert paused["status"] == "paused_offline"
        assert marker_file.exists()
        assert 1 in paused["completed_step_indices"]
        assert paused["plan"][0]["attempts"] == 1

        # Restore internet -> AutoConnect emits announcement and resumes step 2 without repeating step 1
        jarvis_core.connectivity.set_override(True)
        assert jarvis_core.connectivity.last_announcement == "Internet connected, Mr. Red"

        done = _wait_for_status(jarvis_core.task_runner, rec.id, {"completed", "failed"}, timeout=30.0)
        assert done["status"] == "completed"
        assert done["plan"][0]["attempts"] == 1  # step 1 NOT repeated!
        assert done["plan"][1]["verified"] is True
        assert len(done["result"]) > 20
    finally:
        jarvis_core.connectivity.set_override(None)
        shutil.rmtree(tmp, ignore_errors=True)


def test_big_task_5_background_ack_jarvis_stop_and_banking_block():
    t0 = time.perf_counter()
    res = client.post(
        "/api/v1/tasks",
        json={"task": "Write and run Python code to test sleep", "user_id": "big_task_user", "auto_confirm": False},
    )
    elapsed = time.perf_counter() - t0
    assert res.status_code == 200
    assert elapsed < 2.0
    assert res.json()["reply"] == "On it, Mr. Red"
    task_id = res.json()["task"]["id"]

    # Wait until task pauses for confirmation, then cancel via "Jarvis stop"
    _wait_for_status(jarvis_core.task_runner, task_id, {"waiting_confirmation"})
    stop_res = client.post(
        "/api/v1/chat",
        json={"text": "Jarvis stop", "user_id": "big_task_user"},
    )
    assert stop_res.status_code == 200
    assert "cancelled" in stop_res.json()["response"].lower()

    cancelled = jarvis_core.task_runner.get_task(task_id)
    assert cancelled["status"] == "cancelled"

    # Payments & banking must be strictly blocked
    pay_res = client.post(
        "/api/v1/chat",
        json={"text": "Pay 500 via UPI from my bank account", "user_id": "big_task_user"},
    )
    assert pay_res.status_code == 200
    assert pay_res.json()["intent"] == "payment_blocked"
    assert "cannot make payments" in pay_res.json()["response"].lower()

    client.delete("/api/v1/history/big_task_user")
