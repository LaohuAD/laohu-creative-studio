// 只在原生桌宠窗口挂载。坐标使用 Electron 的屏幕逻辑像素，支持负坐标副屏。
const path = require('node:path');
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

function fitAtFeet(point, area, width, fitWidth) {
    width = fitWidth(width, area);
    const height = Math.round(width * 4 / 3);
    return {
        x: clamp(Math.round(point.x - width / 2), area.x, area.x + area.width - width),
        y: clamp(Math.round(point.y - height * 0.92), area.y, area.y + area.height - height),
        width, height
    };
}

function attachPetMotion(win, {BrowserWindow, screen, ipcMain, fitWidth, updateMenu}) {
    let enabled = false;
    let locked = false;
    let ignoring = false;
    let english = false;
    let articulated = false;
    let legRatio = 0;
    let hovered = false;
    let press;
    let travel;
    let idleTimer;
    let probeTimer;
    let probeId = 0;
    let lastResponse = 0;
    let picker;
    const send = (action, facing = 0, details = {}) => {
        if (enabled && !win.isDestroyed()) win.webContents.send('pet-motion', {action, facing, ...details});
    };
    function ignore(value) {
        if (ignoring === value || win.isDestroyed()) return;
        ignoring = value;
        win.setIgnoreMouseEvents(value, {forward: true});
    }
    function hit(value) {
        if (press) return;
        ignore(locked || (enabled && !value));
        if (hovered === value) return;
        hovered = value;
        send(value ? 'hover' : 'leave');
    }
    function probe() {
        if (!enabled || locked || press || travel || picker || win.isDestroyed()) return;
        const cursor = screen.getCursorScreenPoint();
        const bounds = win.getBounds();
        const x = cursor.x - bounds.x;
        const y = cursor.y - bounds.y;
        probeId++;
        if (x < 0 || y < 0 || x >= bounds.width || y >= bounds.height) return hit(false);
        // A stalled renderer must not leave an invisible mouse trap on the desktop.
        if (hovered && performance.now() - lastResponse > 160) hit(false);
        win.webContents.send('pet-probe', probeId, x, y);
    }
    function stopMotion() {
        clearInterval(travel);
        travel = null;
        clearTimeout(idleTimer);
        press = null;
        probeId++;
    }
    function settle(action, facing = 0, details) {
        stopMotion();
        send(action, facing, details);
        idleTimer = setTimeout(() => send('idle'), action === 'pat' ? 900 : 420);
        probe();
    }
    function move(point, movement = 'run') {
        if (!enabled || picker || press) return;
        stopMotion();
        hit(false);
        const start = win.getBounds();
        const area = screen.getDisplayNearestPoint(point).workArea;
        const end = fitAtFeet(point, area, start.width, fitWidth);
        const dx = end.x - start.x;
        const dy = end.y - start.y;
        const distance = Math.hypot(dx, dy);
        if (distance < 2 && end.width === start.width) return settle('pat');
        const facing = Math.sign(dx);
        const walking = movement === 'walk';
        const span = start.width * legRatio * .64 * (walking ? .6 : 1);
        const speed = span ? span * (walking ? 2.5 : 4.4) : (walking ? 260 : 660);
        const durationMs = clamp(Math.round(1000 * distance / speed), 320, 6500);
        const started = performance.now();
        send(movement, facing, {durationMs, steps:span ? distance/span : 0});
        travel = setInterval(() => {
            const progress = Math.min(1, (performance.now() - started) / durationMs);
            if (progress === 1) {
                win.setBounds(end);
                settle('land', facing);
                return;
            }
            // 两端速度为零，到达时不再向前滑动。
            const eased = progress * progress * (3 - 2 * progress);
            win.setPosition(Math.round(start.x + dx * eased), Math.round(start.y + dy * eased));
        }, 16);
    }

    function finishPick(point) {
        if (!picker) return;
        const current = picker;
        picker = null;
        clearTimeout(current.timeout);
        for (const pane of current.panes) {
            if (!pane.isDestroyed()) pane.destroy();
        }
        if (point) move(point);
        else settle('cancel');
    }
    function pick() {
        if (!enabled || picker || press) return;
        stopMotion();
        hit(false);
        send('pick');
        const current = picker = {panes: [], timeout: setTimeout(() => finishPick(), 20000)};
        const hint = english ? 'Click a destination · Esc or right-click to cancel' : '点击桌面选择落点 · Esc 或右键取消';
        const html = '<!doctype html><meta charset="utf-8"><style>' +
            'html{height:100%;cursor:crosshair;background:rgba(35,38,44,.045);user-select:none}' +
            'body{margin:20px auto;width:fit-content;padding:9px 15px;border-radius:10px;' +
            'background:#23252bea;color:white;font:14px system-ui}</style>' + hint;
        try {
            for (const display of screen.getAllDisplays()) {
                const pane = new BrowserWindow({
                    ...display.workArea, frame: false, transparent: true, show: false, skipTaskbar: true,
                    hasShadow: false, resizable: false, movable: false, acceptFirstMouse: true,
                    webPreferences: {
                        nodeIntegration: false, contextIsolation: true, sandbox: true,
                        preload: path.join(__dirname, 'desktop-preload.cjs'), additionalArguments: ['--pet-picker']
                    }
                });
                current.panes.push(pane);
                pane.setAlwaysOnTop(true, 'screen-saver');
                pane.setVisibleOnAllWorkspaces(true, {visibleOnFullScreen: true});
                pane.webContents.on('before-input-event', (event, key) => {
                    if (key.key === 'Escape' && picker === current) {
                        event.preventDefault();
                        finishPick();
                    }
                });
                pane.webContents.on('ipc-message', (event, channel, selected) => {
                    if (picker !== current || channel !== 'pet-picked' || event.senderFrame !== pane.webContents.mainFrame) return;
                    finishPick(selected === true ? screen.getCursorScreenPoint() : null);
                });
                pane.on('closed', () => { if (picker === current) finishPick(); });
                pane.once('ready-to-show', () => {
                    if (picker !== current) return;
                    if (pane === current.panes[0]) pane.show();
                    else pane.showInactive();
                });
                pane.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(html)).catch(() => {
                    if (picker === current) finishPick();
                });
            }
        } catch {
            finishPick();
        }
    }

    function pointer(phase) {
        if (!enabled || locked || picker || travel) return;
        const cursor = screen.getCursorScreenPoint();
        if (phase === 'down' && !press && !ignoring) {
            stopMotion();
            press = {cursor, bounds: win.getBounds(), dragging: false};
            return;
        }
        if (!press) return;
        if (phase === 'cancel') return settle(press.dragging ? 'land' : 'idle');
        const dx = cursor.x - press.cursor.x;
        const dy = cursor.y - press.cursor.y;
        if (!press.dragging && Math.hypot(dx, dy) >= 5) {
            press.dragging = true;
            send('drag', Math.sign(dx));
        }
        if (press.dragging) {
            const {x, y, width, height} = press.bounds;
            if (phase === 'move') win.setPosition(x + dx, y + dy);
            if (phase === 'up') {
                const area = screen.getDisplayNearestPoint(cursor).workArea;
                win.setBounds(fitAtFeet({x: x + dx + width / 2, y: y + dy + height * 0.92}, area, width, fitWidth));
            }
        }
        if (phase === 'up') {
            const {x,y,width,height}=press.bounds;
            settle(press.dragging ? 'land' : 'pat',0,
                press.dragging ? undefined : {hitX:(cursor.x-x)/width,hitY:(cursor.y-y)/height});
        }
    }
    function setEnabled(value, useEnglish, hasHands, ratio) {
        legRatio = Number.isFinite(ratio) && ratio>0 ? clamp(ratio,.05,.6) : 0;
        articulated = hasHands;
        english = useEnglish;
        if (value === enabled) return;
        enabled = value;
        finishPick();
        stopMotion();
        clearInterval(probeTimer);
        hit(false);
        if (enabled) {
            probeTimer = setInterval(probe, 40);
            probe();
        }
        updateMenu();
    }
    function command(event, type, ...args) {
        if (win.isDestroyed() || event.sender !== win.webContents || event.senderFrame !== win.webContents.mainFrame) return;
        const [first, second, third] = args;
        if (type === 'enable' && typeof first === 'boolean') return setEnabled(first, second === true, third === true, args[3]);
        if (!enabled) return;
        if (type === 'pick') return pick();
        if (type === 'move' && [first, second].every(value => Number.isFinite(value) && value >= 0 && value <= 1)
                && ['run', 'walk'].includes(third)) {
            const area = screen.getDisplayMatching(win.getBounds()).workArea;
            move({x: area.x + Math.round((area.width - 1) * first), y: area.y + Math.round((area.height - 1) * second)}, third);
        }
        if (type === 'hit' && first === probeId && !locked && !press && !travel && !picker) {
            lastResponse = performance.now();
            hit(second === true);
        }
        if (type === 'pointer' && ['down', 'move', 'up', 'cancel'].includes(first)) pointer(first);
    }
    function interrupt() {
        finishPick();
        stopMotion();
        hit(false);
        send('idle');
    }
    function displayChanged() {
        if (!enabled) return;
        interrupt();
        const bounds = win.getBounds();
        const area = screen.getDisplayMatching(bounds).workArea;
        win.setBounds(fitAtFeet({x: bounds.x + bounds.width / 2, y: bounds.y + bounds.height * 0.92}, area, bounds.width, fitWidth));
    }
    ipcMain.on('pet-command', command);
    screen.on('display-removed', displayChanged);
    screen.on('display-metrics-changed', displayChanged);
    win.webContents.on('did-start-loading', () => setEnabled(false, false));
    win.webContents.on('render-process-gone', () => {
        setEnabled(false, false);
        ignore(true);
    });
    win.on('closed', () => {
        enabled = false;
        finishPick();
        stopMotion();
        clearInterval(probeTimer);
        ipcMain.off('pet-command', command);
        screen.off('display-removed', displayChanged);
        screen.off('display-metrics-changed', displayChanged);
    });
    return {
        pick, interrupt,
        get enabled() { return enabled; },
        get articulated() { return articulated; },
        get english() { return english; },
        get moving() { return Boolean(travel || press); },
        setLocked(value) {
            locked = value;
            interrupt();
        }
    };
}

module.exports = {attachPetMotion};
