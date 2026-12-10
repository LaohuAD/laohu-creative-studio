import base64
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio_connection import create_connection_router
from studio_motion import MotionWorkbenches
from studio_projects import StudioProjectStore
from tests.test_studio_projects import FakeCanvasAdapter, isolated_temp_directory


API = "/api/studio/motion/library"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jvGUAAAAASUVORK5CYII="
)
START = "<!-- studio-motion-preferences:start -->"
END = "<!-- studio-motion-preferences:end -->"


class MotionLibraryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(isolated_temp_directory()))
        self.library = self.root / "data/motion-reference-library"
        self.typography = self.root / "typography"
        self.knowledge = self.root / "动画创作偏好.md"
        self.manual = "# 创作偏好\n\n手写段落保留。\n"
        self.knowledge.write_bytes(self.manual.replace("\n", "\r\n").encode())
        self.openmotion = {
            "categoryDescriptions": {"界面": "界面操作", "镜头": "镜头运动"},
            "entries": [
                {"id": "open:1", "title": "Zoom Cards", "category": "界面", "summary": "Card stack",
                 "tags": ["UI"], "guide": "Ease the transition", "preview": "objects/cards.mp4",
                 "contactSheet": "objects/cards.webp", "hasProjectFiles": True},
                {"id": "open:2", "title": "Camera Zoom", "category": "镜头", "summary": "Push in"},
                {"id": "open:3", "title": "Drawer", "category": "界面", "tags": ["zOoM"]},
            ],
        }
        self.write_json(self.library / "openmotion/catalog.json", self.openmotion)
        self.write_json(self.library / "styles/catalog.json", {
            "richStyles": [
                {"id": "style:1", "name": "News Caption", "sourceSet": "original",
                 "catalog": {"visual": {"summary": "Clean captions"}}, "appearance": {"shape": "Rectangles"}},
                {"id": "style:2", "name": "Paper", "sourceSet": "original"},
                {"id": "style:3", "name": "Direct", "sourceSet": "original"},
            ],
            "entries": [
                {"id": "style:1", "sourceType": "style", "category": "图形", "renderBackend": "canvas2d",
                 "previewPath": ".agents/skills/laohu-motion/templates/styles/previews/news.jpg"},
                {"id": "style:2", "sourceType": "style", "category": "图形", "previewPath": "previews/missing.jpg"},
                {"id": "style:3", "sourceType": "style", "category": "图形", "previewPath": "gallery/direct.jpg"},
                {"id": "unrelated", "sourceType": "atlas"},
            ],
            "atlasFamilies": [{"id": "family:1", "nameZh": "影像", "summaryZh": "观察层次"}],
            "atlasResources": [
                {"id": "atlas:1", "nameZh": "颗粒", "nameEn": "Grain", "familyId": "family:1",
                 "category": "影像", "summaryZh": "胶片纹理", "limitationsZh": "保留细节"},
            ],
            "motionPromptItems": [
                {"id": "motion:1", "nameZh": "弹性入场", "nameEn": "Pop in", "category": "entrance",
                 "categoryZh": "入场", "meaningZh": "图标弹出", "askExampleZh": "让字标弹出",
                 "runtimePath": "../runtime/motion-vocabulary/motion.mjs", "localNumber": "01",
                 "dimensions": {"width": 640, "height": 360}, "cycleSeconds": 2.5, "availability": "canvas"},
            ],
            "expressionCapabilities": [{"id": "overlay:1", "name": "金句定格", "summary": "逐行显现"}],
        })
        self.write_json(self.typography / "fonts.json", {"entries": [
            {"id": "font:1", "name": "Example Sans", "family": "Example", "category": "无衬线",
             "aliases": ["试验字体"], "scripts": ["Latin"], "weight": {"min": 100, "max": 900},
             "copies": [{"file": {"url": "example.woff2", "format": "woff2"}}]},
            {"id": "font:2", "name": "Example Serif", "family": "Example Serif", "category": "衬线",
             "copies": [{"file": {"path": ".agents/skills/laohu-motion/assets/typography/vendor/serif.ttf",
                                  "format": "truetype"}}]},
        ]})
        for rel, content in {
            "openmotion/objects/cards.mp4": b"fixture video",
            "openmotion/objects/cards.webp": b"fixture poster",
            "styles/previews/news.jpg": b"fixture JPG",
            "styles/gallery/direct.jpg": b"direct fixture JPG",
            "motion-vocabulary/motion.mjs": b"export const example = 1;",
        }.items():
            self.write_file(self.library / rel, content)
        self.write_file(self.typography / "example.woff2", b"fixture font")
        self.write_file(self.typography / "vendor/serif.ttf", b"fixture font")
        self.projects = StudioProjectStore(self.root, FakeCanvasAdapter())
        workbenches = MotionWorkbenches(self.projects)
        self.module = importlib.import_module("studio_motion_library")
        self.service = self.module.MotionLibraryService(
            self.root, workbenches, typography_dir=self.typography, knowledge_path=self.knowledge,
        )
        app = FastAPI()
        app.include_router(create_connection_router(
            self.projects.get, self.projects.connection_snapshot, read_motion_preferences=self.service.preferences,
        ))
        app.include_router(self.module.create_motion_library_router(self.root, workbenches, service=self.service))
        self.client = self.enterContext(TestClient(app, client=("127.0.0.1", 32000)))

    @staticmethod
    def write_file(path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    @classmethod
    def write_json(cls, path, value):
        cls.write_file(path, json.dumps(value, ensure_ascii=False).encode())

    def request(self, method, path, status=200, **kwargs):
        response = self.client.request(method, API + path, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response

    def items(self, source, **params):
        return self.request("GET", "/items", params={"source": source, **params}).json()

    def upload(self, name="sample.png", content=PNG, **fields):
        return self.request("POST", "/personal-picks", 201, files={"file": (name, content)}, data=fields).json()["item"]

    def basket(self, item_id="open:1", **fields):
        return self.request("POST", "/basket", json={
            "id": item_id, "source": "openmotion", "title": "Zoom Cards", **fields,
        }).json()

    def test_overview_and_catalog_invalidation(self):
        expected = {"personal_picks": 0, "openmotion": 3, "motion_prompt": 1, "styles": 3,
                    "atlas": 1, "overlay": 1, "typography": 2}
        result = self.request("GET", "/overview").json()
        self.assertEqual(Path(result["library_root"]), self.library)
        self.assertEqual(result["counts"], expected)
        self.assertEqual(result["categories"], {"openmotion": ["界面", "镜头"], "motion_prompt": ["entrance"],
                                               "styles": ["图形"], "atlas": ["影像"], "typography": ["无衬线", "衬线"]})
        self.assertEqual((result["favorites_count"], result["basket_count"]), (0, 0))
        self.openmotion["entries"].pop()
        catalog = self.library / "openmotion/catalog.json"
        self.write_json(catalog, self.openmotion)
        timestamp = time.time_ns() + 1_000_000_000
        os.utime(catalog, ns=(timestamp, timestamp))
        self.assertEqual(self.request("GET", "/overview").json()["counts"]["openmotion"], 2)
        self.assertEqual(self.items("openmotion")["total"], 2)

    def test_search_filters_and_pagination(self):
        result = self.items("openmotion", q="ZOOM", category="界面", page=2, page_size=1)
        self.assertEqual((result["source"], result["total"], result["page"], result["page_size"]),
                         ("openmotion", 2, 2, 1))
        self.assertEqual([row["id"] for row in result["items"]], ["open:3"])
        self.assertEqual(self.items("openmotion", q="ease the transition")["total"], 1)
        self.assertEqual(self.items("typography", q="试验字体")["total"], 1)
        self.assertEqual(self.request("GET", "/items").json()["source"], "personal-picks")
        for params in ({"source": "unknown"}, {"page": 0}, {"page_size": 101}):
            self.request("GET", "/items", 422, params=params)

    def test_normalized_catalog_items(self):
        video = self.items("openmotion")["items"][0]
        self.assertEqual(video["preview_kind"], "video")
        self.assertEqual(video["preview_url"], API + "/media/openmotion/objects/cards.mp4")
        self.assertEqual(video["poster_url"], API + "/media/openmotion/objects/cards.webp")
        style, missing, direct = self.items("styles")["items"]
        self.assertEqual(style["preview_kind"], "image")
        self.assertEqual(style["preview_url"], API + "/media/styles/previews/news.jpg")
        self.assertEqual(style["details"]["renderBackend"], "canvas2d")
        self.assertEqual(style["details"]["catalog"]["visual"]["summary"], "Clean captions")
        self.assertEqual((missing["preview_kind"], missing["preview_url"]), ("text", None))
        self.assertEqual(direct["preview_url"], API + "/media/styles/gallery/direct.jpg")
        motion = self.items("motion-prompt")["items"][0]
        self.assertEqual(motion["preview_kind"], "canvas")
        self.assertEqual(motion["runtime"], {"module_url": API + "/media/motion-vocabulary/motion.mjs",
                                           "local_number": "01", "width": 640, "height": 360,
                                           "cycle_seconds": 2.5, "availability": "canvas"})
        self.assertEqual(self.items("atlas")["items"][0]["preview_kind"], "text")
        self.assertEqual(self.items("overlay")["items"][0]["title"], "金句定格")
        font, serif = self.items("typography")["items"]
        self.assertEqual(font["preview_kind"], "font")
        self.assertEqual(font["font"], {"file_url": API + "/media/typography/example.woff2",
                                       "family": "Example", "format": "woff2", "scripts": ["Latin"],
                                       "weight_range": {"min": 100, "max": 900}})
        self.assertEqual(serif["font"]["file_url"], API + "/media/typography/vendor/serif.ttf")

    def test_discovers_catalog_video_previews_and_posters_without_reindexing(self):
        for source, folder, poster in (
            ("styles", "previews", "previews/news.jpg"),
            ("overlay", "overlay-previews", "overlay-previews/1.jpg"),
            ("atlas", "atlas-previews", "atlas-previews/1.jpg"),
        ):
            with self.subTest(source=source):
                self.assertNotEqual(self.items(source)["items"][0]["preview_kind"], "video")
                video = f"{folder}/1.mp4"
                self.write_file(self.library / "styles" / poster, b"fixture poster")
                self.write_file(self.library / "styles" / video, b"fixture video")
                item = self.items(source)["items"][0]
                self.assertEqual((item["preview_kind"], item["preview_url"], item["poster_url"]), (
                    "video", f"{API}/media/styles/{video}", f"{API}/media/styles/{poster}",
                ))
                self.assertEqual(self.client.get(item["preview_url"]).headers["content-type"], "video/mp4")
                self.assertEqual(self.client.get(item["poster_url"]).content, b"fixture poster")
                self.basket(item["id"], source=source, title=item["title"])
                prompt = self.request("POST", "/agent-prompt", json={}).json()["prompt"]
                self.assertIn(f"data/motion-reference-library/styles/{video}", prompt)
                (self.library / "styles" / video).unlink()
                fallback = self.items(source)["items"][0]
                self.assertEqual((fallback["preview_kind"], fallback["preview_url"]),
                                 ("image", f"{API}/media/styles/{poster}"))

    def test_catalog_video_paths_prefer_explicit_media_and_reject_unsafe_slugs(self):
        path = self.library / "styles/catalog.json"
        catalog = json.loads(path.read_text())
        catalog["richStyles"][0]["videoPreviewPath"] = "previews/custom clip.mp4"
        catalog["richStyles"][0]["previewPath"] = "previews/custom.webp"
        catalog["expressionCapabilities"].append({"id": "overlay:../hidden"})
        catalog["atlasResources"].append({"id": "atlas:optional-poster"})
        self.write_json(path, catalog)
        for relative in ("previews/custom clip.mp4", "previews/custom.webp", "previews/1.mp4",
                         "hidden.mp4", "atlas-previews/optional-poster.mp4"):
            self.write_file(self.library / "styles" / relative, b"fixture media")
        style = self.items("styles")["items"][0]
        self.assertEqual(style["preview_url"], f"{API}/media/styles/previews/custom%20clip.mp4")
        self.assertEqual(style["poster_url"], f"{API}/media/styles/previews/custom.webp")
        unsafe = self.items("overlay")["items"][1]
        self.assertEqual((unsafe["preview_kind"], unsafe["preview_url"]), ("text", None))
        no_poster = self.items("atlas")["items"][1]
        self.assertEqual((no_poster["preview_kind"], no_poster["poster_url"]), ("video", None))

    def test_media_mime_and_path_confinement(self):
        outside = self.root / "secret.json"
        self.write_file(outside, b"secret")
        (self.library / "openmotion/escape.json").symlink_to(outside)
        for relpath in ("/%2e%2e/%2e%2e/secret.json", "/%2Fetc/passwd", "/%00.json",
                        "/..%5Csecret.json", "/escape.json"):
            response = self.client.get(API + "/media/openmotion" + relpath)
            self.assertIn(response.status_code, (403, 404), response.text)
        self.request("GET", "/media/unknown/catalog.json", 404)
        for path, mime_type in [
            ("motion-vocabulary/motion.mjs", "text/javascript; charset=utf-8"),
            ("openmotion/objects/cards.mp4", "video/mp4"),
            ("openmotion/objects/cards.webp", "image/webp"),
            ("styles/previews/news.jpg", "image/jpeg"),
            ("typography/example.woff2", "font/woff2"),
            ("typography/vendor/serif.ttf", "font/ttf"),
            ("styles/catalog.json", "application/json; charset=utf-8"),
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", f"/media/{path}").headers["content-type"], mime_type)
        (self.library / "personal-picks").symlink_to(self.root, target_is_directory=True)
        response = self.client.get(API + "/media/personal-picks/secret.json")
        self.assertIn(response.status_code, (403, 404))

    def test_write_rejects_symlinked_state_files(self):
        foreign = self.root / "foreign.json"
        self.write_json(foreign, {"favorites": [], "basket": []})
        (self.library / "user-state.json").symlink_to(foreign)
        self.request("POST", "/favorites/toggle", 403, json={"id": "open:1"})
        self.assertEqual(json.loads(foreign.read_text())["favorites"], [])

    def test_personal_pick_lifecycle(self):
        item = self.upload("../样片.png", title="样片", tags="色彩, 构图， 色彩",
                           notes="参考配色", source_url="https://example.com/reference")
        self.assertEqual(item["preview_kind"], "image")
        self.assertEqual(item["tags"], ["色彩", "构图"])
        self.assertEqual(self.client.get(item["preview_url"]).content, PNG)
        self.assertEqual(self.items("personal-picks", q="参考配色")["total"], 1)
        item_id = item["id"]
        path = f"/personal-picks/{item_id}"
        updated = self.request("PATCH", path, json={"title": "新标题", "tags": ["留白"], "notes": ""}).json()["item"]
        self.assertEqual((updated["title"], updated["tags"], updated["notes"]), ("新标题", ["留白"], ""))
        self.assertEqual(updated["source_url"], item["source_url"])
        self.assertEqual(updated["preview_url"], item["preview_url"])
        self.basket(item_id, source="personal-picks")
        self.request("POST", "/favorites/toggle", json={"id": item_id})
        self.request("DELETE", path)
        self.assertEqual(self.client.get(item["preview_url"]).status_code, 404)
        self.assertEqual(self.items("personal-picks")["total"], 0)
        state = self.request("GET", "/state").json()
        self.assertEqual((state["favorites"], state["basket"]), ([], []))
        self.request("PATCH", path, 404, json={"title": "无效"})

    def test_upload_rejects_unsupported_and_over_limit_files(self):
        self.request("POST", "/personal-picks", 422, files={"file": ("bad.svg", b"<svg/>")})
        with patch.object(self.module, "MAX_UPLOAD_BYTES", 5):
            self.request("POST", "/personal-picks", 413, files={"file": ("big.png", PNG)})
        self.assertEqual(self.items("personal-picks")["total"], 0)
        self.assertEqual(list(self.library.glob("personal-picks/media/*")), [])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg and ffprobe required")
    def test_upload_video_generates_six_bounded_keyframes(self):
        generated = self.root / "tiny.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
                        "-i", "color=c=blue:s=800x480:r=12:d=1", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", str(generated)], check=True, timeout=30)
        item = self.upload("tiny.mp4", generated.read_bytes())
        self.assertEqual(item["preview_kind"], "video")
        self.assertEqual(len(item["frames"]), 6)
        self.assertEqual(item["poster_url"], item["frames"][0])
        for index, url in enumerate(item["frames"], 1):
            self.assertTrue(url.endswith(f"/frame-{index:02}.jpg"))
            frame = self.client.get(url)
            self.assertEqual(frame.status_code, 200)
            self.assertTrue(frame.content.startswith(b"\xff\xd8"))
        sample = self.library / "personal-picks/frames" / item["id"] / "frame-01.jpg"
        measured = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                            "-show_entries", "stream=width", "-of", "csv=p=0", str(sample)],
                                            text=True, timeout=10)
        self.assertLessEqual(int(measured), 640)
        self.request("DELETE", f"/personal-picks/{item['id']}")
        self.assertFalse(sample.parent.exists())

    def test_invalid_video_remains_a_pick_without_frames(self):
        item = self.upload("invalid.mp4", b"not a video")
        self.assertEqual((item["preview_kind"], item["frames"]), ("video", []))

    def test_favorites_basket_state_and_limit(self):
        self.request("POST", "/favorites/toggle", json={"id": "open:1"})
        self.assertEqual([item["id"] for item in self.items("favorites")["items"]], ["open:1"])
        self.assertTrue(self.items("openmotion")["items"][0]["favorited"])
        self.request("POST", "/favorites/toggle", json={"id": "open:1"})
        self.assertEqual(self.items("favorites")["total"], 0)
        for i in range(1, 9):
            self.basket(f"open:{i}", note="参考")
        self.assertTrue(self.items("openmotion")["items"][0]["in_basket"])
        self.request("POST", "/basket", 409, json={"id": "overflow", "source": "openmotion", "title": "Too many"})
        basket = self.basket(note="换成慢镜头")["basket"]
        self.assertEqual((len(basket), basket[0]["note"]), (8, "换成慢镜头"))
        self.request("PUT", "/state", 422, json={"favorites": [], "basket": basket + [{**basket[0], "id": "extra"}]})
        self.assertEqual(len(self.request("DELETE", "/basket/open%3A1").json()["basket"]), 7)
        self.assertEqual(self.request("DELETE", "/basket").json()["basket"], [])
        state = self.request("PUT", "/state", json={"favorites": ["open:2"], "basket": [basket[0]]}).json()
        self.assertEqual(self.request("GET", "/state").json(), state)
        self.assertEqual(state["schema"], "laohu.motion.library-user-state/1")
        counts = self.request("GET", "/overview").json()
        self.assertEqual((counts["favorites_count"], counts["basket_count"]), (1, 1))

    def test_write_endpoints_reject_cross_origin(self):
        headers = {"Origin": "https://another.example"}
        for method, path, data in [
            ("POST", "/personal-picks", {"files": {"file": ("sample.png", PNG)}}),
            ("PATCH", "/personal-picks/missing", {"json": {}}),
            ("DELETE", "/personal-picks/missing", {}),
            ("PUT", "/state", {"json": {"favorites": [], "basket": []}}),
            ("POST", "/favorites/toggle", {"json": {"id": "open:1"}}),
            ("POST", "/basket", {"json": {"id": "open:1", "source": "openmotion", "title": "Zoom"}}),
            ("DELETE", "/basket", {}),
            ("DELETE", "/basket/open:1", {}),
            ("PUT", "/preferences", {"json": {}}),
            ("POST", "/agent-prompt", {"json": {}}),
        ]:
            with self.subTest(method=method, path=path):
                self.request(method, path, 403, headers=headers, **data)
        self.request("PUT", "/preferences", headers={"Origin": "http://testserver"}, json={})

    def test_preferences_update_only_managed_block(self):
        self.assertEqual(self.request("GET", "/preferences").json(), {
            "preference_prompt": "", "updated_at": "", "knowledge_path": str(self.knowledge), "knowledge_synced": False,
        })
        manual = self.knowledge.read_bytes()
        prompt = "## 剪纸拼贴\n\n- 保留 **留白**，用 `慢镜头` 交代空间。"
        result = self.request("PUT", "/preferences", json={
            "preference_prompt": f"  \n{prompt}\n  ", "custom_aesthetic_notes": f"旧字段 {END}",
            "subtitle_style_locked": {"legacy": True}, "updated_at": "client timestamp",
        }).json()
        self.assertEqual(result["preference_prompt"], prompt)
        self.assertRegex(result["updated_at"], r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")
        self.assertTrue(result["knowledge_synced"])
        self.assertEqual(self.request("GET", "/preferences").json(), result)
        stored = json.loads((self.library / "preferences.json").read_bytes())
        self.assertEqual(stored, {key: result[key] for key in ("preference_prompt", "updated_at")})
        block = f"{START}\n{prompt}\n{END}\n".replace("\n", "\r\n").encode()
        self.assertEqual(self.knowledge.read_bytes(), manual + b"\r\n" + block)
        self.assertEqual(self.request("PUT", "/preferences", json={"custom_aesthetic_notes": "legacy"}).json(), result)
        with self.knowledge.open("ab") as stream:
            stream.write("\r\n## 后写段落\r\n".encode())
        tail = self.knowledge.read_bytes().split(END.encode(), 1)[1]
        result = self.request("PUT", "/preferences", json={"preference_prompt": "   "}).json()
        self.assertTrue(result["knowledge_synced"])
        self.assertEqual(result["preference_prompt"], "")
        self.assertEqual(self.knowledge.read_bytes(), manual + f"\r\n{START}\r\n{END}".encode() + tail)

    def test_preferences_reject_non_string_and_injected_markers(self):
        initialized = self.request("PUT", "/preferences", json={"preference_prompt": "留白"}).json()
        original = self.knowledge.read_bytes()
        for value in (1, False, None, {}, [], f"text {START}", f"text\n{END}\nother text"):
            with self.subTest(value=value):
                self.request("PUT", "/preferences", 422, json={"preference_prompt": value})
        self.assertEqual(self.request("GET", "/preferences").json(), initialized)
        self.assertEqual(self.knowledge.read_bytes(), original)

    def test_preferences_preserve_ambiguous_markers_and_report_missing_knowledge(self):
        for block in (f"{START}\n手写文本", f"{END}\n{START}", f"{START}\n{START}\n{END}",
                      f"{START}\n{END}\n手写文本 {END}"):
            with self.subTest(block=block):
                original = f"{self.manual}\n{block}".encode()
                self.knowledge.write_bytes(original)
                self.request("PUT", "/preferences", 409, json={"preference_prompt": "留白"})
                self.assertEqual(self.knowledge.read_bytes(), original)
                self.assertFalse((self.library / "preferences.json").exists())
                self.assertEqual(self.request("GET", "/preferences").json()["preference_prompt"], "")
        self.knowledge.unlink()
        response = self.request("PUT", "/preferences", json={"preference_prompt": "留白"}).json()
        self.assertIsNone(response["knowledge_path"])
        self.assertFalse(response["knowledge_synced"])
        self.assertEqual(response["preference_prompt"], "留白")

    def test_preferences_read_existing_markdown_before_first_write(self):
        prompt = "### 构图\n\n保留手作拼贴的层次。"
        self.knowledge.write_bytes(f"{self.manual}\n{START}\n\n{prompt}\n\n{END}\n手写结尾\n".encode())
        path = self.library / "preferences.json"
        for existing in (None, {"preference_prompt": "  ", "preview_first": True}):
            with self.subTest(existing=existing):
                if existing is not None:
                    self.write_json(path, existing)
                result = self.request("GET", "/preferences").json()
                self.assertEqual(result["preference_prompt"], prompt)
                self.assertEqual(result["updated_at"], "")
                self.assertTrue(result["knowledge_synced"])
                self.assertEqual(path.exists(), existing is not None)
        self.request("PUT", "/preferences", json={"preference_prompt": "## 新偏好\n\n暖色"})
        self.assertEqual(self.knowledge.read_bytes(),
                         f"{self.manual}\n{START}\n## 新偏好\n\n暖色\n{END}\n手写结尾\n".encode())

    def test_preferences_read_legacy_notes_as_prompt(self):
        legacy = {"custom_aesthetic_notes": "  手作纸片  ", "preview_first": False}
        self.knowledge.write_text(f"{START}\n```json\n{json.dumps(legacy, ensure_ascii=False)}\n```\n{END}\n")
        result = self.request("GET", "/preferences").json()
        self.assertEqual(result["preference_prompt"], "手作纸片")
        self.assertFalse(result["knowledge_synced"])

    def test_preferences_roll_back_json_when_markdown_update_fails(self):
        path = self.library / "preferences.json"
        markdown = self.knowledge.read_bytes()
        for original in (None, b'{"preview_first": false, "custom_aesthetic_notes": "paper"}'):
            if original is not None:
                path.write_bytes(original)
            with patch.object(self.module, "_replace_markdown", side_effect=OSError("write failed")):
                with self.assertRaises(OSError):
                    self.request("PUT", "/preferences", json={"preference_prompt": "留白"})
            self.assertEqual(self.knowledge.read_bytes(), markdown)
            self.assertEqual(path.read_bytes() if path.exists() else None, original)

    def test_agent_prompt_combines_project_references_and_preferences(self):
        project = self.projects.create("motion", "动画样片")
        prompt = "### 构图\n\n- 使用手作纸片。"
        self.request("PUT", "/preferences", json={"preference_prompt": prompt})
        self.basket(note="只借卡片切换")
        self.basket("atlas:1", source="atlas", title="颗粒", note="用于过场")
        result = self.request("POST", "/agent-prompt", json={
            "project_id": project["id"], "extra_instruction": "做一个十秒预告",
        }).json()
        self.assertEqual(result["basket_count"], 2)
        self.assertEqual(result["project_id"], project["id"])
        for text in ("动画样片", project["id"], "/agent-context?module=motion", "open:1", "openmotion",
                     "Zoom Cards", "data/motion-reference-library/openmotion/objects/cards.mp4", "只借卡片切换",
                     "atlas:1", "data/motion-reference-library/styles/catalog.json", "用于过场",
                     f"审美偏好与默认制作要求\n{prompt}", "做一个十秒预告"):
            self.assertIn(text, result["prompt"])
        english = self.request("POST", "/agent-prompt", json={"lang": "en"}).json()
        self.assertIn("Reference basket", english["prompt"])
        self.assertIn(f"Aesthetic preferences and production defaults\n{prompt}", english["prompt"])
        self.assertIsNone(english["project_id"])

    def test_motion_context_exposes_live_global_preferences_for_every_project(self):
        existing = self.projects.create("motion", "已有作品")
        path = self.library / "preferences.json"
        prompt = "### 动效\n手工纸片滑入。"
        self.knowledge.write_text(f"{START}\n{prompt}\n{END}\n")
        route = f"http://testserver{API}/preferences"

        def context(project, lang):
            response = self.client.get(f"/api/studio/projects/{project['id']}/agent-context", params={
                "module": "motion", "lang": lang,
            })
            self.assertEqual(response.status_code, 200, response.text)
            data = response.json()
            self.assertEqual(data["routes"]["preferences"], route)
            self.assertEqual(data["routes"]["reference_state"], f"http://testserver{API}/state")
            self.assertIn("motion_preferences.preference_prompt", data["instruction"])
            return data["motion_preferences"]

        self.assertEqual(context(existing, "zh"), {
            "preference_prompt": prompt, "default_apply": True, "read_url": route, "update_url": route,
        })
        self.assertFalse(path.exists())
        new = self.projects.create("motion", "新作品")
        self.request("PUT", "/preferences", json={"preference_prompt": "强调负空间"})
        for project in (existing, new):
            self.assertEqual(context(project, "en")["preference_prompt"], "强调负空间")

    def test_motion_connection_guide_requires_preferences_and_discovers_the_basket(self):
        project = self.projects.create("motion", "动画样片")
        path = f"/api/studio/projects/{project['id']}/connection.md"
        for lang, text in (("zh", "参考篮中已选条目"), ("en", "selected reference basket items")):
            guide = self.client.get(path, params={"module": "motion", "lang": lang})
            self.assertEqual(guide.status_code, 200, guide.text)
            self.assertIn(API + "/state", guide.text)
            self.assertIn(text, guide.text)
            self.assertIn("motion_preferences.preference_prompt", guide.text)
            self.assertIn(f"GET http://testserver{API}/preferences", guide.text)
            self.assertIn(f"PUT http://testserver{API}/preferences", guide.text)
            self.assertIn('{"preference_prompt": "..."}', guide.text)
            self.assertIn("默认必须读取并遵循" if lang == "zh" else "read and apply", guide.text)
            prompt = self.client.get(path.removesuffix(".md"), params={"module": "motion", "lang": lang}).json()
            context = self.client.get(prompt["context_url"]).json()
            rule = "每完成并自查一项成果，立即" if lang == "zh" else "each completed and checked item immediately"
            for content in (prompt["text"], context["instruction"], guide.text):
                self.assertIn(rule, content)
                self.assertIn("工作台「素材库」" if lang == "zh" else "workbench media library", content)
            for option in ("--stage", "--preview", "--publish"):
                self.assertIn(option, guide.text)
