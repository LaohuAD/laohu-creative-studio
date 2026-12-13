"""Exercise real task persistence and local routes with simulated work only."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from project_storage import ProjectStorage
from studio_connection import live2d_project_guide
from studio_live2d import Live2DStore
from studio_pet_activity import PetActivity, create_pet_activity_router
from studio_projects import StudioProjectStore
from tests.test_studio_articles import FakeCanvasAdapter, TEST_TMP_ROOT


class PetActivityTests(unittest.TestCase):
    def setUp(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT)
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.storage = ProjectStorage(root)
        self.storage.ensure_layout()
        self.store = Live2DStore(StudioProjectStore(root, FakeCanvasAdapter()), self.storage)
        self.pid = self.store.projects.create("live2d", "测试角色")["id"]
        self.other = self.store.projects.create("live2d", "另一角色")["id"]
        self.url = f"/api/studio/live2d/{self.pid}/activity"
        self.other_url = f"/api/studio/live2d/{self.other}/activity"
        self.now = 1000
        self.pet = PetActivity(clock=lambda: self.now)
        self.storage.on_task_status = self.pet.task_status
        self.app = FastAPI()
        self.app.include_router(create_pet_activity_router(self.store, self.pet))
        self.client = self.enterContext(TestClient(self.app))
        self.start = {"session_id": "agent-001", "task_id": "task-008", "state": "working",
                      "activity": "image_generation"}

    def send(self, **payload):
        result = self.client.post(self.url, json=payload)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        return result.json()

    def read(self):
        result = self.client.get(self.url)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        return result.json()

    def test_sessions_windows_and_terminal_deduplication(self):
        baseline = self.store.get(self.pid)
        self.assertEqual(self.read()["state"], "idle")
        first = self.send(**self.start)
        self.assertEqual((first["active_count"], first["action"], first["duration"]), (1, "draw", 0))
        with TestClient(self.app) as window:
            self.assertEqual(window.get(self.url).json(), first)
            self.assertEqual(window.get(self.other_url).json()["state"], "idle")
        waiting = dict(self.start, session_id="other", activity="approval_required")
        second = self.send(**waiting)
        self.assertEqual((second["active_count"], second["state"], second["action"]), (2, "waiting", "attention"))
        self.assertEqual(self.send(**self.start), second)
        resumed = self.send(session_id="other", state="idle")
        self.assertGreater(resumed["sequence"], second["sequence"])
        self.assertEqual(resumed["active_count"], 1)
        self.assertEqual(self.send(**waiting), resumed)
        end = dict(self.start, state="completed")
        finished = self.send(**end)
        self.assertEqual((finished["active_count"], finished["action"], finished["expression"]), (0, "celebrate", "happy"))
        self.assertEqual(self.send(**end), finished)
        self.now += 3
        self.assertEqual(self.read()["state"], "idle")
        self.assertEqual(self.send(**end)["state"], "idle")
        self.assertEqual(self.store.get(self.pid), baseline)
        self.assertFalse(self.storage.canvas_task_index_path.exists() and self.storage.get_canvas_task("task-008"))

    def test_heartbeat_expiry_and_overlap(self):
        self.send(**self.start)
        second = dict(self.start, task_id="different", activity="writing")
        visible = self.send(**second)
        self.now += 90
        self.assertEqual(self.send(**self.start), visible)
        self.now += 31
        self.assertEqual(self.read()["active_count"], 1)
        self.assertEqual(self.read()["activity"], "image_generation")
        self.now += 90
        self.assertEqual(self.read()["state"], "idle")
        self.send(**self.start)
        second = self.send(**second)
        retained = self.send(**dict(self.start, state="failed"))
        self.assertEqual((retained["sequence"], retained["active_count"]), (second["sequence"], 1))
        self.assertEqual(retained["action"], "write")

    def test_approval_can_resume_and_incomplete_event_does_not_repeat(self):
        waiting = self.send(**dict(self.start, activity="approval_required"))
        self.assertEqual(waiting["state"], "waiting")
        resumed = self.send(session_id="agent-001", task_id="task-008", state="working")
        self.assertEqual((resumed["state"], resumed["action"]), ("working", "work"))
        self.assertEqual(self.send(**dict(self.start, state="failed"))["action"], "sad")
        self.now += 4
        self.assertEqual(self.send(**self.start)["state"], "idle")

    def test_bubble_action_leaves_ongoing_activity_intact(self):
        active = self.send(**self.start)
        bubble = self.send(action="bubble", duration=3.5)
        self.assertEqual((bubble["source"], bubble["action"]), ("manual", "bubble"))
        self.now += 4
        self.assertEqual(self.read()["activity"], active["activity"])

    def test_manual_action_position_expiry_and_restoration(self):
        work = self.send(**self.start)
        wave = {"action": "wave", "expression": "happy", "duration": 3, "intensity": 0.8}
        manual = self.send(**wave)
        self.assertEqual((manual["source"], manual["expression"], manual["active_count"]), ("manual", "happy", 1))
        self.now += 2
        self.assertEqual(self.send(**wave), manual)
        self.now += 1
        restored = self.read()
        self.assertGreater(restored["sequence"], manual["sequence"])
        self.assertEqual(restored["activity"], work["activity"])
        move = self.send(action="move_to", x=0.85, y=0.75, movement="run")
        self.assertEqual((move["x"], move["y"], move["movement"]), (0.85, 0.75, "run"))
        self.assertEqual(self.send(action="move_to", x=0, y=1)["movement"], "walk")
        self.assertEqual(self.send(expression="wink")["expression"], "wink")
        self.assertEqual(self.client.get(self.other_url).json()["state"], "idle")

    def test_persisted_studio_events_only_send_metadata(self):
        observer = Mock(wraps=self.pet.task_status)
        self.storage.on_task_status = observer
        task = {"id": "secret-task", "kind": "live2d_settings_flow", "status": "queued",
                "private_snapshot": {"trusted_context": {"purpose": "decompose", "prompt": "private text"}},
                "request": {"prompt": "private text"}, "result": {"slot": "image", "media": ["private.png"]}}
        self.storage.create_canvas_task(task)
        observer.assert_called_once_with("secret-task", "queued", "live2d_settings_flow", "image", "decompose")
        first = self.read()
        self.assertEqual((first["source"], first["activity"]), ("studio", "layer_decomposition"))
        self.assertEqual(self.client.get(self.other_url).json()["activity"], first["activity"])
        self.assertNotIn("secret-task", str(first))
        self.assertNotIn("private", str(first))
        self.storage.create_canvas_task(task)
        self.storage.update_canvas_task("secret-task", message="private text")
        self.assertEqual(observer.call_count, 1)
        self.storage.update_canvas_task("secret-task", status="running")
        self.assertEqual(self.read(), first)
        self.storage.update_canvas_task("secret-task", status="recoverable")
        self.assertEqual(self.read()["state"], "waiting")
        self.storage.update_canvas_task("secret-task", status="running")
        self.assertEqual(self.read()["state"], "working")
        self.storage.update_canvas_task("secret-task", status="succeeded", result={"media": []})
        self.assertEqual(self.read()["action"], "celebrate")
        self.now += 4
        self.assertEqual(self.read()["state"], "idle")
        self.storage.update_canvas_task("secret-task", status="succeeded")
        self.assertEqual(self.read()["state"], "idle")

    def test_mixed_internal_external_and_stale_internal_events(self):
        self.storage.create_canvas_task({"id": "native", "type": "online-image"})
        self.assertEqual(self.read()["action"], "draw")
        self.assertEqual(self.send(**self.start)["active_count"], 2)
        self.storage.update_canvas_task("native", status="failed")
        self.assertEqual(self.read()["source"], "agent")
        self.assertEqual(self.client.get(self.other_url).json()["action"], "sad")
        self.now += 121
        self.assertEqual(self.read()["state"], "idle")
        for kind, action in (("video", "film"), ("voice", "music"), ("text", "write"), ("music", "music")):
            self.storage.create_canvas_task({"id": kind, "kind": kind})
            self.assertEqual(self.read()["action"], action)
            self.storage.update_canvas_task(kind, status="cancelled")
            self.assertEqual(self.read()["state"], "cancelled")
        self.storage.create_canvas_task({"id": "stale", "kind": "video"})
        self.now += 6 * 3600
        self.assertEqual(self.read()["state"], "idle")

    def test_status_listener_does_not_affect_storage_acceptance(self):
        self.storage.on_task_status = Mock(side_effect=RuntimeError("unrelated failure"))
        with self.assertLogs("project_storage", level="WARNING"):
            self.storage.create_canvas_task({"id": "test", "kind": "text"})
            self.storage.update_canvas_task("test", status="running")
        self.assertEqual(self.storage.get_canvas_task("test")["status"], "running")
        self.storage.on_task_status.reset_mock()
        with patch.object(self.storage, "_save_index", side_effect=OSError("no save")):
            with self.assertRaises(OSError):
                self.storage.update_canvas_task("test", status="failed")
        self.storage.on_task_status.assert_not_called()

    def test_invalid_payloads_rejected(self):
        for payload in (
            {}, {"prompt": "do not send"}, dict(self.start, prompt="secret"), dict(self.start, session_id="../bad"),
            dict(self.start, activity="arbitrary text"), dict(self.start, action="wave"),
            {"state": "idle"}, {"state": "completed", "session_id": "s"}, {"action": "other"},
            {"action": "wave", "x": 1}, {"action": "move_to", "x": 0}, {"action": "move_to", "x": -1, "y": 0},
            {"action": "move_to", "x": 0, "y": 0, "movement": "fly"}, {"expression": "unknown"},
            {"action": "wave", "intensity": 2}, {"action": "wave", "intensity": True},
            {"action": "wave", "duration": 99}, {"action": "wave", "duration": "2"},
        ):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post(self.url, json=payload).status_code, 422)
        self.assertEqual(self.read()["state"], "idle")

    def test_local_same_origin_and_project_guards(self):
        for method in ("GET", "POST"):
            options = {"json": self.start} if method == "POST" else {}
            for headers in ({"Origin": "https://example.org"}, {"Sec-Fetch-Site": "cross-site"}):
                response = self.client.request(method, self.url, headers=headers, **options)
                self.assertEqual(response.status_code, 403)
            with TestClient(self.app, client=("203.0.113.42", 5139)) as remote:
                self.assertEqual(remote.request(method, self.url, **options).status_code, 403)
            with TestClient(self.app, base_url="http://rebound.example", client=("127.0.0.1", 4321)) as rebound:
                response = rebound.request(method, self.url, headers={"Origin": "http://rebound.example"}, **options)
                self.assertEqual(response.status_code, 403)
            with TestClient(self.app, base_url="http://127.0.0.1:8010", client=("127.0.0.1", 4321)) as local:
                response = local.request(method, self.url, headers={"Origin": "http://127.0.0.1:8010"}, **options)
                self.assertEqual(response.status_code, 200)
            response = self.client.request(method, self.url.replace(self.pid, "unknown"), **options)
            self.assertIn(response.status_code, (404, 422))
        self.assertEqual(self.read()["active_count"], 1)

    def test_connection_guide_in_both_languages(self):
        for english in (False, True):
            text = live2d_project_guide("http://localhost:8000", self.pid, english)
            self.assertIn(self.url, text)
            for term in ("session_id", "task_id", "working", "completed", "move_to", "120", "sequence"):
                self.assertIn(term, text)
