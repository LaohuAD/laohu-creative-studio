"""以真实项目、模型端口、流程和共享存储回归，供应商只接收模拟请求。"""
import asyncio
import copy
import io
import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

import main
from studio_hypit_flow import HypitFlowRunner
from studio_live2d import AvatarUpdate, Live2DStore, create_live2d_router
from studio_live2d_generation import (
    CANVAS_ID, StudioLive2DGenerationBridge, _clean_layer, create_studio_live2d_generation_router,
)
from studio_projects import StudioProjectStore
from project_storage import ProjectStorage
from tests.provider_fixture import ConfiguredProvidersMixin
from tests.test_studio_articles import FakeCanvasAdapter, TEST_TMP_ROOT


MODEL = "laohu-image-nb-3"


class AvatarGenerationTests(ConfiguredProvidersMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT)
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.storage = ProjectStorage(root)
        self.storage.ensure_layout()
        self.store = Live2DStore(StudioProjectStore(root, FakeCanvasAdapter()), self.storage)
        self.pid = self.store.projects.create("live2d", "测试角色")["id"]
        self.base = f"/api/studio/live2d/{self.pid}/generations"
        self.canvas = {
            "id": CANVAS_ID, "kind": "smart", "revision": 7,
            "nodes": [{"id": "image", "type": "smart-image-generator",
                       "runSettings": {"provider_id": "ai-money", "model": MODEL}},
                      {"id": "output", "type": "smart-hypit-output", "hypitSlot": "image"}],
            "connections": [{"from": "image", "to": "output", "kind": "input"}],
        }
        self.calls = []
        self.quote_requests = []

        async def quote(request):
            self.quote_requests.append(request)
            return {"estimate_available": True, "amount": 0.1, "currency": "CNY"}

        async def execute(canvas, node, request, request_id, resolved, on_submitted):
            self.calls.append(request)
            on_submitted({"provider_task_id": "local-test"})
            result = root / f"test-{len(self.calls)}.png"
            picture = Image.new("RGB", (120, 160), (255, 0, 255))
            ImageDraw.Draw(picture).rectangle((20, 40, 39, 49), (30, 55, 66))
            picture.save(result)
            return self.storage.store_result_file(result)

        async def collect(result, request, task):
            return [{"kind": "image", "resultId": result["id"], "url": result["url"]}]

        def load_canvas(canvas_id):
            self.assertEqual(canvas_id, CANVAS_ID)
            return copy.deepcopy(self.canvas)

        runner = HypitFlowRunner(
            load_canvas=load_canvas, storage=self.storage,
            prepare_node_request=main.studio_hypit_prepare_node_request,
            preflight_node=main.studio_hypit_preflight_node, execute_node=execute, collect_results=collect,
            notify=lambda *_: None, lock=threading.RLock(), now_ms=lambda: int(time.time() * 1000),
            canvas_id=CANVAS_ID, module_id="live2d",
        )
        self.bridge = StudioLive2DGenerationBridge(
            store=self.store, storage=self.storage, runner=runner, load_canvas=load_canvas, quote_node=quote,
        )
        runner.publish_node_result = self.bridge.publish_node_result
        self.enterContext(patch.object(main, "PROJECT_STORAGE", self.storage))
        app = FastAPI()
        app.include_router(create_studio_live2d_generation_router(bridge=self.bridge))
        app.include_router(create_live2d_router(self.store))
        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.payload = {"purpose": "portrait", "output_node_id": "output", "expected_revision": 1,
                        "settings_revision": 7, "client_operation_id": "example-1", "prompt": "蓝色衬衫的讲解员",
                        "parameters": {"resolution": "2K", "aspect_ratio": "3:4"}}

    def submit(self, payload):
        response = self.client.post(self.base, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        url = self.base + "/" + response.json()["run_id"]
        for _ in range(100):
            task = self.client.get(url).json()
            if task["status"] not in ("running", "queued"):
                self.assertEqual(task["status"], "succeeded", task)
                return task
            time.sleep(0.01)
        self.fail("测试任务未结束")

    def test_portrait_part_association_receipt_and_project_isolation(self):
        self.assertEqual(self.client.get(self.base + "/outputs").json()["model"], MODEL)
        quote = self.client.post(self.base + "/estimate", json=self.payload)
        self.assertEqual(quote.status_code, 200, quote.text)
        self.assertTrue(quote.json()["estimate_available"])
        self.assertEqual(self.storage.list_runs(), [])
        portrait = self.submit(self.payload)
        self.assertIn("association", portrait, portrait)
        self.assertEqual(self.calls[0]["inputs"]["reference"], [])
        self.assertEqual(self.calls[0]["prompt"], self.quote_requests[0]["prompt"])
        source = portrait["association"]["media"]
        part = {**self.payload, "purpose": "part", "part_id": "eye_r_iris", "prompt": "",
                "client_operation_id": "example-2", "expected_revision": 2}
        task = self.submit(part)
        self.assertEqual(self.calls[1]["inputs"]["reference"], [source["url"]])
        self.assertIn("画面左侧", self.calls[1]["prompt"])
        self.assertEqual(task["association"]["revision"], 3)
        self.assertTrue(self.store.get(self.pid)["live2d"]["assembling"])
        saved = self.store.get(self.pid)["live2d"]["layers"][0]
        self.assertEqual(saved["id"], "eye_r_iris")
        self.assertEqual(saved["role"], "eye_r_iris")
        self.assertEqual(saved["opacity"], 1)
        self.assertEqual(saved["bounds"], {"x": 16, "y": 36, "w": 28, "h": 18})
        with Image.open(self.storage.material_path(saved["media_id"])) as crop:
            self.assertEqual(crop.size, (28, 18))
            self.assertEqual(crop.getpixel((0, 0))[3], 0)
            self.assertEqual(crop.getpixel((5, 5)), (30, 55, 66, 255))
        self.assertEqual(self.submit(part)["run_id"], task["run_id"])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.client.post(self.base, json={**part, "part_id": "brow_r"}).status_code, 409)
        self.assertEqual(len(self.client.get(self.base).json()["generations"]), 2)
        other = self.store.projects.create("live2d", "另一个角色")["id"]
        other_url = self.base.replace(self.pid, other) + "/" + task["run_id"]
        self.assertEqual(self.client.get(other_url).status_code, 404)
        self.assertEqual(self.client.post(other_url + "/cancel").status_code, 404)
        self.assertFalse(self.canvas["nodes"][0].get("manualInputRefs"))

    def test_decompose_uses_saved_source_and_preserves_order_without_changing_rig(self):
        portrait = self.submit(self.payload)["association"]["media"]
        baseline = self.store.get(self.pid)["live2d"]
        payload = {**self.payload, "purpose": "decompose", "expected_revision": 2, "prompt": "",
                   "parameters": {"num_layers": 3, "layers": ["背景", "人物", "发饰"]},
                   "client_operation_id": "split"}
        self.assertEqual(self.client.post(self.base, json=payload).status_code, 422)
        media = []
        for index in range(3):
            path = self.store.projects.root / f"layer-{index}.png"
            Image.new("RGBA", (120, 160), (index, 42, 55, 255)).save(path)
            result = self.storage.store_result_file(path)
            media.append({"kind": "image", "resultId": result["id"], "url": result["url"]})

        async def collect(*args):
            return media

        self.bridge.runner.collect_results = collect
        for suffix in ("", "-lowprice"):
            self.canvas["nodes"][0]["runSettings"]["model"] = MODEL + "-layer-decomposition" + suffix
            self.assertEqual(self.client.get(self.base + "/outputs").json()["purposes"], ["decompose"])
            body = {**payload, "client_operation_id": "split" + suffix}
            for invalid in ({"purpose": "part", "part_id": "nose"}, {"purpose": "portrait", "prompt": "画人像"},
                            {"part_id": "nose"}, {"parameters": {**payload["parameters"], "num_layers": 4}}):
                self.assertGreaterEqual(self.client.post(self.base + "/estimate", json={**body, **invalid}).status_code, 400)
            quote = self.client.post(self.base + "/estimate", json=body)
            self.assertEqual(quote.status_code, 200, quote.text)
            task = self.submit(body)
            self.assertEqual(self.calls[-1]["inputs"]["reference"], [portrait["url"]])
            self.assertFalse(self.calls[-1]["prompt"])
            receipt = task["association"]
            self.assertFalse(receipt["applied"])
            self.assertEqual([r["media_id"] for r in receipt["layers"]], [r["resultId"] for r in media])
            self.assertEqual([r["background"] for r in receipt["layers"]], [True, False, False])
            self.assertEqual(self.submit(body)["association"], receipt)
            self.assertEqual(self.store.get(self.pid)["live2d"], baseline)
        self.assertEqual(len(self.calls), 3)

    def test_decomposition_collects_every_layer_from_one_async_task(self):
        model = MODEL + "-layer-decomposition-lowprice"
        urls = [f"https://example.org/{i}.png" for i in range(3)]
        reference = "https://example.org/avatar.png"
        calls, saved = [], []

        def respond(request):
            calls.append((request.method, request.url.path))
            if request.method == "POST":
                body = json.loads(request.content)
                self.assertEqual(body["images"], [reference])
                self.assertNotIn("n", body)
                self.assertEqual(body["metadata"]["layers"], ["背景", "人物", "发饰"])
                self.assertEqual(body["metadata"]["num_layers"], 3)
                return httpx.Response(200, json={"data": {"id": "task-layers", "status": "QUEUED"}})
            return httpx.Response(200, json={"data": {"id": "task-layers", "status": "SUCCESS", "data": {
                "content": {"image_url": urls[0], "image_urls": urls}}}})

        async def save_image(item, prefix):
            saved.append(item["value"])
            return f"/api/results/layer-{len(saved)}"

        real_client = httpx.AsyncClient
        with (patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: real_client(
                  transport=httpx.MockTransport(respond), **kw)),
              patch.object(main, "api_headers", return_value={}),
              patch.object(main, "save_ai_image_to_output", side_effect=save_image),
              patch.object(main, "save_to_history"), patch.object(main, "GLOBAL_LOOP", None),
              patch.object(self.storage, "update_result_metadata")):
            result = asyncio.run(main.build_online_image_result(main.OnlineImageRequest(
                provider_id="ai-money", model=model, reference_images=[main.AIReference(url=reference)],
                parameters={"num_layers": 3, "layers": "背景\n人物\n发饰", "resolution": "2K"})))
        self.assertEqual(calls, [("POST", "/v1/image/generations"), ("GET", "/v1/image/generations/task-layers")])
        self.assertEqual(saved, urls)
        self.assertEqual(len(result["images"]), 3)

    def test_decomposition_transport(self):
        from laohu_protocols import documented_image_body, nano_layer_urls
        model = MODEL + "-layer-decomposition"
        ref = ["https://example.org/avatar.png"]
        fields = {"num_layers": 3, "layers": "背景\n人物\n发饰", "resolution": "2K", "aspect_ratio": "auto"}
        for name in (model, model + "-lowprice"):
            body = main.ai_money_image_request_body("", name, ref, capability_parameters={"metadata": fields})
            self.assertEqual(body, {"model": name, "images": ref,
                                    "metadata": {**fields, "layers": ["背景", "人物", "发饰"]}})
            for refs, values in (([], fields), (ref * 2, fields), (ref, {**fields, "num_layers": 5}),
                                 (ref, {"num_layers": 7}), (ref, {"layers": "背景\n人物"})):
                with self.assertRaises(ValueError):
                    documented_image_body(name, "", refs, {"metadata": values})
        self.assertEqual(documented_image_body(model, "", ref, {"seed": 42})["seed"], 42)
        with self.assertRaises(ValueError):
            documented_image_body(model + "-lowprice", "", ref, {"seed": 42})
        urls = [f"https://example.org/{i}.png" for i in range(3)]
        self.assertEqual(nano_layer_urls({"content": {"image_url": urls[0], "image_urls": urls}}), urls)
        self.assertEqual(nano_layer_urls({"data": {"content": {"layers": [
            {"zindex": i, "url": urls[i]} for i in (2, 0, 1)]}}}), urls)
        self.assertFalse(nano_layer_urls({"content": {"image_url": urls[0]}}))
        with self.assertRaises(HTTPException):
            main.ai_money_extract_image({"content": {"image_url": urls[0]}}, model)
        with patch.object(main, "generate_ai_image") as generate:
            with self.assertRaises(HTTPException):
                asyncio.run(main.build_online_image_result(main.OnlineImageRequest(
                    provider_id="ai-money", model=model, n=3, reference_images=[main.AIReference(url=ref[0])])))
            generate.assert_not_called()

    def test_companion_rig_is_separate_validated_and_revision_guarded(self):
        image = io.BytesIO()
        Image.new("RGBA", (16, 32), "navy").save(image, "PNG")
        mid = self.storage.store_material_bytes(image.getvalue(), "avatar.png")["id"]
        url = self.base.removesuffix("/generations")
        layers = [{"id": role, "role": role, "media_id": mid,
                   "bounds": {"x": 0, "y": 0, "w": 16, "h": 32}} for role in ("body", "head_base")]
        rig = {"width": 16, "height": 32, "layers": layers}
        payload = {"expected_revision": 1, "pet": {"poster_id": mid, "rig": rig}}
        response = self.client.put(url, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        saved = self.client.get(url).json()["live2d"]
        self.assertEqual(saved["layers"], [])
        self.assertEqual(saved["pet"]["rig"]["layers"][1]["url"], self.storage.material_url(mid))
        self.assertEqual(self.client.put(url, json=payload).status_code, 409)
        for invalid in ([layers[0], layers[0]], [layers[0], {**layers[1], "clipBy": "unknown"}], layers[:1]):
            patch = {"expected_revision": 2, "pet": {"rig": {**rig, "layers": invalid}}}
            self.assertEqual(self.client.put(url, json=patch).status_code, 422)
        for change in ({"model_id": mid}, {"poster_id": None}):
            self.assertEqual(self.client.put(url, json={"expected_revision": 2, "pet": change}).status_code, 422)
        updated = self.client.put(url, json={"expected_revision": 2, "pet": {"headScale": 1.1}})
        self.assertEqual(updated.json()["live2d"]["pet"]["rig"], saved["pet"]["rig"])
        cleared = self.client.put(url, json={"expected_revision": 3, "pet": {"rig": None}})
        self.assertNotIn("rig", cleared.json()["live2d"]["pet"])
        self.assertEqual(cleared.json()["live2d"]["pet"]["poster_id"], mid)

    def test_layer_adjustments_survive_project_round_trip(self):
        image = io.BytesIO()
        Image.new("RGBA", (32, 32), "red").save(image, "PNG")
        source = self.storage.store_material_bytes(image.getvalue(), "avatar.png")
        url = self.base.removesuffix("/generations")
        layer = {"id": "front_hair", "media_id": source["id"], "role": "front_hair",
                 "outline": [[0, 0], [1, 0], [0.5, 1]],
                 "bounds": {"x": 0, "y": 0, "w": 32, "h": 32}, "clipBy": "", "invertMask": True,
                 "dynamicZ": {"param": "angleX", "direction": "gt", "threshold": 12, "zOffset": 3},
                 "offsetX": 4, "offsetY": -3, "scale": 1.08, "opacity": 0.75,
                 "keyformOffsets": {"left": {"offsetX": -8, "scale": 0.95}, "up": {"offsetY": 2}}}
        payload = {"expected_revision": 1, "source_id": source["id"], "layers": [layer]}
        response = self.client.put(url, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        saved = self.client.get(url).json()["live2d"]["layers"][0]
        self.assertEqual({k: saved[k] for k in layer}, layer)
        self.assertEqual(self.client.put(url, json=payload).status_code, 409)
        for outline in ([[0, 0], [1, 1]], [[0, 0], [1.1, 0], [0, 1]]):
            invalid = {**payload, "expected_revision": 2, "layers": [{**layer, "outline": outline}]}
            self.assertEqual(self.client.put(url, json=invalid).status_code, 422)
        layer["keyformOffsets"]["left"]["scale"] = 2
        self.assertEqual(self.client.put(url, json={**payload, "expected_revision": 2}).status_code, 422)
        self.assertEqual(self.calls, [])

    def test_agent_attaches_and_removes_narration_without_generation(self):
        url = self.base.removesuffix("/generations")
        sound = self.storage.store_material_bytes(b"RIFF" + bytes(64), "voice.wav")
        note = self.storage.store_material_bytes(b"text", "note.txt")
        invalid = self.client.put(url, json={"expected_revision": 1, "audio_id": note["id"]})
        self.assertEqual(invalid.status_code, 422)
        saved = self.client.put(url, json={"expected_revision": 1, "audio_id": sound["id"]})
        self.assertEqual(saved.json()["live2d"]["audio_url"], sound["url"])
        stale = self.client.put(url, json={"expected_revision": 1, "audio_id": None})
        self.assertEqual(stale.status_code, 409)
        removed = self.client.put(url, json={"expected_revision": 2, "audio_id": None})
        self.assertNotIn("audio_url", removed.json()["live2d"])
        self.assertTrue(self.storage.material_path(sound["id"]))
        self.assertFalse(self.calls)

    def test_only_last_active_controller_drives_overlays_and_live_readout(self):
        path = self.base.removesuffix("/generations")
        headers = {"origin": "http://testserver"}
        with (self.client.websocket_connect(path + "/live?watch=true", headers=headers) as viewer,
              self.client.websocket_connect(path + "/live", headers=headers) as first,
              self.client.websocket_connect(path + "/live", headers=headers) as second):
            def frame(t, claim=False):
                return {"t": t, "values": {}, "claim": claim, "sample": {"angleX": t, "other": 1}}

            first.send_json(frame(10))
            self.assertEqual(viewer.receive_json()["t"], 10)
            second.send_json(frame(1))
            second.send_json(frame(2, claim=True))
            self.assertEqual(viewer.receive_json()["t"], 2)
            first.send_json(frame(11))
            first.send_json(frame(12, claim=True))
            self.assertEqual(viewer.receive_json()["t"], 12)
            self.assertEqual(self.client.get(path + "/performance").json()["live"], {"angleX": 12})
        self.assertIsNone(self.client.get(path + "/performance").json()["live"])
        self.assertFalse(self.calls)

    def test_pet_and_character_sheets_are_separate_from_presenter(self):
        path = self.base.removesuffix("/generations")
        kit = self.client.get(path + "/pet-kit").json()
        self.assertIn("move_to", kit["actions"])
        self.assertEqual(kit["revision"], 1)
        image = io.BytesIO()
        Image.new("RGBA", (16, 32), "navy").save(image, format="PNG")
        mid = self.storage.store_material_bytes(image.getvalue(), "avatar.png")["id"]
        ref = {"media_id": mid, "title": "设定", "credit": "测试", "source": "https://example.com/"}
        first = self.client.put(path, json={"expected_revision": 1, "source_id": mid, "pet": {"poster_id": mid},
                                            "references": {"presenter": ref, "pet": ref}})
        self.assertEqual(first.status_code, 200, first.text)
        rig = first.json()["live2d"]
        self.assertEqual(rig["pet"]["posterUrl"], rig["source_url"])
        self.assertEqual(self.client.put(path, json=kit["sample_patch"]).status_code, 409)
        for patch in [{"modelUrl": "http://example.com/"}, {"model_id": mid}, {"modelScale": 2},
                      {"hairColor": "#ffff"}, {"poster_id": "bad"}]:
            self.assertEqual(self.client.put(path, json={"expected_revision": 2, "pet": patch}).status_code, 422)
        updated = self.client.put(path, json={"expected_revision": 2, "pet": {"hairColor": "#fedcba"},
                                              "references": {"pet": None}}).json()["live2d"]
        self.assertEqual(updated["pet"]["poster_id"], mid)
        self.assertEqual(list(updated["references"]), ["presenter"])
        self.assertEqual(updated["source_id"], mid)
        self.assertNotIn("pet", self.client.put(path, json={"expected_revision": 3, "pet": None}).json()["live2d"])
        self.assertFalse(self.calls)

    def test_external_glb_dependencies_are_rejected(self):
        path = self.base.removesuffix("/generations")
        for url in ["https://example.com/texture.png", "file:///tmp/test.png", "../other.png"]:
            doc = json.dumps({"asset": {"version": "2.0"}, "meshes": [{}], "nodes": [{}],
                              "images": [{"uri": url}]}).encode()
            blob = b"glTF\x02\0\0\0" + (len(doc)+20).to_bytes(4, "little") + len(doc).to_bytes(4, "little") + b"JSON" + doc
            mid = self.storage.store_material_bytes(blob, "blocked.glb")["id"]
            r = self.client.put(path, json={"expected_revision": 1, "pet": {"model_id": mid}})
            self.assertEqual(r.status_code, 422)
        self.assertEqual(self.client.get(path).json()["revision"], 1)

    def test_agent_can_pin_and_release_specific_parameters(self):
        path = self.base.removesuffix("/generations")
        limits = self.client.get(path + "/performance").json()["limits"]
        self.assertEqual(limits["angleX"], [-30, 30])
        self.assertEqual(len(limits), 39)
        for invalid in ({"angleX": 31}, {"mouthOpenY": -1}, {"not_a_control": 1}):
            result = self.client.put(path, json={"expected_revision": 1, "settings": {"overrides": invalid}})
            self.assertEqual(result.status_code, 422)
        settings = {"overrides": {"angleX": -10, "elbowR": .4}, "headGain": .8, "glueEnabled": False}
        saved = self.client.put(path, json={"expected_revision": 1, "settings": settings})
        self.assertEqual(saved.json()["live2d"]["settings"], settings)
        released = self.client.put(path, json={"expected_revision": 2, "settings": {"overrides": {}}})
        self.assertEqual(released.json()["live2d"]["settings"], {**settings, "overrides": {}})
        self.assertFalse(self.calls)

    def test_preview_never_unlocks_or_closes_the_desktop_avatar(self):
        path = self.base.removesuffix("/generations") + "/desktop"
        with (self.client.websocket_connect(path) as pet,
              self.client.websocket_connect(path + "?window=preview") as preview):
            pet.send_json({"locked": True})
            preview.send_json({"locked": False})
            self.assertTrue(self.client.get(path + "?window=preview").json()["running"])
            result = self.client.post(path + "?window=preview&action=background&background=chroma")
            self.assertEqual(result.status_code, 200)
            self.assertEqual(preview.receive_text(), "background:chroma")
            self.assertTrue(self.client.get(path).json()["locked"])
            self.assertEqual(self.client.post(path + "?window=preview&action=lock").status_code, 422)

    def test_closed_pet_previews_its_saved_size_only_for_its_own_project(self):
        path = self.base.removesuffix("/generations") + "/desktop"
        size = self.store.projects.root / "runtime/live2d/sessions" / self.pid / "pet-width"
        self.assertEqual(self.client.get(path).json()["savedWidth"], 360)
        size.parent.mkdir(parents=True)
        size.write_text("423")
        self.assertEqual(self.client.get(path).json()["savedWidth"], 423)
        self.assertNotIn("savedWidth", self.client.get(path + "?window=preview").json())
        other = self.store.projects.create("live2d", "另一个角色")["id"]
        self.assertEqual(self.client.get(path.replace(self.pid, other)).json()["savedWidth"], 360)
        size.write_text("invalid")
        self.assertEqual(self.client.get(path).json()["savedWidth"], 360)

    def test_pet_resize_waits_for_native_dimensions_and_preserves_click_through(self):
        path = self.base.removesuffix("/generations") + "/desktop"
        for query in ("width=90", "width=1500", "window=preview&width=360", "window=pip&width=360", ""):
            self.assertEqual(self.client.post(path + "?action=resize&" + query).status_code, 422)
        with self.client.websocket_connect(path) as pet:
            original = {"locked": True, "shortcut": True, "width": 360, "height": 480, "maxWidth": 600}
            pet.send_json(original)
            self.assertEqual(self.client.get(path).json()["width"], 360)
            with ThreadPoolExecutor(max_workers=1) as executor:
                response = executor.submit(self.client.post, path + "?action=resize&width=700")
                self.assertEqual(pet.receive_text(), "resize:700:1")
                pet.send_json({**original, "resizeId": "0"})
                pet.send_json({**original, "width": 600, "height": 800, "resizeId": "1"})
                actual = response.result(timeout=5).json()
            self.assertEqual((actual["width"], actual["height"]), (600, 800))
            self.assertTrue(actual["locked"])
            pet.send_json({**original, "width": 240, "height": 320})
            self.assertEqual(self.client.get(path).json()["width"], 240)
        self.assertEqual(self.store.get(self.pid)["revision"], 1)

    def test_desktop_recovers_from_tray_click_through_and_reconnects(self):
        path = self.base.removesuffix("/generations") + "/desktop"
        self.assertFalse(self.client.get(path).json()["running"])
        for action in ("unlock", "close"):
            with self.client.websocket_connect(path) as desktop:
                # Native right-click and reconnect both report the actual window state.
                desktop.send_json({"locked": True, "shortcut": False})
                state = self.client.get(path).json()
                self.assertTrue(state["running"] and state["locked"])
                self.assertFalse(state["shortcut"])
                with ThreadPoolExecutor(max_workers=1) as executor:
                    response = executor.submit(self.client.post, path, params={"action": action})
                    self.assertEqual(desktop.receive_text(), action)
                    if action == "unlock":
                        desktop.send_json({"locked": False, "shortcut": False})
                    else:
                        desktop.close()
                    state = response.result(timeout=5).json()
                self.assertFalse(state["locked"])
                self.assertEqual(state["running"], action == "unlock")
            self.assertFalse(self.client.get(path).json()["running"])
        self.assertEqual(self.store.get(self.pid)["revision"], 1)
        self.assertFalse(self.calls)

    def test_existing_source_and_revision_protection(self):
        image = io.BytesIO()
        Image.new("RGB", (120, 160), "white").save(image, "PNG")
        source = self.storage.store_material_bytes(image.getvalue(), "portrait.png")
        self.store.put(self.pid, AvatarUpdate(expected_revision=1, source_id=source["id"]))
        part = {**self.payload, "purpose": "part", "part_id": "arm_l_wave", "expected_revision": 2,
                "parameters": {}}
        self.assertEqual(self.client.post(self.base, json=self.payload).status_code, 409)
        self.assertEqual(self.client.post(self.base, json={**part, "settings_revision": 6}).status_code, 409)
        self.assertEqual(self.client.post(self.base, json={**part, "source_url": "elsewhere"}).status_code, 422)
        self.assertFalse(self.calls)
        task = self.submit(part)
        self.assertEqual(self.calls[0]["inputs"]["reference"], [source["url"]])
        self.assertEqual(self.calls[0]["parameters"]["aspect_ratio"], "3:4")
        self.assertTrue(task.get("association"), task)

    def test_delayed_portrait_does_not_replace_a_new_source(self):
        image = io.BytesIO()
        Image.new("RGB", (120, 160), "navy").save(image, "PNG")
        manual = self.storage.store_material_bytes(image.getvalue(), "new.png")
        original = self.bridge.runner.collect_results

        async def collect_after_manual_change(*args):
            self.store.put(self.pid, AvatarUpdate(expected_revision=1, source_id=manual["id"]))
            return await original(*args)

        self.bridge.runner.collect_results = collect_after_manual_change
        task = self.submit(self.payload)
        self.assertEqual(task["association_error"]["status"], 409)
        self.assertTrue(task["result_ids"])
        self.assertEqual(self.store.get(self.pid)["live2d"]["source_id"], manual["id"])
        self.assertEqual(self.submit(self.payload)["run_id"], task["run_id"])
        self.assertEqual(len(self.calls), 1)

    def test_settings_round_trip_and_missing_task_receipt(self):
        directory = self.storage.data_dir / "canvases"
        directory.mkdir(exist_ok=True)
        with patch.object(main, "CANVAS_DIR", str(directory)):
            service = main.LIVE2D_SETTINGS_CANVAS_SERVICE
            current = service.ensure_canvas()
            change = service.prepare_update_candidate(current, {
                "base_revision": current["revision"], "nodes": self.canvas["nodes"],
                "connections": self.canvas["connections"],
            })
            service.save_agent_canvas(change)
            self.canvas = main.load_canvas_any(CANVAS_ID)
            self.assertEqual(self.canvas["nodes"][0]["runSettings"]["model"], MODEL)
            self.assertEqual(self.canvas["connections"][0]["to"], "output")
        payload = {**self.payload, "settings_revision": self.canvas["revision"]}
        task = self.submit(payload)
        run_id = task["run_id"]
        result = self.storage.get_canvas_task(run_id)["result"]
        receipt = result.pop("live2d_association")
        result["live2d_prepared_media"] = receipt["media"]
        self.storage.update_canvas_task(run_id, result=result)
        self.assertEqual(self.submit(payload)["association"], receipt)
        self.assertEqual(self.store.get(self.pid)["revision"], 2)
        self.assertEqual(len(self.calls), 1)

    def test_transparency_and_mismatched_aspect(self):
        for bg in ("white", (0, 0, 0, 0)):
            layer = Image.new("RGBA", (60, 80), bg)
            ImageDraw.Draw(layer).rectangle((10, 15, 20, 30), "black")
            content, bounds = _clean_layer(layer, (120, 160))
            with Image.open(io.BytesIO(content)) as image:
                self.assertEqual(image.getchannel("A").getextrema(), (0, 255))
                self.assertEqual(image.size, (bounds["w"], bounds["h"]))
        for image in (Image.new("RGBA", (120, 160)), Image.new("RGBA", (120, 120), "black")):
            with self.assertRaises(HTTPException):
                _clean_layer(image, (120, 160))

    def test_nano_banana3_model_management_and_image_transport(self):
        options = main._build_model_management_catalog(main.load_api_providers())["options"]
        for model in (MODEL, MODEL + "-lowprice"):
            option = next(o for o in options if o["catalog_model_id"] == model)
            self.assertEqual(option["canonical_family_label"]["en"], "Nano Banana")
            self.assertTrue(option["selectable"])
            self.assertIn("3", option["display_label"]["en"])
            self.assertEqual(option["operation"], "text_or_reference_to_image")
        calls = []

        def respond(request):
            calls.append((request.url.path, json.loads(request.content)))
            return httpx.Response(200, json={"data": {"result_url": "https://example.org/avatar.png"}})

        real_client = httpx.AsyncClient
        reference = "https://example.org/uploaded.png"
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: real_client(transport=httpx.MockTransport(respond), **kw)), \
                patch.object(main, "api_headers", return_value={}), \
                patch.object(main, "ai_money_upload_reference", return_value=reference) as upload:
            asyncio.run(main.generate_ai_money_image(
                "extract eye", "", "", MODEL, [{"url": "/api/materials/mat_a"}], {"id": "ai-money"},
                capability_parameters={"resolution": "2K", "aspect_ratio": "3:4"},
            ))
            self.assertEqual(upload.await_args.args[2], "/api/materials/mat_a")
        self.assertEqual(calls, [("/v1/image/generations", {"model": MODEL, "images": [reference],
                               "prompt": "extract eye", "resolution": "2K", "aspect_ratio": "3:4"})])
