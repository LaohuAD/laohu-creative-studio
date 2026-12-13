"""专用临时会话，不连接已有角色、不注册系统快捷键、不显示测试窗口。"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "runtime/live2d/node_modules/electron/dist"
ELECTRON = DIST / {"darwin": "Electron.app/Contents/MacOS/Electron", "win32": "electron.exe"}.get(sys.platform, "electron")


class Live2DDesktopTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "需要 Node.js")
    def test_motion_drag_lock_multi_display_and_pick_lifecycle(self):
        subprocess.run(["node", "-e", r"""
const {EventEmitter} = require('node:events');
const assert = require('node:assert/strict');
const {attachPetMotion} = require('./static/live2d/desktop-pet.js');
const ipcMain = new EventEmitter();
const primary = {workArea: {x:0,y:32,width:1440,height:860}};
const secondary = {workArea: {x:-1600,y:-200,width:1600,height:960}};
let cursor = {x:160,y:150};
let now = 0;
let timers = new Map(), seq = 0;
global.performance = {now: () => now};
global.setInterval = global.setTimeout = (fn, ms) => { timers.set(++seq, {fn,ms}); return seq; };
global.clearInterval = global.clearTimeout = id => timers.delete(id);
function tick(ms) {
    const timer = [...timers.values()].find(item => item.ms === ms);
    assert.ok(timer, 'missing timer ' + ms);
    timer.fn();
}
const screen = Object.assign(new EventEmitter(), {
    getAllDisplays: () => [primary,secondary],
    getCursorScreenPoint: () => ({...cursor}),
    getDisplayNearestPoint: point => point.x < 0 ? secondary : primary,
    getDisplayMatching: rect => rect.x + rect.width/2 < 0 ? secondary : primary,
});
const events = [], panes = [];
class Window extends EventEmitter {
    constructor(bounds) {
        super();
        this.bounds = bounds;
        this.webContents = Object.assign(new EventEmitter(), {mainFrame:{},send:(type,...data)=>events.push({type,data})});
        panes.push(this);
    }
    isDestroyed(){return this.closed;}
    destroy(){this.closed = true; this.emit('closed');}
    getBounds(){return {...this.bounds};}
    setBounds(bounds){this.bounds = {...bounds};}
    setPosition(x,y){Object.assign(this.bounds,{x,y});}
    setIgnoreMouseEvents(value){this.ignored=value;}
    setAlwaysOnTop(){}
    setVisibleOnAllWorkspaces(){}
    loadURL(){return Promise.resolve();}
}
const win = new Window({x:100,y:100,width:300,height:400});
panes.length = 0;
const control = attachPetMotion(win, {
    BrowserWindow:Window, screen, ipcMain, fitWidth:width=>width, updateMenu:()=>{}
});
const sender = {sender:win.webContents,senderFrame:win.webContents.mainFrame};
const command = (...args) => ipcMain.emit('pet-command', sender, ...args);
const last = () => events.filter(event=>event.type==='pet-motion').at(-1).data[0];
const probeId = () => events.filter(event=>event.type==='pet-probe').at(-1).data[0];
const preventDefault = () => {};
ipcMain.emit('pet-command', {...sender,senderFrame:{}}, 'enable', true);
assert.equal(control.enabled,false);
command('enable',true);
assert.equal(win.ignored,true);
const first = probeId();
tick(40);
command('hit',first,true);
assert.equal(win.ignored,true,'stale alpha response');
command('hit',probeId(),true);
assert.equal(win.ignored,false);
assert.equal(last().action,'hover');
now += 200;
tick(40);
assert.equal(win.ignored,true,'stalled renderer must release clicks');
command('hit',probeId(),true);
command('pointer','down');
command('pointer','up');
assert.equal(last().action,'pat');
command('pointer','down');
cursor.x += 23;
command('pointer','move');
assert.equal(last().action,'drag');
command('pointer','up');
assert.equal(last().action,'land');
assert.equal(win.bounds.x,123);
command('move',-1,0.5,'run');
assert.equal(control.moving,false);
command('move',0.8,0.5,'walk');
const walk = last();
assert.equal(walk.action,'walk');
assert.equal(walk.facing,1);
now += walk.durationMs/4;
tick(16);
const firstStep = win.bounds.x - 123;
now += walk.durationMs/4;
tick(16);
assert.ok(win.bounds.x - 123 > firstStep*2,'accelerates');
now += walk.durationMs;
tick(16);
assert.equal(win.bounds.x,1001);
assert.equal(win.bounds.y,94);
assert.equal(last().action,'land');
command('pick');
assert.equal(panes.length,2);
assert.equal(panes[1].bounds.x,-1600);
panes[0].webContents.emit('before-input-event',{preventDefault},{key:'Escape'});
assert.equal(last().action,'cancel');
assert.ok(panes.every(pane=>pane.closed));
command('pick');
cursor = {x:-800,y:540};
const selected = panes.at(-1).webContents;
selected.emit('ipc-message',{senderFrame:selected.mainFrame},'pet-picked',true);
assert.ok(panes.every(pane=>pane.closed));
assert.equal(last().action,'run');
assert.equal(last().facing,-1);
now += last().durationMs;
tick(16);
assert.deepEqual(win.bounds,{x:-950,y:172,width:300,height:400});
command('move',0,0,'run');
now += last().durationMs;
tick(16);
assert.deepEqual(win.bounds,{x:-1600,y:-200,width:300,height:400});
command('pick');
tick(20000);
assert.equal(last().action,'cancel');
assert.ok(panes.every(pane=>pane.closed));
command('move',0.5,0.5,'run');
control.setLocked(true);
assert.equal(control.moving,false);
assert.equal(win.ignored,true);
command('enable',false);
assert.equal(win.ignored,true,'mode switch must not bypass lock');
control.setLocked(false);
assert.equal(win.ignored,false);
command('enable',true);
command('pick');
win.destroy();
assert.ok(panes.every(pane=>pane.closed));
assert.equal(ipcMain.listenerCount('pet-command'),0);
assert.equal(screen.listenerCount('display-removed'),0);
assert.equal(timers.size,0);
"""], cwd=ROOT, check=True, timeout=15)

    @unittest.skipUnless(ELECTRON.is_file(), "未安装桌宠的 Electron 运行时")
    def test_hidden_native_window_bridge_and_character_alpha(self):
        cache = ROOT / "cache/studio-tests/tmp"
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            entry = Path(folder) / "fixture.cjs"
            entry.write_text(r"""
const {app, BrowserWindow, ipcMain} = require('electron');
const {EventEmitter} = require('node:events');
const assert = require('node:assert/strict');
const path = require('node:path');
const directory = path.resolve('static/live2d');
const {attachPetMotion} = require(path.join(directory,'desktop-pet.js'));
app.setPath('userData',__dirname);
app.setPath('sessionData',__dirname);
if (process.platform === 'darwin') app.setActivationPolicy('accessory');
app.whenReady().then(async () => {
    const win = new BrowserWindow({x:600,y:230,width:300,height:400,frame:false,transparent:true,show:false,skipTaskbar:true,
        webPreferences:{sandbox:true,contextIsolation:true,backgroundThrottling:false,preload:path.join(directory,'desktop-preload.cjs')}});
    const area = {x:0,y:0,width:1440,height:900};
    let cursor = {x:3,y:10};
    const screen = Object.assign(new EventEmitter(),{
        getCursorScreenPoint:()=>({x:win.getBounds().x+cursor.x,y:win.getBounds().y+cursor.y}),
        getDisplayMatching:()=>({workArea:area}),getDisplayNearestPoint:()=>({workArea:area}),
        getAllDisplays:()=>[{workArea:area}]
    });
    let ignored;
    const setIgnore = win.setIgnoreMouseEvents.bind(win);
    win.setIgnoreMouseEvents = (value, options) => {ignored=value;setIgnore(value,options);};
    let picker, pickerReady;
    function HiddenPicker(options) {
        picker = new BrowserWindow({...options,show:false,width:300,height:400});
        picker.show = picker.showInactive = picker.setVisibleOnAllWorkspaces = picker.setAlwaysOnTop = ()=>{};
        picker.once('ready-to-show',()=>{pickerReady=true;});
        return picker;
    }
    const motion = attachPetMotion(win,{screen,ipcMain,BrowserWindow:HiddenPicker,fitWidth:w=>w,updateMenu:()=>{}});
    const wait = async (fn,label) => {
        for (let i=0;i<100;i++) {
            if (await fn()) return;
            await new Promise(resolve=>setTimeout(resolve,25));
        }
        throw Error(label);
    };
    const html = '<!doctype html><html lang="en"><style>body{margin:0}canvas{width:300px;height:400px}</style><canvas id="companion" width="600" height="800"></canvas></html>';
    const file = path.join(__dirname,'fixture.html');
    require('node:fs').writeFileSync(file,html);
    await win.loadFile(file,{query:{desktop:'1'}});
    const evaluate = code=>win.webContents.executeJavaScript(code);
    await evaluate(`
        window.actions=[];
        window.off=petMotion.onEvent(event=>actions.push(event.action));
        const gl=document.querySelector('canvas').getContext('webgl2',{preserveDrawingBuffer:true,alpha:true});
        gl.enable(gl.SCISSOR_TEST);
        gl.scissor(190,410,200,200);
        gl.clearColor(1,0,0,1);
        gl.clear(gl.COLOR_BUFFER_BIT);
        petMotion.setEnabled(true);
    `);
    await wait(()=>motion.enabled&&ignored===true,'transparent margin must forward clicks');
    cursor = {x:120,y:120};
    await wait(()=>ignored===false,'opaque pet should receive clicks');
    const resize = [];
    ipcMain.on('pet-resize',(_,phase,amount)=>resize.push([phase,amount]));
    const wheel = {type:'mouseWheel',x:120,y:120,deltaX:0,deltaY:120,canScroll:true};
    await evaluate("window.wheels=[];window.addEventListener('wheel',event=>wheels.push(event.altKey))");
    win.webContents.sendInputEvent(wheel);
    await wait(async()=>await evaluate('wheels.length')===1,'ordinary wheel was not delivered');
    assert.deepEqual(resize,[]);
    win.webContents.sendInputEvent({...wheel,modifiers:['alt']});
    await wait(()=>resize.length===1,'Alt wheel should resize');
    assert.deepEqual(resize,[['wheel',1]]);
    const click = type=>win.webContents.sendInputEvent({type,button:'left',x:120,y:120,clickCount:1});
    click('mouseDown');
    click('mouseUp');
    await wait(async()=>await evaluate("actions.includes('pat')"),'trusted pointer should pat');
    cursor = {x:24,y:20};
    await wait(()=>ignored===true,'transparent pixel must release clicks');
    assert.deepEqual(await evaluate('actions.slice(0,3)'),['hover','pat','leave']);
    await evaluate("petMotion.moveTo(.5,.6,'walk')");
    await wait(async()=>await evaluate("actions.includes('land')"),'move should settle');
    assert.equal(win.getBounds().x,570);
    await evaluate('petMotion.pick()');
    await wait(()=>pickerReady,'picker should load');
    assert.equal(picker.isVisible(),false);
    for (const type of ['mouseDown','mouseUp']) {
        picker.webContents.sendInputEvent({type,button:'left',x:24,y:20,clickCount:1});
    }
    await wait(()=>picker.isDestroyed(),'one click must close picker');
    await wait(async()=>await evaluate("actions.includes('run')"),'picker should trigger run');
    await evaluate('off();petMotion.setEnabled(false)');
    await wait(()=>!motion.enabled&&ignored===false,'presenter drag should be restored');
    await win.loadFile(file,{query:{preview:'1'}});
    assert.equal(await evaluate("typeof window.petMotion"),'undefined');
    assert.equal(await evaluate("!!document.querySelector('.avatar-window-close')"),true);
    win.destroy();
    app.exit(0);
}).catch(error=>{console.error(error);app.exit(1);});
""", encoding="utf-8")
            env = dict(os.environ, TMPDIR=folder, TEMP=folder, TMP=folder)
            env.pop("ELECTRON_RUN_AS_NODE", None)
            subprocess.run([str(ELECTRON), f"--user-data-dir={folder}", str(entry)],
                           cwd=ROOT, env=env, timeout=22, check=True)
