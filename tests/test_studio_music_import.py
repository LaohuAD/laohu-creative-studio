import asyncio
import copy
import hashlib
import tempfile
import threading
import unittest
from unittest.mock import Mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from canvas_agent import create_agent_router
from canvas_core.headless_canvas import HeadlessCanvas, HeadlessCanvasError
from studio_connection import create_connection_router
from studio_music import StudioMusicStore
from studio_music_import import StudioMusicImport
from studio_projects import StudioProjectStore
from studio_script_import import StudioScriptImport


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class MusicSource:
    revision = 7
    lyrics = "真实歌词"

    def __init__(self, lock):
        self.lock = lock
        self.reads = 0

    def build_mv_import_snapshot(self, project_id, args):
        if not self.lock.acquire(timeout=1):
            raise AssertionError("Source read must not hold the canvas lock")
        self.lock.release()
        self.reads += 1
        if args["source_revision"] != self.revision:
            raise HTTPException(409, detail={"code": "SOURCE_REVISION_CONFLICT"})
        prompt = "@图片1 河岸，@图片2 河岸，@图片3 旧参考"
        return {
            "music_project_id": project_id, "project_name": "原曲", "song_title": "原曲",
            "project_revision": self.revision, "plan_id": "mvplan_test", "plan_title": "MV",
            "audio_binding": {"mode": "bound_audio", "audio_variant_id": "variant_1"},
            "audio_media": {"id": "variant_1", "result_id": "result_1", "url": "/api/results/song.mp3"},
            "full_lyrics_text": self.lyrics, "full_lyrics_sha256": digest(self.lyrics),
            "visual_anchor_text": "暖色", "visual_anchor_sha256": digest("暖色"),
            "assets": [{"id": "mvasset_1", "category": "scene", "name": "河岸", "layout_badge": "四宫格",
                        "body_markdown": "场景正文", "content_sha256": digest("场景正文")}],
            "parts": [{"id": "mvpart_1", "order": 1, "part_code": "P01", "part_title": "前奏",
                       "start_sec": 0.0, "end_sec": 14.6, "duration_sec": 14.6,
                       "info_markdown": "分段正文", "content_sha256": digest("分段正文"),
                       "video_prompt": prompt, "video_prompt_sha256": digest(prompt),
                       "asset_refs": [{"media_type": "image", "slot": slot,
                                       "asset_id": "archived" if slot == 3 else "mvasset_1"}
                                      for slot in (2, 1, 3)]}],
        }


class MusicImportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.lock = threading.Lock()
        self.canvas = {"id": "work", "kind": "smart", "revision": 1, "nodes": [], "connections": []}
        self.source = MusicSource(self.lock)
        self.saves = 0
        self.executor = self.new_executor()

    def new_executor(self):
        def forbidden(*_args, **_kwargs):
            self.fail("MV import must not call the task or model service")

        executor = HeadlessCanvas(self.load, self.save, self.lock, forbidden, forbidden, forbidden)
        executor.music_import_handler = StudioMusicImport(self.source, executor).execute
        executor.script_source_status = StudioScriptImport(None, executor).check_sources
        return executor

    def load(self, _canvas_id):
        return copy.deepcopy(self.canvas)

    def save(self, candidate):
        candidate["revision"] += 1
        self.canvas = copy.deepcopy(candidate)
        self.saves += 1

    async def do_import(self, request_id="import-1", canvas_id="work", **args):
        body = {"music_project_id": "music_work", "source_revision": 7,
                "expected_canvas_revision": 1, "scope": {"type": "plan"}, **args}
        return await self.executor.execute(canvas_id, "import_music_mv", body, request_id)

    async def test_graph_layout_provenance_and_production_status(self):
        receipt = await self.do_import()
        self.assertEqual((receipt["canvas_revision"], receipt["added_count"], self.saves), (2, 8, 1))
        ids = receipt["node_ids"]
        nodes = {node["id"]: node for node in self.canvas["nodes"]}
        self.assertEqual({node["type"] for node in nodes.values()}, {"smart-material", "smart-group"})
        self.assertEqual(nodes[ids["groups"]["song"]]["x"], 120)
        self.assertEqual(nodes[ids["groups"]["scene"]]["x"], 560)
        self.assertEqual(nodes[ids["audio"]]["images"][0]["resultId"], "result_1")
        part = nodes[ids["parts"]["mvpart_1"]]
        self.assertEqual(part["title"], "P01｜00:00.0–00:14.6 (14.6s)｜前奏")
        self.assertEqual(part["x"], 1040)
        for node in nodes.values():
            self.assertEqual(set(node["sourceRef"]), {
                "module", "projectId", "planId", "kind", "itemId", "projectRevision", "contentSha256", "importId",
            })
            self.assertEqual(node["sourceRef"]["importId"], receipt["import_id"])
        prompt_id = ids["video_prompts"]["mvpart_1"]
        self.assertEqual(nodes[prompt_id]["x"], 1440)
        self.assertEqual([edge["targetFieldKey"] for edge in self.canvas["connections"] if edge["kind"] == "input"],
                         ["image:1", "image:2"])
        self.assertIn({"from": ids["lyrics"], "to": part["id"], "kind": "story"}, self.canvas["connections"])
        self.canvas["nodes"].append({
            "id": "video", "displayNumber": self.canvas["nextNodeNumber"], "type": "smart-video-generator",
            "images": [{"kind": "video", "url": "/video.mp4"}],
        })
        self.canvas["connections"].append({"from": prompt_id, "to": "video", "kind": "input"})
        rows = (await self.executor.execute("work", "production_status", {}, "progress"))["rows"]
        self.assertEqual(rows[0]["part"]["id"], part["id"])
        self.assertEqual(rows[0]["promptNodeIds"], [prompt_id])
        self.assertEqual(rows[0]["videos"][0]["status"], "ready")

    async def test_durable_retry_append_and_new_snapshot(self):
        receipt = await self.do_import()
        self.executor = self.new_executor()
        self.source.revision += 1
        self.assertEqual(await self.do_import(), receipt)
        self.assertEqual(self.source.reads, 1)
        with self.assertRaises(HeadlessCanvasError) as conflict:
            await self.do_import(mode="new_snapshot")
        self.assertEqual(conflict.exception.status_code, 409)

        skipped = await self.do_import("skip", source_revision=8, expected_canvas_revision=2)
        self.assertEqual((skipped["added_count"], skipped["skipped_count"]), (0, 6))
        before = copy.deepcopy(self.canvas)
        self.source.lyrics = "修改后的歌词"
        with self.assertRaises(HeadlessCanvasError) as changed:
            await self.do_import("changed", source_revision=8, expected_canvas_revision=3)
        self.assertEqual(changed.exception.status_code, 409)
        self.assertEqual(changed.exception.detail["code"], "MUSIC_MV_SOURCE_CHANGED")
        self.assertEqual(self.canvas, before)
        new = await self.do_import("new", source_revision=8, expected_canvas_revision=3, mode="new_snapshot")
        newest = [n for n in self.canvas["nodes"] if n["sourceRef"]["importId"] == new["import_id"]]
        bottom = max(n["y"] + n["h"] for n in before["nodes"])
        self.assertGreaterEqual(min(n["y"] for n in newest), bottom + 160)
        self.assertEqual(self.canvas["nodes"][:len(before["nodes"])], before["nodes"])

    async def test_cas_and_invalid_targets(self):
        for kwargs in ({"canvas_id": "music-settings"}, {"expected_canvas_revision": True}):
            with self.assertRaises(HeadlessCanvasError):
                await self.do_import(**kwargs)
        self.canvas["kind"] = "legacy"
        with self.assertRaises(HeadlessCanvasError):
            await self.do_import()
        self.canvas["kind"] = "smart"
        self.assertEqual(self.source.reads, 0)
        results = await asyncio.gather(self.do_import("first"), self.do_import("second"), return_exceptions=True)
        conflict, = [result for result in results if isinstance(result, HeadlessCanvasError)]
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.detail["code"], "CANVAS_REVISION_CONFLICT")
        self.assertEqual(self.saves, 1)

    async def test_saved_draft_plan_with_selected_parts_imports_through_real_store(self):
        with tempfile.TemporaryDirectory() as root:
            projects = StudioProjectStore(root, Mock(spec=["list", "get", "create", "rename", "delete"]))
            project_id = projects.create("music", "预演方案")["id"]
            music = StudioMusicStore(projects)
            app = FastAPI()
            app.include_router(music.router())
            with TestClient(app) as client:
                url = f"/api/studio/music/{project_id}/mv-commands"
                create = client.post(url, json={
                    "request_id": "create", "expected_revision": 1, "action": "create_mv_plan",
                    "args": {"audio_binding": {"mode": "draft_untimed"}},
                })
                self.assertEqual(create.status_code, 200, create.text)
                plan_id = create.json()["plan_id"]
                saved = client.post(url, json={
                    "request_id": "parts", "expected_revision": create.json()["revision"], "action": "set_mv_parts",
                    "args": {"plan_id": plan_id, "parts": [
                        {"part_code": "P01", "part_title": "前奏", "start_sec": 0, "end_sec": 4},
                        {"part_code": "P02", "part_title": "主歌", "start_sec": 4, "end_sec": 8},
                    ]},
                })
                self.assertEqual(saved.status_code, 200, saved.text)
            saved = saved.json()
            selected_id = saved["result"]["part_ids"][1]
            self.executor.music_import_handler = StudioMusicImport(music, self.executor).execute
            receipt = await self.do_import(music_project_id=project_id, source_revision=saved["revision"],
                                           scope={"type": "parts", "ids": [selected_id]})
            self.assertEqual(receipt["plan_id"], plan_id)
            self.assertEqual(list(receipt["node_ids"]["parts"]), [selected_id])
            self.assertNotIn("audio", receipt["node_ids"])
            self.assertEqual(projects.read_music_record(project_id)["revision"], saved["revision"])


class MusicConnectionTests(unittest.TestCase):
    def test_music_facts_routes_and_canvas_capability(self):
        with tempfile.TemporaryDirectory() as root:
            projects = StudioProjectStore(root, Mock(spec=["list", "get", "create", "rename", "delete"]))
            project_id = projects.create("music", "原曲")["id"]
            record = projects.read_music_record(project_id)
            record["music"]["audio_variants"] = [{"id": "take", "timed_lyrics": [{"start": 0, "text": "原词"}]}]
            record["music"]["mv"] = {"plans": {"mvplan_test": {"id": "mvplan_test"}}}
            projects.write_music_record(record)
            app = FastAPI()
            app.include_router(create_connection_router(projects.get, projects.connection_snapshot))
            executor = HeadlessCanvas(lambda _: {}, lambda _: None, threading.Lock(), None, None, None)
            app.include_router(create_agent_router(root, executor.load_canvas, executor=executor))
            with TestClient(app) as client:
                capabilities = client.get("/api/agent/capabilities").json()
                self.assertIn("import_music_mv", capabilities["actions"])
                self.assertIn("import_music_mv", capabilities["content_write_guard"]["required_for"])
                for lang in ("zh", "en"):
                    path = f"/api/studio/projects/{project_id}"
                    response = client.get(f"{path}/agent-context?module=music&lang={lang}")
                    self.assertEqual(response.status_code, 200)
                    context = response.json()
                    self.assertEqual(context["fact"], {"audio_versions": 1, "has_timed_lyrics": True, "mv_plans": 1})
                    routes = context["routes"]
                    for field in ("timed_lyrics", "mv_plans", "mv_commands", "mv_guide"):
                        self.assertIn(field, routes)
                    guide = client.get(routes["mv_guide"])
                    self.assertEqual(guide.status_code, 200)
                    for term in ("draft_untimed", "audio_without_srt", "bound_audio", "set_part_video_prompt", "@图片N",
                                 "import_music_mv", "restore_mv_version", "parts_versions", "video_prompt_versions",
                                 "restore_asset_refs", "current_version_id", "content_write_guard.server_enforced"):
                        self.assertIn(term, guide.text)
                    document = client.get(routes["guide"])
                    self.assertIn(routes["mv_guide"], document.text)
                    self.assertIn(guide.text.replace("{project_id}", project_id), document.text)
                    self.assertIn(f'/api/studio/music/{project_id}/mv-commands', document.text)
                    self.assertIn(f'music_project_id:"{project_id}"', document.text)
                    self.assertIn('/canvases/{canvas_id}/commands/{command_id}', document.text)
                    self.assertIn('archive_fields', document.text)
                    self.assertIn('`title`, `lyrics`, `controlled_lyrics`, `style_prompt`, `exclude_prompt`, '
                                  '`notes`, `cover_prompt`', document.text)
                    self.assertIn('selected_cover_variant_id', document.text)
                    self.assertIn('selected_audio_variant_id', document.text)
