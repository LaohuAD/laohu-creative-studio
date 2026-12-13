"""Isolated real-browser regression for screenplay provenance in the shared canvas."""
from __future__ import annotations

import copy
import base64
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import unittest
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def browser_binary():
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome"), shutil.which("chromium"),
    ]
    return next((path for path in candidates if path and Path(path).is_file()), None)


CHROME = browser_binary()
NODE = shutil.which("node")
CANVAS_ID = "script-import-browser-fixture"


@unittest.skipUnless(CHROME and NODE, "需要本机 Chrome/Chromium 和 Node.js 执行画布来源链浏览器回归")
class StudioScriptCanvasBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validation = ROOT / ".cache" / "validation"
        cls.tmp = ROOT / ".cache" / "tmp"
        cls.validation.mkdir(parents=True, exist_ok=True)
        cls.tmp.mkdir(parents=True, exist_ok=True)
        os.environ["TMPDIR"] = str(cls.tmp)
        cls.canvas_lock = threading.RLock()
        cls.state = {
            "canvas": {
                "id": CANVAS_ID, "title": "隔离剧本来源样例", "project": "safe-script-canvas",
                "kind": "smart", "revision": 1, "updated_at": 100,
                "node_schema_version": 9999, "nodes": [], "connections": [],
                "viewport": {"x": 0, "y": 0, "scale": 1}, "logs": [], "settings": {},
                "scriptImports": {"schema_version": 1, "requests": {}, "snapshots": {}},
            },
            "writes": [],
            "import_workflow": {},
            "import_posts": 0,
        }

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=str(ROOT), **kwargs)

            def log_message(self, *_args):
                pass

            def _json(self, status, payload):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):
                path = urlsplit(self.path).path
                if path == f"/api/canvases/{CANVAS_ID}":
                    with cls.canvas_lock:
                        canvas = copy.deepcopy(cls.state["canvas"])
                    self._json(200, {"canvas": canvas})
                    return
                if path == f"/api/canvases/{CANVAS_ID}/meta":
                    with cls.canvas_lock:
                        canvas = cls.state["canvas"]
                        meta = {key: canvas[key] for key in ("id", "revision", "updated_at")}
                    self._json(200, meta)
                    return
                if path == "/api/canvas-runs":
                    self._json(200, {"runs": []})
                    return
                if path == "/api/smart-canvas/personalization":
                    self._json(200, {})
                    return
                if path.startswith("/api/"):
                    # The source-chain fixture never executes a model. Unrelated
                    # catalog reads return harmless empty values on the isolated origin.
                    self._json(200, {})
                    return
                super().do_GET()

            def do_PUT(self):
                if urlsplit(self.path).path != f"/api/canvases/{CANVAS_ID}":
                    self._json(404, {"detail": "unknown isolated fixture route"})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                request = json.loads(self.rfile.read(length) or b"{}")
                with cls.canvas_lock:
                    current = cls.state["canvas"]
                    if self.headers.get("X-Canvas-Fixture") != cls.state["test_id"]:
                        self._json(409, {"detail": "request from a prior test"})
                        return
                    if int(request.get("base_revision", 0) or 0) != int(current["revision"]):
                        self._json(409, {"detail": "fixture revision conflict"})
                        return
                    current.update({
                        "title": request.get("title", current["title"]),
                        "icon": request.get("icon", current.get("icon", "layers")),
                        "nodes": copy.deepcopy(request.get("nodes", [])),
                        "connections": copy.deepcopy(request.get("connections", [])),
                        "viewport": copy.deepcopy(request.get("viewport", current["viewport"])),
                        "logs": copy.deepcopy(request.get("logs", [])),
                        "settings": copy.deepcopy(request.get("settings", {})),
                    })
                    if "script_imports" in request:
                        current["scriptImports"] = copy.deepcopy(request["script_imports"])
                    current["revision"] += 1
                    current["updated_at"] += 1
                    cls.state["writes"].append(copy.deepcopy(request))
                    saved = copy.deepcopy(current)
                self._json(200, {"canvas": saved})

            def do_POST(self):
                if urlsplit(self.path).path == "/api/canvas-workflows/import":
                    length = int(self.headers.get("Content-Length", "0"))
                    self.rfile.read(length)
                    with cls.canvas_lock:
                        cls.state["import_posts"] += 1
                        workflow = copy.deepcopy(cls.state["import_workflow"])
                    self._json(200, workflow)
                    return
                self._json(200, {"ok": True, "runs": []})

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            cls.debug_port = probe.getsockname()[1]
        cls.profile = cls.tmp / f"script-canvas-browser-{uuid.uuid4().hex}"
        cls.profile.mkdir(parents=True, exist_ok=False)
        cls.chrome = subprocess.Popen([
            CHROME, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--window-size=1440,1000", "--force-device-scale-factor=1",
            f"--user-data-dir={cls.profile}", f"--remote-debugging-port={cls.debug_port}", "about:blank",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.target = cls._wait_for_target()
        if not cls.target:
            cls.tearDownClass()
            raise unittest.SkipTest("Chrome 未能暴露调试目标")
        node_script = r"""const readline=require('readline');
const ws=new WebSocket(process.argv[1]);
const input=readline.createInterface({input:process.stdin});
ws.onopen=()=>{console.log(JSON.stringify({ready:true}));input.on('line',line=>{
  const request=JSON.parse(line);ws.send(JSON.stringify({id:request.id,method:request.method,params:request.params||{}}));
});};
ws.onmessage=event=>{const message=JSON.parse(event.data);if(message.id!==undefined){
  console.log(JSON.stringify({id:message.id,result:message.result||{},error:message.error||null}));
}};"""
        cls.cdp_process = subprocess.Popen(
            [NODE, "-e", node_script, cls.target["webSocketDebuggerUrl"]], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
        )
        if not json.loads(cls.cdp_process.stdout.readline() or "{}").get("ready"):
            cls.tearDownClass()
            raise unittest.SkipTest("未能建立隔离浏览器 CDP 会话")
        cls.cdp("Page.enable")
        cls.cdp("Runtime.enable")
        cls.cdp("Network.enable")
        cls.initial_canvas = copy.deepcopy(cls.state["canvas"])
        cls.cdp("Page.addScriptToEvaluateOnNewDocument", {"source": """(() => {
          window.__scriptCanvasBrowserErrors=[];
          window.__scriptCanvasReadyForTest=false;
          window.waitForCanvasPaint=async (expected, ready=()=>true)=>{
            const deadline=performance.now()+5000;
            while(performance.now()<deadline){
              const matrix=new DOMMatrix(getComputedStyle(world).transform);
              // CSS matrix serialization rounds large offsets to six significant digits.
              if(Math.abs(matrix.a-expected.scale)<.00001 &&
                 Math.abs(matrix.e-expected.x)<.51 && Math.abs(matrix.f-expected.y)<.51 && ready())return;
              await new Promise(requestAnimationFrame);
            }
            throw new Error('Canvas layout did not catch up to its viewport: '+JSON.stringify({
              expected,transform:getComputedStyle(world).transform,inline:world.style.transform
            }));
          };
          addEventListener('error', event=>window.__scriptCanvasBrowserErrors.push(String(event.message||'')));
          addEventListener('unhandledrejection', event=>window.__scriptCanvasBrowserErrors.push(String(event.reason?.stack||event.reason||'')));
          addEventListener('canvas-ready',()=>{window.__scriptCanvasReadyForTest=true;},{once:true});
        })();"""})

    @classmethod
    def tearDownClass(cls):
        try:
            if getattr(cls, "cdp_process", None):
                cls.cdp_process.terminate()
                cls.cdp_process.wait(timeout=5)
            if getattr(cls, "chrome", None):
                cls.chrome.terminate()
                cls.chrome.wait(timeout=10)
        except Exception:
            pass
        if getattr(cls, "server", None):
            cls.server.shutdown()
            cls.server.server_close()
        shutil.rmtree(getattr(cls, "profile", ""), ignore_errors=True)

    @classmethod
    def _wait_for_target(cls):
        import urllib.request
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cls.debug_port}/json/list", timeout=2) as response:
                    for target in json.loads(response.read().decode("utf-8")):
                        if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                            return target
            except Exception:
                time.sleep(0.15)
        return None

    @classmethod
    def cdp(cls, method, params=None):
        request_id = getattr(cls, "cdp_request_id", 0) + 1
        cls.cdp_request_id = request_id
        cls.cdp_process.stdin.write(json.dumps({"id": request_id, "method": method, "params": params or {}}) + "\n")
        cls.cdp_process.stdin.flush()
        response = json.loads(cls.cdp_process.stdout.readline() or "{}")
        if response.get("id") != request_id or response.get("error"):
            raise AssertionError(f"CDP 调用失败：{response.get('error') or response}")
        return response.get("result", {})

    @classmethod
    def evaluate(cls, expression):
        result = cls.cdp("Runtime.evaluate", {
            "expression": expression, "returnByValue": True, "awaitPromise": True,
        })
        if result.get("exceptionDetails"):
            raise AssertionError(f"浏览器用例脚本异常：{result['exceptionDetails']}")
        return result.get("result", {}).get("value")

    def setUp(self):
        test_id = uuid.uuid4().hex
        self.cdp("Page.navigate", {"url": "about:blank"})
        self.assertTrue(self.evaluate("""(async()=>{
            const deadline=performance.now()+5000;
            while(location.href!=='about:blank' && performance.now()<deadline)
                await new Promise(resolve=>setTimeout(resolve,20));
            return location.href==='about:blank';
        })()"""))
        with self.canvas_lock:
            self.state.update(test_id=test_id, canvas=copy.deepcopy(self.initial_canvas),
                              writes=[], import_posts=0, import_workflow={})
        self.cdp("Network.setExtraHTTPHeaders", {"headers": {"X-Canvas-Fixture": test_id}})
        self.cdp("Page.bringToFront")

    def wait_for_canvas_ready_sync(self, timeout=20, quiet_ms=500):
        expected_id = json.dumps(CANVAS_ID)
        return self.evaluate(f"""(async()=>{{
          const deadline=Date.now()+{int(timeout * 1000)};
          let previous='',stableSince=0,last=null;
          while(Date.now()<deadline){{
            try{{
              last={{
                ready:window.__scriptCanvasReadyForTest===true,
                documentReady:document.readyState==='complete' && document.fonts.status==='loaded'
                  && document.visibilityState==='visible' && shell.clientHeight>0
                  && getComputedStyle(world).transform!=='none',
                canvasId:canvas?.id||'',baseId:canvasSyncBase?.id||'',
                revision:Number(canvas?.revision||0),baseRevision:Number(canvasSyncBase?.revision||0),
                inFlight:Boolean(canvasSyncInFlight),queued:Boolean(canvasSyncSaveQueued),
                blocked:Boolean(canvasSyncSaveBlocked),timer:Boolean(saveTimer),
                dirty:typeof canvasSyncHasLocalChanges==='function'
                  ? canvasSyncHasLocalChanges(canvas,canvasSyncBase) : true,
                errors:window.__scriptCanvasBrowserErrors||[]
              }};
            }}catch(error){{last={{error:String(error)}};}}
            const settled=Boolean(last?.ready&&last.documentReady&&last.canvasId==={expected_id}
              &&last.baseId==={expected_id}&&last.revision===last.baseRevision
              &&!last.inFlight&&!last.queued&&!last.blocked&&!last.dirty);
            const signature=settled?JSON.stringify(last):'';
            if(settled&&signature===previous){{
              if(Date.now()-stableSince>={int(quiet_ms)})return {{ok:true,state:last}};
            }}else{{
              stableSince=settled?Date.now():0;
              previous=signature;
            }}
            await new Promise(resolve=>setTimeout(resolve,25));
          }}
          return {{ok:false,state:last}};
        }})()""")

    def open_workflow_transfer_panel(self):
        self.evaluate("document.getElementById('smartWorkflowToggle').click(); true")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.evaluate("document.getElementById('smartWorkflowTransferModal')?.classList.contains('open')"):
                return True
            time.sleep(0.05)
        return False

    def test_canvas_shortcuts_and_history_branches(self):
        with self.canvas_lock:
            original = copy.deepcopy(self.state["canvas"])
        try:
            self.cdp("Page.navigate", {"url":f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id={CANVAS_ID}"})
            self.assertTrue(self.wait_for_canvas_ready_sync()["ok"])
            self.evaluate("""(()=>{
                nodes=[0,1].map(i=>({id:'n'+i,type:'smart-material',images:[],x:120+i*420,y:210}));
                canvas.connections=[{from:'n0',to:'n1',kind:'story'}];
                render();
                smartShortcutToggle.click();
            })()""")

            def key(name, modifiers=0):
                for phase in ("rawKeyDown","keyUp"):
                    self.cdp("Input.dispatchKeyEvent", {"type":phase,"key":name,"modifiers":modifiers})

            ctrl, cmd, shift = 2, 4, 8
            key("a", cmd)
            self.assertEqual(self.evaluate("selectedNodeIds()"), ["n0","n1"])
            key("Escape")
            key("g", ctrl)
            self.assertEqual(self.evaluate("selectedNode().items"), ["n0","n1"])
            key("G", cmd | shift)
            self.assertEqual(self.evaluate("nodes.length"), 2)
            key("z", cmd)
            key("z", ctrl)
            self.assertEqual(self.evaluate("nodes.length"), 2)
            key("Z", ctrl | shift)
            self.assertEqual(self.evaluate("nodes.length"), 3)
            key("Z", cmd | shift)
            self.assertEqual(self.evaluate("nodes.length"), 2)
            key("c", cmd)
            key("v", cmd)
            self.assertEqual(self.evaluate("[nodes.length,canvas.connections.length]"), [4,2])
            key("z", cmd)
            key("z")
            self.assertTrue(self.evaluate("!!zoomPreviewState"))
            key("z")
            key("a")
            self.assertTrue(self.evaluate("assetLibraryOpen"))
            key("a")
            self.assertFalse(self.evaluate("assetLibraryOpen"))
            key("Z", cmd | shift)
            self.assertEqual(self.evaluate("[nodes.length,canvas.connections.length]"), [4,2])
            key("z", cmd)
            key("g", cmd)
            key("Z", cmd | shift)
            self.assertEqual(self.evaluate("nodes.length"), 3)
            key("z", cmd)
            self.evaluate("nodes[0].title='新的编辑';true")
            key("Z", ctrl | shift)
            self.assertEqual(self.evaluate("[nodes.length,nodes[0].title]"), [2,"新的编辑"])
            self.assertTrue(self.evaluate("""(()=>{
                for(const options of [{isComposing:true},{keyCode:229}]){
                    shell.dispatchEvent(new KeyboardEvent('keydown',{key:'Delete',bubbles:true,...options}));
                }
                return nodes.length===2 && selectedNodeIds().length===2;
            })()"""))
            self.evaluate("window.mediaCopyCount=0;copySelectedMediaToSystemClipboard=()=>window.mediaCopyCount++;true")
            key("C", shift)
            key("C", ctrl | shift)
            key("C", cmd | shift)
            self.assertEqual(self.evaluate("window.mediaCopyCount"), 3)
            self.assertEqual(self.evaluate("window.__scriptCanvasBrowserErrors"), [])
        finally:
            self.cdp("Page.navigate", {"url":"about:blank"})
            with self.canvas_lock:
                self.state["canvas"] = original

    def test_empty_upload_area_distinguishes_click_pan_and_alt_drag(self):
        with self.canvas_lock:
            original = copy.deepcopy(self.state["canvas"])
        try:
            self.cdp("Page.navigate", {"url":f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id={CANVAS_ID}"})
            self.assertTrue(self.wait_for_canvas_ready_sync()["ok"])
            x,y = self.evaluate("""(()=>{
                nodes=[{id:'m',type:'smart-material',x:120,y:250,w:220,h:150,images:[]}];
                window.picks=0; pickMediaForSmartNode=()=>window.picks++;
                render();
                const r=world.querySelector('.node-drop').getBoundingClientRect();
                return [r.left+r.width/2,r.top+r.height/2];
            })()""")

            def drag(x,y,dx,dy,modifiers=0):
                for phase,a,b,buttons in (("mousePressed",x,y,1),("mouseMoved",x+dx,y+dy,1),("mouseReleased",x+dx,y+dy,0)):
                    self.cdp("Input.dispatchMouseEvent",{"type":phase,"button":"left","buttons":buttons,
                             "x":a,"y":b,"clickCount":1,"modifiers":modifiers})

            drag(x,y,0,0)
            self.assertEqual(self.evaluate("[window.picks,nodes.length,undoStack.length]"),[1,1,0])
            self.cdp("Input.dispatchKeyEvent",{"type":"rawKeyDown","key":" ","code":"Space"})
            drag(x,y,12,26)
            self.cdp("Input.dispatchKeyEvent",{"type":"keyUp","key":" ","code":"Space"})
            self.assertEqual(self.evaluate("[window.picks,viewport.x,viewport.y,nodes[0].x]"),[1,12,26,120])
            drag(x+12,y+26,180,276,1)
            self.assertEqual(self.evaluate("[window.picks,nodes.length,nodes[1]?.x,nodes[1]?.y,undoStack.length]"),[1,2,300,526,1])
            self.assertEqual(self.evaluate("performUndo();nodes.length"),1)
            self.assertEqual(self.evaluate("performRedo();nodes.length"),2)
        finally:
            self.cdp("Page.navigate", {"url":"about:blank"})
            with self.canvas_lock:
                self.state["canvas"] = original

    def test_large_canvas_gestures_reuse_nodes_paths_and_minimap(self):
        with self.canvas_lock:
            original = copy.deepcopy(self.state["canvas"])
        try:
            self.cdp("Page.navigate", {"url":f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id={CANVAS_ID}"})
            self.assertTrue(self.wait_for_canvas_ready_sync()["ok"])
            result = self.evaluate("""(async()=>{
                const frame=()=>new Promise(requestAnimationFrame);
                nodes=Array.from({length:250},(_,i)=>({id:'n'+i,type:'smart-material',
                    x:120+(i%20)*350,y:140+Math.floor(i/20)*280,w:220,h:150,images:[],displayNumber:i+1}));
                canvas.nodes=nodes;
                canvas.connections=nodes.slice(1).map((n,i)=>({from:'n'+i,to:n.id,kind:'input'}));
                render(); await frame(); await waitForCanvasPaint({...viewport});
                const el=world.querySelector('.image-node[data-id="n1"]');
                const line=world.querySelector('.conn-line[data-conn-index="0"]');
                const oldPath=line.getAttribute('d');
                const other=world.querySelector('.conn-line[data-conn-index="2"]');
                const otherPath=other.getAttribute('d');
                const dot=minimapContent.querySelector('.minimap-node');
                const mapView=minimapViewport;
                const initialLeft=mapView.style.left;
                const mouse=(target,type,x,y)=>target.dispatchEvent(new MouseEvent(type,
                    {bubbles:true,cancelable:true,clientX:x,clientY:y,button:0,buttons:type==='mouseup'?0:1}));
                mouse(shell,'mousedown',40,200);
                mouse(window,'mousemove',80,212);
                mouse(window,'mouseup',80,212);
                await frame();
                const panned=mapView.style.left!==initialLeft;
                clearTimeout(saveTimer);
                saveTimer=null;
                shell.dispatchEvent(new WheelEvent('wheel',{deltaY:100,bubbles:true,cancelable:true,clientX:500,clientY:240}));
                await frame();
                await waitForCanvasPaint({...viewport});
                const start=el.getBoundingClientRect();
                mouse(el,'mousedown',start.x+10,start.y+10);
                for(let i=1;i<=5;i++){
                    mouse(window,'mousemove',start.x+10+i*5,start.y+10+i*3);
                    await frame();
                }
                mouse(window,'mouseup',start.x+35,start.y+25);
                await frame();
                const moveX=()=>el.getBoundingClientRect().x-start.x;
                const moveY=()=>el.getBoundingClientRect().y-start.y;
                for(let deadline=performance.now()+5000;performance.now()<deadline &&
                    (Math.abs(moveX()-25)>=.2 || Math.abs(moveY()-15)>=.2);) await frame();
                const last=el.getBoundingClientRect();
                const end=line.getPointAtLength(line.getTotalLength());
                const hit=world.querySelector('.conn-hit[data-conn-index="0"]');
                const rect=nodeRect(nodes[1]);
                return {panned,zoomed:viewport.scale<1,stable:[el,line,other,dot,mapView].every(e=>e.isConnected),
                    moved:Math.abs(last.x-start.x-25)<0.2 && Math.abs(last.y-start.y-15)<0.2,
                    attached:Math.hypot(end.x-rect.x,end.y-rect.y-rect.height/2)<0.1,
                    updated:line.getAttribute('d')!==oldPath && hit.getAttribute('d')===line.getAttribute('d'),
                    untouched:other.getAttribute('d')===otherPath};
            })()""")
            self.assertTrue(all(result.values()),result)
            self.assertEqual(self.evaluate("window.__scriptCanvasBrowserErrors"), [])
        finally:
            self.cdp("Page.navigate", {"url":"about:blank"})
            with self.canvas_lock:
                self.state["canvas"] = original

    def test_zoomed_pan_coalesces_moves_and_saves_after_the_last_drag(self):
        with self.canvas_lock:
            original = copy.deepcopy(self.state["canvas"])
            initial_writes = len(self.state["writes"])
        try:
            self.cdp("Page.navigate", {"url":f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id={CANVAS_ID}"})
            self.assertTrue(self.wait_for_canvas_ready_sync()["ok"])
            result = self.evaluate("""(async()=>{
                const frame=()=>new Promise(requestAnimationFrame);
                nodes=Array.from({length:120},(_,i)=>({id:'pan'+i,displayNumber:i+1,
                    type:'smart-material',x:200,y:i*850,w:320,h:194,images:[{kind:'text',text:'第 '+i+' 格'}]}));
                canvas.nodes=nodes;
                canvas.connections=nodes.slice(1).map(n=>({from:'pan0',to:n.id,kind:'input'}));
                viewport={x:800,y:-10000,scale:2};
                render(); applyViewport(); await waitForCanvasPaint({...viewport});
                const row=canvasNodeElements.get('pan6'), text=row.querySelector('.media-text-preview');
                const snapshot=canvasSyncCurrentSnapshot();
                snapshot.nodes[6].images[0].text='snapshot only';
                snapshot.connections[0].from='snapshot only';
                const isolated=nodes[6].images[0].text==='第 6 格' && canvas.connections[0].from==='pan0';
                let transforms=0,markers=0;
                const observer=new MutationObserver(records=>{
                    for(const r of records){
                        if(r.target===world) transforms++;
                        if(r.target.classList.contains('minimap-node')) markers++;
                    }
                });
                observer.observe(shell,{subtree:true,attributes:true,attributeFilter:['style']});
                const mouse=(el,type,x,y)=>el.dispatchEvent(new MouseEvent(type,
                    {bubbles:true,cancelable:true,clientX:x,clientY:y,button:0,buttons:type==='mouseup'?0:1}));
                let drift=0;
                const revision=canvas.revision;
                for(let round=0;round<2;round++){
                    setSpaceCanvasPanReady(round===1);
                    mouse(round?text:shell,'mousedown',100,200);
                    for(let i=1;i<=6;i++){
                        for(let j=1;j<=5;j++){
                            const delta=(i-1)*5+j;
                            mouse(!round && j===5?text:window,'mousemove',100+2*delta,200+delta);
                        }
                        await frame();
                        const expected={x:800+round*60+i*10,y:-10000+round*30+i*5,scale:2};
                        const written=new DOMMatrix(world.style.transform);
                        drift=Math.max(drift,Math.abs(written.e-expected.x),Math.abs(written.f-expected.y));
                        await waitForCanvasPaint(expected);
                    }
                    if(round) await new Promise(resolve=>setTimeout(resolve,600));
                    mouse(window,'mouseup',160,230);
                    mouse(shell,'click',160,230);
                    await frame();
                }
                setSpaceCanvasPanReady(false);
                observer.disconnect();
                return {transforms,markers,drift,isolated,stable:row.isConnected && !panState,
                    deferred:!canvasSyncInFlight && revision===canvas.revision};
            })()""")
            self.assertTrue(result["stable"] and result["deferred"] and result["isolated"],result)
            self.assertEqual((result["transforms"],result["markers"],result["drift"]),(12,0,0),result)
            deadline=time.monotonic()+4
            while time.monotonic()<deadline:
                with self.canvas_lock:
                    if len(self.state["writes"])>initial_writes:
                        break
                time.sleep(.05)
            with self.canvas_lock:
                self.assertEqual(len(self.state["writes"]),initial_writes+1)
                self.assertEqual(self.state["canvas"]["viewport"],{"x":920,"y":-9940,"scale":2})
                self.assertEqual(len(self.state["canvas"]["nodes"]),120)
            self.assertEqual(self.evaluate("window.__scriptCanvasBrowserErrors"), [])
        finally:
            self.cdp("Page.navigate", {"url":"about:blank"})
            with self.canvas_lock:
                self.state["canvas"] = original
                del self.state["writes"][initial_writes:]

    def test_dense_zoom_coalesces_wheel_events_and_keeps_moving_anchor(self):
        with self.canvas_lock:
            original = copy.deepcopy(self.state["canvas"])
            initial_writes = len(self.state["writes"])
        try:
            self.cdp("Page.navigate", {"url":f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id={CANVAS_ID}"})
            self.assertTrue(self.wait_for_canvas_ready_sync()["ok"])
            result = self.evaluate("""(async()=>{
                const frame=()=>new Promise(requestAnimationFrame);
                nodes=Array.from({length:250},(_,i)=>({id:'n'+i,type:'smart-material',
                    x:120+(i%20)*350,y:140+Math.floor(i/20)*280,w:220,h:150,images:[],displayNumber:i+1}));
                canvas.nodes=nodes;
                canvas.connections=nodes.slice(1).map((n,i)=>({from:'n'+i,to:n.id,kind:'input'}));
                viewport={scale:.18,x:20,y:70};
                selectedId='n88'; selectedIds=[];
                render(); applyViewport(); await waitForCanvasPaint({...viewport});
                const head=canvasNodeElements.get('n88').querySelector('.node-head');
                const passive=canvasNodeElements.get('n89').querySelector('.node-head');
                const dot=minimapContent.querySelector('.minimap-node');
                const shellRect=shell.getBoundingClientRect();
                const expected={...viewport};
                let paints=0,rewrites=0,drift=0,lateReads=0;
                let previousTransform=world.style.transform;
                const deferredTimers=new Map();
                // Reading the viewport after writing the transform forces layout
                // of the media tree in the same animation frame.
                for(const el of [shell,minimapContent]){
                    for(const key of ['clientWidth','clientHeight']){
                        const read=Object.getOwnPropertyDescriptor(Element.prototype,key).get;
                        Object.defineProperty(el,key,{configurable:true,get(){
                            if(world.style.transform!==previousTransform) lateReads++;
                            return read.call(this);
                        }});
                    }
                }
                const obs=new MutationObserver(records=>{
                    for(const r of records){
                        if(r.target===world) paints++;
                        if(r.target===passive || r.target===dot) rewrites++;
                    }
                });
                for(const el of [world,passive,dot]) obs.observe(el,{attributes:true,attributeFilter:['style']});
                for(let i=0;i<8;i++){
                    for(let j=0;j<8;j++){
                        const deltaY=i<6?20:-20, clientX=500+10*j, clientY=350+5*i;
                        const k=Math.exp(-deltaY*.001);
                        expected.x=expected.x*k+(clientX-shellRect.left)*(1-k);
                        expected.y=expected.y*k+(clientY-shellRect.top)*(1-k);
                        expected.scale*=k;
                        const setTimer=window.setTimeout;
                        // The synthetic wheel stream stays active while each render is inspected.
                        window.setTimeout=(callback,ms,...args)=>{
                            if(ms!==120)return setTimer(callback,ms,...args);
                            const timerId=setTimer(callback,30000,...args);
                            deferredTimers.set(timerId,()=>callback(...args));
                            return timerId;
                        };
                        try{
                            shell.dispatchEvent(new WheelEvent('wheel',{bubbles:true,cancelable:true,
                                clientX,clientY,deltaY,ctrlKey:true}));
                        }finally{window.setTimeout=setTimer;}
                    }
                    await frame();
                    previousTransform=world.style.transform;
                    const m=new DOMMatrix(previousTransform);
                    drift=Math.max(drift,Math.abs(m.e-expected.x),Math.abs(m.f-expected.y),
                        Math.abs(m.a-expected.scale)*1000);
                    await waitForCanvasPaint(expected);
                    const headingScale=new DOMMatrix(head.style.transform).a;
                    drift=Math.max(drift,Math.abs(headingScale*expected.scale-1)*24);
                }
                obs.disconnect();
                for(const el of [shell,minimapContent]){
                    delete el.clientWidth;
                    delete el.clientHeight;
                }
                const markerStyle=()=>new DOMMatrix(getComputedStyle(minimapMarkerLayer).transform);
                const markerPositionMatches=()=>{
                    const targetMarkerStyle=new DOMMatrix(minimapMarkerLayer.style.transform);
                    const m=markerStyle();
                    return Math.abs(m.a-targetMarkerStyle.a)<.00001 &&
                        Math.abs(m.e-targetMarkerStyle.e)<.01 && Math.abs(m.f-targetMarkerStyle.f)<.01;
                };
                await waitForCanvasPaint(expected,markerPositionMatches);
                const live=dot.getBoundingClientRect();
                deferredTimers.get(wheelZoomTimer)();
                await frame();
                await waitForCanvasPaint(expected,markerPositionMatches);
                await frame(); await frame();
                const settled=dot.getBoundingClientRect();
                return {expected,paints,rewrites,drift,lateReads,mapDrift:Math.hypot(live.x-settled.x,live.y-settled.y),
                    labelFits:passive.getBoundingClientRect().width<=passive.parentElement.getBoundingClientRect().width+1,
                    dotConnected:dot.isConnected, headingConnected:head.isConnected, gestureEnded:!wheelZoomTimer};
            })()""")
            self.assertEqual((result["paints"],result["rewrites"]), (8,0),result)
            self.assertEqual(result["lateReads"],0,result)
            self.assertLess(result["drift"],0.1,result)
            self.assertLess(result["mapDrift"],0.1,result)
            self.assertTrue(result["labelFits"], result)
            self.assertTrue(result["dotConnected"] and result["headingConnected"] and result["gestureEnded"], result)
            deadline = time.monotonic()+5
            while time.monotonic()<deadline:
                with self.canvas_lock:
                    if abs(self.state["canvas"]["viewport"]["scale"]-result["expected"]["scale"])<1e-7:
                        break
                time.sleep(.05)
            with self.canvas_lock:
                for key,value in result["expected"].items():
                    self.assertAlmostEqual(self.state["canvas"]["viewport"][key],value)
            self.assertEqual(self.evaluate("window.__scriptCanvasBrowserErrors"), [])
        finally:
            self.cdp("Page.navigate", {"url":"about:blank"})
            with self.canvas_lock:
                self.state["canvas"] = original
                del self.state["writes"][initial_writes:]

    def test_long_canvas_shift_focus_survives_jitter_and_preserves_nodes(self):
        with self.canvas_lock:
            original = copy.deepcopy(self.state["canvas"])
            initial_writes = len(self.state["writes"])
        try:
            self.cdp("Page.navigate", {"url":f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id={CANVAS_ID}"})
            self.assertTrue(self.wait_for_canvas_ready_sync()["ok"])
            self.evaluate("""(async()=>{
                nodes=Array.from({length:90},(_,i)=>({id:'row'+i,displayNumber:i+1,type:'smart-material',
                    x:600,y:i*850,w:320,h:194,images:[{kind:'text',text:'长画布节点 '+i}]}));
                canvas.nodes=nodes;
                canvas.connections=nodes.slice(1).map(n=>({from:'row0',to:n.id,kind:'input'}));
                viewport={x:0,y:100-6*850*.32,scale:.32};
                render(); applyViewport(); await waitForCanvasPaint({...viewport});
                window.row=canvasNodeElements.get('row6');
                window.focusCalls=0; window.snapshots=0;
                const focus=focusSmartNodeInViewport, snapshot=snapshotForUndo;
                focusSmartNodeInViewport=(...args)=>{focusCalls++;return focus(...args)};
                snapshotForUndo=()=>{snapshots++;return snapshot()};
            })()""")
            for jitter in (2,0):
                # Expire the previous wheel save exactly between the two clicks.
                self.evaluate("""(()=>{
                    const timer=window.setTimeout;
                    window.setTimeout=fn=>{window.expireSave=fn;return 0};
                    try{scheduleViewportSave()}finally{window.setTimeout=timer}
                })()""")
                x,y = self.evaluate("(()=>{const r=row.getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()")
                for count in (1,2):
                    for phase,dx in (("mousePressed",0),("mouseMoved",jitter),("mouseReleased",jitter)):
                        if phase=="mouseMoved" and not jitter:
                            continue
                        self.cdp("Input.dispatchMouseEvent", {"type":phase,"x":x+dx,"y":y,"button":"left",
                            "buttons":0 if phase=="mouseReleased" else 1,"clickCount":count,"modifiers":8})
                    if count==1:
                        first_click = self.evaluate("""(()=>{
                            const candidate=shiftNodeClickCandidate;
                            // CDP round trips on slow runners can exceed the user's double-click window.
                            // Fire the pending save at the instant of the first release.
                            if(candidate)candidate.at=Date.now();
                            expireSave();
                            return {pending:!!candidate, saving:canvasSyncInFlight, mounted:row.isConnected};
                        })()""")
                        self.assertEqual(first_click, {"pending": True, "saving": False, "mounted": True})
                result=self.evaluate("""(async()=>{
                    for(let deadline=performance.now()+5000;focusMotion && performance.now()<deadline;)
                        await new Promise(requestAnimationFrame);
                    await waitForCanvasPaint({...viewport});
                    const r=row.getBoundingClientRect();
                    return {calls:focusCalls,snapshots,menu:createMenu.classList.contains('open'),
                        mounted:row.isConnected,scale:viewport.scale,center:Math.abs(r.x+r.width/2-shell.clientWidth/2),
                        edges:canvas.connections.length,drag:!!portDragState};
                })()""")
                self.assertEqual((result["calls"],result["snapshots"]),(1,0),result)
                self.assertTrue(result["mounted"] and not result["menu"] and not result["drag"],result)
                self.assertGreater(result["scale"],1,result)
                self.assertLess(result["center"],1,result)
                self.assertEqual(result["edges"],89)
                self.evaluate("""(async()=>{
                    focusCalls=0; viewport={x:0,y:100-6*850*.32,scale:.32};
                    applyViewport();
                    await waitForCanvasPaint({...viewport});
                })()""")
            self.assertEqual(self.evaluate("window.__scriptCanvasBrowserErrors"), [])
        finally:
            self.cdp("Page.navigate", {"url":"about:blank"})
            with self.canvas_lock:
                self.state["canvas"] = original
                del self.state["writes"][initial_writes:]

    def test_long_canvas_overview_and_focus_keep_visible_content(self):
        with self.canvas_lock:
            original = copy.deepcopy(self.state["canvas"])
            initial_writes = len(self.state["writes"])
        self.cdp("Page.navigate", {"url":f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id={CANVAS_ID}"})
        self.assertTrue(self.wait_for_canvas_ready_sync()["ok"])
        try:
            result=self.evaluate("""(async()=>{
                const frame=()=>new Promise(requestAnimationFrame);
                nodes=[0,75000].map((y,i)=>({id:'n'+i,type:'smart-material',x:120,y,w:320,h:194,
                    images:[{kind:'image',name:'sample.png',url:'/static/images/logo.png',natural_w:150,natural_h:150}]}));
                nodes.push({id:'group',type:'smart-group',x:80,y:5000,w:1352,h:274,items:[]});
                canvas.connections=[{from:'n0',to:'n1',kind:'input'}];
                render(); applyViewport(); await frame();
                const first=canvasNodeElements.get('n0'),last=canvasNodeElements.get('n1');
                const img=last.querySelector('img');
                await img.decode();
                await frame();
                toast('测试提示',{action:'logs'});
                enterZoomPreview();
                await waitForCanvasPaint({...viewport},()=>world.classList.contains('extended-canvas')
                    && getComputedStyle(world).backfaceVisibility==='visible');
                const notice=document.getElementById('toast'), button=notice.querySelector('button');
                const transparent=getComputedStyle(notice).pointerEvents==='none' && getComputedStyle(button).pointerEvents==='auto';
                const group=canvasNodeElements.get('group');
                const barFits=group.querySelector('.smart-group-drag-bar').getBoundingClientRect().height<=group.getBoundingClientRect().height;
                const fits=first.getBoundingClientRect().top>=0 && last.getBoundingClientRect().bottom<=shell.clientHeight;
                const frames=[];
                if(viewportFrame)cancelAnimationFrame(viewportFrame);
                viewportFrame=0;
                const nativeFrame=window.requestAnimationFrame;
                let drawFocusFrame;
                window.requestAnimationFrame=callback=>{
                    if(callback!==drawViewportFrame)return nativeFrame(callback);
                    drawFocusFrame=callback;
                    return -1;
                };
                try{
                    focusSmartNodeInViewport('n1');
                    const start=focusMotion.at;
                    for(let i=1;i<=6;i++){
                        drawFocusFrame(start+i*40);
                        await waitForCanvasPaint({...viewport},()=>getComputedStyle(world).willChange==='auto');
                        const style=getComputedStyle(world);
                        frames.push({flat:style.willChange==='auto' && style.backfaceVisibility==='visible'
                            && !world.getAnimations().length && !world.style.transform.includes('translate3d'),
                            visible:img.isConnected && img.naturalWidth>0 && last.getBoundingClientRect().height>0,
                            synced:Math.abs(new DOMMatrix(style.transform).a-viewport.scale)<.001});
                    }
                }finally{
                    window.requestAnimationFrame=nativeFrame;
                    viewportFrame=0;
                }
                shell.dispatchEvent(new WheelEvent('wheel',{deltaY:80,bubbles:true,cancelable:true,clientX:400,clientY:300}));
                await frame();const stopped=viewport.scale;
                await new Promise(r=>setTimeout(r,320));
                return {fits,frames,transparent,barFits,interrupted:stopped===viewport.scale,overview:!!zoomPreviewState};
            })()""")
            self.assertTrue(result["transparent"] and result["barFits"],result)
            self.assertTrue(result["fits"] and not result["overview"] and result["interrupted"],result)
            self.assertTrue(all(all(frame.values()) for frame in result["frames"]),result)
            self.assertEqual(self.evaluate("window.__scriptCanvasBrowserErrors"), [])
        finally:
            self.cdp("Page.navigate", {"url":"about:blank"})
            with self.canvas_lock:
                self.state["canvas"] = original
                del self.state["writes"][initial_writes:]

    def test_shift_drag_threshold_preserves_input_and_story_connections(self):
        with self.canvas_lock:
            original = copy.deepcopy(self.state["canvas"])
            initial_writes = len(self.state["writes"])
        try:
            self.cdp("Page.navigate", {"url":f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id={CANVAS_ID}"})
            self.assertTrue(self.wait_for_canvas_ready_sync()["ok"])
            self.evaluate("""(()=>{
                nodes=[{id:'a',type:'smart-material',x:100,y:250,w:320,h:194,images:[{kind:'text',text:'示例'}]},
                    {id:'b',type:'smart-image-generator',x:640,y:250,w:320,h:194,images:[]}];
                selectedId=''; selectedIds=[]; canvas.nodes=nodes; canvas.connections=[];
                viewport={x:0,y:0,scale:1}; render(); applyViewport();
            })()""")
            for button,buttons,kind in (("left",1,"input"),("right",2,"story")):
                for phase,x in (("mousePressed",180),("mouseMoved",182),("mouseMoved",700),("mouseReleased",700)):
                    self.cdp("Input.dispatchMouseEvent", {"type":phase,"x":x,"y":320,"button":button,
                        "buttons":0 if phase=="mouseReleased" else buttons,"clickCount":1,"modifiers":8})
                    if phase=="mouseMoved":
                        self.assertEqual(self.evaluate("!!pendingUndoSnapshot && !!world.querySelector('.port-drag-temp')"),x==700)
                self.assertEqual(self.evaluate("canvas.connections.map(c=>[c.from,c.to,c.kind])"),[["a","b",kind]])
                if kind=="input":
                    # Starting a possible pan must not intercept the second click on a wire.
                    x,y=self.evaluate("""(()=>{
                        const path=world.querySelector('.conn-hit');
                        const p=path.getPointAtLength(path.getTotalLength()*.3);
                        return [p.x,p.y];
                    })()""")
                    for count in (1,2):
                        for phase,pressed in (("mousePressed",1),("mouseReleased",0)):
                            self.cdp("Input.dispatchMouseEvent", {"type":phase,"x":x,"y":y,
                                "button":"left","buttons":pressed,"clickCount":count})
                    self.assertEqual(self.evaluate("[canvas.connections.length,createMenu.classList.contains('open')]"),[0,False])
                    self.assertEqual(self.evaluate("performUndo();canvas.connections.length"),1)
                self.assertEqual(self.evaluate("performUndo();canvas.connections.length"),0)
            self.assertEqual(self.evaluate("window.__scriptCanvasBrowserErrors"), [])
        finally:
            self.cdp("Page.navigate", {"url":"about:blank"})
            with self.canvas_lock:
                self.state["canvas"] = original
                del self.state["writes"][initial_writes:]

    def test_group_title_drag_and_background_pan(self):
        group = {"id":"group", "type":"smart-group", "title":"人物资产", "x":200, "y":150,
                 "w":640, "h":460, "items":["one","two"]}
        def member(name, x, kind="smart-material"):
            return {"id":name, "type":kind, "title":name, "x":x, "y":300,
                    "w":130, "h":100, "images":[]}
        with self.canvas_lock:
            original = copy.deepcopy(self.state["canvas"])
            self.state["canvas"].update(nodes=[group,member("one",260),member("two",520,"smart-image-generator"),member("outside",900)],
                                       viewport={"x":180,"y":160,"scale":0.24}, connections=[])

        def pointer_gesture(selector, offset, expected_target=None, delta=(40,24)):
            point = self.evaluate(f"""(() => {{
                const el=document.querySelector({json.dumps(selector)});
                const rect=el.getBoundingClientRect();
                const x=rect.left+rect.width/2, y=rect.top+rect.height*{offset};
                const target=document.elementFromPoint(x,y);
                const expected={json.dumps(expected_target)};
                return {{x,y,hit:expected ? !!target?.closest(expected) : el.contains(target),
                         actual:target?.outerHTML.slice(0,200)}};
            }})()""")
            self.assertTrue(point["hit"], (selector, point))
            x, y = point["x"], point["y"]
            for kind, dx, dy, buttons in (("mousePressed",0,0,1),("mouseMoved",*delta,1),("mouseReleased",*delta,0)):
                self.cdp("Input.dispatchMouseEvent", {"type":kind,"x":x+dx,"y":y+dy,
                         "button":"left","buttons":buttons,"clickCount":1})

        def state():
            return self.evaluate("({positions:Object.fromEntries(nodes.map(n=>[n.id,[n.x,n.y]])),"
                                 "viewport:[viewport.x,viewport.y],scale:viewport.scale,selected:selectedId})")
        try:
            self.cdp("Page.navigate", {"url":f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id={CANVAS_ID}"})
            self.assertTrue(self.wait_for_canvas_ready_sync()["ok"])
            before = state()
            pointer_gesture(".smart-group-card", 0.83)
            panned = state()
            self.assertEqual(panned["positions"], before["positions"])
            self.assertEqual(panned["selected"], before["selected"])
            for i, delta in enumerate((40,24)):
                self.assertAlmostEqual(panned["viewport"][i]-before["viewport"][i], delta)
            pointer_gesture('[data-creation-title="one"]', 0.5, ".smart-group-drag-bar")
            moved = state()
            self.assertEqual(moved["viewport"], panned["viewport"])
            self.assertEqual(moved["positions"]["outside"], before["positions"]["outside"])
            for nid in ("group","one","two"):
                for i, delta in enumerate((40,24)):
                    self.assertAlmostEqual(moved["positions"][nid][i]-before["positions"][nid][i], delta/moved["scale"])
            pointer_gesture('[data-creation-title="outside"]', 0.5, "#shell")
            self.assertEqual(state()["positions"], moved["positions"])
            for i, delta in enumerate((40,24)):
                self.assertAlmostEqual(state()["viewport"][i]-moved["viewport"][i], delta)
            before_single = state()
            pointer_gesture('.image-node[data-id="two"]', 0.5)
            single = state()
            self.assertEqual(single["viewport"], before_single["viewport"])
            for nid in ("group","one","outside"):
                self.assertEqual(single["positions"][nid], before_single["positions"][nid])
            for i, delta in enumerate((40,24)):
                self.assertAlmostEqual(single["positions"]["two"][i]-before_single["positions"]["two"][i], delta/single["scale"])
            self.evaluate("new Promise(resolve=>setTimeout(()=>resolve(true), Math.max(0,suppressNodeClickUntil-Date.now()+1)))")
            if single["selected"] != "two":
                pointer_gesture('.image-node[data-id="two"]', 0.5, delta=(0,0))
            pointer_gesture('[data-node-id="two"][data-smart-node-action="rename"]', 0.5, delta=(0,0))
            self.assertEqual(self.evaluate("document.activeElement.dataset.nodeTitleInput"), "two")
            self.cdp("Input.insertText", {"text":"场景图"})
            self.cdp("Input.dispatchKeyEvent", {"type":"keyDown","key":"Enter","code":"Enter","windowsVirtualKeyCode":13})
            self.assertEqual(self.evaluate("nodes.find(n=>n.id==='two').title"), "场景图")
        finally:
            self.cdp("Page.navigate", {"url":"about:blank"})
            with self.canvas_lock:
                self.state["canvas"] = original

    def test_grouped_references_draw_and_disconnect_at_the_actual_node(self):
        def card(node_id, kind, x, y):
            return dict(id=node_id, title=node_id, type=kind, x=x, y=y, w=140, h=110, images=[])
        group = dict(id="assets", title="场景资产", type="smart-group", x=180, y=100,
                     w=650, h=440, items=["ref","image1","image2"])
        fixture = [group, card("ref","smart-material",220,190),
                   card("image1","smart-image-generator",610,190),
                   card("image2","smart-image-generator",610,360),
                   card("external","smart-material",10,560),
                   card("video","smart-video-generator",950,260)]
        pairs = [("ref","image1"), ("external","image1"), ("external","image2"),
                 ("image1","video"), ("image2","video")]
        edges = [{"from":start, "to":end, "kind":"input"} for start,end in pairs]
        edges += [{"from":"external","to":end,"kind":"story"} for end in ("image1","image2")]
        edges.append({"from":"ref","to":"assets","kind":"story"})
        with self.canvas_lock:
            original = copy.deepcopy(self.state["canvas"])
            self.state["canvas"].update(nodes=fixture, connections=edges, viewport={"x":40,"y":40,"scale":0.8})
        try:
            self.cdp("Page.navigate", {"url":f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id={CANVAS_ID}"})
            self.assertTrue(self.wait_for_canvas_ready_sync()["ok"])
            result = self.evaluate("""(() => {
                const lines=[...world.querySelectorAll('.conn-line')];
                const endpoints=lines.map(line=>{
                    const indices=line.dataset.connIndex.split(',').map(Number);
                    const edge=canvas.connections[indices[0]];
                    const rect=nodeRect(nodes.find(n=>n.id===(edge.kind==='story'?'assets':edge.to)));
                    const end=line.getPointAtLength(line.getTotalLength());
                    return [indices,Math.hypot(end.x-rect.x,end.y-rect.y-rect.height/2)<0.1];
                });
                const inside=lines.find(line=>line.dataset.connIndex==='0');
                const middle=inside.getPointAtLength(inside.getTotalLength()/2).matrixTransform(inside.getScreenCTM());
                const hit=document.elementFromPoint(middle.x,middle.y)?.closest('[data-conn-index]');
                return {endpoints,insideHit:hit?.dataset.connIndex};
            })()""")
            self.assertEqual(result["endpoints"], [[[i], True] for i in range(5)] + [[[5,6], True], [[7], True]])
            self.assertEqual(result.get("insideHit"), "0")
            remaining = self.evaluate("""(() => {
                world.querySelector('.conn-cut[data-conn-index="1"]').dispatchEvent(new MouseEvent('click',{bubbles:true}));
                return canvas.connections.filter(e=>e.kind==='input').map(e=>[e.from,e.to]);
            })()""")
            self.assertEqual(remaining, [list(pair) for i,pair in enumerate(pairs) if i != 1])
        finally:
            self.cdp("Page.navigate", {"url":"about:blank"})
            with self.canvas_lock:
                self.state["canvas"] = original

    def test_opening_agent_image_nodes_preserves_shared_identity(self):
        from studio_execution import recipe
        master = {"id":"master", "displayNumber":1, "type":"smart-image-generator", "title":"母图",
                  "x":80, "y":80, "w":316, "h":194, "images":[], "outputKind":"image",
                  "creationId":"shared-image", "creationOwnerNodeId":"master", "creationInputBinding":[],
                  "runSettings":{"engine":"api", "apiKind":"image", "capabilityParameters":{},
                                 "provider_id":"", "model":"", "imageFamilyId":"", "count":1}}
        master["creationSignature"] = json.dumps(recipe(master), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        sibling = {**copy.deepcopy(master), "id":"other-part", "displayNumber":2, "x":480}
        with self.canvas_lock:
            original = copy.deepcopy(self.state["canvas"])
            self.state["canvas"].update(nodes=[master,sibling], connections=[])
        try:
            self.cdp("Page.navigate", {"url":f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id={CANVAS_ID}"})
            result = self.evaluate("""(async()=>{
                const until=performance.now()+15000;
                while(performance.now()<until){
                    const shared=document.querySelector('.image-node[data-id="other-part"]');
                    if(shared)return [!!shared.querySelector('[data-production-master]'),nodes.find(n=>n.id==='other-part').creationId];
                    await new Promise(resolve=>setTimeout(resolve,80));
                }
                return [];
            })()""")
            self.assertEqual(result, [False,"shared-image"])
        finally:
            self.cdp("Page.navigate", {"url":"about:blank"})
            with self.canvas_lock:
                self.state["canvas"] = original

    def test_source_reference_survives_canvas_save_reload_and_workflow_export(self):
        url = f"http://127.0.0.1:{self.port}/static/smart-canvas.html?id={CANVAS_ID}"
        self.cdp("Page.navigate", {"url": url})
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                ready = self.evaluate("typeof canvas !== 'undefined' && canvas?.id === " + json.dumps(CANVAS_ID) + " && !!document.getElementById('world')")
                if ready:
                    break
            except AssertionError:
                pass
            time.sleep(0.1)
        else:
            self.fail(f"smart-canvas 未启动：{self.evaluate('JSON.stringify({url:location.href, errors:window.__scriptCanvasBrowserErrors})')}")

        sync = self.wait_for_canvas_ready_sync()
        self.assertTrue(sync["ok"], f"首次载入未完成 canvas-ready 与保存同步：{sync}")

        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                controls_ready = self.evaluate("!!document.getElementById('smartWorkflowToggle')?.onclick && !!document.getElementById('smartWorkflowImportInput')")
                if controls_ready:
                    break
            except AssertionError:
                pass
            time.sleep(0.1)
        else:
            self.fail("工作流导入控件尚未绑定交互")

        created = self.evaluate(r"""(async()=>{
          const sourceRef={module:'script',projectId:'script-source-project',projectRevision:12,
            importId:'script-source-import',sourceNodeId:'episode-1',sourceContentSha256:'a'.repeat(64),sourceStart:0,sourceEnd:8};
          nodes=[
            {id:'fixture-episode',type:'smart-material',title:'第 1 集',x:0,y:0,
              images:[{kind:'text',text:'整集剧本正文'}],sourceRef},
            {id:'fixture-segment',type:'smart-material',title:'第 1 场·分段 1',x:360,y:0,
              images:[{kind:'text',text:'😀中文分段正文'}],
              sourceRef:{...sourceRef,sourceNodeId:'segment-1',sourceContentSha256:'b'.repeat(64),sourceStart:0,sourceEnd:7},
              production:{role:'segment',order:1}}
          ];
          canvas.nodes=nodes;
          canvas.connections=[];
          canvas.scriptImports={schema_version:1,requests:{'request-1':{request_id:'request-1'}},snapshots:{'import-1':{
            import_id:'import-1',source_project_id:'script-source-project',source_revision:12,
            episodes:[{source_node_id:'fixture-episode',segments:[{node_id:'fixture-segment',source_segment_id:'segment-1',content_sha256:'b'.repeat(64)}]}]
          }}};
          canvas.revision=1;canvas.updated_at=100;
          selectedId='';selectedIds=[];
          canvasSyncRememberBase(canvas);
          const saved=await saveCanvas();
          return {saved, revision:canvas.revision, payload:JSON.stringify(canvas.scriptImports)};
        })()""")
        self.assertTrue(created and created["saved"], created)
        with self.canvas_lock:
            self.assertEqual(len(self.state["writes"]), 1,
                             [write["base_revision"] for write in self.state["writes"]])
            expected_imports = json.loads(created["payload"])
            expected_imports.setdefault("advisorySnapshots", {})
            self.assertEqual(self.state["writes"][0]["script_imports"], expected_imports)
            self.assertEqual(self.state["canvas"]["nodes"][1]["sourceRef"]["sourceStart"], 0)

        self.cdp("Page.reload")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                loaded = self.evaluate("typeof canvas !== 'undefined' && canvas?.revision === 2 && canvas?.scriptImports?.snapshots?.['import-1']?.episodes?.length === 1")
                if loaded:
                    break
            except AssertionError:
                pass
            time.sleep(0.1)
        else:
            self.fail("重新载入没有恢复来源引用与脚本导入索引")

        sync = self.wait_for_canvas_ready_sync()
        self.assertTrue(sync["ok"], f"重载后应用启动尚未完成，不能操作工作流面板：{sync}")

        workflow = {
            "nodes": [
                {"id": "incoming-episode", "type": "smart-material", "title": "导入的整集", "x": 0, "y": 0,
                 "images": [{"kind": "text", "text": "完整文本"}],
                 "sourceRef": {"module": "script", "projectId": "another-script", "projectRevision": 4,
                               "importId": "another-import", "sourceNodeId": "episode-9",
                               "sourceContentSha256": "c" * 64, "sourceStart": 10, "sourceEnd": 18}},
                {"id": "incoming-segment", "type": "smart-material", "title": "导入分段", "x": 300, "y": 0,
                 "images": [{"kind": "text", "text": "某一段"}],
                 "sourceRef": {"module": "script", "projectId": "another-script", "projectRevision": 4,
                               "importId": "another-import", "sourceNodeId": "segment-9",
                               "sourceContentSha256": "d" * 64, "sourceStart": 10, "sourceEnd": 13},
                 "production": {"role": "segment", "order": 1}},
            ],
            "connections": [],
            "script_imports": {"schema_version": 1, "snapshots": {"incoming-receipt": {
                "import_id": "incoming-receipt", "source_project_id": "another-script", "source_revision": 4,
                "episodes": [{"source_node_id": "incoming-episode", "segments": [
                    {"node_id": "incoming-segment", "source_segment_id": "segment-9", "content_sha256": "d" * 64}
                ]}],
            }}},
        }
        with self.canvas_lock:
            self.state["import_workflow"] = copy.deepcopy(workflow)
        self.assertTrue(self.open_workflow_transfer_panel(), "通过真实工具栏操作打开工作流面板失败")
        encoded_workflow = json.dumps(json.dumps(workflow, ensure_ascii=False))
        expression = (
            "(()=>{const input=document.getElementById('smartWorkflowImportInput');if(!input)return null;"
            "const file=new File([" + encoded_workflow + "],'script-workflow.json',{type:'application/json'});"
            "const transfer=new DataTransfer();transfer.items.add(file);"
            "Object.defineProperty(input,'files',{configurable:true,value:transfer.files});"
            "input.dispatchEvent(new Event('change',{bubbles:true}));"
            "return transfer.files.length;})()"
        )
        import_trigger = self.evaluate(expression)
        self.assertEqual(import_trigger, 1, import_trigger)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            state = self.evaluate("({count:nodes.length, transfers:Object.keys({...canvas?.scriptImports?.snapshots,...canvas?.scriptImports?.advisorySnapshots}).filter(key=>key.startsWith('scriptimport_transfer_')).length})")
            if state and state["count"] >= 4 and state["transfers"] == 1:
                break
            time.sleep(0.1)
        else:
            debug = self.evaluate("JSON.stringify({errors:window.__scriptCanvasBrowserErrors,modal:document.getElementById('smartWorkflowTransferModal')?.className,input:document.getElementById('smartWorkflowImportInput')?.files?.length,sub:document.getElementById('smartWorkflowTransferSub')?.textContent,meta:document.getElementById('smartWorkflowExportMeta')?.textContent,toast:document.getElementById('toast')?.textContent,ids:nodes.map(n=>n.id),imports:canvas?.scriptImports})")
            with self.canvas_lock:
                debug += f" server_posts={self.state['import_posts']}"
            self.fail(f"工作流文件导入没有建立映射后的来源记录：{state}; {debug}")
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            with self.canvas_lock:
                saved_transfers = [key for key in {**self.state["canvas"]["scriptImports"]["snapshots"],
                                                    **self.state["canvas"]["scriptImports"].get("advisorySnapshots", {})}
                                   if key.startswith("scriptimport_transfer_")]
                import_posts = self.state["import_posts"]
            if saved_transfers and import_posts == 1:
                break
            time.sleep(0.1)
        else:
            self.fail("导入后的节点及来源索引没有通过真实画布保存请求持久化")

        transfer_state = self.evaluate(r"""(()=>{
          const allSnapshots={...canvas.scriptImports.snapshots,...canvas.scriptImports.advisorySnapshots};
          const transferred=Object.entries(allSnapshots).find(([key])=>key.startsWith('scriptimport_transfer_'))?.[1];
          const episode=transferred?.episodes?.[0];
          const byId=new Map(nodes.map(node=>[node.id,node]));
          return {episode,sourceRef:byId.get(episode?.source_node_id)?.sourceRef,
            sourceId:episode?.source_node_id,segmentId:episode?.segments?.[0]?.node_id};
        })()""")
        self.assertTrue(transfer_state and transfer_state["episode"], transfer_state)
        self.assertEqual(transfer_state["sourceRef"]["sourceNodeId"], "episode-9")

        self.assertTrue(self.open_workflow_transfer_panel(), "导入关闭面板后，无法通过真实工具栏重新打开")
        actual_download = self.evaluate(r"""(async()=>{
          window.__scriptWorkflowDownload=null;
          const original=URL.createObjectURL;
          const originalClick=HTMLAnchorElement.prototype.click;
          URL.createObjectURL=blob=>{window.__scriptWorkflowBlob=blob;return original.call(URL,blob);};
          HTMLAnchorElement.prototype.click=function(){window.__scriptWorkflowFilename=this.download;};
          document.querySelector('.workflow-export-actions button.secondary').click();
          for(let i=0;i<80&&!window.__scriptWorkflowBlob;i++)await new Promise(resolve=>setTimeout(resolve,25));
          HTMLAnchorElement.prototype.click=originalClick;
          if(!window.__scriptWorkflowBlob)return null;
          return {filename:window.__scriptWorkflowFilename,text:await window.__scriptWorkflowBlob.text()};
        })()""")
        self.assertTrue(actual_download and actual_download["filename"].endswith(".json"), actual_download)
        downloaded_workflow = json.loads(actual_download["text"])
        self.assertEqual(len(downloaded_workflow["nodes"]), 2)
        self.assertIn(transfer_state["sourceId"], [node["id"] for node in downloaded_workflow["nodes"]])
        self.assertIn(transfer_state["segmentId"], [node["id"] for node in downloaded_workflow["nodes"]])
        self.assertEqual(downloaded_workflow["script_imports"].get("schema_version"), 1)
        self.assertEqual(len(downloaded_workflow["script_imports"]["snapshots"]), 1)
        exported_episode = next(iter(downloaded_workflow["script_imports"]["snapshots"].values()))["episodes"][0]
        self.assertEqual(exported_episode["source_node_id"], transfer_state["sourceId"])
        self.assertEqual(exported_episode["segments"][0]["node_id"], transfer_state["segmentId"])

        self.evaluate("document.getElementById('smartWorkflowTransferModal')?.classList.remove('open')")
        screenshot = self.cdp("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
        screenshot_path = self.validation / "script-canvas-source-chain.png"
        screenshot_path.write_bytes(base64.b64decode(screenshot["data"]))
        self.assertGreater(screenshot_path.stat().st_size, 1000)

        with self.canvas_lock:
            errors = self.evaluate("window.__scriptCanvasBrowserErrors")
            self.assertGreaterEqual(len(self.state["writes"]), 2)
            self.assertTrue(self.state["canvas"]["scriptImports"]["snapshots"])
        self.assertEqual(errors, [], errors)


if __name__ == "__main__":
    unittest.main()
