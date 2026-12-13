import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import time
import unittest
from urllib.parse import urlsplit
from urllib.request import urlopen

from fastapi import FastAPI
from fastapi.testclient import TestClient

from project_storage import ProjectStorage
from studio_connection import create_connection_router
from studio_motion import MotionWorkbenches, create_motion_router, motion_entry, file_stamp
from studio_project_media import ProjectMedia, create_project_media_router
from studio_projects import StudioProjectStore, create_studio_projects_router
from test_studio_projects import FakeCanvasAdapter, isolated_temp_directory


class MotionProjectTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(isolated_temp_directory()))
        self.adapter = FakeCanvasAdapter()
        self.store = StudioProjectStore(root, self.adapter)
        self.storage = ProjectStorage(root)
        self.manager = MotionWorkbenches(self.store, self.storage)
        self.store.before_motion_archive = self.manager.archive
        self.library = ProjectMedia(self.storage, self.store, self.manager)
        self.addCleanup(self.manager.close)
        app = FastAPI()
        app.include_router(create_studio_projects_router(root, self.adapter, store=self.store))
        app.include_router(create_connection_router(self.store.get))
        app.include_router(create_motion_router(self.manager))
        app.include_router(create_project_media_router(self.library))
        self.client = self.enterContext(TestClient(app, client=("127.0.0.1", 32100)))
        self.project = self.new_project()
        self.pid = self.project["id"]
        self.api = f"/api/studio/motion/projects/{self.pid}"

    def new_project(self):
        response = self.client.post("/api/studio/projects", json={"module": "motion", "name": "动画样片"})
        response.raise_for_status()
        return response.json()["project"]

    def test_project_identity_brief_conflict_and_archive(self):
        other = self.new_project()
        self.assertNotEqual(other["id"], self.pid)
        self.assertEqual(self.client.get(self.api+"/editor").json(), {"state": "closed"})
        path = Path(self.client.get(self.api+"/workspace").json()["project_directory"])
        self.assertTrue(path.is_dir())
        self.assertEqual(self.client.get(self.api+"/brief").json(), {"content":"", "exists":False, "sha256":""})
        saved = self.client.put(self.api+"/brief", json={"content":"本片制作简报", "expected_sha256":""})
        saved.raise_for_status()
        self.assertEqual((path/"brief.md").read_text(), "本片制作简报")
        self.assertEqual(self.client.put(self.api+"/brief", json={"content":"误覆盖", "expected_sha256":""}).status_code, 409)
        self.assertFalse(self.client.get(f"/api/studio/motion/projects/{other['id']}/brief").json()["exists"])
        self.store.rename(self.pid, "改名", "motion", 1)
        for lang in ("zh","en"):
            prompt = self.client.get(f"/api/studio/projects/{self.pid}/connection?module=motion&lang={lang}").json()
            self.assertIn("改名", prompt["text"])
            self.assertIn("制作进度" if lang == "zh" else "Production Progress", prompt["text"])
            detail = self.client.get(prompt["document_url"]).text
            for required in (self.api+"/workspace", self.api+"/inputs", "expected_sha256", "laohu-motion", "motion-settings"):
                self.assertIn(required, detail)
            self.assertNotIn("/studio/music/"+self.pid, detail)
        self.assertFalse(self.manager.editors)
        self.store.delete(self.pid,"motion",2)
        self.assertFalse(path.exists())
        self.assertEqual(self.client.get(self.api+"/workspace").status_code,404)
        self.store.restore(self.pid,"motion")
        self.assertEqual(self.client.get(self.api+"/brief").json()["sha256"],saved.json()["sha256"])
        self.assertEqual(self.store.get(self.pid,"motion")["name"], "改名")

    def test_shared_bytes_and_independent_project_references(self):
        item = self.storage.store_material_bytes(b"shared image", "镜头.png")
        file = self.storage.material_path(item["id"])
        output = self.storage.store_result_file(file, "生成结果.png")
        self.assertTrue(file.samefile(self.storage.result_path(output["id"])))
        self.storage.store_result_file(file,"复用结果.png",move=True)
        self.assertTrue(file.exists())
        another = self.storage.store_material_bytes(b"different image", "镜头.png")
        self.assertNotEqual(another["sha256"], item["sha256"])
        projects = [self.store.create(module, "同名项目") for module in ("music","script","article","novel","hypit")]
        projects.append(self.project)
        canvas = self.storage.data_dir / "canvases" / "canvas-old.json"
        canvas.parent.mkdir()
        canvas.write_text(json.dumps(dict(id="canvas-old",title="旧画布",kind="smart",
                                          nodes=[{"url":item["url"]},{"resultId":output["id"]}])))

        for project in projects:
            base = "/api/studio/project-media/{module}/{id}/references/".format(**project)
            self.client.put(base+item["id"]).raise_for_status()
            self.client.put(base+output["id"]).raise_for_status()
        listed = self.client.get("/api/studio/project-media").json()["items"]
        self.assertEqual(len(listed), 2)
        merged = next(row for row in listed if row["sha256"]==item["sha256"])
        self.assertEqual(len(merged["projects"]), 7)
        self.assertEqual(len(merged["ids"]),3)
        self.assertIn(item["id"],merged["ids"])
        self.assertIn(output["id"],merged["ids"])
        self.assertEqual(self.client.put(base+output["id"],headers={"Origin":"https://example.invalid"}).status_code,403)
        self.client.delete(base+output["id"]).raise_for_status()
        motion = self.client.get("/api/studio/project-media",params=dict(module="motion",project_id=self.pid))
        self.assertEqual(motion.json()["items"], [])
        self.assertTrue(file.is_file())
        self.assertEqual(self.client.get("/api/studio/project-media",params=dict(module="music",project_id=projects[0]["id"])).json()["items"][0]["sha256"], item["sha256"])
        with self.assertRaisesRegex(Exception,"同名项目"):
            self.library.check_delete([item["id"]])

    def _write_canvas_reference_fixture(self, nodes):
        canvas = self.adapter.items["canvas-old"]
        canvas["nodes"] = nodes
        return canvas

    def _canvas_reference_media(self):
        current = self.storage.store_material_bytes(b"current canvas media", "当前素材.png")
        local_url = self.storage.store_material_bytes(b"local url canvas media", "本地链接素材.png")
        result_source = self.storage.root / "历史结果.png"
        result_source.write_bytes(b"historical canvas result")
        historical = self.storage.store_result_file(result_source, "历史结果.png")
        return current, local_url, historical

    def test_canvas_references_preview_and_commit_across_modules(self):
        current, local_url, historical = self._canvas_reference_media()
        nodes = [
            {"id": "canvas-node-current", "displayNumber": 12,
             "images": [{"material_id": current["id"]}], "resultVersions": [],
             "prompt": "PRIVATE_CANVAS_PROMPT", "content": "PRIVATE_CANVAS_BODY"},
            {"id": "canvas-node-history", "displayNumber": 24,
             "images": [], "resultVersions": [{"id": "history-v1", "images": [{"resultId": historical["id"]}]}]},
            {"id": "canvas-node-indexed", "displayNumber": 36,
             "images": [{"material_id": current["id"]}, {"url": local_url["url"]}], "resultVersions": []},
        ]
        self._write_canvas_reference_fixture(nodes)
        selections = [
            {"node_number": 12},
            {"node_number": 24, "version_number": 1},
            {"node_number": 36, "item_number": 2},
        ]
        expected = {
            (12, current["id"]): current["sha256"],
            (24, historical["id"]): historical["sha256"],
            (36, local_url["id"]): local_url["sha256"],
        }
        targets = [self.project]
        targets.extend(self.store.create(module, f"跨模块素材-{module}")
                       for module in ("music", "script", "article", "novel", "hypit"))

        for target in targets:
            with self.subTest(module=target["module"]):
                base = f"/api/studio/project-media/{target['module']}/{target['id']}/canvas-references"
                before = self.client.get("/api/studio/project-media", params={
                    "module": target["module"], "project_id": target["id"],
                })
                before.raise_for_status()
                self.assertEqual(before.json()["items"], [])
                pins_before = self.library.links.read_bytes() if self.library.links.exists() else None

                preview = self.client.post(base + "/resolve", json={
                    "canvas_id": "canvas-old", "selections": selections,
                })
                self.assertEqual(preview.status_code, 200, preview.text)
                preview_body = preview.json()
                self.assertEqual(len(preview_body["items"]), 3)
                self.assertTrue(preview_body.get("commit"))
                encoded_preview = json.dumps(preview_body, ensure_ascii=False)
                self.assertNotIn("PRIVATE_CANVAS_PROMPT", encoded_preview)
                self.assertNotIn("PRIVATE_CANVAS_BODY", encoded_preview)
                self.assertNotIn('"prompt"', encoded_preview)
                self.assertNotIn('"content"', encoded_preview)
                pins_after = self.library.links.read_bytes() if self.library.links.exists() else None
                self.assertEqual(pins_after, pins_before, "resolve 预检不能创建或写入项目素材引用")

                actual = {
                    (item["node_number"], item["media_id"]): item["sha256"]
                    for item in preview_body["items"]
                }
                self.assertEqual(actual, expected)
                self.assertEqual(
                    {(item["node_number"], item["node_id"]) for item in preview_body["items"]},
                    {(12, "canvas-node-current"), (24, "canvas-node-history"), (36, "canvas-node-indexed")},
                )

                committed = self.client.put(base, json=preview_body["commit"])
                self.assertEqual(committed.status_code, 200, committed.text)
                self.assertTrue(committed.json()["linked"])
                self.assertEqual(len(committed.json()["items"]), 3)

                readback = self.client.get("/api/studio/project-media", params={
                    "module": target["module"], "project_id": target["id"],
                })
                readback.raise_for_status()
                linked_rows = readback.json()["items"]
                self.assertEqual({row["sha256"] for row in linked_rows}, set(expected.values()))
                for row in linked_rows:
                    project_link = next(project for project in row["projects"]
                                        if project["module"] == target["module"]
                                        and project["project_id"] == target["id"])
                    self.assertIn("linked", project_link["roles"])

                if target["module"] == "motion":
                    repeated = self.client.put(base, json=preview_body["commit"])
                    self.assertEqual(repeated.status_code, 200, repeated.text)
                    self.assertTrue(repeated.json()["linked"])
                    after_repeat = self.client.get("/api/studio/project-media", params={
                        "module": target["module"], "project_id": target["id"],
                    })
                    after_repeat.raise_for_status()
                    self.assertEqual(len(after_repeat.json()["items"]), 3)

    def test_canvas_references_reject_ambiguous_missing_and_invalid_indices(self):
        first = self.storage.store_material_bytes(b"ambiguous one", "歧义一.png")
        second = self.storage.store_material_bytes(b"ambiguous two", "歧义二.png")
        self._write_canvas_reference_fixture([{
            "id": "canvas-node-ambiguous", "displayNumber": 8,
            "images": [{"material_id": first["id"]}, {"material_id": second["id"]}],
            "resultVersions": [{"id": "version-one", "images": [{"material_id": first["id"]}]}],
        }])
        base = f"/api/studio/project-media/motion/{self.pid}/canvas-references"

        ambiguous = self.client.post(base + "/resolve", json={
            "canvas_id": "canvas-old", "selections": [{"node_number": 8}],
        })
        self.assertEqual(ambiguous.status_code, 409, ambiguous.text)

        missing = self.client.post(base + "/resolve", json={
            "canvas_id": "canvas-old", "selections": [{"node_number": 99}],
        })
        self.assertEqual(missing.status_code, 404, missing.text)

        for selection in (
            {"node_number": 8, "item_number": 0},
            {"node_number": 8, "item_number": 3},
            {"node_number": 8, "version_number": 0, "item_number": 1},
            {"node_number": 8, "version_number": 2, "item_number": 1},
        ):
            with self.subTest(selection=selection):
                invalid = self.client.post(base + "/resolve", json={
                    "canvas_id": "canvas-old", "selections": [selection],
                })
                self.assertIn(invalid.status_code, (404, 422), invalid.text)
        readback = self.client.get("/api/studio/project-media", params={
            "module": "motion", "project_id": self.pid,
        })
        readback.raise_for_status()
        self.assertEqual(readback.json()["items"], [])

    def test_canvas_references_reject_changed_source_and_target_revision(self):
        current, local_url, historical = self._canvas_reference_media()
        source = self._write_canvas_reference_fixture([{
            "id": "canvas-node-revision", "displayNumber": 12,
            "images": [{"material_id": current["id"]}],
            "resultVersions": [{"id": "history-v1", "images": [{"resultId": historical["id"]}]}],
        }])
        base = f"/api/studio/project-media/motion/{self.pid}/canvas-references"

        source_preview = self.client.post(base + "/resolve", json={
            "canvas_id": "canvas-old", "selections": [{"node_number": 12}],
        })
        self.assertEqual(source_preview.status_code, 200, source_preview.text)
        source["nodes"][0]["images"] = [{"url": local_url["url"]}]
        stale_source = self.client.put(base, json=source_preview.json()["commit"])
        self.assertEqual(stale_source.status_code, 409, stale_source.text)

        target_preview = self.client.post(base + "/resolve", json={
            "canvas_id": "canvas-old", "selections": [{"node_number": 12}],
        })
        self.assertEqual(target_preview.status_code, 200, target_preview.text)
        self.store.rename(self.pid, "修订后的动画项目", "motion", self.project["revision"])
        stale_target = self.client.put(base, json=target_preview.json()["commit"])
        self.assertEqual(stale_target.status_code, 409, stale_target.text)

        readback = self.client.get("/api/studio/project-media", params={
            "module": "motion", "project_id": self.pid,
        })
        readback.raise_for_status()
        self.assertEqual(readback.json()["items"], [])

    def test_native_upload_and_published_versions_use_one_inode_each(self):
        root = self.store.motion_dir/self.pid
        data = b"native uploaded audio"
        digest = hashlib.sha256(data).hexdigest()
        file = root/".showreel-progress/user-inputs"/(digest+"-讲解.wav")
        file.parent.mkdir(parents=True)
        file.write_bytes(data)
        out = root/"out"
        out.mkdir()
        final = out/"final.mp4"
        final.write_bytes(b"published version 1")
        (out/"preview.mp4").write_bytes(b"preview")
        response = self.client.post(self.api+"/media/sync").json()
        self.assertEqual(response["errors"], [])
        material = self.storage.list_materials()[0]
        original = self.storage.list_results()[0]
        self.assertTrue(self.storage.material_path(material["id"]).samefile(file))
        self.assertTrue(self.storage.result_path(original["id"]).samefile(final))
        (out/"render.tmp").write_bytes(b"published version 2")
        os.replace(out/"render.tmp",final)
        self.client.post(self.api+"/media/sync").raise_for_status()
        self.client.post(self.api+"/media/sync").raise_for_status()
        self.assertEqual(len(self.storage.list_results()),2)
        self.assertEqual(self.storage.result_path(original["id"]).read_bytes(),b"published version 1")
        other = self.new_project()
        reply = self.client.post(f"/api/studio/motion/projects/{other['id']}/inputs",json={"asset_id":material["id"]})
        reply.raise_for_status()
        self.assertTrue(file.samefile(self.store.motion_dir/other['id']/reply.json()["file"]))
        uses = next(r for r in self.library.catalog()["items"] if r["sha256"]==digest)["projects"]
        self.assertCountEqual([p["project_id"] for p in uses], [self.pid,other["id"]])
        self.store.delete(self.pid,"motion",1)
        self.assertTrue(self.storage.result_path(original["id"]).exists())

    def test_delete_managed_input_cleans_library_after_last_project(self):
        self.storage.check_project_references = self.library.check_delete
        root = self.store.motion_dir / self.pid
        data = b"unique title"
        name = hashlib.sha256(data).hexdigest() + "-title.txt"
        file = root / ".showreel-progress/user-inputs" / name
        file.parent.mkdir(parents=True)
        file.write_bytes(data)
        item = self.manager.sync_media(self.pid)["items"][0]
        library_file = self.storage.material_path(item["id"])
        other = self.new_project()
        other_api = f"/api/studio/motion/projects/{other['id']}"
        rel = self.client.post(other_api+"/inputs", json={"asset_id":item["id"]}).json()["file"]
        def remove(api, stamp):
            return self.client.request("DELETE", api+"/inputs", json={"file":rel,"stamp":stamp})
        self.assertEqual(remove(self.api, "0-0-0").status_code, 409)
        self.assertTrue(remove(self.api, file_stamp(file)).json()["shared_retained"])
        self.assertFalse(file.exists())
        self.assertTrue(library_file.exists())
        self.assertEqual([p["project_id"] for p in self.library.catalog()["items"][0]["projects"]], [other["id"]])
        other_file = self.store.motion_dir / other["id"] / rel
        self.assertFalse(remove(other_api, file_stamp(other_file)).json()["shared_retained"])
        self.assertFalse(library_file.exists())
        self.assertEqual(self.storage.list_materials(), [])

    def test_legacy_original_registered_and_deleted_with_its_record(self):
        self.storage.check_project_references = self.library.check_delete
        root = self.store.motion_dir / self.pid
        config = root / ".showreel-progress/workbench.json"
        config.parent.mkdir()
        rel = "input/原字幕.srt"
        config.write_text(json.dumps({"title":"样片", "userInputs":[{"file":rel}]}))
        raw = root / rel
        raw.parent.mkdir()
        raw.write_text("字幕")
        item = self.manager.sync_media(self.pid)["items"][0]
        canonical = self.storage.material_path(item["id"])
        self.assertEqual(canonical.read_text(), "字幕")
        self.assertFalse(raw.samefile(canonical))
        self.client.request("DELETE",self.api+"/inputs",json={"file":rel,"stamp":file_stamp(raw)}).raise_for_status()
        self.assertFalse(raw.exists())
        self.assertFalse(canonical.exists())
        self.assertEqual(json.loads(config.read_text()),{"title":"样片","userInputs":[]})

    def test_restart_retains_selected_prerequisites_and_rejects_stale_plans(self):
        root = self.store.motion_dir / self.pid
        for name in ["input/voice.wav", "brief.md", "timeline.js", ".showreel-progress/status.json",
                     ".showreel-progress/artifacts/previous.png", "out/old.mp4"]:
            file = root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("old")
        api = self.api+"/restart"
        keep = {"keep":["brief.md"]}
        plan = self.client.post(api, json=keep).json()
        (root/"timeline.js").write_text("edited since preview")
        self.assertEqual(self.client.post(api,json={**keep,"expected_revision":plan["revision"]}).status_code,409)
        self.assertTrue((root/"out/old.mp4").exists())
        plan = self.client.post(api,json=keep).json()
        self.client.post(api,json={**keep,"expected_revision":plan["revision"]}).raise_for_status()
        self.assertTrue((root/"brief.md").is_file())
        self.assertTrue((root/"input/voice.wav").is_file())
        self.assertFalse((root/"timeline.js").exists())
        self.assertFalse((root/".showreel-progress/status.json").exists())
        self.assertFalse((root/"out/old.mp4").exists())
        config = json.loads((root/".showreel-progress/workbench.json").read_text())
        self.assertEqual(config["userInputs"], [{"file":"input/voice.wav","name":"voice.wav"}])
        plan = self.client.post(api,json={}).json()
        self.client.post(api,json={"expected_revision":plan["revision"]}).raise_for_status()
        self.assertFalse((root/"brief.md").exists())

    def test_native_build_outputs_across_modules_reuse_content_and_report_each_project(self):
        users = [self.store.create(module, "共享结果项目") for module in ("hypit", "music")]
        records = []
        targets = []
        for project in users:
            target = self.storage.results_dir/project["module"]/project["id"]/"theme.wav"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"same bytes from two immutable builds")
            records.append(self.storage.register_managed_result(target, source_module=project["module"],
                                                               source_project_id=project["id"]))
            targets.append(target)
        self.assertEqual(records[0]["id"],records[1]["id"])
        self.assertTrue(targets[0].samefile(targets[1]))
        self.assertCountEqual([row["module"] for row in self.library.catalog()["items"][0]["projects"]],
                              ["hypit","music"])

    def test_settings_tests_unassigned_and_trusted_work_results_scoped(self):
        project = self.store.create("novel","小说")
        for i,context in enumerate([{},{"module_id":"novel","project_id":project["id"]}]):
            file = self.storage.root/f"run{i}.txt"
            file.write_text(str(i))
            item = self.storage.store_result_file(file)
            run = self.storage.prepare_run("novel-settings","node",f"op{i}",{},{},{"trusted_context":context})
            self.storage.append_run_results(run["run_id"],[item["id"]])
        items = {i["name"]:i["projects"] for i in self.library.catalog()["items"]}
        self.assertEqual(items["run0.txt"],[])
        self.assertEqual(items["run1.txt"],[{"module":"novel","project_id":project["id"],"name":"小说","roles":["generated"]}])

    @unittest.skipUnless(motion_entry() and shutil.which("node"), "需要安装动画技能与 Node.js")
    def test_native_editor_uses_imported_shared_result_and_stops_on_archive(self):
        output = self.storage.results_dir / "片头口播.txt"
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text("这是片头",encoding="utf-8")
        item = self.storage.register_managed_result(output)
        args = {"result_id":item["id"]}
        imported = self.client.post(self.api+"/inputs",json=args)
        imported.raise_for_status()
        self.assertEqual(self.client.post(self.api+"/inputs",json=args).json(),imported.json())
        project = self.store.motion_dir / self.pid
        self.assertEqual((project/imported.json()["file"]).read_text(),"这是片头")
        studio = "http://127.0.0.1:3300"
        status = self.client.post(studio+self.api+"/editor")
        end = time.monotonic()+10
        while status.json().get("state")=="starting" and time.monotonic()<end:
            time.sleep(.05)
            status = self.client.get(self.api+"/editor")
        status.raise_for_status()
        url=status.json()["url"]
        self.assertEqual(self.client.post(self.api+"/editor").json()["url"],url)
        with urlopen(url, timeout=5) as page:
            self.assertEqual(page.status,200)
            self.assertIn(studio, page.headers["Content-Security-Policy"])
        native = HTTPConnection(urlsplit(url).netloc, timeout=5)
        try:
            native.request("GET", "/progress", headers={"Sec-Fetch-Dest":"document"})
            redirect = native.getresponse()
            self.assertEqual(redirect.status, 302)
            self.assertEqual(redirect.headers["Location"], studio+self.project["url"])
            redirect.read()
            native.request("HEAD", "/favicon.ico")
            icon = native.getresponse()
            self.assertEqual(icon.headers["Location"], studio+"/static/images/logo.png")
            icon.read()
        finally:
            native.close()
        with urlopen(url.replace("/progress","/__workbench/model"),timeout=10) as response:
            model = json.load(response)
        self.assertIn("片头口播",json.dumps(model,ensure_ascii=False))
        process = self.manager.editors[self.pid].process
        self.store.delete(self.pid,"motion",1)
        self.assertIsNotNone(process.poll())
        self.assertTrue(output.is_file())
