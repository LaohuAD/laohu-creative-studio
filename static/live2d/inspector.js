import {createLayers} from './layers.js';
import {PHYSICS_STYLE_PRESETS} from './presets.js';

const $ = id => document.getElementById(id);
const engines = {
    autoBlink:['自动眨眼','Auto blink'], breathing:['呼吸','Breathing'], sway:['自然微摆','Idle sway'],
    physics:['物理惯性','Physics'], glueEnabled:['接缝缝合','Seam glue'],
    clippingMasksEnabled:['裁剪蒙版','Clipping masks'], dynamicDrawOrder:['动态图层顺序','Dynamic draw order'],
    bangsShadow:['刘海投影','Bangs shadow'], eyeThroughBangs:['透刘海眉眼','Eyes through bangs'],
};
const inspection = {showMesh:['网格','Mesh'], showDeformers:['变形器','Deformers']};
const meters = {
    hairFront:['前发摆动','Bangs'], twinTailL2:['左马尾惯性','Left tail'], twinTailR2:['右马尾惯性','Right tail'],
    ahoge:['呆毛弹性','Hair spring'], eyeJellyX:['瞳孔回弹','Eye recoil'],
};
function node(parent, tag, text='', className='') {
    const el = document.createElement(tag);
    el.className = className;
    el.textContent = text;
    parent.append(el);
    return el;
}
function section(parent, title, open=true) {
    const details = node(parent,'details');
    details.open = open;
    node(details,'summary',title);
    return details;
}
function button(parent, label, click) {
    const el = node(parent,'button',label);
    el.onclick = click;
    return el;
}
function press(el, on) {
    if (el.getAttribute('aria-pressed') !== String(Boolean(on))) el.setAttribute('aria-pressed',Boolean(on));
}

export function createInspector({groups, stage, L, controls, project, report, defaults}) {
    let view = 'realtime', lastRender, lastRefresh = 0, start = 0, frames = 0, blinkStart = -1;
    let parts;
    const options = {};
    const layers = createLayers({stage,L,options,node,button,press,$});
    const presetsToShow = new Map();
    const slides = new Map(), switches = new Map(), readings = new Map();
    const positions = {};
    const pad = document.createElement('div');
    pad.className = 'angle-pad';
    pad.setAttribute('aria-label',L('九宫格头部角度','Head angle pad'));
    const handle = node(pad,'i');
    const set = (key,value) => { controls().overrides[key] = value; };
    function setXY(x,y) {
        set('angleX',x);
        set('angleY',y);
    }
    for (const y of [30,0,-30]) {
        for (const x of [-30,0,30]) {
            const point = button(pad,'',event=>{ if (event.detail === 0) setXY(x,y); });
            point.onpointerdown = () => setXY(x,y);
            point.title = 'X ' + x + '° · Y ' + y + '°';
            point.setAttribute('aria-label',point.title);
        }
    }
    function drag(e) {
        const rect = pad.getBoundingClientRect();
        const angle = fraction => Math.max(-30,Math.min(30,Math.round((fraction-.5)*750)/10));
        setXY(angle((e.clientX-rect.left)/rect.width),-angle((e.clientY-rect.top)/rect.height));
    }
    pad.onpointerdown = e => {
        pad.setPointerCapture(e.pointerId);
        if (e.target === pad) drag(e);
    };
    pad.onpointermove = e => { if (pad.hasPointerCapture(e.pointerId)) drag(e); };

    function slider(parent, key, [zh,en,min,max]) {
        const degrees = max >= 10;
        const label = L(zh,en);
        const row = node(parent,'div','','tune');
        const title = node(row,'label',label);
        const readout = button(row,'',()=>{ delete controls().overrides[key]; });
        readout.title = L('点击恢复联动','Click to resume tracking') + ' · ' + key;
        const input = node(row,'input');
        input.type = 'range';
        input.id = title.htmlFor = 'rig-' + key;
        input.min = min;
        input.max = max;
        input.step = degrees ? .1 : .01;
        input.oninput = () => set(key,input.valueAsNumber);
        if (degrees || ['eyeLOpen','eyeROpen','eyeBallX','eyeBallY','mouthOpenY','mouthForm','browLAngle','browRAngle'].includes(key)) {
            const keys = node(row,'div','','keyforms');
            for (const value of [min,max === 1.25 ? 1 : (min+max)/2,max]) {
                const snap = button(keys,'',()=>set(key,value));
                snap.style.left = (value-min)/(max-min)*100 + '%';
                snap.title = label + ' · ' + value + (degrees ? '°' : '');
                snap.setAttribute('aria-label',snap.title);
            }
        }
        slides.set(key,{input,readout,degrees});
    }
    for (const [id,group] of Object.entries(groups)) {
        const parent = id === 'physics' ? $('engine') : $('realtime');
        const panel = section(parent,L(...group.title),id !== 'advanced');
        if (id === 'head') {
            node(panel,'small',L('九宫格视角盘 · 点击或拖动','Click or drag') + '   XY ±30°');
            panel.append(pad);
        }
        if (id === 'physics') {
            const presets = node(panel,'div','','presets');
            for (const preset of PHYSICS_STYLE_PRESETS) {
                const item = button(presets,L(preset.label,preset.labelEn),()=>Object.assign(controls().overrides,preset.values));
                presetsToShow.set(item,preset.values);
            }
        }
        for (const [key,info] of Object.entries(group.items)) slider(panel,key,info);
    }
    const telemetry = section($('realtime'),L('实时物理反馈','Live physics'));
    for (const [key,label] of Object.entries(meters)) {
        const row = node(telemetry,'div','','reading');
        node(row,'span',L(...label));
        const meter = node(row,'meter');
        meter.min = -1;
        meter.max = 1;
        readings.set(key,{meter,value:node(row,'output')});
    }
    const pipeline = section($('engine'),L('自动动作与渲染','Motion and rendering'));
    $('engine').prepend(pipeline);
    const debug = section($('engine'),L('本页检查视图','Local inspection'));
    for (const [key,label] of Object.entries({...engines,...inspection})) {
        const local = key in inspection;
        const row = node(local ? debug : pipeline,'label','','switch-row');
        node(row,'span',L(...label));
        const input = node(row,'input');
        input.type = 'checkbox';
        input.onchange = () => { (local ? options : controls())[key] = input.checked; };
        input.disabled = stage.backend !== 'webgl2' && ['showDeformers','bangsShadow','eyeThroughBangs'].includes(key);
        switches.set(key,input);
    }
    const blink = node(pipeline,'div','','tune');
    node(blink,'label',L('眨眼频率','Blink rate')).htmlFor = 'blinkRate';
    const rate = node(blink,'output');
    const frequency = node(blink,'input');
    Object.assign(frequency,{type:'range',id:'blinkRate',min:.25,max:3,step:.05});
    frequency.oninput = () => { controls().blinkRate = frequency.valueAsNumber; };
    button(pipeline,L('立刻眨眼','Blink now'),()=>{ blinkStart = performance.now(); });

    const speeds = node(pipeline,'div','','row');
    const rates = new Map();
    for (const [value,zh,en] of [[.6,'舒缓','Slow'],[1,'自然','Normal'],[1.6,'活泼','Fast']]) {
        rates.set(button(speeds,L(zh,en),()=>{controls().blinkRate = value; controls().autoBlink = true;}),value);
    }
    const shortcuts = {showMesh:$('mesh'),showDeformers:$('deformers')};
    for (const [key,el] of Object.entries(shortcuts)) {
        el.title = L(...inspection[key]);
        el.setAttribute('aria-label',el.title);
        el.onclick = () => { options[key] = !options[key]; };
    }
    function switchView(next) {
        positions[view] = $('inspector').scrollTop;
        if (view === 'layers' && next !== view) layers.leave();
        view = next;
        for (const tab of $('inspectTabs').children) {
            const active = tab.dataset.view === view;
            press(tab,active);
            $(tab.dataset.view).hidden = !active;
        }
        $('inspector').scrollTop = positions[view] || 0;
    }
    for (const tab of $('inspectTabs').children) tab.onclick = () => switchView(tab.dataset.view);
    $('resetParams').onclick = () => {
        if (view === 'layers') {
            layers.reset();
            return;
        }
        const saved = project().live2d.settings ?? {};
        if (view === 'engine') {
            for (const key of [...Object.keys(engines),'blinkRate']) controls()[key] = saved[key] ?? defaults[key];
            for (const key in inspection) delete options[key];
        }
        for (const key of slides.keys()) {
            if ((key in groups.physics.items) !== (view === 'engine')) continue;
            if (saved.overrides?.[key] != null) set(key,saved.overrides[key]);
            else delete controls().overrides[key];
        }
    };
    let feedback;
    $('copyParams').onclick = async () => {
        if (!lastRender) return;
        try {
            // Render the current inspection state at the last real frame time.
            // Keep this synchronous so clipboard user activation is retained.
            const {t,values} = lastRender;
            const {frame} = render(t,{...values,overrides:controls().overrides});
            if (!frame) return;
            const live = {};
            for (const key of slides.keys()) live[key] = Number(frame.params[key].toFixed(3));
            const snapshot = {project_id:project().id, revision:project().revision, settings:controls(), live};
            if (view === 'layers') {
                snapshot.selected_layer_id = layers.selectedId;
                snapshot.inspection_angle = layers.angle;
                snapshot.layers = layers.snapshot();
                snapshot.landmark_changes = layers.pivotChanges();
            }
            await navigator.clipboard.writeText(L('角色预览快照。live 是当前帧，仅调整我指定的项。','Preview snapshot. Only adjust requested values. live is one frame.') + '\n' + JSON.stringify(snapshot,null,2));
            $('copyParams').textContent = L('已复制','Copied');
            clearTimeout(feedback);
            feedback = setTimeout(()=>{ $('copyParams').textContent = L('复制给 Agent','Copy for Agent'); },1600);
        } catch (error) { report(error); }
    };
    function update(ms,frame) {
        if (!frame) return;
        for (const [key,item] of Object.entries(shortcuts)) press(item,options[key]);
        press($('hair'),!$('inspector').hidden && layers.hairActive);
        if (!start) start = ms;
        frames++;
        if (ms-start >= 800) {
            $('fps').textContent = Math.round(frames*1000/(ms-start)) + ' FPS';
            start = ms;
            frames = 0;
        }
        if ($('inspector').hidden || ms-lastRefresh < 48) return;
        lastRefresh = ms;
        const {params,phys} = frame;
        if (view === 'layers') layers.dynamic();
        for (const [key,{input,readout,degrees}] of slides) {
            if ((key in groups.physics.items ? 'engine' : 'realtime') !== view) continue;
            const value = params[key];
            if (!input.matches(':active')) input.value = value;
            const fixed = Object.hasOwn(controls().overrides,key);
            readout.textContent = (fixed ? '↺ ' : '') + value.toFixed(degrees ? 1 : 2) + (degrees ? '°' : '');
            readout.classList.toggle('fixed',fixed);
        }
        handle.style.left = 50 + params.angleX*4/3 + '%';
        handle.style.top = 50 - params.angleY*4/3 + '%';
        for (const [key,{value,meter}] of readings) {
            meter.value = phys[key];
            value.textContent = phys[key].toFixed(2);
        }
        for (const [key,input] of switches) input.checked = (key in inspection ? options : controls())[key] ?? false;
        if (view === 'engine') {
            for (const [el,values] of presetsToShow) press(el,Object.entries(values).every(([key,v])=>params[key] === v));
            for (const [el,value] of rates) press(el,controls().autoBlink && controls().blinkRate === value);
        }
        rate.textContent = controls().blinkRate.toFixed(2) + '×';
        frequency.value = controls().blinkRate;
    }
    function render(t,values) {
        const trial = view === 'layers' && !$('inspector').hidden;
        if (trial && layers.checkingPivots) {
            const {zoom,panX,panY} = values;
            const neutral = {zoom,panX,panY,sway:false,breathing:false,autoBlink:false,physics:false};
            layers.positionPivots(neutral);
            const frame = stage.render(t,neutral,layers.model);
            if (frame) lastRender = {t,values};
            return {frame};
        }
        const angle = trial && layers.angle;
        const input = {...values,...options};
        if (angle) input.overrides = {...values.overrides,...angle};
        const frame = stage.render(t,input,trial ? layers.model : stage.model);
        if (frame) lastRender = {t,values};
        return {frame, sample:angle ? null : frame?.params};
    }
    return {
        update,
        sync() {
            if (parts === stage.model?.parts) return;
            parts = stage.model.parts;
            const has = pattern=>parts.some(part=>pattern.test(part.role));
            for (const [key,el] of Object.entries(shortcuts)) {
                el.hidden = switches.get(key).disabled;
                switches.get(key).parentElement.hidden = el.hidden;
            }
            const sources = {hairFront:/^front_hair$/,twinTailL2:/^twin_tail_l$/,twinTailR2:/^twin_tail_r$/,ahoge:/^ahoge$/,eyeJellyX:/^eye_[lr]_iris$/};
            for (const [key,{meter}] of readings) meter.parentElement.hidden = !has(sources[key]);
            telemetry.hidden = !Array.from(readings.values()).some(({meter})=>!meter.parentElement.hidden);
            for (const key of ['bangsShadow','eyeThroughBangs']) {
                const checkbox = switches.get(key);
                checkbox.parentElement.hidden = checkbox.disabled || !has(/^front_hair$/);
            }
            layers.reset();
        },
        hair() { switchView('layers'); layers.openHair(); },
        close() {
            layers.leave();
            for (const key in inspection) delete options[key];
        },
        render,
        blink(ms) {
            const elapsed = ms-blinkStart;
            if (blinkStart >= 0 && elapsed < 220) return Math.sin(Math.PI * Math.max(0,elapsed)/220);
        }
    };
}
