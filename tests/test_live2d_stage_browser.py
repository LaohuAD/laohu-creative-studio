"""Render real pixels with synthetic RGBA layers, independent of private projects or demo assets."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_studio_brand_browser as _brand  # noqa: E402


@unittest.skipUnless(_brand.CHROME and _brand.NODE, "需要本机 Chrome/Chromium 和 Node.js")
class Live2DStageBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class browser(_brand.StudioBrandBrowserTests):
            graphics_flags = ("--enable-unsafe-swiftshader",)
        browser.setUpClass()
        cls.addClassCleanup(browser.tearDownClass)
        cls.browser = browser()
        url = f"http://127.0.0.1:{browser.http_port}/fixture/brand-storage-ready.html"
        cls.browser.cdp("Page.navigate", {"url": url})
        cls.browser.wait_for_document(url)

    def test_poster_and_live_companion_use_distinct_modes(self):
        b = self.browser
        url = f"http://127.0.0.1:{b.http_port}/static/live2d.html?id=twoforms"
        setup = b.cdp("Page.addScriptToEvaluateOnNewDocument", {"source": """
          const fetchAsset=window.fetch;
          window.polls=0;window.errors=[];
          window.addEventListener('error',e=>window.errors.push(e.message));
          window.fetch=(url,opts)=>{
            if(url==='/api/studio/projects?module=live2d'){
              return Promise.resolve(Response.json({projects:[
                {id:'different',name:'双形态',url:'/static/live2d.html?id=different',
                 avatar:{source_id:'mat_mock',poster_id:'mat_other',layers:4,pet_layers:5}},
                {id:'rigged',name:'可动角色',url:'/static/live2d.html?id=rigged',
                 avatar:{source_id:'mat_mock',poster_id:'mat_pet',layers:4,pet_layers:5}}
              ]}));
            }
            if(url==='/api/studio/live2d/twoforms/activity'){
              window.polls++;
              return Promise.resolve(Response.json({state:'working',activity:'image_generation',
                sequence:1,action:'draw',expression:'neutral',intensity:1,active_count:1}));
            }
            if(url!=='/api/studio/live2d/twoforms') return fetchAsset(url,opts);
            const art=document.createElement('canvas').toDataURL();
            return Promise.resolve(Response.json({id:'twoforms',module:'live2d',revision:2,name:'双形态',
              live2d:{source_id:'mat_mock',source_url:art,layers:[],pet:{poster_id:'mat_pet',posterUrl:art},
                references:{pet:{title:'Q',url:art,source:'https://example.com',credit:'demo'}}}}));
          };
          window.WebSocket=class {close(){}};
        """})
        try:
            b.cdp("Page.navigate", {"url": url})
            b.wait_for_document(url)
            result = b.evaluate("""(async()=>{
                const el=id=>document.getElementById(id);
                const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
                for(let i=0;i<100 && el('relatedAvatar').hidden;i++) await wait(25);
                const link=el('relatedAvatar');
                const hostTarget=link.search;
                el('petForm').click();
                const petTarget=link.search, petPage=location.search;
                const poster=!el('petPoster').hidden && el('companion').hidden && !el('linkWork').hidden;
                el('sheet').click();
                const title=el('sheetTitle').innerText;
                el('closeSheet').click();
                const off=window.polls;
                el('linkWork').click();
                for(let i=0;i<100 && !el('activityLabel').innerText.includes('生成图片');i++) await wait(20);
                const still=el('activityLabel').innerText;
                el('testBody').click();
                const trialHidden=link.hidden;
                const sample=document.createElement('canvas');
                sample.width=sample.height=50;
                const ctx=sample.getContext('2d',{willReadFrequently:true});
                const visible=()=>{
                    ctx.clearRect(0,0,50,50);
                    ctx.drawImage(el('companion'),0,0,50,50);
                    return ctx.getImageData(0,0,50,50).data.filter((a,i)=>i%4===3 && a>80).length;
                };
                for(let i=0;i<125 && visible()<50;i++) await wait(40);
                const pixels=visible();
                for(let i=0;i<120 && !el('activityLabel').innerText.includes('生成图片');i++) await wait(25);
                const label=el('activityLabel').innerText;
                el('linkWork').click();
                const count=window.polls;
                document.querySelector('[data-act="wave"]').click();
                await wait(850);
                const manual=el('activityLabel').innerText;
                el('testBody').click();
                const restored=!el('petPoster').hidden && el('companion').hidden;
                el('hostForm').click();
                return {hostTarget,petTarget,petPage,trialHidden,hostPage:location.search,
                    poster,still,pixels,title,off,count,label,manual,stopped:window.polls===count,restored,
                    presenter:!el('avatar').hidden && el('petPoster').hidden,errors:window.errors};
            })()""")
            self.assertEqual(result["errors"], [])
            self.assertEqual(result["hostTarget"], "?id=rigged")
            self.assertEqual(result["petTarget"], "?id=rigged&form=pet")
            self.assertEqual(result["petPage"], "?id=twoforms&form=pet")
            self.assertEqual(result["hostPage"], "?id=twoforms")
            self.assertTrue(result["trialHidden"])
            self.assertEqual(result["title"], "Q")
            self.assertGreater(result["pixels"], 50, result)
            self.assertEqual(result["off"], 0)
            self.assertGreater(result["count"], 0)
            self.assertIn("生成图片", result["still"])
            self.assertIn("生成图片", result["label"])
            self.assertIn("挥手", result["manual"])
            for field in ("poster", "restored", "presenter", "stopped"):
                self.assertTrue(result[field], result)
        finally:
            b.cdp("Page.removeScriptToEvaluateOnNewDocument", {"identifier": setup["identifier"]})

    def test_layered_companion_uses_own_or_shared_textures_with_stable_camera(self):
        b = self.browser
        setup = b.cdp("Page.addScriptToEvaluateOnNewDocument", {"source": """
          const original=window.fetch;
          window.WebSocket=class {close(){}};
          window.errors=[];
          addEventListener('error',event=>errors.push(event.message));
          addEventListener('unhandledrejection',event=>errors.push(String(event.reason)));
          window.fetch=(url,opts)=>{
            if(url!=='/api/studio/live2d/layers') return original(url,opts);
            function makeRig(color) {
              const source=document.createElement('canvas');
              source.width=60;source.height=80;
              const ctx=source.getContext('2d');
              ctx.fillStyle=color;
              ctx.fillRect(0,0,60,80);
              const url=source.toDataURL();
              const parts=[['body',22,32,16,42],['head_base',15,8,30,26],['arm_l',38,35,5,31]];
              return {width:60,height:80,landmarks:{ground:true,headProjection:{yaw:22,pitch:15,roll:0},
                       portraitFrame:{zoom:1.54,panX:0,panY:-.54}},layers:parts.map(([role,x,y,w,h])=>({
                id:role,role,bounds:{x,y,w,h},url,followHead:role==='head_base'?1:0
              }))};
            }
            const live2d={source_id:'mat_host',...makeRig('red')};
            if(location.search.includes('own=1')) {
              live2d.pet={rig:makeRig('blue'),posterUrl:live2d.layers[0].url};
              live2d.landmarks.closeFrame={zoom:2.65,panX:.03,panY:-1.6};
            }
            return Promise.resolve(Response.json({id:'layers',module:'live2d',revision:1,name:'分层',live2d}));
          };
        """})
        try:
            for own in (0, 1):
                url = f"http://127.0.0.1:{b.http_port}/static/live2d.html?id=layers&form=pet&own={own}"
                b.cdp("Page.navigate", {"url": url})
                b.wait_for_document(url)
                result = b.evaluate("""(async()=>{
                  const el=id=>document.getElementById(id);
                  const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
                  const canvas=document.createElement('canvas');
                  canvas.width=90;canvas.height=120;
                  const ctx=canvas.getContext('2d',{willReadFrequently:true});
                  const read=()=>{
                    ctx.clearRect(0,0,90,120);
                    ctx.drawImage(el('companion'),0,0,90,120);
                    const rgba=ctx.getImageData(0,0,90,120).data;
                    let top=120,bottom=0,red=0,blue=0;
                    for(let i=0;i<rgba.length;i+=4) if(rgba[i+3]>120){
                      const y=Math.floor(i/360);
                      top=Math.min(y,top);bottom=Math.max(y,bottom);
                      red+=rgba[i];blue+=rgba[i+2];
                    }
                    return {height:bottom-top,blue:blue>red};
                  };
                  for(let i=0;i<100 && read().height<20;i++) await wait(40);
                  const idle=read();
                  document.querySelector('[data-act=wave]').click();
                  await wait(660);
                  const wave=read();
                  const label=el('activityLabel').innerText;
                  for(let i=0;i<3;i++){el('hostForm').click();el('petForm').click();await wait(10);}
                  await wait(400);
                  const pet={idle,wave,label,again:read(),errors,poster:!el('petPoster').hidden,
                             test:!el('testBody').hidden,hint:el('petHint').innerText,shadow:!el('petGround').hidden};
                  el('hostForm').click();
                  const framing=[el('zoomReset').textContent];
                  if(el('shots').hidden) {
                    for(let i=0;i<2;i++){el('framing').click();framing.push(el('zoomReset').textContent);}
                  } else {
                    for (const shot of ['close','wide','medium']) {
                      document.querySelector('[data-shot='+shot+']').click();
                      framing.push(el('zoomReset').textContent);
                    }
                  }
                  return {...pet,framing,legacy:!el('framing').hidden};
                })()""")
                self.assertTrue(result["shadow"], result)
                self.assertEqual(result["legacy"], not own)
                self.assertEqual(result["framing"], ["154%", "265%", "100%", "154%"] if own else
                                 ["154%", "100%", "154%"], result)
                self.assertFalse(result["poster"] or result["test"], result)
                self.assertIn("2.5D", result["hint"])
                self.assertIn("挥手", result["label"])
                self.assertEqual(result["errors"], [])
                for key in ("idle", "wave", "again"):
                    self.assertGreater(result[key]["height"], 35, result)
                    self.assertEqual(result[key]["blue"], bool(own), result)
                self.assertLess(abs(result["idle"]["height"] - result["wave"]["height"]), 6, result)
        finally:
            b.cdp("Page.removeScriptToEvaluateOnNewDocument", {"identifier": setup["identifier"]})

    def test_performance_panels_only_open_on_demand(self):
        browser = self.browser
        url = f"http://127.0.0.1:{browser.http_port}/static/live2d.html?id=sample"
        setup = browser.cdp("Page.addScriptToEvaluateOnNewDocument", {"source": """
          const realFetch = window.fetch;
          window.fetch = (url, options) => {
            if (url !== '/api/studio/live2d/sample') return realFetch(url, options);
            const art = document.createElement('canvas').toDataURL();
            return Promise.resolve(Response.json({
              id:'sample', module:'live2d', name:'讲解员', revision:1,
              live2d:{source_id:'mat_demo', layers:[{id:'body',url:art,zIndex:18},
                {id:'front_hair',url:art,zIndex:18},{id:'hair_side_r',url:art,zIndex:20}]}
            }));
          };
          window.WebSocket = class {close() {}};
        """})
        try:
            browser.cdp("Page.navigate", {"url": url})
            browser.wait_for_document(url)
            states = browser.evaluate("""(async () => {
              for (let i=0; i<80 && document.querySelector('footer').hidden; i++)
                await new Promise(resolve=>setTimeout(resolve,25));
              const shown = () => Array.from(document.querySelectorAll('aside [id$=Panel]'))
                .filter(panel => panel.getClientRects().length).map(panel => panel.id);
              const states = [shown()];
              for (const key of ['manual','cursor','cursor','manual']) {
                document.getElementById(key).click();
                states.push(shown());
              }
              window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));
              states.push(shown());
              return {states, uploads:document.querySelectorAll('input[type=file]').length};
            })()""")
            self.assertEqual(states["states"], [[], ["manualPanel"], ["cursorPanel"], [], ["manualPanel"], []])
            self.assertEqual(states["uploads"], 0)
            self.assertTrue(browser.evaluate("""(() => {
                document.querySelector('#manual').click();
                document.querySelector('[data-close-tool=manual]').click();
                return document.getElementById('manualPanel').hidden && document.activeElement.id==='manual';
            })()"""))
            checks = browser.evaluate("""(async () => {
              const el = id => document.getElementById(id);
              const until = async ready => {
                const end = performance.now()+4000;
                while (!ready() && performance.now()<end) await new Promise(done=>setTimeout(done,25));
                return ready();
              };
              const audio = new AudioContext();
              const stream = audio.createMediaStreamDestination().stream;
              const requests = [];
              navigator.mediaDevices.getUserMedia = async constraints => {
                requests.push(constraints);
                return stream;
              };
              el('face').click();
              const bounds = element=>element.getBoundingClientRect();
              const camera = bounds(el('camera')).top >= bounds(el('cameraHint').parentElement).bottom &&
                 bounds(el('camera')).bottom <= bounds(el('mic')).top;
              const standby = el('facePanel').contains(el('mic')) && requests.length === 0;
              el('mic').click();
              await until(()=>el('mic').getAttribute('aria-pressed')==='true');
              const mic = requests.length === 1 && requests[0].audio && !requests[0].video &&
                  el('mic').getAttribute('aria-pressed') === 'true';
              el('parameters').click();
              const parallel = !!el('facePanel').getClientRects().length && !!el('inspector').getClientRects().length;
              const slider = el('rig-angleX');
              slider.value = -18.6;
              slider.dispatchEvent(new Event('input'));
              const pinned = await until(()=>slider.previousElementSibling.textContent.includes('-18.6°'));
              const number = document.querySelectorAll('#inspector input[id^="rig-"]').length;
              slider.previousElementSibling.click();
              const released = await until(()=>Math.abs(slider.valueAsNumber) < 5);
              document.querySelector('[data-view=layers]').click();
              const layers = el('layerCount').textContent === '3' && !el('layers').hidden;
              document.querySelector('[data-view=engine]').click();
              const engine = !el('engine').hidden && el('engine').querySelectorAll('input').length > 10;
              el('parameters').click();
              const returned = !el('facePanel').hidden && stream.active;
              el('face').click();
              const stopped = !stream.active;
              await audio.close();
              el('output').click();
              const popup = el('preview').tagName === 'BUTTON' && el('backgrounds').children.length === 3;
              el('dialog').close();
              return {camera,standby,mic,parallel,pinned,number,released,layers,engine,returned,stopped,popup};
            })()""")
            self.assertEqual(checks["number"], 39)
            for key, value in checks.items():
                if key != "number":
                    with self.subTest(check=key):
                        self.assertTrue(value, checks)
            trials = browser.evaluate("""(async () => {
              const {Live2DStage} = await import('/static/live2d/stage.js');
              const original = Live2DStage.prototype.render;
              let draws = 0, drawn, snapshot;
              Live2DStage.prototype.render = function(...args) {
                const frame = original.apply(this,args);
                const model = args[2], part = model?.parts.find(p=>p.id==='front_hair');
                drawn = frame && {angleX:frame.params.angleX,angleY:frame.params.angleY,
                  trial:!!model && model!==this.model,part:part && {
                    offsetX:part.keyformOffsets?.left?.offsetX,clip:part.clipBy,
                    invert:part.invertMask,z:part.zIndex}};
                draws++;
                return frame;
              };
              try {
                const el = id => document.getElementById(id);
                const find = (parent,text) => Array.from(parent.querySelectorAll('button')).find(b=>b.textContent===text);
                Object.defineProperty(navigator,'clipboard',{value:{writeText:async value=>{
                  snapshot=JSON.parse(value.slice(value.indexOf('{')));
                }}});
                const copy = () => {
                  const before=draws;
                  snapshot=undefined;
                  el('copyParams').click();
                  return draws===before+1;
                };
                el('demo').click();
                el('backdrop').click();
                const demo = !el('pose').querySelector('[value=wave]') && el('demo').getAttribute('aria-pressed')==='true' && el('stage').dataset.scene==='dark';
                el('demo').click();
                el('hair').click();
                const filtered = el('layers').querySelectorAll('.part:not([hidden])').length===2;
                const active = () => el('layers').querySelector('.layer-editor:not([hidden])');
                const picker = active().querySelector('select');
                picker.value='front_hair';
                picker.dispatchEvent(new Event('change'));
                find(active(),'正面').click();
                const frontRedrawn = copy();
                const frontAngle = snapshot?.inspection_angle?.angleX===0 && snapshot?.live.angleX===0;
                const frontFrame = drawn?.trial && drawn.angleX===snapshot?.live.angleX && drawn.angleY===snapshot?.live.angleY;
                find(active(),'左转').click();
                find(active(),'→').click();
                const mask = active().querySelectorAll('select')[1];
                mask.value='body';
                mask.dispatchEvent(new Event('change'));
                find(active(),'反向蒙版').click();
                find(active(),'下移').click();
                const leftRedrawn = copy();
                const part = snapshot?.layers.find(p=>p.id==='front_hair');
                const offset = part?.keyformOffsets?.left?.offsetX===1;
                const clipping = part?.clipBy==='body' && part.invertMask;
                const order = part?.zIndex<18;
                const leftAngle = snapshot?.inspection_angle?.angleX===-30 && snapshot?.live.angleX===-30;
                const leftFrame = drawn?.trial && drawn.angleX===snapshot?.live.angleX && drawn.angleY===snapshot?.live.angleY;
                const renderedLayer = drawn?.part?.offsetX===1 && drawn.part.clip===part?.clipBy &&
                  drawn.part.invert===part?.invertMask && drawn.part.z===part?.zIndex;
                const unpinned = !('angleX' in (snapshot?.settings.overrides ?? {}));
                find(el('layers'),'检查支点').click();
                const pivot = document.querySelector('.pivot-markers button');
                pivot.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft'}));
                const pivotRedrawn = copy();
                const marker = !!snapshot?.landmark_changes?.bustCenter;
                el('resetParams').click();
                const resetRedrawn = copy();
                const reset = !snapshot?.layers.find(p=>p.id==='front_hair').keyformOffsets &&
                   !Object.keys(snapshot?.landmark_changes ?? {}).length && document.querySelector('.pivot-markers').hidden;
                el('parameters').click();
                return {demo,filtered,frontRedrawn,frontAngle,frontFrame,leftRedrawn,offset,clipping,order,
                  leftAngle,leftFrame,renderedLayer,unpinned,pivotRedrawn,marker,resetRedrawn,reset};
              } finally {
                Live2DStage.prototype.render = original;
              }
            })()""")
            for key, value in trials.items():
                with self.subTest(check=key):
                    self.assertTrue(value, trials)
        finally:
            browser.cdp("Page.removeScriptToEvaluateOnNewDocument", setup)

    def test_desktop_framing_matches_overlay_after_pan_zoom_and_resize(self):
        browser = self.browser
        url = f"http://127.0.0.1:{browser.http_port}/static/live2d.html?id=framing"
        setup = browser.cdp("Page.addScriptToEvaluateOnNewDocument", {"source": """
          const original = window.fetch;
          window.petSize = {running:true,installed:true,width:360,height:480,maxWidth:900};
          const art = document.createElement('canvas');
          art.width = 64; art.height = 96;
          const ctx = art.getContext('2d');
          ctx.fillStyle='#3b72ca'; ctx.fillRect(2,5,55,80);
          window.fetch = (url,opts) => {
            if (url==='/api/studio/live2d/framing/desktop') return Promise.resolve(Response.json(window.petSize));
            if (url!=='/api/studio/live2d/framing') return original(url,opts);
            return Promise.resolve(Response.json({id:'framing',module:'live2d',name:'测试',revision:1,
                live2d:{source_id:'art',width:64,height:96,settings:{sway:false,breathing:false,
                  autoBlink:false,physics:false,panX:-.42,panY:.1,zoom:1.24},
                  layers:[{id:'body',url:art.toDataURL(),bounds:{x:0,y:0,w:64,h:96}}]}}));
          };
          window.WebSocket=class {close() {}};
        """})
        try:
            browser.cdp("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 720, "deviceScaleFactor": 1, "mobile": False})
            browser.cdp("Page.navigate", {"url": url})
            browser.wait_for_document(url)
            result = browser.evaluate("""(async () => {
              const el=id=>document.getElementById(id);
              const wait=async check=>{
                for(let i=0;i<100 && !check();i++) await new Promise(resolve=>setTimeout(resolve,20));
                if (!check()) throw Error('Frame did not initialize');
                await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
              };
              await wait(()=>!el('parameters').hidden && el('fps').textContent);
              const canvas=el('avatar');
              const preview = canvas.getBoundingClientRect();
              const initial = preview.height>600 && Math.abs(preview.width/preview.height-.75)<.001 &&
                  el('frameLabel').textContent.includes('360 × 480') && el('frameLabel').textContent.includes('127%') &&
                  el('frameLabel').getBoundingClientRect().top>0 &&
                  preview.bottom<document.querySelector('footer').getBoundingClientRect().top;
              el('face').click();
              await wait(()=>!el('facePanel').hidden);
              const face = canvas.getBoundingClientRect().left>el('facePanel').getBoundingClientRect().right &&
                  canvas.clientHeight===610;
              el('parameters').click();
              el('manual').click();
              const overlay=document.createElement('iframe');
              overlay.style.cssText='position:fixed;left:0;top:0;width:360px;height:480px;border:none';
              overlay.src=location.href+'&overlay=1&desktop=1';
              document.body.append(overlay);
              await new Promise(done=>overlay.onload=done);
              const doc=overlay.contentDocument;
              await wait(()=>doc.title.includes('测试'));
              const other=doc.getElementById('avatar');
              const clean = !doc.getElementById('frameLabel').getClientRects().length &&
                  other.clientWidth===360 && other.clientHeight===480;
              const pixels = source=>{
                const ctx=document.createElement('canvas').getContext('2d');
                ctx.canvas.width=360; ctx.canvas.height=480;
                ctx.drawImage(source,0,0,360,480);
                return ctx;
              };
              const first=pixels(canvas);
              const clipped = first.getImageData(0,230,1,1).data[3]>0 && first.getImageData(359,230,1,1).data[3]===0;
              // Compare the visible contour in output coordinates, allowing
              // antialiasing to differ between the larger preview and the pet.
              const contour=ctx=>{
                const rgba=ctx.getImageData(0,0,360,480).data;
                const edges = [360,480,-1,-1];
                for(let i=0;i<360*480;i++) if(rgba[i*4+3]>127) {
                  const x=i%360, y=Math.floor(i/360);
                  edges[0]=Math.min(edges[0],x); edges[1]=Math.min(edges[1],y);
                  edges[2]=Math.max(edges[2],x); edges[3]=Math.max(edges[3],y);
                }
                return edges;
              };
              const petEdges=contour(pixels(other));
              const match=contour(first).every((v,i)=>Math.abs(v-petEdges[i])<=1);
              overlay.remove();
              window.petSize={...window.petSize,width:675,height:900};
              document.dispatchEvent(new Event('visibilitychange'));
              await wait(()=>el('frameLabel').textContent.includes('675'));
              const rect=canvas.getBoundingClientRect();
              const scaled=rect.height===preview.height && Math.abs(rect.width/rect.height-.75)<.001 &&
                  canvas.width===675 && canvas.height===900 && el('frameLabel').textContent.includes('68%') &&
                  rect.right<el('inspector').getBoundingClientRect().left &&
                  rect.left>el('manualPanel').getBoundingClientRect().right;
              window.petSize={running:false,savedWidth:225};
              document.dispatchEvent(new Event('visibilitychange'));
              await wait(()=>el('frameLabel').textContent.includes('225 × 300'));
              const closed = canvas.clientHeight===610 && el('frameLabel').textContent.includes('203%');
              return {initial,face,clean,clipped,match,scaled,closed};
            })()""")
            self.assertTrue(all(result.values()), result)
        finally:
            browser.cdp("Emulation.clearDeviceMetricsOverride", {})
            browser.cdp("Page.removeScriptToEvaluateOnNewDocument", setup)

    def test_curved_tuft_and_loose_curls_keep_inertia_at_a_stop(self):
        reports = self.browser.evaluate("""(async () => {
          const {Live2DStage} = await import('/static/live2d/stage.js');
          const art = document.createElement('canvas');
          art.width = art.height = 100;
          const brush = art.getContext('2d');
          brush.fillStyle = '#3653a8';
          brush.fillRect(3, 3, 94, 94);
          const url = art.toDataURL();
          const base = {url, bounds:{x:0,y:0,w:100,h:100}, meshCols:10,meshRows:10};
          const rig = {width:100,height:100,landmarks:{strandDynamics:true},layers:[
            {...base,id:'ahoge',pivot:{x:.8,y:.8}},
            {...base,id:'back_hair_outer_r',outline:[[0,0],[.6,0],[.6,1],[0,1]]},
          ]};
          const reports = [];
          for (const fallback of [false,true]) {
            const canvas = document.createElement('canvas');
            if (fallback) canvas.getContext('2d');
            const stage = new Live2DStage(canvas);
            await stage.load(rig);
            const frame = (t,extra) => stage.render(t,{liveHair:true,breathing:false,sway:false,wind:0,...extra});
            const vertex = (role,col,row) => {
              const gpu = stage.renderer.loadedByRole.get(role);
              const i = 2*(row*(gpu.cols+1)+col);
              return Array.from(gpu.deformedPositions.slice(i,i+2));
            };
            const positions = () => [vertex('ahoge',8,8),vertex('ahoge',1,8),vertex('back_hair_outer_r',2,9)];
            frame(0,{});
            const neutral = positions();
            for (let n=1;n<=35;n++) frame(n/30,{angleX:15,stride:{speed:1,facing:1,phase:n}});
            frame(36/30,{});
            const delta = positions().map(([x,y],i)=>Math.hypot(x-neutral[i][0],y-neutral[i][1]));
            frame(37/30,{physics:false});
            const disabled = positions().every(([x,y],i)=>Math.hypot(x-neutral[i][0],y-neutral[i][1]) < .01);
            reports.push({root:delta[0],tip:delta[1],curl:delta[2],disabled});
            stage.destroy();
          }
          return reports;
        })()""")
        for report in reports:
            self.assertLess(report['root'], .01, report)
            self.assertGreater(report['tip'], 1, report)
            self.assertGreater(report['curl'], 1, report)
            self.assertTrue(report['disabled'], report)

    def test_presenter_gaze_leads_the_correct_hand_and_relaxes_after_the_cue(self):
        sample = self.browser.evaluate("""(async () => {
          const {paramsAt} = await import('/static/live2d/stage.js');
          const at=(pose,poseTime,speech)=>paramsAt(16,{pose,poseTime,speech,sway:false});
          const result=['pointLeft','pointRight'].map(pose=>{
            const early=at(pose,.18), hold=at(pose,1.2), end=at(pose,3.1);
            return [early.eyeBallX,early.elbowL,early.elbowR,hold.pointL||0,hold.pointR||0,
              end.eyeBallX,end.elbowL,end.elbowR];
          });
          const energy=speech=>{
            const p=at('explain',.8,speech);
            return p.elbowL+p.elbowR;
          };
          const lead=t=>{
            const p=at('explain',t,1);
            return p.elbowL-p.elbowR;
          };
          return {result,emphasis:energy(1)-energy(0),lead:[lead(1),lead(3.1),lead(4.2)]};
        })()""")
        for index, values in enumerate(sample["result"]):
            self.assertGreater(values[0]*(2*index-1), .7)
            self.assertEqual(values[1:3], [0, 0])
            self.assertEqual(values[3:5], [index, 1-index])
            self.assertEqual(values[5:], [0, 0, 0])
        self.assertGreater(sample["emphasis"], .65)
        self.assertGreater(sample["lead"][0], .5)
        self.assertAlmostEqual(sample["lead"][1], 0)
        self.assertLess(sample["lead"][2], -.5)

    def test_wrist_path_finger_flex_and_prop_contacts(self):
        checks = self.browser.evaluate("""(async () => {
          const {registeredSurface}=await import('/static/live2d/registered-portrait.js');
          const {readHands}=await import('/static/live2d/hand-gestures.js');
          const {teaMotion,keyMotion}=await import('/static/live2d/pet-performance.js');
          const lm={shoulderL:{x:.65,y:.34},shoulderR:{x:.35,y:.34},
                    elbowL:{x:.71,y:.49},wristL:{x:.76,y:.63}};
          let prior, jump=0, reach=Infinity;
          for(let i=-60;i<=100;i++) {
            const deform=registeredSurface({lm,role:'arm_l',W:1024,H:1536,breath:.5,phys:{},
              p:{armL:.35,elbowL:.9,wristL:0},transformBodyPoint:(x,y)=>[x,y],
              tracking:{L:{weight:1,out:i/100,down:0,swing:.27,direction:0}}});
            const [x,y]=deform(.76*1024,.63*1536),[ex,ey]=deform(.71*1024,.49*1536);
            if(prior) jump=Math.max(jump,Math.hypot(x-prior[0],y-prior[1]));
            reach=Math.min(reach,Math.hypot(x-ex,y-ey));
            prior=[x,y];
          }
          const hand=Array.from({length:21},(_,i)=>({x:.35,y:.8-i*.02,z:0}));
          const before=readHands([hand],false).R;
          hand[8].z=.06;
          const after=readHands([hand],false).R;
          let contact=true;
          for(let i=0;i<480;i++) {
            const t=i/100,tea=teaMotion(t);
            if((tea.lift>0 && tea.grip<.999) || (tea.sip>.8 && tea.eyes<.9)) contact=false;
            for(const piano of [false,true]) for(const side of [-1,1]) {
              const key=keyMotion(piano,t,side);
              if(!Number.isFinite(key.x+key.y) || (key.down && key.y<(piano?149:137))) contact=false;
            }
          }
          const {paramsAt}=await import('/static/live2d/stage.js');
          const missing=paramsAt(.6,{mouth:NaN,mouthForm:NaN,vowel:'A'});
          return {continuous:jump<8,volume:reach>75,contact,
            face:Number.isFinite(missing.mouthOpenY+missing.mouthForm),
            fingers:after.bends[0]>before.bends[0]+.5 && after.bends[1]===before.bends[1],
            bass:keyMotion(true,.37,1).down!==keyMotion(true,.37,-1).down};
        })()""")
        self.assertTrue(all(checks.values()), checks)

    def test_hand_and_shoulder_capture_mirrors_and_recovers_from_occlusion(self):
        result = self.browser.evaluate("""(async () => {
          const {solveArms, upperBody, handFilter, classify} = await import('/static/live2d/hand-gestures.js');
          const {paramsAt} = await import('/static/live2d/stage.js');
          const pose=[];
          for(const [i,x,y] of [[11,.3,.5],[12,.7,.6],[13,.18,.63],[14,.78,.68],[15,.23,.25],[16,.8,.28]])
            pose[i]={x,y,visibility:.99};
          const hand = Array.from({length:21},()=>({x:.23,y:.19,visibility:0}));
          hand[0]={x:.23,y:.25};hand[9]={x:.23,y:.15};
          const signs=[];
          for(const tip of [0,8,12,16,20]) {
            if(tip) hand[tip]={x:.23,y:.08};
            signs.push(classify(hand));
          }
          hand[16].y=hand[20].y=.19;
          const frame=upperBody(pose,false);
          const reverse=upperBody(pose,true);
          const target=solveArms([hand],false,[],new Map(),frame);
          const flipped=solveArms([hand],true,[],new Map(),reverse);
          const filter=handFilter();
          for(let i=0;i<=10;i++) filter(target,i*40);
          const held=structuredClone(filter({},480));
          const sample=paramsAt(1,{handTracking:held,sway:false});
          const controls=Object.keys(held.R);
          for(let time=520;time<1300;time+=40) filter({},time);
          const missing=filter({},1300);
          pose[11].visibility=.1;
          return {signs,mirrored:target.R.kind==='peace' && flipped.L.kind==='peace' &&
              Math.abs(frame.lean+reverse.lean)<.001,held:sample.elbowR>.8 && held.R.weight>.9,
              local:!controls.includes('point') && !controls.includes('landmarks'),
              released:Object.keys(missing).length===0,hidden:!upperBody(pose,false)};
        })()""")
        self.assertEqual(result.pop('signs'), ['guard','attention','peace','','wave'])
        self.assertTrue(all(result.values()), result)

    def test_registered_portrait_shares_art_without_bleeding_adjacent_regions(self):
        checks = self.browser.evaluate("""(async () => {
          const {Live2DStage} = await import('/static/live2d/stage.js');
          const art = document.createElement('canvas');
          art.width = art.height = 128;
          const paint = art.getContext('2d');
          paint.fillStyle = '#f00';
          paint.fillRect(0, 0, 128, 128);
          paint.fillStyle = '#0f0';
          paint.fillRect(20, 40, 88, 48);
          const url = art.toDataURL();
          const layers = ['body', 'skirt'].map((role,i)=>({
            id:role,role,url,bounds:{x:24+44*i, y:44, w:36, h:40},
            outline:[[0,0],[1,0],[1,1],[0,1]]
          }));
          const results = [];
          for (const fallback of [false,true]) {
            const canvas = document.createElement('canvas');
            canvas.width = canvas.height = 128;
            if (fallback) canvas.getContext('2d');
            const stage = new Live2DStage(canvas);
            await stage.load({width:128,height:128,landmarks:{registeredPortrait:true},layers});
            const out = document.createElement('canvas').getContext('2d');
            stage.render(0,{breathing:false,sway:false,physics:false});
            out.drawImage(canvas,0,0);
            const pixel = (x)=>Array.from(out.getImageData(x,64,1,1).data);
            results.push([pixel(44),pixel(84),pixel(64)[3]]);
            stage.destroy();
          }
          return results;
        })()""")
        for left, right, gap in checks:
            self.assertEqual(left, [0, 255, 0, 255])
            self.assertEqual(right, left)
            self.assertEqual(gap, 0)

    def test_pose_playback_uses_independent_arms_and_is_seekable(self):
        results = self.browser.evaluate("""(async () => {
          const {Live2DStage} = await import('/static/live2d/stage.js');
          function part(id, x, y, w, h, color) {
            const c = document.createElement('canvas');
            c.width = w;
            c.height = h;
            const ctx = c.getContext('2d');
            ctx.fillStyle = color;
            ctx.fillRect(1, 1, w - 2, h - 2);
            return {id, url: c.toDataURL(), bounds: {x, y, w, h}};
          }
          const layers = [
            part('body', 79, 104, 98, 142, '#235680'),
            part('arm_l', 169, 116, 21, 104, '#eb6043'),
            part('arm_r', 65, 116, 21, 104, '#fdc679'),
            part('head_base', 82, 19, 92, 90, '#ffdfc9'),
            part('eye_l_sclera', 138, 46, 24, 18, '#ffffff'),
            part('eye_l_iris', 145, 47, 11, 16, '#7b39cd'),
            part('eye_l_closed', 138, 59, 24, 5, '#301317'),
            part('mouth_closed', 118, 88, 20, 5, '#84171a'),
            part('mouth_cavity', 118, 87, 20, 14, '#991832'),
          ];
          const report = [];
          for (const forceFallback of [false, true]) {
            const canvas = document.createElement('canvas');
            canvas.width = canvas.height = 256;
            if (forceFallback) canvas.getContext('2d');
            const stage = new Live2DStage(canvas);
            const rig = {width: 256, height: 256, layers};
            await stage.load(rig);
            function frame(t, inputs) {
              stage.render(t, inputs);
              return canvas.toDataURL();
            }
            const wave = {pose: 'wave', expression: 'happy'};
            const atStart = frame(0.5, wave);
            const moving = atStart !== frame(1.4, wave);
            const seekable = atStart === frame(0.5, wave);
            const solo = {soloPartId:'arm_l', breathing:false, sway:false, physics:false};
            const arm = frame(0, solo);
            const isolated = arm === frame(0, {...solo, armR:0.8});
            const lifted = arm !== frame(0, {...solo, armL:0.8});
            const bent = arm !== frame(0, {...solo, elbowL:0.7});
            const wrist = arm !== frame(0, {...solo, wristL:0.9});
            const blink = frame(0, {blink:0}) !== frame(0, {blink:1});
            const gaze = frame(0, {gazeX:-1}) !== frame(0, {gazeX:1});
            const mouth = frame(0, {mouth:0}) !== frame(0, {mouth:1});
            const bounds = stage.model.parts.find(p => p.id === 'arm_l').bounds;
            bounds.x += 16;
            const adjusted = arm !== frame(0, solo);
            const sample = document.createElement('canvas').getContext('2d');
            sample.drawImage(canvas, 0, 0);
            const transparent = sample.getImageData(0, 0, 1, 1).data[3] === 0;
            const opaque = sample.getImageData(190, 127, 1, 1).data[3] > 0;
            const hair = part('front_hair',82,16,92,27,'#423456');
            await stage.load({...rig, layers:[...layers,hair]});
            const angles = {...solo,soloPartId:hair.id,overrides:{angleX:-30}};
            const left = frame(0,angles);
            const front = frame(0,{...angles,overrides:{}});
            const trial = {...stage.model,parts:stage.model.parts.map(p=>p.id===hair.id ?
              {...p,keyformOffsets:{left:{offsetX:-45}}} : p)};
            stage.render(0,angles,trial);
            const shifted = left !== canvas.toDataURL() && left === frame(0,angles);
            stage.render(0,{...angles,overrides:{}},trial);
            const unchangedFront = front === canvas.toDataURL();
            const masked = {...stage.model,parts:stage.model.parts.map(p=>p.id===hair.id ?
              {...p,clipBy:'head_base'} : p)};
            stage.render(0,{},masked);
            const normalMask = canvas.toDataURL();
            masked.parts.at(-1).invertMask = true;
            stage.render(0,{},masked);
            const inverted = normalMask !== canvas.toDataURL();
            const variant = part('arm_l_wave', 172, 67, 20, 64, '#4abc67');
            await stage.load({...rig, layers: [...layers, variant]});
            const replaced = atStart !== frame(0.5, wave);
            const previous = frame(0.5, wave);
            let kept = false;
            try {
              await stage.load({layers:[{id:'bad', url:'data:image/png,invalid'}]});
            } catch {
              kept = previous === frame(0.5, wave);
            }
            const earlier = stage.load(rig);
            const latest = stage.load({source_url: layers[0].url});
            await Promise.all([earlier, latest]);
            const latestOnly = stage.model.parts.length === 1 && frame(0, {}) === frame(0.5, wave);
            const fallback = !forceFallback || stage.backend === 'canvas2d';
            stage.destroy();
            report.push({moving, seekable, isolated, lifted, bent, wrist, blink, gaze, mouth, adjusted,
                         transparent, opaque, shifted, unchangedFront, inverted, replaced, kept, latestOnly, fallback});
          }
          return report;
        })()""")
        self.assertEqual(len(results), 2)
        for result in results:
            self.assertTrue(all(result.values()), result)
