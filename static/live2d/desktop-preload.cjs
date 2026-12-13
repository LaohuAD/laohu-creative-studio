// Window controls live outside the avatar canvas and the OBS browser source.
const {contextBridge, ipcRenderer} = require('electron');

const desktop = new URLSearchParams(location.search).has('desktop');
let enabled = false;
let activePointer;
if (desktop && process.isMainFrame) {
    const send = (type, ...args) => ipcRenderer.send('pet-command', type, ...args);
    const listeners = new Set();
    const sample = document.createElement('canvas');
    sample.width = sample.height = 1;
    const pixel = sample.getContext('2d', {willReadFrequently: true});

    // 按渲染后的透明度命中，避免透明外框拦住桌面和其他应用。
    function onCharacter(x, y) {
        const canvas = document.getElementById('companion');
        if (!canvas || !pixel) return false;
        const rect = canvas.getBoundingClientRect();
        if (x < rect.left || x >= rect.right || y < rect.top || y >= rect.bottom) return false;
        const sx = Math.floor((x - rect.left) * canvas.width / rect.width);
        const sy = Math.floor((y - rect.top) * canvas.height / rect.height);
        try {
            pixel.clearRect(0, 0, 1, 1);
            pixel.drawImage(canvas, sx, sy, 1, 1, 0, 0, 1, 1);
            return pixel.getImageData(0, 0, 1, 1).data[3] >= 36;
        } catch {
            return false;
        }
    }
    ipcRenderer.on('pet-probe', (_event, probeId, x, y) => {
        if (enabled) send('hit', probeId, onCharacter(x, y));
    });
    ipcRenderer.on('pet-motion', (_event, detail) => {
        for (const callback of listeners) callback(detail);
    });
    contextBridge.exposeInMainWorld('petMotion', {
        setEnabled(value, articulated = false, legRatio = 0) {
            if (typeof value !== 'boolean') return;
            if (enabled !== value) activePointer = null;
            enabled = value;
            const canvas = document.getElementById('companion');
            if (canvas) {
                canvas.style.setProperty('-webkit-app-region', 'no-drag', 'important');
                canvas.style.touchAction = 'none';
            }
            document.querySelectorAll('.pet-corner').forEach(handle => {
                handle.style.display = enabled ? 'none' : '';
            });
            send('enable', enabled, document.documentElement.lang.startsWith('en'), articulated === true, legRatio);
        },
        moveTo(x, y, movement = 'run') {
            if (enabled) send('move', x, y, movement);
        },
        pick() {
            if (enabled) send('pick');
        },
        onEvent(callback) {
            if (typeof callback !== 'function') throw new TypeError('Expected a pet event listener');
            listeners.add(callback);
            return () => listeners.delete(callback);
        }
    });
    // Some platforms forward wheels directly to the renderer, bypassing before-mouse-event.
    window.addEventListener('wheel', event => {
        if (!event.isTrusted || !event.altKey || !event.deltaY || activePointer != null) return;
        if (enabled && !onCharacter(event.clientX, event.clientY)) return;
        event.preventDefault();
        ipcRenderer.send('pet-resize', 'wheel', -Math.sign(event.deltaY));
    }, {capture: true, passive: false});
    window.addEventListener('pointerdown', event => {
        if (!enabled || !event.isTrusted || event.button !== 0 || activePointer != null) return;
        if (!onCharacter(event.clientX, event.clientY)) return;
        event.preventDefault();
        event.target.setPointerCapture(event.pointerId);
        activePointer = event.pointerId;
        send('pointer', 'down');
    }, true);
    window.addEventListener('pointermove', event => {
        if (activePointer === event.pointerId) send('pointer', 'move');
    }, true);
    function release(event) {
        if (activePointer !== event.pointerId) return;
        activePointer = null;
        send('pointer', event.type === 'pointerup' ? 'up' : 'cancel');
    }
    window.addEventListener('pointerup', release, true);
    window.addEventListener('pointercancel', release, true);
    window.addEventListener('lostpointercapture', release, true);
}

window.addEventListener('DOMContentLoaded', () => {
    if (process.argv.includes('--pet-picker')) {
        window.addEventListener('pointerup', event => {
            if (event.isTrusted) ipcRenderer.send('pet-picked', event.button === 0);
        }, {once: true});
        window.addEventListener('contextmenu', event => event.preventDefault());
        return;
    }
    const params = new URLSearchParams(location.search);
    if (params.has('preview') || params.has('pip')) {
        const close = document.createElement('button');
        close.className = 'avatar-window-close';
        const english = document.documentElement.lang.startsWith('en');
        const label = params.has('preview')
            ? (english ? 'Close preview' : '关闭独立预览')
            : (english ? 'Close PiP' : '关闭画中画');
        close.setAttribute('aria-label', label);
        close.title = label + ' (Esc)';
        close.textContent = '×';
        close.onclick = () => ipcRenderer.send('close-avatar-window');
        document.body.append(close);
        return;
    }
    // A transparent, draggable canvas needs explicit non-draggable resize targets.
    for (const corner of ['nw', 'ne', 'sw', 'se']) {
        const handle = document.createElement('div');
        handle.className = 'pet-corner ' + corner;
        if (enabled) handle.style.display = 'none';
        handle.title = document.documentElement.lang.startsWith('en') ? 'Drag to resize' : '拖动调整桌宠大小';
        handle.onpointerdown = event => {
            if (event.button !== 0) return;
            event.preventDefault();
            handle.setPointerCapture(event.pointerId);
            ipcRenderer.send('pet-resize', corner, event.screenX, event.screenY);
        };
        handle.onpointermove = event => {
            if (handle.hasPointerCapture(event.pointerId)) {
                ipcRenderer.send('pet-resize', 'move', event.screenX, event.screenY);
            }
        };
        handle.onlostpointercapture = () => ipcRenderer.send('pet-resize', 'end');
        document.body.append(handle);
    }
});
