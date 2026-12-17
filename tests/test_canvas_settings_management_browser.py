"""画布模型管理入口的隔离 Chromium 回归。"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
TASK_CACHE = ROOT / ".cache" / "tmp" / "conflict-dialog-clarity-20261117"


def browser_binary():
    candidates = (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    )
    return next((path for path in candidates if path and Path(path).is_file()), None)


CHROME = browser_binary()
NODE = shutil.which("node")


@unittest.skipUnless(CHROME and NODE, "需要本机 Chrome/Chromium 和 Node.js 执行隔离浏览器回归")
class CanvasSettingsManagementBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        contract_source = (ROOT / "static" / "js" / "smart-node-contract.js").read_text(encoding="utf-8")
        schema_match = re.search(r"\bconst\s+SCHEMA_VERSION\s*=\s*(\d+)\s*;", contract_source)
        if not schema_match:
            raise AssertionError("无法从 SmartNodeContract 读取当前画布 schema 版本")
        cls.canvas_schema_version = int(schema_match.group(1))
        cls.reset_state()

        def track_api_request(method):
            def wrapped(self):
                path = urlsplit(self.path).path
                if not path.startswith("/api/"):
                    return method(self)
                self.server.begin_api_request(path)
                try:
                    return method(self)
                finally:
                    self.server.finish_api_request(path)
            return wrapped

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=str(ROOT), **kwargs)

            def log_message(self, *_args):
                pass

            def _json(self, status, payload):
                body = json.dumps(payload).encode("utf-8")
                state = type(self).owner.state
                path = urlsplit(self.path).path
                tag = None
                if "catalog_reads" in state and path in ("/api/model-capabilities", "/api/studio/canvas/model-management-catalog"):
                    tag = '"' + hashlib.sha256(body).hexdigest() + '"'
                    if self.headers.get("If-None-Match") == tag:
                        status, body = 304, b""
                    state["catalog_reads"].append((path, status))
                self.send_response(status)
                if tag:
                    self.send_header("ETag", tag)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except BrokenPipeError:
                    pass

            def _body(self):
                return json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")

            @track_api_request
            def do_GET(self):
                path = urlsplit(self.path).path
                owner = type(self).owner
                if path == "/__fixture_barrier":
                    self._json(200, {"ok": True})
                    return
                if path.startswith("/api/"):
                    owner.state["api_requests"].append(path)
                    gate = owner.state["delayed_api"].get(path)
                    if gate is not None:
                        owner.state["delayed_api_started"].set()
                        owner.state["delayed_api_started_paths"].append(path)
                        gate.wait(15)
                if path == "/api/laohu/model-prices" and "pricing" in owner.state:
                    self._json(200, owner.state["pricing"])
                    return
                if path == "/api/model-pricing" and "pricing" in owner.state:
                    self._json(200, {"image_reference_prices": {"rows": [{"id": "example-only"}]}})
                    return
                if path == "/api/static-revision":
                    self._json(200, {"revision": owner.state.get("interface_revision", "initial")})
                    return
                if path == "/api/studio/canvas/settings-canvas":
                    type(self).owner.state["bootstrap_gets"] += 1
                    self._json(200, {
                        "id": "canvas-settings", "canvas": type(self).owner.state["canvas"],
                        "url": "/static/smart-canvas.html?id=canvas-settings&mode=canvas-settings",
                    })
                    return
                if path == "/api/canvases/canvas-settings":
                    type(self).owner.state["canvas_gets"] += 1
                    self._json(200, {"canvas": type(self).owner.state["canvas"]})
                    type(self).owner.state["canvas_get_responses"] += 1
                    return
                if path == "/api/canvases/canvas-settings/meta":
                    canvas = type(self).owner.state["canvas"]
                    self._json(200, {"id": canvas["id"], "revision": canvas["revision"], "updated_at": canvas["updated_at"]})
                    return
                if path == "/api/studio/canvas/model-management-catalog":
                    type(self).owner.state["catalog_gets"] += 1
                    self._json(200, type(self).owner.catalog_payload())
                    return
                if path.startswith("/api/studio/model-options"):
                    self._json(200, type(self).owner.enabled_options_payload())
                    return
                if path == "/api/smart-canvas/personalization":
                    self._json(200, type(self).owner.state["personalization"])
                    type(self).owner.state["personalization_get_responses"] += 1
                    type(self).owner.state["api_responses"].append(path)
                    return
                if path == "/api/providers":
                    self._json(200, {"providers": type(self).owner.state["providers"]})
                    type(self).owner.state["api_responses"].append(path)
                    return
                if path == "/api/config":
                    self._json(200, {"api_providers": type(self).owner.state["providers"], "comfy_instances": []})
                    type(self).owner.state["api_responses"].append(path)
                    return
                if path == "/api/results":
                    self._json(200, {"items": [{"id": "result-fixture", "kind": "text",
                                                "name": "已保存的结果", "url": "/api/results/result-fixture"}]})
                    return
                if path == "/api/model-capabilities":
                    self._json(200, type(self).owner.capability_payload())
                    type(self).owner.state["api_responses"].append(path)
                    return
                if path == "/api/app-info":
                    self._json(200, {"version": "fixture"})
                    return
                if path.startswith("/api/"):
                    type(self).owner.state["api_reads"].append(path)
                    self._json(200, {})
                    return
                super().do_GET()

            @track_api_request
            def do_PATCH(self):
                path = urlsplit(self.path).path
                body = self._body()
                type(self).owner.state["writes"].append(("PATCH", path, body))
                if path != "/api/studio/canvas/model-enablement":
                    self._json(403, {"detail": "isolated browser fixture blocks this PATCH"})
                    return
                if set(body) != {"option_id", "enabled", "catalog_revision"}:
                    self._json(400, {"detail": "expected exact-option patch"})
                    return
                option = next((item for item in type(self).owner.state["options"]
                               if item["option_id"] == body["option_id"]), None)
                if option is None or body["catalog_revision"] != type(self).owner.state["catalog_revision"]:
                    self._json(409, {"detail": "fixture option or revision mismatch"})
                    return
                option["enabled"] = body["enabled"]
                provider = next((item for item in type(self).owner.state["providers"]
                                 if item["id"] == option["connection_id"]), None)
                if provider is not None:
                    model_id = option["catalog_model_id"]
                    if body["enabled"] and model_id not in provider["image_models"]:
                        provider["image_models"].append(model_id)
                    elif not body["enabled"] and not any(
                        sibling["enabled"] and sibling["catalog_model_id"] == model_id
                        and sibling["connection_id"] == option["connection_id"]
                        and sibling["region_id"] == option["region_id"]
                        for sibling in type(self).owner.state["options"]
                    ):
                        provider["image_models"] = [value for value in provider["image_models"] if value != model_id]
                type(self).owner.state["catalog_revision"] = "fixture-catalog-next"
                self._json(200, {"option_id": option["option_id"], "enabled": option["enabled"],
                                 "catalog_revision": type(self).owner.state["catalog_revision"]})

            @track_api_request
            def do_PUT(self):
                path = urlsplit(self.path).path
                body = self._body()
                type(self).owner.state["writes"].append(("PUT", path, body))
                if path == "/api/smart-canvas/personalization":
                    type(self).owner.state["personalization"] = body
                    self._json(200, body)
                    return
                if path == "/api/canvases/canvas-settings":
                    canvas = type(self).owner.state["canvas"]
                    if type(self).owner.state.get("concurrent_moves", 0):
                        type(self).owner.state["concurrent_moves"] -= 1
                        canvas["revision"] += 1
                        canvas["updated_at"] += 1
                        canvas["nodes"][1]["x"] += 10
                    if body.get("base_revision") != canvas["revision"]:
                        self._json(409, {"detail": {"canvas": canvas}})
                        return
                    graph = {key: value for key, value in body.items()
                             if key not in {"base_revision", "base_updated_at", "client_id", "migration_version"}}
                    migration_version = int(body.get("migration_version") or 0)
                    if migration_version:
                        graph["node_schema_version"] = max(
                            int(canvas.get("node_schema_version") or 0), migration_version,
                        )
                    type(self).owner.state["canvas"] = {
                        **canvas, **graph, "revision": canvas["revision"] + 1,
                        "updated_at": canvas["updated_at"] + 1,
                    }
                    self._json(200, {"canvas": type(self).owner.state["canvas"]})
                    return
                self._json(403, {"detail": "isolated fixture blocks provider/config writes"})

            @track_api_request
            def do_POST(self):
                path = urlsplit(self.path).path
                body = self._body()
                type(self).owner.state["writes"].append(("POST", path, body))
                if path == "/api/studio/canvas/settings-canvas/reset":
                    canvas = type(self).owner.state["canvas"]
                    if body.get("base_revision") != canvas["revision"]:
                        self._json(409, {"detail": {"canvas": canvas}})
                        return
                    type(self).owner.state["canvas"] = {
                        **canvas, "nodes": [], "connections": [], "logs": [], "settings": {},
                        "viewport": {"x": 0, "y": 0, "scale": 1},
                        "revision": canvas["revision"] + 1, "updated_at": canvas["updated_at"] + 1,
                    }
                    self._json(200, {"id": "canvas-settings", "canvas": type(self).owner.state["canvas"], "reset": True})
                    return
                if path == "/api/smart-canvas/personalization/reset":
                    preferences = type(self).owner.state["personalization"]
                    if body.get("scope") != "node" or not body.get("option_id") or not body.get("node_type"):
                        self._json(400, {"detail": "expected exact node reset"})
                        return
                    option_id = body["option_id"]
                    option = next((item for item in type(self).owner.state["options"]
                                   if item["option_id"] == option_id and item["node_type"] == body["node_type"]), None)
                    if option is None:
                        self._json(409, {"detail": "unknown exact option"})
                        return
                    preferences["parameterPresentation"].pop(option_id, None)
                    provider_id = option["connection_id"]
                    family_id = option["canonical_family_id"]
                    node_type = option["node_type"]
                    layout_key = "::".join((node_type, provider_id, family_id, option["catalog_model_id"]))
                    for key in list(preferences["parameterOptionOrder"]):
                        if key.startswith(f"parameter-options::{layout_key}::"):
                            preferences["parameterOptionOrder"].pop(key, None)
                    preferences["executionLayouts"].pop(layout_key, None)
                    for key in list(preferences["modelOrder"]):
                        if key in {f"families::{node_type}", f"platforms::{node_type}"} or key.startswith(f"families::{node_type}::"):
                            preferences["modelOrder"].pop(key, None)
                    preferences["reset_epoch"] += 1
                    self._json(200, {"ok": True, "personalization": preferences})
                    return
                if path == "/api/agent/canvases/canvas-settings/commands":
                    type(self).owner.state["agent_commands"].append(body)
                    self._json(200, {"id": "fixture-command", "status": "succeeded", "result": {}})
                    return
                self._json(403, {"detail": "isolated fixture blocks generation/provider submissions"})

        class BrowserFixtureServer(ThreadingHTTPServer):
            # A browser opens several independent same-origin requests during
            # startup. The stdlib default listen backlog is only five, which
            # can drop requests on Windows before a handler thread is created.
            request_queue_size = 64
            daemon_threads = True

            def __init__(self, *args, **kwargs):
                self._active_api_requests = 0
                self._active_api_paths = {}
                self._active_api_condition = threading.Condition()
                super().__init__(*args, **kwargs)

            def begin_api_request(self, path):
                with self._active_api_condition:
                    self._active_api_requests += 1
                    self._active_api_paths[path] = self._active_api_paths.get(path, 0) + 1

            def finish_api_request(self, path):
                with self._active_api_condition:
                    self._active_api_requests = max(0, self._active_api_requests - 1)
                    remaining = self._active_api_paths.get(path, 0) - 1
                    if remaining > 0:
                        self._active_api_paths[path] = remaining
                    else:
                        self._active_api_paths.pop(path, None)
                    self._active_api_condition.notify_all()

            def wait_for_api_idle(self, timeout):
                with self._active_api_condition:
                    return self._active_api_condition.wait_for(
                        lambda: self._active_api_requests == 0, timeout=timeout,
                    )

            def active_api_paths(self):
                with self._active_api_condition:
                    return dict(self._active_api_paths)

        Handler.owner = cls
        cls.server = BrowserFixtureServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            cls.debug_port = probe.getsockname()[1]
        cache = Path(os.environ.get("TMPDIR", str(TASK_CACHE))) / "browser-profile"
        cache.mkdir(parents=True, exist_ok=True)
        cls.profile = cache / f"canvas-settings-management-browser-{int(time.time())}"
        cls.profile.mkdir(parents=True, exist_ok=True)
        cls.chrome = subprocess.Popen([
            CHROME, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--window-size=1440,1000", "--force-device-scale-factor=1",
            f"--user-data-dir={cls.profile}", f"--remote-debugging-port={cls.debug_port}", "about:blank",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.target = cls._wait_target()
        if not cls.target:
            cls.tearDownClass()
            raise unittest.SkipTest("Chrome 未能暴露隔离调试目标")
        script = r"""const readline=require('readline');const ws=new WebSocket(process.argv[1]);const input=readline.createInterface({input:process.stdin});ws.onopen=()=>{console.log(JSON.stringify({ready:true}));input.on('line',line=>{const q=JSON.parse(line);ws.send(JSON.stringify({id:q.id,method:q.method,params:q.params||{}}));});};ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id!==undefined)console.log(JSON.stringify({id:m.id,result:m.result||{},error:m.error||null}));};"""
        cls.cdp_process = subprocess.Popen([NODE, "-e", script, cls.target["webSocketDebuggerUrl"]],
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.DEVNULL, text=True, bufsize=1)
        if not json.loads(cls.cdp_process.stdout.readline() or "{}").get("ready"):
            cls.tearDownClass()
            raise unittest.SkipTest("无法建立 CDP 会话")
        cls.request_id = 0
        cls.cdp("Page.enable")
        cls.cdp("Runtime.enable")

    @classmethod
    def reset_state(cls):
        cls.state = {
            "canvas": {
                "id": "canvas-settings", "title": "画布模型设置", "project": "__canvas_settings__",
                "revision": 1, "updated_at": 1791158400000, "node_schema_version": cls.canvas_schema_version,
                "nodes": [], "connections": [],
                "viewport": {"x": 0, "y": 0, "scale": 1}, "logs": [], "settings": {},
            },
            "providers": [{
                "id": "fixture-provider", "name": "Fixture API", "protocol": "openai",
                "enabled": True, "image_models": ["fixture-image-a"], "chat_models": [],
                "video_models": [], "audio_models": [], "disabled_model_options": [],
            }, {
                "id": "runninghub", "name": "RunningHub", "protocol": "runninghub",
                "enabled": True, "image_models": [], "chat_models": [], "video_models": [],
                "audio_models": [], "rh_regions": {
                    "global": {"enabled": True, "image_models": [], "chat_models": [], "video_models": [], "audio_models": [], "rh_apps": [], "rh_workflows": []},
                    "cn": {"enabled": False, "image_models": [], "chat_models": [], "video_models": [], "audio_models": [], "rh_apps": [], "rh_workflows": []},
                },
            }], "personalization": {
                "version": 1, "reset_epoch": 0, "executionLayouts": {}, "parameterOptionOrder": {}, "modelOrder": {},
                "parameterPresentation": {},
            },
            "options": [
                {"option_id": "fixture-option-enabled", "catalog_model_id": "fixture-image-a",
                 "node_type": "image_generation", "enabled": True, "readiness": "ready", "runnable": True,
                 "selectable": True, "validation_mode": "strict", "operation": "text_to_image",
                 "canonical_family_id": "fixture-image-family",
                 "canonical_family_label": {"zh": "测试图片模型", "en": "Fixture Image"},
                 "display_mode": "A 标准模式", "variant_id": "fixture-image-a-v1",
                 "connection_id": "fixture-provider", "capability_provider_id": "fixture-provider",
                 "platform_label": "Fixture API", "region_id": "", "inputs": {
                     "prompt": {"media_type": "text", "role": "prompt", "min": 1, "max": 1},
                 }, "output": {"media_type": "image", "min": 1, "max": 1}, "parameters": {
                     "quality": {"type": "enum", "options": ["standard", "high"], "default": "standard", "required": True},
                     "seed": {"type": "integer", "min": 0, "max": 99, "required": True},
                 }},
                {"option_id": "fixture-option-disabled", "catalog_model_id": "fixture-image-a",
                 "node_type": "image_generation", "enabled": False, "readiness": "ready", "runnable": True,
                 "selectable": True, "validation_mode": "strict", "operation": "text_or_reference_to_image",
                 "canonical_family_id": "fixture-image-family",
                 "canonical_family_label": {"zh": "测试图片模型", "en": "Fixture Image"},
                 "display_mode": "A 图生图", "variant_id": "fixture-image-a-i2i",
                 "connection_id": "fixture-provider", "capability_provider_id": "fixture-provider",
                 "platform_label": "Fixture API", "region_id": "", "inputs": {
                     "prompt": {"media_type": "text", "role": "prompt", "min": 1, "max": 1},
                     "reference": {"media_type": "image", "role": "reference", "min": 0, "max": 1},
                 }, "output": {"media_type": "image", "min": 1, "max": 1}, "parameters": {
                     "quality": {"type": "enum", "options": ["standard", "high"], "default": "high", "required": True},
                     "seed": {"type": "integer", "min": 0, "max": 99, "required": True},
                 }},
            ],
            "catalog_revision": "fixture-catalog-1", "bootstrap_gets": 0, "canvas_gets": 0, "canvas_get_responses": 0,
            "catalog_gets": 0, "personalization_get_responses": 0, "api_reads": [], "api_requests": [],
            "api_responses": [], "delayed_api": {},
            "delayed_api_started": threading.Event(), "delayed_api_started_paths": [],
            "writes": [], "agent_commands": [],
        }

    @classmethod
    def catalog_payload(cls):
        if "management_catalog" in cls.state:
            return cls.state["management_catalog"]
        return {"options": json.loads(json.dumps(cls.state["options"])),
                # 生产管理端点同时返回完整的严格能力投影；它与普通启用候选分开，
                # 让管理画布能选择未启用项，而普通候选接口仍只返回 A。
                "catalog": cls.capability_payload(),
                "catalog_revision": cls.state["catalog_revision"], "selection_contract_version": 1}

    @classmethod
    def capability_payload(cls):
        if "capability_catalog" in cls.state:
            return cls.state["capability_catalog"]
        profiles = []
        for option in cls.state["options"]:
            profiles.append({
                **option,
                "provider_id": option["connection_id"],
                "provider_name": "Fixture API",
                "model_id": option["catalog_model_id"],
                "family_id": option["canonical_family_id"],
                "family_name": option["canonical_family_label"]["zh"],
                "family_name_en": option["canonical_family_label"]["en"],
                "variant_name": option["display_mode"],
                "variant_name_en": option["display_mode"],
            })
        families_by_key = {}
        for profile in profiles:
            key = (profile["canonical_family_id"], profile["node_type"])
            family = families_by_key.setdefault(key, {
                "family_id": key[0],
                "display_name": profile["canonical_family_label"]["zh"],
                "display_name_en": profile["canonical_family_label"]["en"],
                "family_name": profile["canonical_family_label"]["zh"],
                "family_name_en": profile["canonical_family_label"]["en"],
                "canonical_family_label": profile["canonical_family_label"],
                "node_type": key[1],
                "variants": [],
            })
            family["variants"].append(profile)
        return {"schema_version": 1, "providers": [{
            "id": "fixture-provider", "name": "Fixture API", "protocol": "openai",
            "models": profiles, "families": list(families_by_key.values()),
        }]}

    @classmethod
    def enabled_options_payload(cls):
        return {"module_id": "canvas", "selection_policy": "multiple", "options": [
            option for option in json.loads(json.dumps(cls.state["options"])) if option["enabled"]
        ], "catalog_revision": cls.state["catalog_revision"]}

    @classmethod
    def tearDownClass(cls):
        process = getattr(cls, "cdp_process", None)
        if process:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        chrome = getattr(cls, "chrome", None)
        if chrome:
            chrome.terminate()
            try:
                chrome.wait(timeout=10)
            except subprocess.TimeoutExpired:
                chrome.kill()
        server = getattr(cls, "server", None)
        if server:
            server.shutdown()
            server.server_close()
        profile = getattr(cls, "profile", None)
        if profile:
            shutil.rmtree(profile, ignore_errors=True)

    @classmethod
    def _wait_target(cls):
        import urllib.request
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cls.debug_port}/json/list", timeout=2) as response:
                    for target in json.loads(response.read().decode("utf-8")):
                        if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                            return target
            except Exception:
                time.sleep(0.2)
        return None

    @classmethod
    def cdp(cls, method, params=None):
        cls.request_id += 1
        request_id = cls.request_id
        cls.cdp_process.stdin.write(json.dumps({"id": request_id, "method": method, "params": params or {}}) + "\n")
        cls.cdp_process.stdin.flush()
        response = json.loads(cls.cdp_process.stdout.readline() or "{}")
        if response.get("id") != request_id or response.get("error"):
            raise AssertionError(f"CDP 调用失败：{response.get('error') or response}")
        return response.get("result", {})

    @classmethod
    def evaluate(cls, expression):
        result = cls.cdp("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True})
        if result.get("exceptionDetails"):
            raise AssertionError(result["exceptionDetails"])
        return result.get("result", {}).get("value")

    def setUp(self):
        self.cdp("Page.navigate", {"url": "about:blank"})
        self.assertTrue(self.evaluate("(async()=>{for(let i=0;i<80;i++){if(location.href==='about:blank')return true;await new Promise(r=>setTimeout(r,10));}return false;})()"))
        # Navigation cancels the old document's fetches, but stateful API
        # handlers can still be completing. A fixture barrier queues behind
        # already-open connections; drain API handlers before replacing shared
        # state. Static asset transfers are intentionally not part of this
        # barrier because they do not touch the fixture state and may finish
        # after the browser has canceled them.
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{type(self).port}/__fixture_barrier", timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read().decode("utf-8")), {"ok": True})
        self.assertTrue(type(self).server.wait_for_api_idle(timeout=5),
                        "前一用例仍有 API fixture handler 未结束，不能重置共享状态；"
                        f"active={type(self).server.active_api_paths()}")
        self.cdp("Storage.clearDataForOrigin", {
            "origin": f"http://127.0.0.1:{type(self).port}", "storageTypes": "local_storage",
        })
        type(self).reset_state()

    def wait_for(self, expression, message, timeout=12):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.evaluate(expression):
                    return
            except AssertionError:
                pass
            time.sleep(0.05)
        self.fail(message() if callable(message) else message)

    def open_settings_canvas(self, *, wait_for_providers=True):
        self.cdp("Page.navigate", {"url": f"http://127.0.0.1:{self.port}/static/api-settings.html"})
        self.wait_for("location.pathname==='/static/api-settings.html' && document.readyState==='complete' && "
                      "!!document.getElementById('canvasModelsNav')", "API 设置页没有加载")
        if wait_for_providers:
            self.wait_for("!!document.querySelector('#settingsContent[aria-busy=false]')", "API 设置页尚未完成首次读取")
        self.evaluate("document.getElementById('canvasModelsNav').click(); true")
        self.wait_for("(()=>{const f=document.getElementById('canvasSettingsCanvasFrame');return !!f&&!f.hidden&&f.contentWindow?.location?.pathname==='/static/smart-canvas.html'&&!!f.contentWindow.document.getElementById('world')})()",
                      "画布模型入口没有加载共享 settings canvas")
        deadline = time.time() + 8
        while time.time() < deadline and type(self).state["canvas_gets"] == 0:
            time.sleep(0.03)
        self.assertGreater(type(self).state["canvas_gets"], 0, "共享画布加载后必须读取标准 canvas GET")

    def frame_eval(self, expression):
        return self.evaluate(
            "document.getElementById('canvasSettingsCanvasFrame').contentWindow.eval(" + json.dumps(expression) + ")"
        )

    def scroll_frame_into_outer_view(self):
        """用真实滚轮把嵌入画布移入外层窗口，避免离屏坐标制造假失败。"""
        for _ in range(4):
            metrics = json.loads(self.evaluate(
                "JSON.stringify((()=>{const frame=document.getElementById('canvasSettingsCanvasFrame');"
                "const rect=frame.getBoundingClientRect();return {viewport:innerHeight,scrollY,"
                "frame:{top:rect.top,bottom:rect.bottom,height:rect.height}}})())"
            ))
            if metrics["frame"]["top"] >= 0 and metrics["frame"]["bottom"] <= metrics["viewport"]:
                return metrics
            # API 页的右侧留白在 iframe 之外，滚轮事件会滚动外层文档。
            x = max(8, self.evaluate("innerWidth") - 8)
            y = max(8, min(metrics["viewport"] - 8, metrics["frame"]["bottom"] - 24))
            delta = 100 if metrics["frame"]["bottom"] > metrics["viewport"] else -100
            previous = metrics["scrollY"]
            self.cdp("Input.dispatchMouseEvent", {
                "type": "mouseMoved", "x": x, "y": y,
            })
            self.cdp("Input.dispatchMouseEvent", {
                "type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": delta,
            })
            self.wait_for(
                f"document.getElementById('canvasSettingsCanvasFrame').getBoundingClientRect().bottom<={metrics['viewport']}"
                if delta > 0 else
                f"document.getElementById('canvasSettingsCanvasFrame').getBoundingClientRect().top>=0",
                lambda: f"真实滚轮没有滚动外层设置页：before={metrics}", timeout=2,
            )
            current = self.evaluate("scrollY")
            self.assertNotEqual(current, previous, f"外层滚轮没有移动页面：{metrics}")
        metrics = json.loads(self.evaluate(
            "JSON.stringify((()=>{const r=document.getElementById('canvasSettingsCanvasFrame').getBoundingClientRect();"
            "return {viewport:innerHeight,scrollY,top:r.top,bottom:r.bottom}})())"
        ))
        self.assertGreaterEqual(metrics["top"], 0, metrics)
        self.assertLessEqual(metrics["bottom"], metrics["viewport"], metrics)
        return metrics

    def pointer_click_in_frame(self, selector):
        """按子文档真实命中点点击，并返回坐标与命中元素供回归诊断。"""
        point = json.loads(self.evaluate(
            "JSON.stringify((()=>{const frame=document.getElementById('canvasSettingsCanvasFrame');const doc=frame?.contentDocument;"
            f"const target=doc?.querySelector({json.dumps(selector)});"
            "if(!frame||!target)return null;const fr=frame.getBoundingClientRect(),r=target.getBoundingClientRect();"
            "const x=r.left+r.width/2,y=r.top+r.height/2,hit=doc.elementFromPoint(x,y);"
            "return {x:fr.left+x*(fr.width/frame.clientWidth),y:fr.top+y*(fr.height/frame.clientHeight),"
            "frame:fr.toJSON(),target:r.toJSON(),hit:hit?.outerHTML?.slice(0,180)||'',"
            "targetHit:!!hit&&(target===hit||target.contains(hit)),viewport:{width:innerWidth,height:innerHeight}}})())"
        ))
        self.assertIsNotNone(point, f"找不到点击目标：{selector}")
        self.assertTrue(point["targetHit"], f"目标被画布内其他浮层遮挡：{selector}，{point}")
        self.assertGreaterEqual(point["y"], 0, point)
        self.assertLess(point["y"], point["viewport"]["height"], point)
        self.cdp("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": point["x"], "y": point["y"]})
        self.cdp("Input.dispatchMouseEvent", {
            "type": "mousePressed", "x": point["x"], "y": point["y"],
            "button": "left", "buttons": 1, "clickCount": 1,
        })
        self.cdp("Input.dispatchMouseEvent", {
            "type": "mouseReleased", "x": point["x"], "y": point["y"],
            "button": "left", "buttons": 0, "clickCount": 1,
        })
        return point

    def capture_acceptance_screenshot(self, name):
        destination = TASK_CACHE / "screenshots" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        result = self.cdp("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
        destination.write_bytes(base64.b64decode(result["data"]))
        return destination

    def capture_frame_element_screenshot(self, selector, name, padding=20):
        bounds = self.evaluate(
            "(() => {"
            "const frame=document.getElementById('canvasSettingsCanvasFrame');"
            f"const element=frame?.contentWindow?.document.querySelector({json.dumps(selector)});"
            "if(!frame||!element)return null;"
            "const f=frame.getBoundingClientRect(),r=element.getBoundingClientRect();"
            f"const p={int(padding)};"
            "const left=Math.max(0,f.left+r.left-p),top=Math.max(0,f.top+r.top-p);"
            "const right=Math.min(innerWidth,f.left+r.right+p),bottom=f.top+r.bottom+p;"
            "return right>left&&bottom>top?{x:left,y:top,width:right-left,height:bottom-top}:null;"
            "})()"
        )
        self.assertIsNotNone(bounds, f"找不到复核弹窗截图范围：{selector}")
        scroll = self.evaluate("({x:scrollX,y:scrollY})") or {"x": 0, "y": 0}
        result = self.cdp("Page.captureScreenshot", {
            "format": "png", "captureBeyondViewport": True,
            "clip": {**bounds, "x": bounds["x"] + scroll["x"], "y": bounds["y"] + scroll["y"], "scale": 1},
        })
        destination = TASK_CACHE / "screenshots" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(base64.b64decode(result["data"]))
        return destination

    @classmethod
    def conflict_canvas_fixture(cls):
        return {
            "id": "canvas-settings", "title": "画布模型设置", "project": "__canvas_settings__",
            "revision": 1, "updated_at": 1791158400000, "node_schema_version": cls.canvas_schema_version,
            "nodes": [
                {"id": "fixture-node-a", "displayNumber": 1, "type": "smart-prompt", "title": "提示词 A",
                 "promptDraftText": "原提示词", "x": 20, "y": 30, "w": 280, "h": 180},
                {"id": "fixture-node-b", "displayNumber": 2, "type": "smart-prompt", "title": "提示词 B",
                 "promptDraftText": "另一段原文", "x": 400, "y": 30, "w": 280, "h": 180},
            ],
            "connections": [], "viewport": {"x": 0, "y": 0, "scale": 1}, "logs": [], "settings": {},
        }

    def open_conflict_canvas_fixture(self):
        type(self).state["canvas"] = self.conflict_canvas_fixture()
        self.open_settings_canvas()
        self.wait_for(
            "(()=>{const w=document.getElementById('canvasSettingsCanvasFrame')?.contentWindow;"
            "return !!w&&w.eval(\"canvas?.id==='canvas-settings'&&!canvasSyncInFlight&&"
            "nodes?.some(n=>n.id==='fixture-node-a')&&nodes?.some(n=>n.id==='fixture-node-b')\")})()",
            lambda: "隔离冲突画布没有完成加载：" + str(self.evaluate(
                "JSON.stringify({canvas:document.getElementById('canvasSettingsCanvasFrame')?.contentWindow?.canvas,"
                "body:document.body.innerText.slice(0,240)})"
            )),
        )
        self.assertFalse(type(self).state["writes"], "加载隔离画布不能触发写入")

    def publish_canvas_update(self, snapshot):
        type(self).state["canvas"] = json.loads(json.dumps(snapshot))
        self.frame_eval(
            "handleCanvasUpdatedMessage({type:'canvas_updated',canvas_id:'canvas-settings',"
            f"revision:{int(snapshot['revision'])},updated_at:{int(snapshot['updated_at'])}}});true"
        )

    def drag_in_frame(self, source_selector, target_selector, target_x_ratio=0.5, target_y_ratio=0.5):
        coordinates = self.evaluate("(() => {\n"
            "const frame=document.getElementById('canvasSettingsCanvasFrame');"
            "const doc=frame?.contentDocument;"
            f"const source=doc?.querySelector({json.dumps(source_selector)});"
            f"const target=doc?.querySelector({json.dumps(target_selector)});"
            f"const targetXRatio={float(target_x_ratio)!r},targetYRatio={float(target_y_ratio)!r};"
            "if(!frame||!source||!target)return null;"
            "const fr=frame.getBoundingClientRect(),sr=source.getBoundingClientRect(),tr=target.getBoundingClientRect();"
            "const sx=fr.left+(sr.left+sr.width/2)*(fr.width/frame.clientWidth);"
            "const sy=fr.top+(sr.top+sr.height/2)*(fr.height/frame.clientHeight);"
            "const tx=fr.left+(tr.left+tr.width*targetXRatio)*(fr.width/frame.clientWidth);"
            "const ty=fr.top+(tr.top+tr.height*targetYRatio)*(fr.height/frame.clientHeight);"
            "const hit=doc.elementFromPoint(sr.left+sr.width/2,sr.top+sr.height/2);"
            "return {sx,sy,tx,ty,frame:fr.toJSON(),frameClient:{width:frame.clientWidth,height:frame.clientHeight},source:sr.toJSON(),target:tr.toJSON(),sourceHit:hit?.outerHTML?.slice(0,180)||''};})()")
        self.assertIsNotNone(coordinates, f"未找到拖动柄：{source_selector} -> {target_selector}")
        sx, sy, tx, ty = (coordinates[key] for key in ("sx", "sy", "tx", "ty"))
        self.cdp("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": sx, "y": sy})
        # hover 可能切换预览标签或收到并发画布快照；按实际 pointerdown 前的 DOM 再校准一次坐标。
        after_hover = self.evaluate("(() => {"
            "const frame=document.getElementById('canvasSettingsCanvasFrame');const doc=frame?.contentDocument;"
            f"const source=doc?.querySelector({json.dumps(source_selector)});"
            f"const target=doc?.querySelector({json.dumps(target_selector)});"
            f"const targetXRatio={float(target_x_ratio)!r},targetYRatio={float(target_y_ratio)!r};"
            "if(!frame||!source||!target)return null;const fr=frame.getBoundingClientRect();"
            "const sr=source.getBoundingClientRect(),tr=target.getBoundingClientRect();"
            "const hit=doc.elementFromPoint(sr.left+sr.width/2,sr.top+sr.height/2);"
            "return {sx:fr.left+(sr.left+sr.width/2)*(fr.width/frame.clientWidth),"
            "sy:fr.top+(sr.top+sr.height/2)*(fr.height/frame.clientHeight),"
            "tx:fr.left+(tr.left+tr.width*targetXRatio)*(fr.width/frame.clientWidth),"
            "ty:fr.top+(tr.top+tr.height*targetYRatio)*(fr.height/frame.clientHeight),"
            "source:sr.toJSON(),target:tr.toJSON(),sourceHit:hit?.outerHTML?.slice(0,180)||'',"
            "sourceHitRect:hit?.getBoundingClientRect?.().toJSON()||null,sourceHitMatches:!!hit&&(source===hit||source.contains(hit)),"
            "sourceConnected:source.isConnected,scope:source.dataset.preferenceScope||''};})()")
        self.assertIsNotNone(after_hover, f"hover 后排序柄或目标被重绘移除：{source_selector} -> {target_selector}")
        self.assertTrue(after_hover["sourceHitMatches"],
                        f"真实指针命中点被其他浮层覆盖：{source_selector}，{after_hover}")
        sx, sy, tx, ty = (after_hover[key] for key in ("sx", "sy", "tx", "ty"))
        self.cdp("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": sx, "y": sy})
        self.cdp("Input.dispatchMouseEvent", {"type": "mousePressed", "x": sx, "y": sy,
                                               "button": "left", "buttons": 1, "clickCount": 1})
        after_press = self.frame_eval("JSON.stringify({preference:typeof smartPreferencePointerDragState==='undefined'?null:smartPreferencePointerDragState&&{scope:smartPreferencePointerDragState.scope,button:smartPreferencePointerDragState.button?.dataset.preferenceId,order:smartPreferencePointerDragState.originalOrder.map(item=>item.dataset.preferenceId)},parameter:typeof smartParameterPresentationDragState==='undefined'?null:smartParameterPresentationDragState&&{optionId:smartParameterPresentationDragState.optionId,key:smartParameterPresentationDragState.row?.dataset.parameterKey,pointerId:smartParameterPresentationDragState.pointerId,moved:smartParameterPresentationDragState.moved,original:smartParameterPresentationDragState.originalOrder.map(item=>item.dataset.parameterKey),current:capabilityPresentationRows(smartParameterPresentationDragState.container,smartParameterPresentationDragState.optionId).map(item=>item.dataset.parameterKey)}})")
        for fraction in (0.25, 0.5, 0.75, 1.0):
            self.cdp("Input.dispatchMouseEvent", {
                "type": "mouseMoved", "x": sx + (tx - sx) * fraction,
                "y": sy + (ty - sy) * fraction, "button": "left", "buttons": 1,
            })
            time.sleep(0.035)
        before_release = self.frame_eval("JSON.stringify({preference:typeof smartPreferencePointerDragState==='undefined'?null:smartPreferencePointerDragState&&{moved:smartPreferencePointerDragState.moved,order:smartPreferencePointerDragState.list&&[...smartPreferencePointerDragState.list.children].map(item=>item.dataset.preferenceId)},parameter:typeof smartParameterPresentationDragState==='undefined'?null:smartParameterPresentationDragState&&{optionId:smartParameterPresentationDragState.optionId,key:smartParameterPresentationDragState.row?.dataset.parameterKey,pointerId:smartParameterPresentationDragState.pointerId,moved:smartParameterPresentationDragState.moved,original:smartParameterPresentationDragState.originalOrder.map(item=>item.dataset.parameterKey),current:capabilityPresentationRows(smartParameterPresentationDragState.container,smartParameterPresentationDragState.optionId).map(item=>item.dataset.parameterKey)}})")
        self.cdp("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": tx, "y": ty,
                                               "button": "left", "buttons": 0, "clickCount": 1})
        after_release = self.frame_eval("JSON.stringify({preference:typeof smartPreferencePointerDragState==='undefined'?null:smartPreferencePointerDragState,parameter:typeof smartParameterPresentationDragState==='undefined'?null:smartParameterPresentationDragState,rows:[...document.querySelectorAll('.capability-summary-popover [data-parameter-option-id][data-parameter-key]')].map(item=>item.dataset.parameterKey)})")
        return {"coordinates": coordinates, "after_hover": after_hover, "after_press": after_press,
                "before_release": before_release, "after_release": after_release}

    def test_marquee_and_select_all_delete_as_one_undo(self):
        for embedded in (True, False):
            with self.subTest(embedded=embedded):
                if embedded:
                    self.open_conflict_canvas_fixture()
                    evaluate = self.frame_eval
                else:
                    self.setUp()
                    type(self).state["canvas"] = self.conflict_canvas_fixture()
                    self.cdp("Page.navigate", {"url": f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id=canvas-settings"})
                    self.wait_for("typeof nodes!=='undefined' && nodes.length===2", "普通画布没有加载节点")
                    evaluate = self.evaluate
                rendered = "['fixture-node-a','fixture-node-b'].every(id=>world.querySelector('.image-node[data-id='+id+']'))"
                if embedded:
                    rendered = "document.getElementById('canvasSettingsCanvasFrame').contentWindow.eval(" + json.dumps(rendered) + ")"
                self.wait_for(rendered, "框选操作需要两个已渲染的节点")
                def key(name, modifiers=0):
                    for phase in ("rawKeyDown", "keyUp"):
                        self.cdp("Input.dispatchKeyEvent", {"type": phase, "key": name, "modifiers": modifiers})
                evaluate("""(()=>{
                    canvas.connections=[{from:'fixture-node-a',to:'fixture-node-b',kind:'story'}];
                    const input=document.createElement('input');
                    input.id='shortcut-test-field'; shell.append(input);input.focus();
                    const a=world.querySelector('[data-id="fixture-node-a"]').getBoundingClientRect();
                    const b=world.querySelector('[data-id="fixture-node-b"]').getBoundingClientRect();
                    shell.dispatchEvent(new MouseEvent('mousedown',{bubbles:true,button:0,ctrlKey:true,
                        clientX:a.left-5,clientY:a.top-5}));
                    window.dispatchEvent(new MouseEvent('mouseup',{bubbles:true,button:0,ctrlKey:true,
                        clientX:b.right+5,clientY:b.bottom+5}));
                })()""")
                self.assertEqual(evaluate("selectedNodeIds().length"), 2)
                key("Backspace")
                self.assertEqual(evaluate("nodes.length"), 0)
                self.assertEqual(evaluate("canvas.connections.length"), 0)
                key("z", 4)
                self.assertEqual(evaluate("canvas.connections.length"), 1)
                self.assertEqual(evaluate("nodes.length"), 2)
                key("Z", 4 | 8)
                self.assertEqual(evaluate("[nodes.length,canvas.connections.length]"), [0,0])
                key("z", 2)
                self.assertEqual(evaluate("[nodes.length,canvas.connections.length]"), [2,1])
                evaluate("document.getElementById('shortcut-test-field').focus()")
                key("a", 2)
                key("Backspace")
                self.assertEqual(evaluate("nodes.length"), 2)
                evaluate("shell.focus()")
                key("a", 2)
                self.assertEqual(evaluate("selectedNodeIds().length"), 2)
                key("Delete")
                self.assertEqual(evaluate("nodes.length"), 0)

    def test_api_settings_opens_dedicated_graph_in_shared_canvas_shell(self):
        self.open_settings_canvas()
        details = self.evaluate("(() => {const frame=document.getElementById('canvasSettingsCanvasFrame');return {src:frame.src, hidden:frame.hidden, status:document.getElementById('canvasSettingsStatus')?.textContent||''}})()")
        self.assertIn("id=canvas-settings", details["src"], details)
        self.assertIn("mode=canvas-settings", details["src"], details)
        self.assertIn("embedded=1", details["src"], details)
        self.assertFalse(details["hidden"], details)
        self.assertEqual(self.frame_eval("document.documentElement.dataset.canvasMode"), "canvas-settings")
        self.assertEqual(type(self).state["bootstrap_gets"], 1)
        self.assertEqual(type(self).state["canvas_gets"], 1)
        self.assertEqual(type(self).state["canvas"]["nodes"], [])
        self.assertEqual(type(self).state["canvas"]["connections"], [])
        self.assertFalse(type(self).state["agent_commands"], "只打开管理画布不能运行节点")

    def test_canvas_toolbar_alignment_and_default_output_port(self):
        self.open_settings_canvas()
        self.wait_for("document.getElementById('canvasSettingsCanvasFrame').contentWindow.eval('!!canvas && !hypitOutputDrawerToggle.disabled')",
                      "管理画布未就绪")
        geometry = """(()=>{
            const title = document.getElementById('smartTitle').getBoundingClientRect();
            const buttons = [...document.querySelectorAll('#settingsCanvasToolbar button')]
                .map(button => button.getBoundingClientRect()).filter(rect => rect.width && rect.height);
            return {count:buttons.length, aligned:buttons.every(rect =>
                Math.abs(rect.y + rect.height/2 - title.y - title.height/2) <= 1),
                spacing:buttons.slice(1).map((rect,i)=>Math.round(rect.left-buttons[i].right)),
                separate:title.right <= buttons[0].left, old:!!document.getElementById('canvasAgentToggle')};
        })()"""
        def check(row):
            self.assertTrue(row['aligned'] and row['separate'], row)
            self.assertLessEqual(max(row['spacing']) - min(row['spacing']), 1, row)
            self.assertFalse(row['old'])
        def check_default_button():
            button = self.frame_eval("""(()=>{
                const b=hypitOutputDrawerToggle, label=b.querySelector('span');
                const r=label.getBoundingClientRect(), bar=b.closest('.settings-canvas-toolbar').getBoundingClientRect();
                return {text:b.innerText.trim(), name:b.getAttribute('aria-label'), title:b.title,
                    visible:r.width>0 && r.left>=bar.left && r.right<=bar.right,
                    emphasized:getComputedStyle(b).backgroundColor!==getComputedStyle(canvasProductionToggle).backgroundColor};
            })()""")
            self.assertEqual(button, dict(text='添加默认输出端口', name='添加默认输出端口',
                                          title='添加默认输出端口', visible=True, emphasized=True))
        self.frame_eval("document.documentElement.dataset.studioTheme='lamplit-bindery'; true")
        check(self.frame_eval(geometry))
        check_default_button()
        self.frame_eval("hypitOutputDrawerToggle.click(); hypitOutputDrawer.querySelector('[data-hypit-slot=image]').click(); true")
        self.assertEqual(self.frame_eval("nodes.filter(isHypitOutputNode).map(n=>n.hypitSlot)"), ["image"])
        self.frame_eval("hypitOutputDrawerToggle.click(); hypitOutputDrawer.querySelector('[data-hypit-slot=image]').click(); true")
        self.assertEqual(self.frame_eval("nodes.filter(isHypitOutputNode).length"), 1)
        self.assertTrue(self.frame_eval("""(async()=>{
            const node = createExecutionNode(0, 0, SMART_NODE_TYPES.imageGenerator);
            const output = nodes.find(isHypitOutputNode);
            if(!connectInputToHypitOutput(node.id, output.id)) return false;
            clearTimeout(saveTimer);
            await saveCanvas();
            return true;
        })()"""))
        self.assertEqual(len(type(self).state['canvas']['connections']), 1)
        self.cdp("Emulation.setDeviceMetricsOverride", {"width":390, "height":844, "deviceScaleFactor":1, "mobile":False})
        self.addCleanup(lambda: self.cdp("Emulation.clearDeviceMetricsOverride"))
        check(self.frame_eval(geometry))
        check_default_button()
        self.assertFalse(type(self).state["agent_commands"])
        self.cdp("Page.navigate", {"url": f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id=normal"})
        self.wait_for("document.readyState==='complete' && !!document.querySelector('.canvas-topbar')", "作品画布未加载")
        check(self.evaluate(geometry))
        self.assertTrue(self.evaluate("document.getElementById('hypitCanvasTools').hidden"))

    def test_runninghub_site_switches_show_red_off_green_on_without_saving_changes(self):
        self.cdp("Page.navigate", {"url": f"http://127.0.0.1:{self.port}/static/api-settings.html"})
        self.wait_for("document.readyState==='complete'&&!!document.getElementById('providerList')",
                      "API 设置页没有加载 RunningHub 假数据")
        self.wait_for("!!document.querySelector('.runninghub-provider-card .provider-card-main')",
                      lambda: "RunningHub 左栏入口未加载：" + str(self.evaluate("JSON.stringify({url:location.href,providers:document.getElementById('providerList')?.innerHTML,body:document.body.innerText.slice(0,500)})")))
        self.evaluate("document.querySelector('.runninghub-provider-card .provider-card-main').click();true")
        self.wait_for("!!document.getElementById('rhGlobalEnabledInput')&&!!document.getElementById('rhCnEnabledInput')",
                      lambda: "RunningHub 站点开关没有渲染：" + str(self.evaluate("JSON.stringify({url:location.href,global:!!document.getElementById('rhGlobalEnabledInput'),cn:!!document.getElementById('rhCnEnabledInput'),content:document.getElementById('settingsContent')?.innerText.slice(0,500)})")))
        state = self.evaluate("JSON.stringify(['global','cn'].map(region=>{const input=document.getElementById(region==='global'?'rhGlobalEnabledInput':'rhCnEnabledInput');return {region,checked:input.checked,label:input.closest('.rh-region-switch')?.innerText.trim(),track:getComputedStyle(input.nextElementSibling).backgroundColor}}))")
        observed = json.loads(state)
        self.assertEqual([(item["region"], item["checked"], item["track"]) for item in observed], [
            ("global", True, "rgb(22, 163, 74)"),
            ("cn", False, "rgb(220, 38, 38)"),
        ], observed)
        self.assertFalse(type(self).state["writes"], "只读核对站点状态不能触发保存")

    def test_laohu_price_panel_shows_real_model_instead_of_image_examples(self):
        state = type(self).state
        model = "qwen-image-2.1-turbo"
        sibling = model + "-other"
        state["providers"][0].update(id="ai-money", name="laohu", image_models=[model, sibling])
        for option in state["options"]:
            option.update(connection_id="ai-money", catalog_model_id=model if option["enabled"] else sibling,
                          capability_provider_id="ai-money")
        catalog = self.capability_payload()
        catalog["providers"][0].update(id="ai-money", name="laohu")
        state["capability_catalog"] = catalog
        state["pricing"] = {"models": {model: {
            "billing_basis": {"unit": "image", "drivers": ["resolution"]},
            "price_table": {"per": "request", "rows": [
                {"source": "history", "params": {"resolution": "2k", "reference": "image"}, "price_cny": .11424},
            ]},
        }}}
        self.open_settings_canvas()
        self.wait_for("document.getElementById('canvasSettingsCanvasFrame').contentWindow.eval("
                      "\"laohuPriceFeed.get().status==='ready'\")", "没有载入隔离价格表")
        self.frame_eval("""openSmartPriceComparison({providerId:'ai-money',modelId:'qwen-image-2.1-turbo',
            nodeType:'image_generation'});smartPriceComparisonBody.querySelector('summary').click();true""")
        text = self.frame_eval("smartPriceComparisonBody.textContent")
        self.assertIn("历史参考 ¥0.11424 / 次", text)
        self.assertIn("2k · 参考图", text)
        self.assertIn("必填 文字", text)
        self.assertNotIn("example-only", text)
        self.assertEqual(self.frame_eval("smartPriceComparisonBody.querySelector('.price-cell.highlight a').href"),
                         "https://api.lao-hu.com/pricing/" + model)
        self.assertIn(sibling, text)
        self.frame_eval("smartPriceComparisonSearch.value='qwen-image-2.1-turbo';renderPriceComparisonTable();true")
        self.assertNotIn(sibling, self.frame_eval("smartPriceComparisonBody.textContent"))
        self.assertTrue(self.frame_eval("!!smartPriceComparisonBody.querySelector('details[open]')"))
        self.assertEqual(state["api_requests"].count("/api/laohu/model-prices"), 1)
        self.assertFalse(state["writes"])

    def test_model_text_fields_and_price_actions_keep_consistent_layout(self):
        from main import build_model_capability_catalog
        from provider_fixture import configured_providers

        state = type(self).state
        runninghub = next(item for item in state["providers"] if item["id"] == "runninghub")
        runninghub["rh_regions"]["global"]["audio_models"] = ["minimax/music-2.5", "minimax/speech-02-hd"]
        runninghub["rh_regions"]["global"]["video_models"] = ["MiniMax-H3 Text-to-Video", "alibaba/wan-2.6/text-to-video"]
        laohu = next(item for item in configured_providers() if item["id"] == "ai-money")
        laohu["audio_models"] = ["mureka-v9-song", "suno-generation"]
        state["providers"] = [runninghub, laohu]
        state["capability_catalog"] = build_model_capability_catalog(state["providers"])
        state["options"] = [{**option, "enabled": True} for option in state["capability_catalog"]["options"]]
        lyrics = "沿着长街走过\n把星光写进歌里\n到了副歌再唱一遍\n第四行仍然可以看见"
        recipes = [
            ("minimax/music-2.5", "runninghub", "music", {"lyrics": lyrics}),
            ("minimax/speech-02-hd", "runninghub", "audio", {}),
            ("mureka-v9-song", "ai-money", "music", {"style_prompt": "轻柔的民谣"}),
            ("suno-generation", "ai-money", "music", {"custom": True, "style": "流行"}),
            ("MiniMax-H3 Text-to-Video", "runninghub", "video", {}),
            ("alibaba/wan-2.6/text-to-video", "runninghub", "video", {}),
        ]
        for index, (model, provider, kind, params) in enumerate(recipes):
            option = next(item for item in state["options"] if item["catalog_model_id"] == model)
            state["canvas"]["nodes"].append({
                "id": f"field-fixture-{index}", "type": f"smart-{kind}-generator", "title": model, "x": 320, "y": 80,
                "promptDraftText": "已填写的内容" if kind == "music" else "",
                "runSettings": {"engine": "api", "apiKind": kind, f"{kind}Model": model, f"{kind}Provider": provider,
                                "capabilityParameters": {model: params}},
                "modelSelection": {"schema_version": 2, "option_id": option["option_id"], "connection_id": provider,
                                   "region_id": option["region_id"], "operation": option["operation"], "parameters": params},
            })

        self.cdp("Page.navigate", {"url": f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id=canvas-settings"})
        self.wait_for(f"typeof nodes!=='undefined'&&nodes.length==={len(recipes)}&&modelCapabilityCatalog.options?.length>0",
                      "共享画布未读取实际模型的隔离目录")
        self.evaluate("selectedId='field-fixture-0';updateComposer();true")
        self.wait_for("!!document.querySelector('.model-prompt-editor[data-capability-param=lyrics]')",
                      lambda: "MiniMax 的歌词输入框未出现：" + str(self.evaluate("""JSON.stringify({
                          node:selectedNode(),settingsMetadata:{music:settings.musicModel, provider:settings.musicProvider,
                          region:settings.rhRegion, family:settings.musicFamilyId, kind:settings.apiKind},
                          selection:activeSettingsSubject()?.id, params:dynamicParams?.textContent.trim().slice(0,300),
                          options:modelCapabilityCatalog.options.filter(o=>o.node_type==='music_generation').map(o=>o.catalog_model_id)
                      })""")))

        observed = self.evaluate("""(()=>{
            const lyrics=document.querySelector('.model-prompt-editor[data-capability-param=lyrics]');
            const row=lyrics.closest('.prompt-row');
            return {shared:!!row&&row.contains(promptInput),height:lyrics.clientHeight,value:lyrics.textContent,
                label:composerPromptLabel.textContent,placeholder:promptInput.dataset.placeholder,
                lyricsLabel:lyrics.getAttribute('aria-label')};
        })()""")
        self.assertTrue(observed["shared"])
        self.assertGreaterEqual(observed["height"], 80)
        self.assertEqual(observed["value"], lyrics)
        self.assertEqual((observed["label"], observed["lyricsLabel"]), ("曲风与编配", "歌词"))
        self.assertNotIn("歌词", observed["placeholder"])

        self.addCleanup(lambda: self.cdp("Emulation.clearDeviceMetricsOverride"))
        for width, height in ((1440, 900), (430, 720)):
            self.cdp("Emulation.setDeviceMetricsOverride", {
                "width": width, "height": height, "deviceScaleFactor": 1, "mobile": False,
            })
            for index, label in enumerate(("曲风与编配", "朗读文本", "歌词", "歌词", "")):
                with self.subTest(width=width, model=recipes[index][0]):
                    self.evaluate(f"selectedId='field-fixture-{index}';updateComposer();true")
                    state_geometry = self.evaluate("""(()=>{
                        const row=dynamicParams.querySelector('.capability-cost-estimate');
                        const detail=row.querySelector('[data-canvas-cost-detail]');
                        const compare=row.querySelector('[data-smart-price-jump]');
                        const makeState=state=>{
                            runCostState=state;
                            syncRunCostLabels();
                            return [Math.round(row.getBoundingClientRect().right-compare.getBoundingClientRect().right),detail.hidden];
                        };
                        return {
                            idle:makeState({status:'idle'}),
                            missing:makeState({status:'ready',quote:{reason_code:'missing_input'}}),
                            unavailable:makeState({status:'ready',quote:{reason_code:'usage'}}),
                            quoted:makeState({status:'ready',quote:{estimate_available:true,amount:0.12,currency:'CNY'}}),
                            label:composerPromptLabel.textContent,
                            actionsVisible:!!row.closest('.composer-cost-control')?.querySelector('.composer-cost-toggle')?.offsetWidth,
                            icons:[...dynamicParams.querySelectorAll('.capability-help-btn,.capability-settings-pill,.composer-cost-toggle')].map(btn=>{
                                const b=btn.getBoundingClientRect(),i=btn.querySelector('svg').getBoundingClientRect();
                                return [b.width,b.height,i.width,i.height,i.x+i.width/2-b.x-b.width/2,i.y+i.height/2-b.y-b.height/2,
                                    b.y+b.height/2,getComputedStyle(btn).borderTopLeftRadius];
                            }),
                            geometry:[runBtn, dynamicParams.querySelector('.capability-model-picker-pill'),
                                dynamicParams.querySelector('.capability-summary-pill')].map(el=>el?.getBoundingClientRect().y??null),
                            styleLabel:composer.querySelector('[data-capability-param=style_prompt],[data-capability-param=style]')?.getAttribute('aria-label')
                        };
                    })()""")
                    self.assertEqual(state_geometry["label"], label)
                    self.assertTrue(state_geometry["actionsVisible"])
                    icons = state_geometry["icons"]
                    self.assertGreaterEqual(len(icons), 2)
                    for w, h, iw, ih, dx, dy, cy, radius in icons:
                        self.assertAlmostEqual(w, h, delta=.5)
                        self.assertAlmostEqual(w, icons[0][0], delta=.5)
                        self.assertAlmostEqual(cy, icons[0][6], delta=1)
                        self.assertEqual(radius, "50%")
                        self.assertAlmostEqual(iw, ih, delta=.5)
                        self.assertAlmostEqual(iw, icons[0][2], delta=.5)
                        self.assertLess(max(abs(dx), abs(dy)), 1, icons)
                    if index in (0, 2, 4):
                        tops = [y for y in state_geometry["geometry"] if y is not None]
                        self.assertLess(max(tops) - min(tops), 14 if width > 640 else 60, state_geometry)
                    if index in (2, 3):
                        self.assertEqual(state_geometry["styleLabel"], "曲风与编配")
                    self.assertTrue(state_geometry["idle"][1])
                    self.assertTrue(state_geometry["missing"][1])
                    self.assertFalse(state_geometry["unavailable"][1])
                    self.assertFalse(state_geometry["quoted"][1])
                    offsets = [state_geometry[key][0] for key in ("idle", "missing", "unavailable", "quoted")]
                    self.assertLessEqual(max(offsets), 4, offsets)
                    self.assertEqual(len(set(offsets)), 1, offsets)

        self.cdp("Emulation.setDeviceMetricsOverride", {
            "width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False,
        })
        self.evaluate("selectedId='field-fixture-5';updateComposer();true")
        self.wait_for("!!modelPromptFields.querySelector('.model-prompt-editor[data-capability-param]') && !modelPromptFields.hidden",
                      "Wan 视频没有显示并排的负向提示词")
        routing = self.evaluate("""(()=>{
            const node=selectedNode(),source={id:'avoid-text',type:'smart-material',title:'避开的元素',
                displayNumber:31,x:20,y:10,images:[{kind:'text',text:'模糊'}]};
            nodes.push(source);
            const linked=connectInputNodeWithTargetField(source.id,node.id);
            const input=modelPromptFields.querySelector('.model-prompt-editor'), key=input.dataset.capabilityParam;
            input.focus();input.replaceChildren();document.execCommand('insertText',false,'避免@');
            const choice=mentionPicker.querySelector('.mention-option');
            const candidate=choice.textContent.trim();
            choice.dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}));
            const chip=input.querySelector('[contenteditable=false].mention-image-token');
            const label=chip.dataset.name;
            promptInput.textContent='海边日落';
            const positive=buildPromptRequest(node).prompt;
            const shared=inputMentionCandidateImages(node).find(ref=>ref.nodeId===source.id);
            promptInput.insertAdjacentHTML('beforeend',mentionTokenHtml(shared));
            const both=buildPromptRequest(node).prompt;
            source.images[0].text='文字水印';
            const model=settings.videoModel;
            const negative=withConnectedModelTextInputs(node,settings).capabilityParameters[model][key];
            return {linked,key,label,candidate,raw:settings.capabilityParameters[model][key],positive,both,negative};
        })()""")
        self.assertTrue(routing['linked'])
        self.assertEqual(routing['key'].lower().replace('_', ''), 'negativeprompt')
        self.assertEqual(routing['raw'].rstrip(), '避免@{text[i=0]:avoid-text}')
        self.assertEqual((routing['label'],routing['candidate']), ('文本1','文本1'))
        self.assertEqual(routing['positive'], '海边日落')
        self.assertIn('模糊', routing['both'])
        self.assertEqual(routing['negative'].rstrip(), '避免文字水印')
        widths = []
        for zoom in (.15, .5, 1, 2):
            geometry = self.evaluate(f"""(async()=>{{
                viewport.scale={zoom};viewport.x=10;viewport.y=200;applyViewport();
                await new Promise(requestAnimationFrame);
                await Promise.all([world,composer].flatMap(el=>el.getAnimations()).map(anim=>anim.finished.catch(()=>{{}})));
                await new Promise(requestAnimationFrame);
                const n=world.querySelector('.image-node[data-id="field-fixture-5"]');
                const card=composer.getBoundingClientRect(), art=n.getBoundingClientRect();
                const field=modelPromptFields.getBoundingClientRect(), main=promptInput.getBoundingClientRect();
                return {{gap:card.top-art.bottom,width:card.width,split:field.left>=main.right-1}};
            }})()""")
            self.assertGreater(geometry['gap'], 0, geometry)
            self.assertTrue(geometry['split'], geometry)
            widths.append(geometry['width'])
        self.assertLess(max(widths[1:]) - min(widths[1:]), 2, widths)
        self.assertAlmostEqual(widths[0] / widths[-1], .8, delta=.03)

        # Reproduce the two Suno editors with real keyboard input, a mid-sentence
        # caret and a saved legacy whole-source reference.
        self.evaluate("""(()=>{
            const source=nodes.find(n=>n.id==='avoid-text');
            source.images=[{kind:'text',text:'第一段'},{kind:'text',text:'第二段'}];
            selectedId='field-fixture-3';updateComposer();
            connectInputNodeWithTargetField(source.id,selectedId);
            const model=settings.musicModel, profile=modelTextProfileForNode(selectedNode(),settings);
            setCapabilityParameter(profile,'style','@{text:avoid-text}');syncModelPromptFields();
            return true;
        })()""")
        self.assertTrue(self.evaluate("modelPromptFields.querySelector('.mention-image-token')?.textContent==='文本1'"))
        self.evaluate("""(()=>{
            const ed=modelPromptFields.querySelector('.model-prompt-editor');
            ed.focus();ed.textContent='开头结尾';
            const range=document.createRange();range.setStart(ed.firstChild,2);range.collapse(true);
            getSelection().removeAllRanges();getSelection().addRange(range);
            return true;
        })()""")
        self.cdp("Input.insertText", {"text": "＠"})
        self.assertEqual(self.evaluate("[...mentionPicker.querySelectorAll('.mention-option')].map(b=>b.textContent.trim())"), ["文本1", "文本2"])
        for key in ("ArrowDown", "ArrowDown", "Enter"):
            self.cdp("Input.dispatchKeyEvent", {"type": "keyDown", "key": key})
            self.cdp("Input.dispatchKeyEvent", {"type": "keyUp", "key": key})
        self.assertTrue(self.evaluate("modelPromptFields.querySelector('.mention-image-token')?.textContent==='文本2'"))
        self.evaluate("""(()=>{
            promptInput.textContent='';promptInput.focus();
            getSelection().collapse(promptInput,0);return true;
        })()""")
        self.cdp("Input.insertText", {"text": "@"})
        self.evaluate("mentionPicker.querySelector('.mention-option').dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}));true")
        def read_fields():
            return self.evaluate("""(()=>{
                const input=modelPromptFields.querySelector('.model-prompt-editor');
                const style=withConnectedModelTextInputs(selectedNode(),settings).capabilityParameters[settings.musicModel].style;
                return [promptInput.querySelector('.mention-image-token')?.dataset.name,
                        input.querySelector('.mention-image-token')?.dataset.name,modelPromptValue(input),
                        buildPromptRequest(selectedNode()).prompt,style];
            })()""")
        expected = ["文本1", "文本2", "开头@{text[i=1]:avoid-text} 结尾", "第一段", "开头第二段 结尾"]
        self.assertEqual(read_fields(), expected)
        self.evaluate("(async()=>{await saveCanvas();window.__beforeMentionReload=true;return true;})()")
        self.cdp("Page.reload", {"ignoreCache": True})
        self.wait_for("!window.__beforeMentionReload&&typeof updateComposer==='function'&&typeof nodes!=='undefined'&&nodes.some(n=>n.id==='avoid-text')&&modelCapabilityCatalog.options?.length",
                      "保存后重开未读取已连接的素材或模型")
        self.evaluate("selectedId='field-fixture-3';updateComposer();true")
        self.wait_for("document.querySelector('.model-prompt-editor .mention-image-token')?.textContent==='文本2'",
                      "重开后曲风栏没有恢复原引用标签")
        self.assertEqual(read_fields(), expected)

        self.cdp("Emulation.setDeviceMetricsOverride", {
            "width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False,
        })
        geometry = self.evaluate("""(()=>{
            const picker=dynamicParams.querySelector('.capability-model-picker');
            picker.querySelector('.capability-model-picker-pill').click();
            const box=picker.querySelector('.capability-model-picker-popover').getBoundingClientRect();
            const stages=[...picker.querySelectorAll('.capability-model-picker-stages > section')].map(el=>el.getBoundingClientRect());
            picker.querySelector('.capability-model-picker-pill').click();
            return {width:box.width,count:stages.length,unused:box.right-stages.at(-1).right};
        })()""")
        self.assertEqual(geometry['count'], 3)
        self.assertGreater(geometry['width'], 300)
        self.assertLessEqual(geometry['width'], 655)
        self.assertLess(geometry['unused'], 25)

        # Use the real picker on each field. An unsupported attachment must leave
        # the saved Suno settings editable, identify the input, and recover on removal.
        self.evaluate("""(()=>{
            const ref=nodes.find(n=>n.id==='avoid-text');
            for(const kind of ['image','video','audio'])ref.images.push({kind,url:'/api/results/'+kind});
            assetLibrary={categories:[{id:'fixture',name:'素材',type:'image',
                items:[{kind:'video',url:'/api/results/library-video',name:'参考片段'}]}]};
            updateComposer();renderDynamicParams();return true;
        })()""")
        for editor in ('promptInput', "modelPromptFields.querySelector('.model-prompt-editor')"):
            self.evaluate(f"""(()=>{{const ed={editor};ed.focus();getSelection().collapse(ed,ed.childNodes.length);return true;}})()""")
            self.cdp("Input.insertText", {"text": "@"})
            self.assertEqual(self.evaluate("mentionPicker._items.map(ref=>ref.kind)"), ['text','text','image','video','audio'])
            self.assertFalse(self.evaluate("mentionPicker.querySelector('[data-mention-source=asset]').disabled"))
            if editor == 'promptInput':
                self.evaluate("closeMentionPicker();document.execCommand('delete');true")
        self.evaluate("""(()=>{
            mentionPicker.querySelector('[data-mention-source=asset]').dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}));
            mentionPicker.querySelector('.mention-option').dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}));
            renderDynamicParams();return true;
        })()""")
        self.assertTrue(self.evaluate("!!modelPromptFields.querySelector('.mention-image-token[data-kind=video]')"))
        self.assertTrue(self.evaluate("buildPromptRequest(selectedNode()).refs.some(r=>r.url==='/api/results/library-video'&&r.kind==='video')"))
        self.assertIn('不支持图片', self.evaluate("dynamicParams.querySelector('[data-picker-input-issue]').textContent"))
        self.assertTrue(self.evaluate("runBtn.disabled && !!dynamicParams.querySelector('.capability-summary-pill')"))
        self.assertEqual(self.evaluate("settings.musicModel"), "suno-generation")
        self.evaluate("""(async()=>{await saveCanvas();window.__beforeMediaReload=true;return true;})()""")
        self.cdp("Page.reload", {"ignoreCache": True})
        self.wait_for("!window.__beforeMediaReload && typeof nodes!=='undefined' && nodes.some(n=>n.id==='avoid-text') && modelCapabilityCatalog.options?.length", "媒体引用未保存")
        self.evaluate("selectedId='field-fixture-3';updateComposer();true")
        self.wait_for("!!modelPromptFields.querySelector('.mention-image-token[data-kind=video]')", "重开后曲风栏未恢复视频引用")
        self.evaluate("""(()=>{
            const ed=modelPromptFields.querySelector('.model-prompt-editor');
            ed.querySelector('[data-kind=video]').remove();ed.dispatchEvent(new Event('input'));
            nodes.find(n=>n.id==='avoid-text').images.splice(2);updateComposer();renderDynamicParams();
            return true;
        })()""")
        self.assertFalse(self.evaluate("runBtn.disabled || !!dynamicParams.querySelector('[data-picker-input-issue]')"))
        self.assertEqual(self.evaluate("settings.musicModel"), "suno-generation")

    def test_ai_app_picker_wraps_long_names_and_filters_without_switching(self):
        self.check_ai_app_picker()

    def test_ai_app_picker_with_reduced_motion(self):
        self.cdp("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]})
        self.addCleanup(lambda: self.cdp("Emulation.setEmulatedMedia", {"features": []}))
        self.check_ai_app_picker()

    def check_ai_app_picker(self):
        state = type(self).state
        provider = next(item for item in state["providers"] if item["id"] == "runninghub")
        fields = [dict(nodeId="1", fieldName="text", fieldType="STRING", label="提示词", enabled=True)]
        titles = ["音乐数字人 V4", "AI Emotional Voice Cloning with different emotions and voices " * 2,
                  "参考人像和场景生成音乐视频" * 6, "LongName" * 14, "音效制作", "高清放大"]
        apps = [dict(id=str(71100+i), appId=str(71100+i), title=title, fields=fields, enabled=True)
                for i, title in enumerate(titles)]
        provider["rh_regions"]["global"]["rh_apps"] = provider["rh_apps"] = apps
        state["canvas"]["nodes"] = [dict(
            id="app", type="smart-ai-app", title="AI 应用", x=400, y=60, images=[],
            runSettings=dict(engine="runninghub", rhRegion="global", rhConfigKey="app:71100",
                             rhAppId="71100", rhFields=fields))]
        self.cdp("Emulation.setDeviceMetricsOverride", {"width":390, "height":650, "deviceScaleFactor":1, "mobile":False})
        self.addCleanup(lambda: self.cdp("Emulation.clearDeviceMetricsOverride"))
        self.cdp("Page.navigate", {"url": f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id=canvas-settings"})
        self.wait_for("!!document.querySelector('.image-node[data-id=app]')", "应用节点未加载")
        self.evaluate("document.querySelector('.image-node[data-id=app]').click()")
        self.wait_for("document.querySelectorAll('.rh-entry-option').length===6", "应用列表未加载")
        self.evaluate("document.querySelector('.rh-config-control .smart-pill').click()")
        self.wait_for("document.activeElement.matches('.rh-app-search input')", "打开后应可直接搜索")
        self.assertTrue(self.evaluate("""(()=>{
            const picker=document.querySelector('.rh-app-picker'), rect=picker.getBoundingClientRect();
            const list=picker.querySelector('.rh-config-list'), search=picker.querySelector('input');
            const hit=el=>{const r=el.getBoundingClientRect();return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
            const rows=[...list.querySelectorAll('button')];
            if(rect.left<0 || rect.right>innerWidth || rect.bottom>innerHeight || !hit(search) ||
               list.scrollHeight<=list.clientHeight || !hit(rows[0])) return false;
            list.scrollTop=list.scrollHeight;
            return hit(rows.at(-1)) && hit(search) && rows.every(row=>{
                const box=row.getBoundingClientRect(), label=row.querySelector('span').getBoundingClientRect();
                return label.top>=box.top && label.bottom<=box.bottom && row.scrollWidth<=row.clientWidth;
            });
        })()"""))
        for query, expected in [("voice", ["app:71101"]), ("71105", ["app:71105"]), ("无此应用", []),
                                ("", ["app:" + app["id"] for app in apps])]:
            self.assertEqual(self.evaluate("""(query=>{
                const picker=document.querySelector('.rh-app-picker'), input=picker.querySelector('input');
                input.value=query; input.dispatchEvent(new Event('input',{bubbles:true}));
                return [[...picker.querySelectorAll('button')].filter(b=>b.offsetHeight).map(b=>b.dataset.smartValue),
                        !!picker.querySelector('.rh-app-empty').offsetHeight, settings.rhConfigKey];
            })(""" + json.dumps(query) + ")"), [expected, not expected, "app:71100"])
        self.cdp("Input.dispatchKeyEvent", {"type":"keyDown", "key":"ArrowDown", "code":"ArrowDown"})
        self.assertTrue(self.evaluate("document.activeElement.matches('.rh-entry-option.active')"))
        self.cdp("Input.dispatchKeyEvent", {"type":"keyDown", "key":"Escape", "code":"Escape"})
        self.assertTrue(self.evaluate("document.activeElement.matches('.rh-config-control .smart-pill[aria-expanded=false]')"))
        # 同一节点的延迟刷新可能落在点击与下一帧之间，也可能在用户输入之后完成。
        self.evaluate("document.querySelector('.rh-config-control .smart-pill').click(); renderDynamicParams()")
        self.wait_for("document.activeElement.matches('.rh-app-search input')", "重绘后应可直接搜索")
        self.assertTrue(self.evaluate("""(()=>{
            const input=document.activeElement;
            input.value='7110';
            input.dispatchEvent(new Event('input',{bubbles:true}));
            const list=document.querySelector('.rh-config-list');
            list.scrollTop=48;
            const top=list.scrollTop;
            renderDynamicParams();
            return top>0 && document.activeElement.matches('.rh-app-search input') &&
                document.activeElement.value==='7110' && document.querySelector('.rh-config-list').scrollTop===top;
        })()"""), "重绘应保留搜索词、焦点和列表位置")
        self.evaluate("document.querySelector('.rh-entry-option[data-smart-value=\"app:71101\"]').click()")
        self.wait_for("""(()=>{
            const label=document.querySelector('.rh-config-control .smart-pill .sub');
            return settings.rhConfigKey==='app:71101' && label?.textContent.includes('Voice Cloning') &&
                label.scrollWidth<=label.clientWidth && label.scrollHeight<=label.clientHeight;
        })()""", "选中后应完整显示长名称")

    def test_mai_versions_share_one_family_and_keep_exact_selection(self):
        from main import build_model_capability_catalog
        from provider_fixture import configured_providers

        state = type(self).state
        provider = next(p for p in configured_providers() if p["id"] == "ai-money")
        provider["name"] = "laohu"
        state["providers"] = [provider]
        state["capability_catalog"] = build_model_capability_catalog([provider])
        ids = {o["catalog_model_id"]: o["option_id"] for o in state["capability_catalog"]["options"]}
        state["canvas"]["nodes"] = [{
            "id": "mai", "type": "smart-image-generator", "title": "MAI", "x": 320, "y": 80,
            "runSettings": {"engine": "api", "apiKind": "image", "provider_id": "ai-money",
                            "model": "mai-image-2-6-flash", "imageFamilyId": "series-image-mai-image"},
            "modelSelection": {"schema_version": 2, "option_id": ids["mai-image-2-6-flash"],
                               "connection_id": "ai-money", "operation": "text_or_reference_to_image", "parameters": {}},
        }]
        self.cdp("Page.navigate", {"url": f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id=canvas-settings"})
        self.wait_for("!!document.querySelector('.image-node[data-id=mai]')", "旧节点未加载")
        # 同一测试类共用 Chrome，隔离手动换模型写入的最近使用记录。
        previous = self.evaluate("localStorage.getItem(RECENT_SMART_SETTINGS_KEY)")
        self.addCleanup(self.evaluate, "localStorage.removeItem(RECENT_SMART_SETTINGS_KEY)" if previous is None
                        else f"localStorage.setItem(RECENT_SMART_SETTINGS_KEY, {json.dumps(previous)})")
        self.evaluate("document.querySelector('.image-node[data-id=mai]').click()")
        self.wait_for("!!document.querySelector('.capability-model-picker-pill')", "图片模型列表未加载")
        self.evaluate("document.querySelector('.capability-model-picker-pill').click()")
        result = self.evaluate("""(()=>{
            const stage=name=>[...dynamicParams.querySelectorAll('button[data-capability-picker-stage='+name+']')]
                .filter(b=>!b.hidden);
            const labels=name=>stage(name).map(b=>b.getAttribute('aria-label'));
            const families=labels('family'), modes=labels('variant'), selected=activeSettingsSubject().modelSelection.option_id;
            const input=dynamicParams.querySelector('[data-capability-picker-search]');
            input.value='mai-image-2-7-flash';
            input.dispatchEvent(new Event('input',{bubbles:true}));
            return {families,modes,selected,filtered:['family','platform','variant'].map(labels)};
        })()""")
        self.assertEqual(result["families"].count("MAI Image"), 1)
        self.assertTrue(self.evaluate("""(() => {
            const option = dynamicParams.querySelector('button[data-capability-picker-stage=variant]:not([hidden])');
            const rate = option.querySelector('[data-laohu-rate]').textContent;
            return !!rate && option.getAttribute('aria-description') === rate;
        })()"""))
        self.assertCountEqual(result["modes"], ["2.6", "2.6 Flash", "2.7", "2.7 Flash"])
        self.assertEqual(result["selected"], ids["mai-image-2-6-flash"])
        self.assertEqual(result["filtered"], [["MAI Image"], ["laohu"], ["2.7 Flash"]])
        self.evaluate("dynamicParams.querySelector('button[data-capability-picker-stage=variant]:not([hidden])').click()")
        self.assertEqual(self.evaluate("[settings.model,activeSettingsSubject().modelSelection.option_id]"),
                         ["mai-image-2-7-flash", ids["mai-image-2-7-flash"]])

    def test_happywan_video_picker_and_management_modes(self):
        from main import _build_model_management_catalog, build_model_capability_catalog
        from provider_fixture import configured_providers
        from laohu_protocols import HAPPYWAN_MODELS

        state = type(self).state
        provider = next(p for p in configured_providers() if p["id"] == "ai-money")
        provider["name"] = "laohu"
        state["providers"] = [provider]
        state["capability_catalog"] = build_model_capability_catalog([provider])
        state["management_catalog"] = _build_model_management_catalog([provider])
        state["options"] = state["management_catalog"]["options"]
        selected = next(o for o in state["options"] if o["catalog_model_id"] == "happywan-standard-t2v")
        state["canvas"]["nodes"] = [{
            "id": "happy", "type": "smart-video-generator", "title": "HappyWan", "x": 320, "y": 80,
            "runSettings": {"engine":"api", "apiKind":"video", "videoProvider":"ai-money",
                            "videoModel":selected["catalog_model_id"], "videoFamilyId":"series-video-happywan"},
            "modelSelection": {"schema_version":2, "option_id":selected["option_id"], "connection_id":"ai-money",
                               "operation":selected["operation"], "parameters":{}},
        }]
        inspect_picker = """(()=>{
            selectedId='happy';updateComposer();
            document.querySelector('.capability-model-picker-pill').click();
            const input=dynamicParams.querySelector('[data-capability-picker-search]');
            input.value='Happy Wan';input.dispatchEvent(new Event('input',{bubbles:true}));
            const labels=name=>[...dynamicParams.querySelectorAll('button[data-capability-picker-stage='+name+']')]
                .filter(b=>!b.hidden).map(b=>b.getAttribute('aria-label'));
            return [labels('family'),labels('platform'),labels('variant')];
        })()"""
        self.cdp("Page.navigate", {"url": f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id=canvas-settings"})
        self.wait_for("!!document.querySelector('.image-node[data-id=happy]')", "视频节点未加载")
        families, platforms, modes = self.evaluate(inspect_picker)
        self.assertEqual((families, platforms), (["HappyWan"], ["laohu"]))
        self.assertCountEqual(modes, [o["display_mode"].replace("Standard", "标准") for o in state["options"]
                                      if o["catalog_model_id"] in HAPPYWAN_MODELS and o["operation"] == "text_to_video"])
        candidates = self.evaluate("""[ {image:1}, {image:2}, {video:1}, {audio:1} ].map(counts=>{
            const mode=counts.image===1?'image2video':'multimodal2video';
            const roles=counts.image?{reference:counts.image}:counts.video?{source_video:1}:{reference_audio:1};
            const families=capabilityFamiliesAcrossEnabledProviders('video_generation',{text:1,...counts},'',
                {prompt:1,...roles},{__execution_mode:mode});
            return families.find(f=>f.family_id==='series-video-happywan')?.variants.map(v=>v.model_id) || [];
        })""")
        for index, matches in enumerate(candidates):
            suffixes = ('-i2v','-r2v') if index < 2 else ('-r2v',)
            self.assertCountEqual(matches, [m for m in HAPPYWAN_MODELS if m.endswith(suffixes)])
        defaults = self.evaluate("""capabilityParameterValues(
            capabilityProfileFor('ai-money','happywan-prime-r2v','video_generation'), {})""")
        self.assertEqual(defaults, dict(reference_task_type='reference', duration=5, aspect_ratio='adaptive',
                                        resolution='720p', generate_audio=True))
        self.open_settings_canvas()
        self.wait_for("document.getElementById('canvasSettingsCanvasFrame').contentWindow.eval("
                      "'typeof nodes!==\"undefined\"&&nodes.length===1&&canvasModelManagementCatalog.options.length>0')",
                      "模型管理目录未加载")
        families, platforms, modes = self.frame_eval(inspect_picker)
        self.assertEqual((families, platforms), (["HappyWan"], ["laohu"]))
        self.assertCountEqual(modes, [o["display_mode"].replace("Standard", "标准") for o in state["options"] if o["catalog_model_id"] in HAPPYWAN_MODELS])

    def test_api_settings_shows_one_kling_family_with_distinct_modes_and_sites(self):
        from main import _build_model_management_catalog, build_model_capability_catalog
        from provider_fixture import configured_providers

        state = type(self).state
        runninghub = next(item for item in state["providers"] if item["id"] == "runninghub")
        runninghub["rh_regions"]["cn"]["enabled"] = True
        laohu = next(item for item in configured_providers() if item["id"] == "ai-money")
        selected_id = "kling-lip-sync-video"
        state["providers"] = [runninghub, laohu]
        state["capability_catalog"] = build_model_capability_catalog(state["providers"])
        state["management_catalog"] = _build_model_management_catalog(state["providers"])
        options = state["management_catalog"]["options"]
        state["options"] = options
        selected = next(option for option in options if option["catalog_model_id"] == selected_id)
        state["canvas"]["nodes"] = [{
            "id": "kling-fixture", "type": "smart-video-generator", "title": "可灵对口型", "x": 320, "y": 80,
            "runSettings": {"engine": "api", "apiKind": "video", "videoProvider": "ai-money",
                            "videoModel": selected_id, "videoFamilyId": "series-video-kling"},
            "modelSelection": {"schema_version": 2, "option_id": selected["option_id"], "connection_id": "ai-money",
                               "operation": selected["operation"], "parameters": {}},
        }]
        self.open_settings_canvas()
        self.wait_for("document.getElementById('canvasSettingsCanvasFrame').contentWindow.eval("
                      "'typeof nodes!==\"undefined\"&&nodes.length===1&&canvasModelManagementCatalog.options.length>0')",
                      "API 设置画布未读取管理目录")
        self.frame_eval("selectedId='kling-fixture';updateComposer();true")
        self.frame_eval("document.querySelector('.capability-model-picker-pill').click();true")
        observed = self.frame_eval("""(()=>{
            const stage=(name)=>Array.from(dynamicParams.querySelectorAll(
                '[data-capability-picker-stage='+name+'] [data-capability-picker-option]'));
            return {families:stage('family').map(item=>item.getAttribute('aria-label')),
                platforms:stage('platform').map(item=>item.getAttribute('aria-label')),
                modes:stage('variant').map(item=>[item.getAttribute('aria-label'),item.dataset.capabilityPickerOptionId]),
                selected:activeSettingsSubject().modelSelection.option_id};
        })()""")
        self.assertEqual(observed["families"].count("Kling"), 1)
        self.assertIn("RunningHub · AI", observed["platforms"])
        self.assertIn("RunningHub · CN", observed["platforms"])
        self.assertIn(selected["option_id"], [option_id for _, option_id in observed["modes"]])
        self.assertTrue(any("文生视频" in label for label, _ in observed["modes"]))
        self.assertEqual(observed["selected"], selected["option_id"])

    def test_formal_canvas_picker_keeps_model_and_parameter_order_read_only(self):
        # 旧版本只保存了节点布局；打开模型选择器时必须补齐新偏好映射，不能因缺 modelOrder 崩溃。
        type(self).state["personalization"] = {
            "version": 1, "reset_epoch": 0,
            "executionLayouts": {"image_generation::fixture-provider::fixture-image-family::fixture-image-a": {"width": "full"}},
        }
        canvas_url = f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id=canvas-settings"
        ready_expression = (
            f"location.href==={json.dumps(canvas_url)}&&document.readyState==='complete'&&"
            "!!document.getElementById('world')&&typeof loadSmartCanvasPersonalization==='function'&&"
            "Array.from(document.scripts).some(script=>{try{return new URL(script.src,location.href).pathname==='/static/js/smart-canvas.js'}catch(e){return false}})&&"
            "typeof canvas!=='undefined'&&canvas?.id==='canvas-settings'&&"
            "typeof SmartNodeContract!=='undefined'&&Number(canvas.node_schema_version)===SmartNodeContract.SCHEMA_VERSION&&"
            "typeof smartNodeMigrationPending!=='undefined'&&!smartNodeMigrationPending&&"
            "typeof canvasSyncInFlight!=='undefined'&&!canvasSyncInFlight&&"
            "typeof canvasSyncSaveQueued!=='undefined'&&!canvasSyncSaveQueued"
        )
        self.evaluate("document.body.innerHTML='<div id=\"world\"></div>';true")
        self.assertTrue(self.evaluate("document.readyState==='complete'&&!!document.getElementById('world')"),
                        "模拟的旧 about:blank 文档应满足原就绪判断")
        self.assertFalse(self.evaluate(ready_expression),
                         "模拟的旧文档不得满足绑定目标 URL、脚本及画布身份的就绪判断")
        canvas_snapshot_gate = threading.Event()
        type(self).state["delayed_api"] = {"/api/canvases/canvas-settings": canvas_snapshot_gate}
        type(self).state["delayed_api_started"].clear()
        type(self).state["delayed_api_started_paths"] = []
        navigation = self.cdp("Page.navigate", {"url": canvas_url})
        self.assertFalse(navigation.get("errorText"), f"普通画布页导航失败：{navigation}")
        try:
            self.wait_for(
                f"location.href==={json.dumps(canvas_url)}&&document.readyState==='complete'&&!!document.getElementById('world')&&"
                "typeof loadSmartCanvasPersonalization==='function'&&Array.from(document.scripts).some(script=>{try{return new URL(script.src,location.href).pathname==='/static/js/smart-canvas.js'}catch(e){return false}})",
                lambda: "普通画布页没有完成目标文档及共享脚本加载：" + str(self.evaluate(
                    "JSON.stringify({url:location.href,readyState:document.readyState,world:!!document.getElementById('world'),loader:typeof loadSmartCanvasPersonalization,scripts:[...document.scripts].filter(item=>item.src.includes('smart-canvas.js')).map(item=>item.src)})"
                )))
            self.assertTrue(type(self).state["delayed_api_started"].wait(timeout=8),
                            "普通画布页没有开始读取共享画布快照")
            self.assertIn("/api/canvases/canvas-settings", type(self).state["delayed_api_started_paths"])
            self.assertFalse(self.evaluate(ready_expression),
                             "共享画布 GET 被阻塞时，目标 canvas 身份尚未准备好，不应进入只读交互")
            self.evaluate("window.__formalCanvasReady=false;window.addEventListener('canvas-ready',()=>{window.__formalCanvasReady=true;},{once:true});true")
            canvas_snapshot_gate.set()
            self.wait_for(ready_expression + "&&window.__formalCanvasReady===true",
                          lambda: "普通画布页没有应用目标快照并完成 canvas-ready：" + str(self.evaluate(
                              "JSON.stringify({url:location.href,readyState:document.readyState,ready:window.__formalCanvasReady===true,canvas:{id:typeof canvas==='undefined'?null:canvas?.id,schema:typeof canvas==='undefined'?null:canvas?.node_schema_version,contract:typeof SmartNodeContract==='undefined'?null:SmartNodeContract.SCHEMA_VERSION,migrationPending:typeof smartNodeMigrationPending==='undefined'?null:smartNodeMigrationPending,inFlight:typeof canvasSyncInFlight==='undefined'?null:canvasSyncInFlight,saveQueued:typeof canvasSyncSaveQueued==='undefined'?null:canvasSyncSaveQueued},navigation:performance.getEntriesByType('navigation').map(item=>({name:item.name,type:item.type,domComplete:Math.round(item.domComplete),loadEventEnd:Math.round(item.loadEventEnd)}))})"
                          )))
        finally:
            canvas_snapshot_gate.set()
            type(self).state["delayed_api"].pop("/api/canvases/canvas-settings", None)
        self.assertGreater(type(self).state["canvas_get_responses"], 0,
                           "canvas-ready 必须发生在共享画布 GET 响应完成之后")
        startup_contract = {
            "/api/smart-canvas/personalization", "/api/config", "/api/model-capabilities",
        }
        deadline = time.time() + 8
        while time.time() < deadline and not startup_contract.issubset(set(type(self).state["api_responses"])):
            time.sleep(0.03)
        self.assertTrue(startup_contract.issubset(set(type(self).state["api_responses"])),
                        "目标画布启动所需的个性化、配置和能力请求必须由隔离服务端完整响应；"
                        f"requests={type(self).state['api_requests']}，responses={type(self).state['api_responses']}")
        self.wait_for("document.documentElement.dataset.canvasSettings!=='true'",
                      "正式画布不能进入设置管理模式")
        deadline = time.time() + 8
        while time.time() < deadline and type(self).state["personalization_get_responses"] == 0:
            time.sleep(0.03)
        self.assertGreater(type(self).state["personalization_get_responses"], 0,
                           "正式画布交互前应读取服务端旧形状个性化偏好；"
                           f"page={self.evaluate('JSON.stringify({url:location.href,readyState:document.readyState,canvasId:canvas?.id||null,loader:{type:typeof loadSmartCanvasPersonalization,name:typeof loadSmartCanvasPersonalization===\"function\"?loadSmartCanvasPersonalization.name:null,scripts:[...document.scripts].filter(item=>item.src.includes(\"smart-canvas.js\")).map(item=>item.src)},apiResources:performance.getEntriesByType(\"resource\").filter(item=>item.name.includes(\"/api/\")).map(item=>({name:item.name,status:item.responseStatus}))})')}，"
                           f"apiRequestCount={len(type(self).state['api_requests'])}，"
                           f"apiRequests={type(self).state['api_requests'][-30:]}，"
                           f"personalizationResponseCount={type(self).state['personalization_get_responses']}")
        self.wait_for("Boolean(smartCanvasPersonalization&&smartCanvasPersonalization.modelOrder&&"
                      "smartCanvasPersonalization.parameterOptionOrder&&smartCanvasPersonalization.parameterPresentation)",
                      lambda: "旧形状偏好未被安全归一化：" + str(self.evaluate("JSON.stringify({prefs:smartCanvasPersonalization,modelOrder:smartCanvasPersonalization?.modelOrder})")))
        self.evaluate("document.getElementById('shell').dispatchEvent(new MouseEvent('dblclick',{bubbles:true,clientX:760,clientY:320}));true")
        self.wait_for("!!document.querySelector('.create-menu.open')", "空白画布双击没有打开添加菜单")
        self.evaluate("document.querySelector('[data-create-type=\\\"image-generator\\\"]').click();true")
        self.wait_for("!!document.querySelector('.image-node')", "添加菜单没有创建图片节点")
        self.wait_for("!!document.querySelector('[data-capability-model-picker] .capability-model-picker-pill')",
                      lambda: "正式图片节点选择器未挂载：" + str(self.evaluate("JSON.stringify({node:document.querySelector('.image-node')?.outerHTML?.slice(0,1200),body:document.body.innerText.slice(0,300)})")))
        deadline = time.time() + 12
        while time.time() < deadline:
            page_state = json.loads(self.evaluate(
                "JSON.stringify({revision:canvas?.revision,nodes:canvas?.nodes?.length,inFlight:canvasSyncInFlight,queued:canvasSyncSaveQueued,blocked:canvasSyncSaveBlocked})"
            ))
            if type(self).state["canvas"]["nodes"] and not page_state["inFlight"] and not page_state["queued"]:
                break
            time.sleep(0.03)
        self.assertTrue(type(self).state["canvas"]["nodes"], "新增节点应先按正常画布链路持久化")
        self.assertFalse(page_state["inFlight"] or page_state["queued"],
                         f"新增节点请求尚未完成：页面={page_state}，服务端 revision={type(self).state['canvas']['revision']}")
        quiet_since = time.time()
        settle_deadline = quiet_since + 12
        last_write_count = len(type(self).state["writes"])
        while time.time() - quiet_since < 0.6 and time.time() < settle_deadline:
            page_state = json.loads(self.evaluate(
                "JSON.stringify({inFlight:canvasSyncInFlight,queued:canvasSyncSaveQueued})"
            ))
            if page_state["inFlight"] or page_state["queued"]:
                quiet_since = time.time()
            if len(type(self).state["writes"]) != last_write_count:
                last_write_count = len(type(self).state["writes"])
                quiet_since = time.time()
            time.sleep(0.03)
        self.assertGreaterEqual(time.time() - quiet_since, 0.6,
                                f"新增节点保存未能稳定：页面={page_state}，服务端revision={type(self).state['canvas']['revision']}，writes={len(type(self).state['writes'])}")
        self.assertFalse(page_state["inFlight"] or page_state["queued"],
                         f"建立只读基线前仍有保存请求：{page_state}")
        # 建立只读检查基线：schema 初始化和新增节点保存属于测试准备，不属于候选浏览。
        type(self).state["writes"].clear()
        self.evaluate("window.__canvasTestErrors=[];window.addEventListener('error',event=>window.__canvasTestErrors.push(event.message||'unknown error'))")
        self.evaluate("document.querySelector('[data-capability-model-picker] .capability-model-picker-pill').click();true")
        self.wait_for("!!document.querySelector('[data-capability-picker-stage=variant] [data-capability-picker-option]')",
                      "正式候选模式没有渲染")
        self.evaluate("document.querySelector('[data-capability-picker-stage=variant] [data-capability-picker-option]').click();true")
        self.wait_for("document.querySelector('[data-capability-model-picker] .capability-model-picker-pill')?.getAttribute('aria-expanded')==='false'",
                      lambda: "正式画布选择运行模式后应保持原有自动收起行为：" + str(self.evaluate("JSON.stringify({url:location.href,manager:isCanvasSettingsMode,pickers:[...document.querySelectorAll('[data-capability-model-picker]')].map(p=>({connected:p.isConnected,pinned:p.classList.contains('pinned'),subject:p.dataset.capabilitySubjectId,pill:p.querySelector(':scope > .capability-model-picker-pill')?.getAttribute('aria-expanded'),pillConnected:p.querySelector(':scope > .capability-model-picker-pill')?.isConnected})),errors:window.__canvasTestErrors,dynamicNode:dynamicParams?.dataset.smartNodeId,active:activeSettingsSubject()?.id,preferences:smartCanvasPersonalization,model:settings.model,selection:selectedNode()?.modelSelection,toast:document.querySelector('.toast')?.innerText})")))
        self.assertFalse(self.evaluate("window.__canvasTestErrors||[]"), "旧形状偏好不能使模型选择器渲染抛错")
        self.assertEqual(self.evaluate("JSON.stringify({canvasSettings:document.documentElement.dataset.canvasSettings||'',handles:document.querySelectorAll('[data-preference-sort-handle],[data-capability-option-sort-handle],[data-parameter-presentation-order-handle]').length,stages:[...new Set([...document.querySelectorAll('[data-capability-picker-stage]')].map(item=>item.dataset.capabilityPickerStage))]})"),
                         '{"canvasSettings":"","handles":0,"stages":["family","platform","variant"]}')
        quiet_since = time.time()
        last_write_count = 0
        deadline = quiet_since + 2
        while time.time() < deadline:
            write_count = len(type(self).state["writes"])
            if write_count != last_write_count:
                last_write_count = write_count
                quiet_since = time.time()
            elif time.time() - quiet_since >= 0.6:
                break
            time.sleep(0.03)
        presentation_writes=[item for item in type(self).state["writes"] if item[1]=="/api/smart-canvas/personalization"]
        self.assertFalse(presentation_writes, "正式候选浏览不能写入管理专用的模型/参数展示偏好")

    def test_management_variant_selection_keeps_picker_open(self):
        self.open_settings_canvas()
        frame = "document.getElementById('canvasSettingsCanvasFrame').contentWindow"
        self.frame_eval("document.getElementById('shell').dispatchEvent(new MouseEvent('dblclick',{bubbles:true,clientX:760,clientY:320}));true")
        self.wait_for(f"{frame}.document.querySelector('.create-menu.open')!==null", "空白画布双击没有打开添加菜单")
        self.frame_eval("document.querySelector('[data-create-type=\\\"image-generator\\\"]').click();true")
        self.wait_for(f"{frame}.document.querySelector('[data-capability-model-picker] .capability-model-picker-pill')!==null",
                      "管理画布没有创建图片节点")
        self.frame_eval("document.querySelector('[data-capability-model-picker] .capability-model-picker-pill').click();true")
        self.wait_for(f"{frame}.document.querySelector('[data-capability-picker-stage=variant] [data-capability-picker-option]')!==null",
                      "管理画布没有显示运行模式")
        self.frame_eval("document.querySelector('[data-capability-picker-stage=variant] [data-capability-picker-option]').click();true")
        self.wait_for(f"{frame}.document.querySelector('[data-capability-model-picker] .capability-model-picker-pill')?.getAttribute('aria-expanded')==='true'",
                      "canvas-settings 管理模式选择运行模式后必须保留四栏选择器")

    def test_unchanged_focus_refresh_preserves_open_picker_dom_and_browsing_state(self):
        # 增加真实目录项，让运行模式栏确实可滚动；该目录在刷新前后保持字节级等价。
        for index in range(8):
            extra = json.loads(json.dumps(type(self).state["options"][0]))
            extra.update({
                "option_id": f"fixture-refresh-{index}",
                "catalog_model_id": f"fixture-refresh-model-{index}",
                "display_mode": f"refresh-state 测试模式 {index}", "variant_id": f"fixture-refresh-v{index}",
                "enabled": True,
            })
            type(self).state["options"].append(extra)
        self.open_settings_canvas()
        frame = "document.getElementById('canvasSettingsCanvasFrame').contentWindow"
        self.frame_eval("document.getElementById('shell').dispatchEvent(new MouseEvent('dblclick',{bubbles:true,clientX:760,clientY:320}));true")
        self.wait_for(f"{frame}.document.querySelector('.create-menu.open')!==null", "空白画布双击没有打开添加菜单")
        self.frame_eval("document.querySelector('[data-create-type=\\\"image-generator\\\"]').click();true")
        self.wait_for(f"{frame}.document.querySelector('[data-capability-model-picker] .capability-model-picker-pill')!==null",
                      "图片节点没有展示共享模型选择器")
        self.frame_eval("document.querySelector('[data-capability-model-picker] .capability-model-picker-pill').click();true")
        self.wait_for(f"{frame}.document.querySelector('[data-capability-picker-stage=variant] [data-capability-picker-option]')!==null",
                      "运行模式目录没有渲染")
        self.frame_eval("""(() => {
          const picker=document.querySelector('[data-capability-model-picker]');
          const search=picker.querySelector('[data-capability-picker-search]');
          const list=picker.querySelector('[data-capability-picker-stage="variant"] [data-capability-picker-options]');
          search.value='refresh-state'; search.dispatchEvent(new Event('input',{bubbles:true})); search.focus();
          list.scrollTop=Math.max(1,list.scrollHeight-list.clientHeight);
          window.__refreshBrowseBaseline={picker,search,list,scrollTop:list.scrollTop,active:document.activeElement,activeSearch:false};
          const rect=search.getBoundingClientRect();
          window.__refreshSearchRect={left:rect.left,top:rect.top,width:rect.width,height:rect.height};
          const original=refreshSmartConfigFromSettings;
          refreshSmartConfigFromSettings=async(...args)=>{
            window.__focusRefreshPromise=Promise.resolve().then(()=>original(...args)).then(()=>{
              window.__focusRefreshDone=true;
            },error=>{
              window.__focusRefreshError=String(error?.message||error);
              window.__focusRefreshDone=true;
            });
            return window.__focusRefreshPromise;
          };
          window.__focusRefreshDone=false;
          return true;
        })()""")
        self.scroll_frame_into_outer_view()
        click_point = json.loads(self.evaluate(
            "JSON.stringify((()=>{const frame=document.getElementById('canvasSettingsCanvasFrame');"
            "const outer=frame.getBoundingClientRect();const inner=frame.contentWindow.__refreshSearchRect;"
            "return {x:outer.left+inner.left+inner.width/2,y:outer.top+inner.top+inner.height/2}})())"
        ))
        for params in (
            {"type": "mouseMoved", "x": click_point["x"], "y": click_point["y"]},
            {"type": "mousePressed", "x": click_point["x"], "y": click_point["y"], "button": "left", "clickCount": 1},
            {"type": "mouseReleased", "x": click_point["x"], "y": click_point["y"], "button": "left", "clickCount": 1},
        ):
            self.cdp("Input.dispatchMouseEvent", params)
        focused = self.frame_eval("window.__refreshBrowseBaseline.activeSearch=document.activeElement===window.__refreshBrowseBaseline.search;window.__refreshBrowseBaseline.activeElement=document.activeElement?.outerHTML?.slice(0,160)||'';window.__refreshBrowseBaseline.activeSearch")
        self.assertTrue(focused, self.frame_eval("JSON.stringify({active:document.activeElement?.outerHTML?.slice(0,160),search:window.__refreshBrowseBaseline?.search?.outerHTML})"))
        self.frame_eval("window.__focusRefreshDone=false;window.__focusRefreshError='';lastConfigRefreshAt=Date.now()-5000;window.addEventListener('focus',()=>{window.__focusListenerObserved=true;},{once:true});window.dispatchEvent(new Event('focus'));true")
        self.wait_for(f"{frame}.__focusRefreshDone===true", lambda: "焦点刷新没有完成：" + str(self.frame_eval("JSON.stringify({listener:window.__focusListenerObserved,done:window.__focusRefreshDone,error:window.__focusRefreshError||'',active:document.activeElement?.outerHTML?.slice(0,160),requests:window.__refreshBrowseBaseline?.picker?.isConnected})")))
        self.assertFalse(self.frame_eval("window.__focusRefreshError||''"), "无变化焦点刷新不应失败")
        state = json.loads(self.frame_eval("JSON.stringify((()=>{const b=window.__refreshBrowseBaseline;const p=document.querySelector('[data-capability-model-picker]');const s=p?.querySelector('[data-capability-picker-search]');const l=p?.querySelector('[data-capability-picker-stage=variant] [data-capability-picker-options]');return {samePicker:b.picker===p,sameSearch:b.search===s,sameList:b.list===l,scrollTop:l?.scrollTop,expectedScrollTop:b.scrollTop,search:s?.value,activeSearch:document.activeElement===s,baselineActiveSearch:b.activeSearch,pinned:p?.classList.contains('pinned')}})())"))
        self.assertTrue(state["samePicker"], state)
        self.assertTrue(state["sameSearch"], state)
        self.assertTrue(state["sameList"], state)
        self.assertEqual(state["scrollTop"], state["expectedScrollTop"], state)
        self.assertEqual(state["search"], "refresh-state", state)
        self.assertTrue(state["baselineActiveSearch"], state)
        self.assertEqual(state["activeSearch"], state["baselineActiveSearch"], state)
        self.assertTrue(state["pinned"], state)
        self.assertGreater(state["expectedScrollTop"], 0, state)

    def test_catalog_revalidation_reuses_unchanged_data_and_detects_profile_edits(self):
        state = type(self).state
        state["catalog_reads"] = []
        self.open_settings_canvas()
        self.frame_eval("loadConfig()")
        state["catalog_reads"].clear()
        same = self.frame_eval("loadConfig()")
        self.assertFalse(same["catalogChanged"] or same["managementCatalogChanged"])
        paths = ["/api/model-capabilities", "/api/studio/canvas/model-management-catalog"]
        self.assertCountEqual(state["catalog_reads"], [(path,304) for path in paths])
        state["catalog_reads"].clear()
        # A label can change without changing the option IDs or selection revision.
        state["options"][0]["display_mode"] = "updated mode"
        changed = self.frame_eval("loadConfig()")
        self.assertTrue(changed["catalogChanged"] and changed["managementCatalogChanged"])
        self.assertCountEqual(state["catalog_reads"], [(path,200) for path in paths])
        self.assertEqual(self.frame_eval("modelCapabilityCatalog.providers[0].models[0].display_mode"), "updated mode")

    def test_management_directory_starts_while_formal_catalog_is_pending(self):
        gate = threading.Event()
        state = type(self).state
        state["delayed_api"] = {"/api/model-capabilities": gate}
        try:
            self.open_settings_canvas(wait_for_providers=False)
            deadline = time.monotonic() + 3
            while not state["catalog_gets"] and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertGreater(state["catalog_gets"], 0)
        finally:
            gate.set()

    def test_result_catalog_is_only_requested_when_results_are_visible(self):
        self.open_settings_canvas()
        self.wait_for("document.getElementById('canvasSettingsCanvasFrame').contentWindow.eval('!!canvas && !!canvasSyncBase')",
                      "等待画布实际快照")
        self.assertNotIn("/api/results", type(self).state["api_requests"])
        self.frame_eval("toggleAssetLibrary(true);document.querySelector('[data-asset-tab=result]').click();true")
        self.wait_for("document.getElementById('canvasSettingsCanvasFrame').contentDocument"
                      ".querySelector('[data-asset-id=result-fixture]')?.textContent.includes('已保存的结果')",
                      "打开生成结果后应显示服务端结果")

    def test_canvas_screen_load_does_not_wait_for_auxiliary_workflows_or_assets(self):
        state = type(self).state
        workflow_gate = threading.Event()
        asset_gate = threading.Event()
        state["delayed_api"] = {"/api/workflows": workflow_gate, "/api/asset-library": asset_gate}
        try:
            self.cdp("Page.navigate", {"url": f"http://127.0.0.1:{self.port}/static/api-settings.html"})
            self.wait_for("document.readyState==='complete'&&!!document.getElementById('canvasModelsNav')",
                          "API 设置页没有加载")
            self.evaluate("document.getElementById('canvasModelsNav').click();true")
            self.wait_for("(()=>{const f=document.getElementById('canvasSettingsCanvasFrame');return !!f&&!f.hidden&&f.contentWindow?.location?.pathname==='/static/smart-canvas.html'&&!!f.contentWindow.document.getElementById('world')})()",
                          "管理画布 iframe 没有挂载")
            deadline = time.time() + 8
            if "/api/workflows" not in state["delayed_api_started_paths"]:
                while time.time() < deadline and "/api/workflows" not in state["delayed_api_started_paths"]:
                    time.sleep(0.03)
            self.assertIn("/api/workflows", state["delayed_api_started_paths"], state["api_requests"])
            self.wait_for(
                "(()=>{const f=document.getElementById('canvasSettingsCanvasFrame');const w=f?.contentWindow;return Boolean(w?.location?.search.includes('id=canvas-settings')&&w?.document.querySelector('#world')&&w?.document.querySelector('#smartTitle')&&w?.document.querySelector('#runBtn'))})()",
                lambda: "辅助接口仍被挂起时，画布首屏未达到可操作状态：" + str(self.evaluate(
                    "JSON.stringify((()=>{const f=document.getElementById('canvasSettingsCanvasFrame');const w=f?.contentWindow;return {requests:" +
                    json.dumps(state["api_requests"]) + ",url:w?.location?.href||'',mode:w?.document.documentElement.dataset.canvasMode||'',world:!!w?.document.querySelector('#world'),title:!!w?.document.querySelector('#smartTitle'),run:!!w?.document.querySelector('#runBtn'),body:w?.document.body?.innerText.slice(0,300)}})())"
                )), timeout=8,
            )
            canvas_response_deadline = time.time() + 4
            while time.time() < canvas_response_deadline and state["canvas_get_responses"] == 0:
                time.sleep(0.02)
            self.assertGreater(state["canvas_get_responses"], 0,
                               "辅助请求未完成时，首屏必须已收到共享画布标准 GET 响应")
            self.frame_eval("document.getElementById('shell').dispatchEvent(new MouseEvent('dblclick',{bubbles:true,clientX:760,clientY:320}));true")
            self.wait_for("document.getElementById('canvasSettingsCanvasFrame').contentWindow.document.querySelector('.create-menu.open')!==null", "辅助请求未完成时画布仍应能响应新建操作")
            self.assertIn("/api/workflows", state["api_requests"])
            self.assertIn("/api/asset-library", state["api_requests"])
            self.assertIn("/api/asset-library", state["delayed_api_started_paths"],
                          "首屏后应并行开始素材目录请求，不应等工作流请求返回")
            self.assertFalse(workflow_gate.is_set())
            self.assertFalse(asset_gate.is_set())
        finally:
            workflow_gate.set()
            asset_gate.set()

    def test_display_order_and_parameter_presentation_do_not_toggle_global_enablement(self):
        self.open_settings_canvas()
        self.wait_for("typeof document.getElementById('canvasSettingsCanvasFrame').contentWindow.saveSmartCanvasPersonalization==='function'",
                      "共享画布个性化函数没有加载")
        before = [item["enabled"] for item in type(self).state["options"]]
        self.frame_eval("smartCanvasPersonalizationStore().modelOrder['image_generation']=['fixture-option-disabled','fixture-option-enabled'];smartCanvasPersonalizationStore().parameterPresentation={'fixture-option-enabled':{'quality':{visible:false,width:'half'}}};saveSmartCanvasPersonalization();true")
        self.wait_for("true", "偏好请求完成", timeout=0.2)
        deadline = time.time() + 4
        while time.time() < deadline and not any(path == "/api/smart-canvas/personalization" for _method, path, _body in type(self).state["writes"]):
            time.sleep(0.03)
        writes = type(self).state["writes"]
        prefs = [body for method, path, body in writes if method == "PUT" and path == "/api/smart-canvas/personalization"]
        self.assertTrue(prefs, writes)
        self.assertEqual(prefs[-1]["modelOrder"]["image_generation"], ["fixture-option-disabled", "fixture-option-enabled"])
        self.assertEqual(prefs[-1]["reset_epoch"], 0)
        self.assertEqual(prefs[-1]["parameterPresentation"]["fixture-option-enabled"]["quality"], {"width": "half"})
        self.assertNotIn("visible", prefs[-1]["parameterPresentation"]["fixture-option-enabled"]["quality"])
        self.assertEqual([item["enabled"] for item in type(self).state["options"]], before)
        self.assertFalse(any(path == "/api/studio/canvas/model-enablement" for _method, path, _body in writes))

    def test_management_picker_enables_one_exact_option_and_updates_normal_candidates(self):
        extra = json.loads(json.dumps(type(self).state["options"][0]))
        extra.update({
            "option_id": "fixture-option-sort-extra", "catalog_model_id": "fixture-image-c",
            "enabled": False, "display_mode": "C 标准模式", "variant_id": "fixture-image-c-v1",
        })
        type(self).state["options"].append(extra)
        type(self).state["personalization"]["parameterPresentation"]["fixture-option-disabled"] = {
            "quality": {"visible": False, "width": "half", "order": 0},
        }
        self.open_settings_canvas()
        outer_frame = self.scroll_frame_into_outer_view()
        deadline = time.time() + 8
        while time.time() < deadline and type(self).state["catalog_gets"] == 0:
            time.sleep(0.03)
        self.assertGreater(type(self).state["catalog_gets"], 0, "管理模式没有请求精确目录")
        self.assertEqual(self.frame_eval("canvasModelManagementCatalog.options.length"), 3)
        frame = "document.getElementById('canvasSettingsCanvasFrame').contentWindow"
        self.frame_eval("fetch('/api/studio/model-options?module_id=canvas&slot_id=image').then(r=>r.json()).then(v=>window.__beforeEnablement=v);true")
        self.wait_for(f"{frame}.__beforeEnablement?.options?.length===1", "普通候选初始状态未排除禁用项")
        before_offered = self.frame_eval("window.__beforeEnablement.options.map(item=>item.catalog_model_id)")
        self.assertEqual(before_offered, ["fixture-image-a"])

        # 通过真实添加菜单创建节点，再按模型、平台、运行模式打开管理第四栏。
        self.frame_eval("document.getElementById('shell').dispatchEvent(new MouseEvent('dblclick',{bubbles:true,clientX:760,clientY:320}));true")
        self.wait_for(f"{frame}.document.querySelector('.create-menu.open')!==null", "空白画布双击没有打开添加菜单")
        self.frame_eval("document.querySelector('[data-create-type=\\\"image-generator\\\"]').click();true")
        self.wait_for(f"{frame}.document.querySelector('.image-node')!==null", "添加菜单没有创建图片生成节点")
        self.wait_for(f"{frame}.document.querySelector('[data-capability-model-picker] .capability-model-picker-pill')!==null",
                      "图片节点没有展示共享模型选择器")
        self.frame_eval("document.querySelector('[data-capability-model-picker] .capability-model-picker-pill').click();true")
        self.wait_for(f"{frame}.document.querySelector('[data-capability-picker-stage=family] [data-capability-picker-option]')!==null",
                      lambda: "管理目录没有渲染模型家族：" + str(self.frame_eval("JSON.stringify({picker:document.querySelector('[data-capability-model-picker]')?.outerHTML,stages:[...document.querySelectorAll('[data-capability-picker-stage]')].map(item=>({stage:item.dataset.capabilityPickerStage,html:item.innerHTML.slice(0,800)})),selected:document.querySelector('.image-node')?.innerText})")))
        self.frame_eval("document.querySelector('[data-capability-picker-stage=family] [data-capability-picker-option]').click();true")
        self.wait_for(f"{frame}.document.querySelector('[data-capability-picker-stage=platform] [data-capability-picker-option]')!==null",
                      "选择家族后没有渲染平台")
        self.frame_eval("document.querySelector('[data-capability-picker-stage=platform] [data-capability-picker-option]').click();true")
        self.wait_for(f"{frame}.document.querySelector('[data-capability-picker-stage=variant] [data-capability-picker-option]')!==null",
                      "选择平台后没有渲染运行模式")
        stage_handles = self.frame_eval("JSON.stringify(Object.fromEntries(['family','platform','variant'].map(stage=>[stage,document.querySelectorAll(`[data-capability-picker-stage=\\\"${stage}\\\"] [data-preference-sort-handle]`).length])))")
        counts = json.loads(stage_handles)
        self.assertEqual((counts["family"], counts["platform"]), (1, 1), counts)
        self.assertGreaterEqual(counts["variant"], 2,
                         self.frame_eval("JSON.stringify({options:[...document.querySelectorAll('[data-capability-picker-stage=variant] button[data-preference-id]')].map(item=>({id:item.dataset.capabilityPickerOptionId,operation:item.dataset.capabilityPickerOperation,text:item.innerText})),models:canvasModelManagementCatalog.catalog.providers.flatMap(p=>p.models).map(p=>({id:p.option_id,model:p.model_id,operation:p.operation}))})"))
        variant_scope = self.frame_eval("document.querySelector('[data-capability-picker-stage=variant] [data-preference-sort-handle]')?.dataset.preferenceScope||''")
        before_variant_order = self.frame_eval("JSON.stringify([...document.querySelectorAll('[data-capability-picker-stage=variant] button[data-preference-id]')].map(item=>item.dataset.preferenceId))")
        before_order = json.loads(before_variant_order)
        self.assertTrue(variant_scope.startswith("variants::image_generation::"), variant_scope)
        self.assertGreaterEqual(len(before_order), 2)
        self.assertEqual(self.frame_eval("document.querySelectorAll('[data-model-order-move],[data-parameter-order-move]').length"), 0)
        self.frame_eval("window.__dragEvents=[];['pointerdown','pointermove','pointerup','pointercancel'].forEach(t=>document.addEventListener(t,e=>window.__dragEvents.push({type:t,x:e.clientX,y:e.clientY,pointerId:e.pointerId,button:e.button,defaultPrevented:e.defaultPrevented,handleScope:e.target?.closest?.('[data-preference-sort-handle]')?.dataset.preferenceScope||'',target:e.target?.outerHTML?.slice(0,100),hit:document.elementFromPoint(e.clientX,e.clientY)?.outerHTML?.slice(0,100)}),true));true")
        drag_coords = self.drag_in_frame(
            '[data-capability-picker-stage="variant"] button[data-preference-id]:first-of-type [data-preference-sort-handle]',
            '[data-capability-picker-stage="variant"] button[data-preference-id]:last-of-type [data-preference-sort-handle]',
        )
        self.wait_for("true", "模式顺序写回完成", timeout=0.2)
        expected_order = before_order[1:] + before_order[:1]
        deadline = time.time() + 4
        while time.time() < deadline:
            saved_orders = [body.get("modelOrder", {}).get(variant_scope)
                            for method, path, body in type(self).state["writes"]
                            if method == "PUT" and path == "/api/smart-canvas/personalization"]
            if saved_orders and saved_orders[-1] == expected_order:
                break
            time.sleep(0.03)
        drag_debug = {
            "coords": drag_coords,
            "events": self.frame_eval("JSON.stringify(window.__dragEvents||[])") ,
            "order": self.frame_eval("JSON.stringify([...document.querySelectorAll('[data-capability-picker-stage=variant] button[data-preference-id]')].map(item=>item.dataset.preferenceId))"),
        }
        self.assertTrue(saved_orders and saved_orders[-1] == expected_order,
                        "候选拖动后未按实际移动顺序保存：" + str(drag_debug))
        clicked = self.frame_eval("(()=>{const option=document.querySelector('[data-capability-picker-stage=variant] [data-capability-picker-option-id=\\\"fixture-option-disabled\\\"]');if(!option)return false;option.click();return true})()")
        self.assertTrue(clicked, "管理目录里的同模型图生图 operation 必须能按 option_id 精确选择试跑")
        toggle_selector = "[data-capability-picker-stage=management] input[data-model-enablement-toggle][data-model-enablement-option-id='fixture-option-disabled']"
        deadline = time.time() + 8
        selected_identity = {}
        while time.time() < deadline:
            selected_identity = json.loads(self.frame_eval("JSON.stringify(nodes.find(n=>n.type==='smart-image-generator')?.modelSelection||{})"))
            persisted = next((item for item in type(self).state["canvas"]["nodes"]
                              if item.get("type") == "smart-image-generator"), {})
            persisted_identity = persisted.get("modelSelection") or {}
            if (selected_identity.get("option_id") == "fixture-option-disabled"
                    and selected_identity.get("operation") == "text_or_reference_to_image"
                    and persisted_identity.get("option_id") == "fixture-option-disabled"
                    and persisted_identity.get("operation") == "text_or_reference_to_image"):
                break
            time.sleep(0.05)
        self.assertEqual((selected_identity.get("option_id"), selected_identity.get("operation")),
                         ("fixture-option-disabled", "text_or_reference_to_image"),
                         "选中运行模式后必须把精确身份写入真实节点对象：" + str(selected_identity))
        persisted = next((item for item in type(self).state["canvas"]["nodes"]
                          if item.get("type") == "smart-image-generator"), {})
        self.assertEqual((persisted.get("modelSelection", {}).get("option_id"),
                          persisted.get("modelSelection", {}).get("operation")),
                         ("fixture-option-disabled", "text_or_reference_to_image"),
                         "精确运行模式身份必须经标准画布 PUT 持久化：" + str(persisted.get("modelSelection")))
        self.assertGreaterEqual(type(self).state["canvas"].get("node_schema_version", 0), 7,
                                "fixture 的画布 PUT 必须按服务端迁移契约确认节点 schema 版本")
        self.assertFalse(self.frame_eval("(()=>{const t=document.getElementById('toast');return !!t?.classList.contains('show')&&t.innerText.includes('画布结构已更新')})()"),
                         "真实 schema migration_version 已确认后不能显示要求重启服务的误导提示")
        self.frame_eval("(()=>{const pill=document.querySelector('[data-capability-model-picker] .capability-model-picker-pill');if(pill?.getAttribute('aria-expanded')!=='true')pill?.click();return pill?.getAttribute('aria-expanded')})()")
        self.wait_for(f"{frame}.document.querySelector('[data-capability-picker-stage=management] input[data-model-enablement-toggle]')?.getBoundingClientRect().width>0",
                      "重新打开模型选择后管理第四栏没有可见开关")
        self.wait_for(
            f"{frame}.document.querySelector('[data-capability-model-picker]')?.classList.contains('pinned')"
            f"&&{frame}.getComputedStyle({frame}.document.querySelector('.capability-model-picker-popover')).visibility==='visible'"
            f"&&Number({frame}.getComputedStyle({frame}.document.querySelector('.capability-model-picker-popover')).opacity)>=0.99",
            "四栏模型选择浮层尚未完整显示",
        )
        toggle_js = json.dumps(toggle_selector)
        self.wait_for(f"{frame}.document.querySelector({toggle_js})!==null", "选中精确运行模式后未出现管理开关")
        self.assertFalse(self.frame_eval(f"document.querySelector({toggle_js}).checked"))
        self.assertEqual(self.frame_eval(f"getComputedStyle(document.querySelector({toggle_js}).nextElementSibling).backgroundColor"), "rgb(220, 38, 38)")
        self.capture_acceptance_screenshot("canvas-settings-management-fourth-column-off.png")
        switch_track = toggle_selector + " + .rh-switch-track"
        switch_hit = self.pointer_click_in_frame(switch_track)
        deadline = time.time() + 5
        while time.time() < deadline and not any(
            method == "PATCH" and path == "/api/studio/canvas/model-enablement"
            for method, path, _body in type(self).state["writes"]
        ):
            time.sleep(0.03)
        patches = [body for method, path, body in type(self).state["writes"]
                   if method == "PATCH" and path == "/api/studio/canvas/model-enablement"]
        self.assertEqual(patches, [{
            "option_id": "fixture-option-disabled", "enabled": True,
            "catalog_revision": "fixture-catalog-1",
        }])
        self.assertTrue(self.frame_eval(f"document.querySelector({toggle_js}).checked"))
        self.wait_for(
            f"getComputedStyle({frame}.document.querySelector({toggle_js}).nextElementSibling).backgroundColor==='rgb(22, 163, 74)'",
            "启用状态的绿色轨道没有完成状态更新",
        )
        self.assertEqual(self.frame_eval(f"getComputedStyle(document.querySelector({toggle_js}).nextElementSibling).backgroundColor"), "rgb(22, 163, 74)")
        self.frame_eval("(()=>{const pill=document.querySelector('[data-capability-model-picker] .capability-model-picker-pill');if(pill?.getAttribute('aria-expanded')!=='true')pill?.click();return pill?.getAttribute('aria-expanded')})()")
        self.wait_for(
            f"{frame}.document.querySelector('[data-capability-model-picker]')?.classList.contains('pinned')"
            f"&&{frame}.getComputedStyle({frame}.document.querySelector('.capability-model-picker-popover')).visibility==='visible'"
            f"&&Number({frame}.getComputedStyle({frame}.document.querySelector('.capability-model-picker-popover')).opacity)>=0.99",
            "启用后第四栏没有稳定显示",
        )
        self.capture_acceptance_screenshot("canvas-settings-management-fourth-column-on.png")
        self.assertEqual(type(self).state["providers"][0]["image_models"], ["fixture-image-a"])

        self.frame_eval("fetch('/api/studio/model-options?module_id=canvas&slot_id=image').then(r=>r.json()).then(v=>window.__afterEnablement=v);true")
        self.wait_for(f"{frame}.__afterEnablement?.options?.length===2", "启用后正式画布候选没有更新")
        offered = self.frame_eval("window.__afterEnablement.options.map(item=>item.catalog_model_id)")
        self.assertEqual(set(offered), {"fixture-image-a"})
        self.assertEqual({item["operation"] for item in self.frame_eval("window.__afterEnablement.options")},
                         {"text_to_image", "text_or_reference_to_image"})
        self.assertFalse(type(self).state["agent_commands"], "模型管理开关不能提交运行命令")
        self.assertFalse(any(path == "/api/config" for _method, path, _body in type(self).state["writes"]))
        self.assertFalse(any(path == "/api/providers" for _method, path, _body in type(self).state["writes"]))

        self.frame_eval("(()=>{const pill=document.querySelector('[data-capability-model-picker] .capability-model-picker-pill');if(pill?.getAttribute('aria-expanded')==='true')pill.click();return pill?.getAttribute('aria-expanded')})()")
        self.wait_for(f"{frame}.document.querySelector('[data-capability-model-picker] .capability-model-picker-pill')?.getAttribute('aria-expanded')==='false'",
                      "关闭四栏菜单后仍有浮层遮挡节点参数柄")
        self.wait_for(f"{frame}.document.querySelector('.capability-summary-pill')!==null", "严格模型参数面板没有显示")
        self.frame_eval("document.querySelector('.capability-summary-pill').click();true")
        self.wait_for(
            f"{frame}.document.querySelector('.capability-summary-control')?.classList.contains('pinned')"
            f"&&{frame}.getComputedStyle({frame}.document.querySelector('.capability-summary-popover')).visibility==='visible'"
            f"&&Number({frame}.getComputedStyle({frame}.document.querySelector('.capability-summary-popover')).opacity)>=0.99",
            "参数popover没有完全显示，不能用其隐藏DOM模拟拖动",
        )
        self.wait_for(f"{frame}.document.querySelector('[data-parameter-option-id=\\\"fixture-option-disabled\\\"][data-parameter-key=\\\"seed\\\"]')!==null",
                      "必填且没有默认值的 Schema 参数没有显示")
        parameter_state = self.frame_eval("JSON.stringify({keys:[...document.querySelectorAll('.capability-summary-popover [data-parameter-key]')].map(item=>item.dataset.parameterKey),visibleControls:document.querySelectorAll('[data-parameter-presentation-visible]').length,required:document.querySelector('[data-parameter-key=\\\"seed\\\"]')?.closest('[data-required-parameter-guard=\\\"visible\\\"]')!==null,width:[...document.querySelectorAll('[data-parameter-presentation-width][data-parameter-presentation-key=\\\"quality\\\"]')].map(item=>({width:item.dataset.parameterPresentationWidth,pressed:item.getAttribute('aria-pressed')}))})")
        state_data = json.loads(parameter_state)
        self.assertIn("quality", state_data["keys"])
        self.assertIn("seed", state_data["keys"], "旧 visible:false 不得隐藏参数")
        self.assertEqual(state_data["visibleControls"], 0)
        self.assertTrue(state_data["required"])
        self.assertEqual({item["width"] for item in state_data["width"]}, {"half", "full"})
        self.assertEqual(next(item["pressed"] for item in state_data["width"] if item["width"] == "half"), "true")

        seed_selector = '.capability-summary-popover [data-parameter-presentation-order-handle][data-parameter-presentation-key="seed"]'
        quality_selector = '.capability-summary-popover [data-parameter-presentation-order-handle][data-parameter-presentation-key="quality"]'
        # 字段按行内位置决定先后；把种子字段拖到目标行上部，明确表示插入质量字段之前。
        parameter_drag = self.drag_in_frame(
            seed_selector,
            '.capability-summary-popover .capability-summary-field[data-parameter-key="quality"]',
            target_x_ratio=0.1,
            target_y_ratio=0.15,
        )
        deadline = time.time() + 4
        latest_presentation = None
        while time.time() < deadline:
            writes = [body for method, path, body in type(self).state["writes"]
                      if method == "PUT" and path == "/api/smart-canvas/personalization"]
            if writes and writes[-1].get("parameterPresentation", {}).get("fixture-option-disabled", {}).get("seed", {}).get("order") == 0:
                latest_presentation = writes[-1]["parameterPresentation"]["fixture-option-disabled"]
                break
            time.sleep(0.03)
        self.assertIsNotNone(latest_presentation, "参数字段 pointer drag 没有保存新顺序：" + str({
            "drag": parameter_drag,
            "events": self.frame_eval("JSON.stringify(window.__dragEvents||[])") ,
            "rows": self.frame_eval("JSON.stringify([...document.querySelectorAll('.capability-summary-popover [data-parameter-key]')].map(item=>({key:item.dataset.parameterKey,order:item.dataset.parameterPresentationOrder,rect:item.getBoundingClientRect().toJSON()})))") ,
            "prefs": type(self).state["personalization"].get("parameterPresentation", {}).get("fixture-option-disabled"),
        }))
        self.assertLess(latest_presentation["seed"]["order"], latest_presentation["quality"]["order"])

        self.frame_eval("document.querySelector('[data-parameter-presentation-width=\\\"full\\\"][data-parameter-presentation-key=\\\"quality\\\"]').click();true")
        deadline = time.time() + 4
        while time.time() < deadline:
            writes = [body for method, path, body in type(self).state["writes"]
                      if method == "PUT" and path == "/api/smart-canvas/personalization"]
            if writes and writes[-1].get("parameterPresentation", {}).get("fixture-option-disabled", {}).get("quality", {}).get("width") == "full":
                break
            time.sleep(0.03)
        self.assertEqual(writes[-1]["parameterPresentation"]["fixture-option-disabled"]["quality"]["width"], "full")

        self.wait_for(f"{frame}.document.querySelector('[data-canvas-settings-reset-node=\\\"1\\\"]')!==null",
                      "精确、严格可运行节点没有显示重置设置")
        before_reset = self.frame_eval("JSON.stringify((()=>{const n=nodes.find(item=>item.type==='smart-image-generator');return {id:n?.id,type:n?.type,provider:n?.runSettings?.imageProvider,model:n?.runSettings?.imageModel,selection:n?.modelSelection||n?.runSettings?.modelSelection||{},images:n?.images||[],inputs:n?.inputRefs||[],connections:canvas.connections||[]}})())")
        before_reset_state = json.loads(before_reset)
        self.frame_eval("document.querySelector('[data-canvas-settings-reset-node=\\\"1\\\"]').click();true")
        deadline = time.time() + 6
        while time.time() < deadline and not any(
            method == "POST" and path == "/api/smart-canvas/personalization/reset"
            for method, path, _body in type(self).state["writes"]
        ):
            time.sleep(0.03)
        resets = [body for method, path, body in type(self).state["writes"]
                  if method == "POST" and path == "/api/smart-canvas/personalization/reset"]
        self.assertEqual(resets[-1], {"scope": "node", "option_id": "fixture-option-disabled", "node_type": "image_generation"})
        deadline = time.time() + 6
        while time.time() < deadline:
            current = type(self).state["personalization"]
            if (current.get("reset_epoch") == 1 and
                    "fixture-option-disabled" not in current.get("parameterPresentation", {})):
                break
            time.sleep(0.03)
        self.assertEqual(type(self).state["personalization"].get("reset_epoch"), 1)
        self.assertNotIn("fixture-option-disabled",
                         type(self).state["personalization"].get("parameterPresentation", {}),
                         "精准模型显示偏好重置没有生效")
        deadline = time.time() + 6
        while time.time() < deadline and not type(self).state["canvas"]["nodes"]:
            time.sleep(0.03)
        saved_node = next(item for item in type(self).state["canvas"]["nodes"] if item.get("id") == before_reset_state["id"])
        self.assertEqual(saved_node["type"], before_reset_state["type"])
        saved_selection = saved_node.get("modelSelection") or saved_node["runSettings"].get("modelSelection") or {}
        for identity_key in ("connection_id", "option_id", "operation", "region_id", "schema_version"):
            self.assertEqual(saved_selection.get(identity_key), before_reset_state["selection"].get(identity_key),
                             f"重置展示设置不得改变模型身份字段 {identity_key}")
        self.assertEqual(saved_selection.get("option_id"), "fixture-option-disabled")
        self.assertEqual(saved_selection.get("operation"), "text_or_reference_to_image")
        model_params = saved_node["runSettings"].get("capabilityParameters", {}).get("fixture-image-a", {})
        self.assertEqual(model_params.get("quality"), "high")
        self.assertNotIn("seed", model_params, "无 schema default 的必填参数不能凭空补值")
        self.assertEqual(saved_node.get("images", []), before_reset_state["images"])
        self.assertEqual(type(self).state["canvas"].get("connections", []), before_reset_state["connections"])
        self.assertEqual(type(self).state["providers"][0]["image_models"], ["fixture-image-a"])

    def test_required_schema_parameter_cannot_be_hidden_behind_advanced_display(self):
        self.cdp("Page.navigate", {"url": f"http://127.0.0.1:{self.port}/tests/browser/model-config-demo.html"})
        self.wait_for("document.readyState==='complete'&&!!window.__demo", "公共模型控件测试页未加载")
        self.evaluate("""(() => {
          const option={option_id:'fixture-required-option',canonical_family_id:'fixture-family',canonical_family_label:{zh:'假模型',en:'Fixture'},catalog_model_id:'fixture-required-model',node_type:'image_generation',operation:'text_to_image',connection_id:'fixture',region_id:'',selectable:true,runnable:true,parameters:{required_quality:{type:'enum',label:'必填质量',required:true,level:'advanced',ui:{level:'advanced'},options:['standard','high']}}};
          const catalog={options:[option],profiles:[]};
          window.__requiredFixture=window.__demo.mountInline('host',{catalog,selection:{optionId:option.option_id,parameters:{}}});
          return true;
        })()""")
        self.wait_for("!!document.querySelector('[data-param-key=required_quality]')",
                      lambda: "必填参数不应因为 advanced 展示级别或 presentation 偏好被隐藏：" + str(
                          self.evaluate("JSON.stringify({host:document.getElementById('host')?.innerHTML, errors:window.__modelConfigErrors||[]})")
                      ))
        shown = self.evaluate("(() => ({row:document.querySelector('[data-param-key=required_quality]')?.textContent||'',guard:document.querySelector('[data-required-parameter-guard=visible]')!==null}))()")
        self.assertIn("必填质量", shown["row"], shown)
        self.assertTrue(shown["guard"], shown)

    def test_interface_update_leaves_canvas_open_until_manual_refresh(self):
        self.open_settings_canvas()
        self.evaluate("window.originalCanvasWindow = document.querySelector('#canvasSettingsCanvasFrame').contentDocument; true")
        self.frame_eval("window.liveDraft='未提交输入'; true")
        self.assertTrue(self.evaluate("document.querySelector('#interfaceUpdateNotice').hidden"))
        type(self).state["interface_revision"] = "updated"
        self.evaluate("window.dispatchEvent(new Event('focus'))")
        self.wait_for("!document.querySelector('#interfaceUpdateNotice').hidden", "更新应就地提示手动刷新")
        self.assertTrue(self.frame_eval("document.querySelector('#interfaceUpdateNotice').hidden"))
        self.evaluate("document.dispatchEvent(new Event('focusout'))")
        self.assertTrue(self.evaluate("originalCanvasWindow===document.querySelector('#canvasSettingsCanvasFrame').contentDocument"))
        self.assertEqual(self.frame_eval("window.liveDraft"), "未提交输入")
        self.assertFalse(self.frame_eval("!!document.querySelector('.studio-dialog-overlay')"))
        self.cdp("Page.reload", {})
        self.wait_for("document.readyState==='complete' && !window.originalCanvasWindow && document.querySelector('#interfaceUpdateNotice')?.hidden", "手动刷新后提示应清除")

    def test_repeated_independent_canvas_updates_finish_saving_without_review(self):
        self.open_conflict_canvas_fixture()
        initial_x = type(self).state["canvas"]["nodes"][1]["x"]
        type(self).state["concurrent_moves"] = 2
        self.frame_eval("nodes[0].promptDraftText='本页编辑';canvas.nodes=nodes;void saveCanvas();true")
        self.wait_for("document.getElementById('canvasSettingsCanvasFrame').contentWindow.eval('canvas.revision===4')",
                      "连续两次独立更新后应自动保存合并结果")
        saved = type(self).state["canvas"]
        self.assertEqual(saved["nodes"][0]["promptDraftText"], "本页编辑")
        self.assertEqual(saved["nodes"][1]["x"], initial_x + 20)
        self.assertTrue(self.frame_eval("!canvasSyncSaveBlocked && document.querySelector('#canvasSyncConflictBanner').hidden"))

    def test_canvas_sync_applies_remote_only_and_disjoint_edits_without_conflict_dialog(self):
        self.open_conflict_canvas_fixture()
        base = json.loads(json.dumps(type(self).state["canvas"]))
        remote_only = json.loads(json.dumps(base))
        remote_only["revision"] = 2
        remote_only["updated_at"] += 1
        remote_only["nodes"][1]["title"] = "另一窗口标题"
        self.publish_canvas_update(remote_only)
        self.wait_for(
            "(()=>{const w=document.getElementById('canvasSettingsCanvasFrame').contentWindow;"
            "return w.eval(\"canvas?.revision===2&&nodes?.find(n=>n.id==='fixture-node-b')?.title==='另一窗口标题'\")})()",
            "另一窗口的独立修改没有自动同步",
        )
        self.assertTrue(self.frame_eval("document.getElementById('canvasSyncConflictBanner').hidden"))
        self.assertFalse(self.frame_eval("!!document.querySelector('.studio-dialog-overlay')"))
        self.assertFalse(type(self).state["writes"], "只有远端修改时不应回写或弹冲突框")

        self.frame_eval("nodes.find(n=>n.id==='fixture-node-a').promptDraftText='本页独立提示';canvas.nodes=nodes;true")
        disjoint = json.loads(json.dumps(type(self).state["canvas"]))
        disjoint["revision"] = 3
        disjoint["updated_at"] += 1
        disjoint["nodes"][1]["x"] = 515
        self.publish_canvas_update(disjoint)
        self.wait_for(
            "(()=>{const w=document.getElementById('canvasSettingsCanvasFrame').contentWindow;"
            "return w.eval(\"nodes?.find(n=>n.id==='fixture-node-a')?.promptDraftText==='本页独立提示'&&"
            "nodes?.find(n=>n.id==='fixture-node-b')?.x===515&&!canvasSyncSaveBlocked\")})()",
            "不同节点/字段的并行修改没有自动合并",
        )
        deadline = time.time() + 8
        while time.time() < deadline:
            saved = type(self).state["canvas"]
            if saved["revision"] >= 4 and saved["nodes"][0].get("promptDraftText") == "本页独立提示":
                break
            time.sleep(0.03)
        saved = type(self).state["canvas"]
        self.assertEqual(saved["revision"], 4)
        saved_nodes = {node["id"]: node for node in saved["nodes"]}
        self.assertEqual(saved_nodes["fixture-node-a"]["promptDraftText"], "本页独立提示")
        self.assertEqual(saved_nodes["fixture-node-b"]["title"], "另一窗口标题")
        self.assertEqual(saved_nodes["fixture-node-b"]["x"], 515)
        self.assertTrue(self.frame_eval("document.getElementById('canvasSyncConflictBanner').hidden"))
        self.assertFalse(self.frame_eval("!!document.querySelector('.studio-dialog-overlay')"))

    def test_canvas_sync_pending_conflict_survives_repeated_poll_and_user_choice(self):
        self.open_conflict_canvas_fixture()
        base = json.loads(json.dumps(type(self).state["canvas"]))
        self.frame_eval(
            "nodes.find(n=>n.id==='fixture-node-a').promptDraftText='本页初稿';"
            "nodes.find(n=>n.id==='fixture-node-b').promptDraftText='本页独立字段';canvas.nodes=nodes;true"
        )
        first_remote = json.loads(json.dumps(base))
        first_remote["revision"] = 2
        first_remote["updated_at"] += 1
        first_remote["nodes"][0]["promptDraftText"] = "已保存初稿"
        first_remote["nodes"][1]["x"] = 480
        self.publish_canvas_update(first_remote)
        self.wait_for(
            "(()=>{const w=document.getElementById('canvasSettingsCanvasFrame').contentWindow;"
            "return w.eval(\"canvas?.revision===2&&canvasSyncSaveBlocked===true&&"
            "canvasSyncConflictState?.conflicts?.length===1\")})()",
            "真实字段冲突没有进入保留草稿的阻塞状态",
        )
        self.assertTrue(self.frame_eval("!document.getElementById('canvasSyncConflictBanner').hidden"))
        banner_summary = self.frame_eval("document.querySelector('[data-conflict-summary]')?.textContent")
        self.assertIn("有 1 处内容同时被修改", banner_summary)
        self.assertIn("自动保存已暂停", banner_summary)
        self.assertIn("本页修改仍保留", banner_summary)
        self.assertIn("其他不冲突更新已合并", banner_summary)
        self.assertFalse(self.frame_eval("!!document.querySelector('.studio-dialog-overlay')"), "冲突应只显示入口，不自动弹选择框")
        self.assertFalse(type(self).state["writes"], "未明确选择前不能自动写入冲突")
        self.scroll_frame_into_outer_view()
        self.capture_acceptance_screenshot("canvas-conflict-banner.png")

        self.frame_eval("mergeReloadCanvasNow();true")
        self.wait_for(
            "(()=>{const w=document.getElementById('canvasSettingsCanvasFrame').contentWindow;"
            "return w.eval(\"canvas?.revision===2&&canvasSyncSaveBlocked===true&&canvasSyncConflictState?.conflicts?.length===1\")})()",
            "同一服务器修订的轮询清掉了未解决冲突",
        )
        self.frame_eval(
            "nodes.find(n=>n.id==='fixture-node-a').promptDraftText='本页最新手动值';"
            "nodes.find(n=>n.id==='fixture-node-b').promptDraftText='阻塞期间新增的本页值';canvas.nodes=nodes;true"
        )
        later_remote = json.loads(json.dumps(first_remote))
        later_remote["revision"] = 3
        later_remote["updated_at"] += 1
        later_remote["nodes"][1]["title"] = "后来的另一窗口标题"
        self.publish_canvas_update(later_remote)
        self.wait_for(
            "(()=>{const w=document.getElementById('canvasSettingsCanvasFrame').contentWindow;"
            "return w.eval(\"canvas?.revision===3&&canvasSyncSaveBlocked===true&&"
            "canvasSyncConflictState?.conflicts?.length===1&&"
            "nodes?.find(n=>n.id==='fixture-node-a')?.promptDraftText==='本页最新手动值'&&"
            "nodes?.find(n=>n.id==='fixture-node-b')?.promptDraftText==='阻塞期间新增的本页值'&&"
            "nodes?.find(n=>n.id==='fixture-node-b')?.title==='后来的另一窗口标题'\")})()",
            "阻塞期间本页新改动或远端独立改动被丢失，或原冲突被轮询解除",
        )
        self.assertFalse(type(self).state["writes"], "复核前不能因为冲突暂时消失而自动提交")
        button = self.frame_eval("document.querySelector('[data-conflict-review]')?.textContent")
        self.assertIn("查看并合并更新", button)
        self.frame_eval("document.querySelector('[data-conflict-review]').click();true")
        self.wait_for(
            "!!document.getElementById('canvasSettingsCanvasFrame')?.contentWindow?.document.querySelector('.studio-dialog-overlay')&&"
            "document.getElementById('canvasSettingsCanvasFrame').contentWindow.document.querySelector('.studio-dialog-message')?.textContent.includes('本页最新手动值')",
            lambda: "复核对话框没有列出当前冲突值：" + str(self.frame_eval(
                "JSON.stringify({blocked:canvasSyncSaveBlocked,state:canvasSyncConflictState?.conflicts?.map(item=>({path:item.path,local:String(item.local),remote:String(item.remote)})),"
                "dialog:document.querySelector('.studio-dialog-overlay')?.innerText||'',toasts:[...document.querySelectorAll('.toast')].map(item=>item.innerText),"
                "button:document.querySelector('[data-conflict-review]')?.outerHTML})"
            )),
        )
        time.sleep(0.2)
        self.capture_acceptance_screenshot("canvas-conflict-review.png")
        self.capture_frame_element_screenshot(".studio-dialog-panel", "canvas-conflict-dialog-detail.png", padding=60)
        dialog_message = self.frame_eval("document.querySelector('.studio-dialog-message')?.textContent")
        self.assertIn("以下 1 处冲突", dialog_message)
        self.assertIn("全部 1 处保留本页内容", self.frame_eval("[...document.querySelectorAll('.studio-dialog-actions button')].map(button=>button.textContent).join('|')"))
        self.assertIn("本页最新手动值", dialog_message)
        self.assertIn("已保存初稿", dialog_message)
        self.assertFalse(type(self).state["writes"], "对话框展示期间不能先写入")
        self.frame_eval("[...document.querySelectorAll('.studio-dialog-actions button')].find(button=>button.textContent==='稍后处理').click();true")
        self.wait_for(
            "(()=>{const w=document.getElementById('canvasSettingsCanvasFrame').contentWindow;"
            "return !w.document.querySelector('.studio-dialog-overlay')&&w.eval('canvasSyncSaveBlocked===true')&&"
            "!w.document.getElementById('canvasSyncConflictBanner').hidden})()",
            "选择稍后处理后应保留本地草稿和唯一复核入口",
        )
        self.assertFalse(type(self).state["writes"], "稍后处理不得写入")
        self.frame_eval("document.querySelector('[data-conflict-review]').click();true")
        self.wait_for(
            "!!document.getElementById('canvasSettingsCanvasFrame')?.contentWindow?.document.querySelector('.studio-dialog-overlay')",
            "稍后处理后不能再次打开冲突复核",
        )
        self.frame_eval(
            "nodes.find(n=>n.id==='fixture-node-a').promptDraftText='复核期间再次修改的本页值';canvas.nodes=nodes;true"
        )
        stale_dialog_remote = json.loads(json.dumps(later_remote))
        stale_dialog_remote["revision"] = 4
        stale_dialog_remote["updated_at"] += 1
        stale_dialog_remote["nodes"][0]["promptDraftText"] = "复核期间更新的已保存值"
        type(self).state["canvas"] = stale_dialog_remote
        self.frame_eval(
            "[...document.querySelectorAll('.studio-dialog-actions button')].find(button=>"
            "button.textContent.includes('全部 1 处保留本页内容')).click();true"
        )
        self.wait_for(
            "(()=>{const w=document.getElementById('canvasSettingsCanvasFrame').contentWindow;"
            "return !w.document.querySelector('.studio-dialog-overlay')&&w.eval(\"canvas?.revision===4&&"
            "canvasSyncSaveBlocked===true&&canvasSyncConflictState?.conflicts?.[0]?.local==='复核期间再次修改的本页值'&&"
            "canvasSyncConflictState?.conflicts?.[0]?.remote==='复核期间更新的已保存值'\")})()",
            "同一冲突值在弹窗打开期间变化后，旧选择必须作废并保留最新双方值",
        )
        self.assertFalse(type(self).state["writes"], "冲突值变化后的过时选择不得提交")
        self.assertIn("冲突值又有变化", self.frame_eval("document.querySelector('[data-conflict-summary]')?.textContent"))
        self.frame_eval("document.querySelector('[data-conflict-review]').click();true")
        self.wait_for(
            "!!document.getElementById('canvasSettingsCanvasFrame')?.contentWindow?.document.querySelector('.studio-dialog-overlay')&&"
            "document.getElementById('canvasSettingsCanvasFrame').contentWindow.document.querySelector('.studio-dialog-message')?.textContent.includes('复核期间更新的已保存值')",
            "刷新后的复核没有显示最新保存值",
        )
        refreshed_message = self.frame_eval("document.querySelector('.studio-dialog-message')?.textContent")
        self.assertIn("复核期间再次修改的本页值", refreshed_message)
        self.assertIn("复核期间更新的已保存值", refreshed_message)
        time.sleep(0.2)
        self.capture_acceptance_screenshot("canvas-conflict-review.png")
        self.frame_eval(
            "[...document.querySelectorAll('.studio-dialog-actions button')].find(button=>"
            "button.textContent.includes('全部 1 处保留本页内容')).click();true"
        )
        deadline = time.time() + 10
        while time.time() < deadline:
            writes = [body for method, path, body in type(self).state["writes"]
                      if method == "PUT" and path == "/api/canvases/canvas-settings"]
            saved = type(self).state["canvas"]
            if writes and saved["revision"] == 5:
                break
            time.sleep(0.03)
        writes = [body for method, path, body in type(self).state["writes"]
                  if method == "PUT" and path == "/api/canvases/canvas-settings"]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]["base_revision"], 4)
        saved = type(self).state["canvas"]
        saved_nodes = {node["id"]: node for node in saved["nodes"]}
        self.assertEqual(saved_nodes["fixture-node-a"]["promptDraftText"], "复核期间再次修改的本页值")
        self.assertEqual(saved_nodes["fixture-node-b"]["promptDraftText"], "阻塞期间新增的本页值")
        self.assertEqual(saved_nodes["fixture-node-b"]["title"], "后来的另一窗口标题")
        self.assertEqual(saved_nodes["fixture-node-b"]["x"], 480)
        self.assertFalse(self.frame_eval("canvasSyncSaveBlocked"))
        self.assertTrue(self.frame_eval("document.getElementById('canvasSyncConflictBanner').hidden"))


if __name__ == "__main__":
    unittest.main()
