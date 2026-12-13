// A transparent host for the same project-scoped overlay used in OBS.
const { app, BrowserWindow, Menu, Tray, nativeImage, screen, globalShortcut, ipcMain } = require('electron');
const path = require('node:path');
const fs = require('node:fs');
const {attachPetMotion} = require('./desktop-pet.js');
const target = new URL(process.argv.find(arg=>arg.startsWith('http://127.0.0.1:')));
if (target.hostname !== '127.0.0.1' || target.pathname !== '/static/live2d.html' ||
    !/^[a-zA-Z0-9_-]+$/.test(target.searchParams.get('id') || '')) {
    throw new Error('Invalid avatar window address');
}
const kind = target.searchParams.has('pip') ? 'pip' : target.searchParams.has('preview') ? 'preview' : 'desktop';
const pet = kind === 'desktop';
const colors = {dark:'#181922', light:'#e4e6ea', chroma:'#00ff00'};
const projectId = target.searchParams.get('id');
const session = path.resolve(__dirname, '../../runtime/live2d/sessions', pet ? projectId : kind + '/' + projectId);
fs.mkdirSync(session, {recursive:true});
app.setPath('userData', session);
app.setPath('sessionData', session);
app.commandLine.appendSwitch('disable-renderer-backgrounding');
if (!app.requestSingleInstanceLock()) app.quit();
const sizeFile = path.join(session, 'pet-width');
const minWidth = 135;
function maximumWidth(area) {
    return Math.max(minWidth, Math.min(1400, area.width, Math.floor(area.height * 3 / 4)));
}
function fitWidth(width, area) {
    return Math.round(Math.min(maximumWidth(area), Math.max(minWidth, width)));
}
function savedWidth() {
    try {
        const width = Number(fs.readFileSync(sizeFile, 'utf8'));
        if (Number.isInteger(width) && width >= minWidth) return width;
    } catch { /* First launch uses the standard size. */ }
    return 360;
}

let tray;
app.whenReady().then(() => {
    const area = screen.getPrimaryDisplay().workArea;
    const width = pet ? fitWidth(savedWidth(), area) : kind === 'preview' ? 540 : 360;
    const height = Math.round(width * 4 / 3);
    const win = new BrowserWindow({
        width, height,
        ...(pet ? {x:area.x + Math.max(0, area.width-width-20), y:area.y + Math.max(0, area.height-height-20)} : {}),
        frame: !pet, transparent: pet, hasShadow: !pet, useContentSize: true, acceptFirstMouse: true,
        backgroundColor: pet ? '#00000000' : colors[target.searchParams.get('background')] || colors.dark,
        skipTaskbar: false, show: false, resizable: true,
        webPreferences: {
            nodeIntegration: false, contextIsolation: true, sandbox: true, backgroundThrottling: false,
            preload:path.join(__dirname, 'desktop-preload.cjs')
        }
    });
    if (kind !== 'preview') {
        win.setAlwaysOnTop(true, 'floating');
        win.setVisibleOnAllWorkspaces(true, {visibleOnFullScreen: true});
    }
    win.webContents.setWindowOpenHandler(() => ({action:'deny'}));
    win.webContents.on('will-navigate', event => event.preventDefault());
    win.webContents.session.setPermissionRequestHandler((_web, _permission, callback) => callback(false));
    if (!pet) {
        ipcMain.on('close-avatar-window', event => {
            if (!win.isDestroyed() && event.sender === win.webContents) win.close();
        });
        win.webContents.on('before-input-event', (event, input) => {
            if (input.type === 'keyDown' && input.key === 'Escape') {
                event.preventDefault();
                win.close();
            }
        });
    }
    let locked = false;
    let control;
    let closed = false;
    const mac = process.platform === 'darwin';
    let canLock = false;
    let updateMenu;
    let drag;
    let motion;
    let saveTimer;
    function sendState(resizeId) {
        if (closed || control?.readyState !== WebSocket.OPEN) return;
        const state = {locked, shortcut:canLock};
        if (pet) {
            const bounds = win.getBounds();
            const display = screen.getDisplayMatching(bounds).workArea;
            Object.assign(state, {width:bounds.width, height:bounds.height, maxWidth:maximumWidth(display), resizeId});
        }
        control.send(JSON.stringify(state));
    }
    function resizePet(requested, anchor = win.getBounds(), corner = '') {
        if (motion?.moving) motion.interrupt();
        const display = screen.getDisplayMatching(anchor).workArea;
        const width = fitWidth(requested, display);
        const height = Math.round(width * 4 / 3);
        const dx = anchor.width - width;
        const x = anchor.x + (corner ? (corner.endsWith('w') ? dx : 0) : Math.round(dx / 2));
        const y = anchor.y + (corner.startsWith('s') ? 0 : anchor.height - height);
        win.setBounds({
            x:Math.max(display.x, Math.min(x, display.x + display.width - width)),
            y:Math.max(display.y, Math.min(y, display.y + display.height - height)),
            width, height
        });
    }
    function saveSize() {
        try {
            fs.writeFileSync(sizeFile + '.tmp', String(win.getBounds().width));
            fs.renameSync(sizeFile + '.tmp', sizeFile);
        } catch (error) { console.warn('Could not remember desktop avatar size', error.code); }
    }
    function setLocked(value) {
        if (closed) return;
        drag = null;
        locked = value;
        motion.setLocked(value);
        updateMenu();
        sendState();
    }
    function connect() {
        if (closed) return;
        control = new WebSocket('ws://' + target.host + '/api/studio/live2d/' + projectId + '/desktop?window=' + kind);
        control.onopen = () => sendState();
        control.onmessage = ({data}) => {
            if (data === 'close') win.close();
            if (pet && (data === 'lock' || data === 'unlock')) setLocked(data === 'lock');
            if (pet && data.startsWith('resize:')) {
                const [,width,resizeId] = data.split(':');
                if (Number.isInteger(Number(width))) {
                    drag = null;
                    resizePet(Number(width));
                    sendState(resizeId);
                }
            }
            if (!pet && data.includes(':')) {
                const [command, background] = data.split(':');
                win.setBackgroundColor(colors[background] || colors.dark);
                if (command === 'focus') {
                    if (win.isMinimized()) win.restore();
                    win.show();
                }
            }
        };
        control.onclose = () => { if (!closed) setTimeout(connect, 1200); };
    }
    win.on('closed', () => {
        closed = true;
        control?.close();
        tray?.destroy();
    });
    if (pet) {
        const icon = nativeImage.createFromPath(path.join(__dirname, '../images/logo.png'));
        tray = new Tray(icon.resize({width: 18, height: 18}));
        const shortcut = mac ? '⌘⇧L' : 'Ctrl+Shift+L';
        function swap() {
            motion.interrupt();
            const bounds = win.getBounds();
            const display = screen.getDisplayMatching(bounds).workArea;
            const left = bounds.x + bounds.width/2 < display.x + display.width/2;
            win.setPosition(display.x + (left ? display.width - bounds.width - 16 : 16), bounds.y);
        }
        canLock = globalShortcut.register('CommandOrControl+Shift+L', () => setLocked(!locked));
        globalShortcut.register('CommandOrControl+Shift+S', swap);
        function menuItems() {
            const toggle = locked ? '恢复鼠标操作' : '开启鼠标穿透';
            const movement = motion.enabled ? [{
                label: motion.english ? 'Run to a spot…' : '跑到指定位置…',
                click: () => motion.pick()
            }, {
                label: motion.english ? 'Actions' : '桌宠动作',
                submenu: [['wave','挥手'],['pat','摸头'],['think','思考'],['cheek','托腮'],['work','敲键盘'],
                    ['bubble','鲸鱼泡泡'],['search','放大镜查找'],['piano','弹琴'],['tea','喝茶'],['draw','画画'],['write','写作'],['heart','比心'],
                    ['phone','看手机'],['dance','跳舞'],['sleep','休息'],['idle','待机']]
                    .filter(([name]) => motion.articulated || ['wave','pat','think','work','draw','write','dance','sleep','idle'].includes(name))
                    .map(([name,label]) => ({label:motion.english ? name : label,
                        click:() => win.webContents.send('pet-motion',{action:'perform',name})}))
            }] : [];
            return [
                {label:toggle + (canLock ? '  ' + shortcut : ''), click:() => setLocked(!locked)},
                {label:locked ? '鼠标会点到桌宠后面的窗口' :
                    (mac ? '穿透后可从顶部菜单栏或角色页恢复' : '穿透后可从系统托盘或角色页恢复'), enabled:false},
                {type:'separator'},
                ...movement,
                {label:'移到屏幕另一侧', click:swap},
                {label:'关闭桌宠', click:() => win.close()}
            ];
        }
        updateMenu = () => {
            const name = win.getTitle().split(' · 虚拟形象')[0];
            tray.setToolTip(name + (locked ? ' · 鼠标穿透中' : ' · 桌宠'));
            if (mac) tray.setTitle(locked ? '恢复点击' : '桌宠');
            tray.setContextMenu(Menu.buildFromTemplate([
                {label:name, enabled:false}, {type:'separator'}, ...menuItems()
            ]));
        };
        motion = attachPetMotion(win, {BrowserWindow, screen, ipcMain, fitWidth, updateMenu});
        const menu = () => Menu.buildFromTemplate(menuItems()).popup({window:win});
        updateMenu();
        win.on('page-title-updated', () => setImmediate(() => { if (!closed) updateMenu(); }));
        if (!mac) tray.on('click', () => { if (locked) setLocked(false); else menu(); });
        app.on('second-instance', () => setLocked(false));
        win.webContents.on('context-menu', menu);
        win.on('system-context-menu', event => { event.preventDefault(); menu(); });
        win.setAspectRatio(3/4);
        win.setMinimumSize(minWidth, Math.round(minWidth * 4/3));
        ipcMain.on('pet-resize', (event, phase, x, y) => {
            if (closed || locked || event.sender !== win.webContents || event.senderFrame !== win.webContents.mainFrame) return;
            if (phase === 'wheel' && (x === 1 || x === -1)) {
                resizePet(win.getBounds().width + x * 12);
                return;
            }
            if (motion.enabled) return;
            if (phase === 'end') {
                drag = null;
                return;
            }
            if (!Number.isFinite(x) || !Number.isFinite(y)) return;
            if (['nw','ne','sw','se'].includes(phase)) {
                drag = {corner:phase, x, y, bounds:win.getBounds()};
            } else if (phase === 'move' && drag) {
                const dx = (x - drag.x) * (drag.corner.endsWith('w') ? -1 : 1);
                const dy = (y - drag.y) * (drag.corner.startsWith('n') ? -1 : 1);
                const change = Math.abs(dx) > Math.abs(dy) ? dx : dy * 3/4;
                resizePet(drag.bounds.width + change, drag.bounds, drag.corner);
            }
        });
        win.on('resize', () => {
            sendState();
            clearTimeout(saveTimer);
            saveTimer = setTimeout(saveSize, 250);
        });
        win.on('moved', () => { if (!motion.moving) sendState(); });
        win.on('close', () => {
            clearTimeout(saveTimer);
            saveSize();
        });
        win.webContents.on('before-mouse-event', (event, input) => {
            if (input.type !== 'mouseWheel' || locked || !input.deltaY || !input.modifiers?.includes('alt')) return;
            event.preventDefault();
            resizePet(win.getBounds().width + Math.sign(input.deltaY) * 12);
        });
    }
    win.once('ready-to-show', () => {
        if (pet) win.showInactive();
        else win.show();
        connect();
    });
    win.loadURL(target.href).catch(() => app.quit());
});
app.on('window-all-closed', () => app.quit());
app.on('will-quit', () => globalShortcut.unregisterAll());
