import {Companion} from '/static/live2d/companion.js';
import {createInspector} from '/static/live2d/inspector.js';
import {Live2DStage, EXPRESSIONS, POSES, paramsAt} from '/static/live2d/stage.js';
import {AudioLipSyncAnalyzer} from '/static/vendor/avatar/audioLipSync.js';

const params = new URLSearchParams(location.search);
const id = params.get('id');
const overlay = params.has('overlay');
const api = '/api/studio/live2d/' + encodeURIComponent(id);
const $ = key => document.getElementById(key);
const dialog = $('dialog');
const canvas = $('avatar');
const stage = new Live2DStage(canvas);
const sound = new AudioLipSyncAnalyzer();
const defaults = {pose:'idle', expression:'neutral', zoom:1, panX:0, panY:0, intensity:1,
    armL:0,armR:0,elbowL:0,elbowR:0,wristL:0,wristR:0,autoBlink:true,breathing:true,sway:true,physics:true,
    glueEnabled:true,clippingMasksEnabled:true,dynamicDrawOrder:true,bangsShadow:true,eyeThroughBangs:false,
    headGain:1.15,expressionGain:1.15,smoothing:.4,blinkRate:1,overrides:{}};
const english = () => window.StudioI18n?.lang?.() === 'en';
const L = (zh, en) => english() ? en : zh;
const poseNames = {idle:'Idle',wave:'Wave',explain:'Explain',present:'Present',shake:'Shake head',
    pointLeft:'Point upper left',pointRight:'Point upper right',
    nod:'Nod',tilt:'Head tilt',talk:'Talk',breeze:'Breeze',bounce:'Bounce'};
const expNames = {neutral:'Neutral',happy:'Happy',sad:'Sad',angry:'Angry',surprised:'Surprise',
    wink:'Wink',shy_puff:'Shy',sleepy:'Sleepy',smirk:'Smirk'};
let project, rig, face, socket, received;
let petFrame = {width:360,height:480,running:false};
let mode = null, demoStart = 0;
const sequence = [['wave','happy'],['pointRight','neutral'],['explain','neutral'],['pointLeft','neutral'],['nod','smirk'],['present','surprised'],['tilt','happy'],['idle','neutral']];
let demoSequence = sequence;
const pointer = {x:0, y:0};
const gaze = {x:0, y:0};
const ratio = key => $(key).valueAsNumber / 100;
let controls = {...defaults};
let poseStart = -1, previousPoseStart = -1, expressionStart = -1, previousPose, previousExpression;
let stopped = false, loading = false, lastSend = 0;
let claim = false, inspecting = false, inspector, captureVersion = 0;
let localAudio = false;
let speechLevel = 0, lastSpeechTime = 0;
const pressed = key => $(key).getAttribute('aria-pressed') === 'true';
const tuning = ['headGain','expressionGain','smoothing'];
const clamp = (value, min, max) => Math.max(min, Math.min(value, max));

function status(message, error=false) {
    $('status').textContent = message;
    $('status').parentElement.classList.toggle('error', error);
}
function report(error) {
    const message = error.message || String(error);
    if (dialog.open) $('notice').textContent = message;
    status(message, true);
}
function action(node, handler) {
    node.onclick = async () => {
        node.disabled = true;
        try { await handler(); }
        catch (error) { report(error); }
        finally {
            node.disabled = false;
        }
    };
}
function make(tag, text, parent) {
    const el = document.createElement(tag);
    el.textContent = text;
    parent.append(el);
    return el;
}
async function request(path='', method='GET',signal) {
    const response = await fetch(api + path, {cache:'no-store', method,signal});
    const result = await response.json();
    if (!response.ok) {
        const detail = result.detail || result.error || result;
        const message = Array.isArray(detail) ? detail.map(issue=>
            [issue.loc?.slice(1).join('.'),issue.msg].filter(Boolean).join(' · ')).join('\n') :
            detail.message || (typeof detail === 'string' ? detail : JSON.stringify(detail));
        throw Object.assign(new Error(message), {status:response.status});
    }
    return result;
}

function choose(key, value) {
    if (key === 'pose') {
        previousPose = controls.pose;
        previousPoseStart = poseStart;
        poseStart = performance.now()/1000;
    } else {
        previousExpression = controls.expression;
        expressionStart = performance.now()/1000;
    }
    controls[key] = value;
    for (const item of $(key).children) item.setAttribute('aria-pressed', item.value === value);
}
// Build the nine small face choices only on demand. A short-lived 2D stage
// keeps the presenter, the inspector and any live outputs untouched.
const expressionsByModel = new WeakMap();
async function expressionTiles() {
    const model=stage.model;
    if (overlay || petMode || mode!=='manual' || !model?.landmarks?.closeFrame) return;
    const panel=$('expression');
    if (!expressionsByModel.has(model)) {
        const {width,height,landmarks,layers}=rig;
        const generate=async()=>{
            const surface=document.createElement('canvas');
            surface.width=surface.height=180;
            surface.getContext('2d');
            const preview=new Live2DStage(surface);
            try {
                const facial=layers.filter(p=>/^(eye_|head_|front_hair|hair_side|brow_|nose|mouth_|cheek_|ear_|fin_)/.test(p.role));
                if (!facial.some(p=>p.role==='head_base')) return {};
                await preview.load({width,height,landmarks:structuredClone(landmarks),
                    layers:facial.map(p=>({...p,meshRows:6,meshCols:6}))});
                const center=preview.model.landmarks.headCenter;
                const scale=.94*5*surface.width/Math.max(width,height);
                const crop=Math.min(surface.width,scale*preview.model.landmarks.faceRadius.rx*width*2.7);
                const offset=(surface.width-crop)/2;
                const tiles={};
                for(const expression of Object.keys(EXPRESSIONS)) {
                    await new Promise(resolve=>window.requestIdleCallback ?
                        window.requestIdleCallback(resolve,{timeout:120}) : setTimeout(resolve,16));
                    if (stage.model!==model || stopped) return {};
                    preview.render(.5,{expression,zoom:5,panX:(1-2*center.x)*width*scale/surface.width,
                        panY:(2*center.y-1)*height*scale/surface.height,autoBlink:false,sway:false,physics:false});
                    const tile=document.createElement('canvas');
                    tile.width=tile.height=94;
                    tile.getContext('2d').drawImage(surface,offset,offset,crop,crop,0,0,94,94);
                    tiles[expression]=tile.toDataURL();
                }
                return tiles;
            } finally { preview.destroy(); }
        };
        expressionsByModel.set(model,generate().catch(()=>({})));
    }
    const tiles=await expressionsByModel.get(model);
    if (stage.model!==model) return;
    for(const button of panel.children) {
        if(!tiles[button.value] || button.querySelector('img')) continue;
        const img=document.createElement('img');
        img.alt='';
        img.src=tiles[button.value];
        button.prepend(img);
    }
}
function ui() {
    for (const button of document.querySelectorAll('[data-close-tool]')) {
        button.ariaLabel = button.title = L('收起面板','Close panel');
    }
    for (const element of document.querySelectorAll('[data-en]')) {
        element.dataset.zh ??= element.textContent;
        element.textContent = L(element.dataset.zh, element.dataset.en);
    }
    const roles = new Set(stage.model?.parts.filter(part=>part.visible).map(part=>part.role));
    const pointing = stage.model?.landmarks?.presenterHands && stage.model.parts.some(p=>p.role==='hand_atlas');
    const allowed = {wave:roles.has('arm_l') || roles.has('arm_l_wave'), present:roles.has('arm_r') || roles.has('arm_r_present'),
        pointLeft:!!pointing && roles.has('arm_r'), pointRight:!!pointing && roles.has('arm_l'),
        explain:roles.has('arm_l') && roles.has('arm_r')};
    demoSequence = sequence.filter(([id])=>allowed[id] !== false);
    for (const [key, options, names] of [['pose',POSES,poseNames],['expression',EXPRESSIONS,expNames]]) {
        $(key).replaceChildren();
        for (const [value, label] of Object.entries(options)) {
            if (key === 'pose' && allowed[value] === false) continue;
            const button = make('button',L(label,names[value]),$(key));
            button.value = value;
            button.setAttribute('aria-pressed',value === controls[key]);
            button.onclick = () => choose(key, value);
        }
    }
    expressionTiles();
}
const companion=new Companion({overlay,L,request,id,report:error=>{
    if (testBody) switchForm(true,false);
    report(/WebGL/i.test(error.message)?new Error(L('3D 需要 WebGL，请开启浏览器硬件加速。','Enable hardware acceleration to use WebGL for 3D.')):error);
}});
let petMode=false, testBody=false, firstDisplay=true, lastStillFrame;
// Missing Q artwork is different from a supplied, still Q illustration. Only
// reuse a complete presenter rig when no separate companion was requested.
function companionConfig(avatar) {
    if (avatar?.pet) return avatar.pet;
    if (!(avatar?.layers.length>=2) || avatar.assembling || !avatar.layers.some(p=>p.role==='head_base')) return null;
    const {layers,width,height,landmarks,settings}=avatar;
    return {rig:{layers,width,height,landmarks,settings}};
}
let availablePet;
const sheet=()=>rig?.references?.[petMode && rig.pet?'pet':'presenter'];

// A still and a rig can be separate projects. Only offer a link for an
// unambiguous match on the actual source assets, never on a similar name.
let relatedAvatar;
function showRelatedAvatar() {
    const link = $('relatedAvatar');
    link.hidden = true;
    if (!relatedAvatar || testBody) return;
    const {avatar, name, url} = relatedAvatar;
    if (petMode ? !(avatar.pet_layers || avatar.pet_model) : !avatar.layers || avatar.assembling) return;
    const target = new URL(url, location.origin);
    if (petMode) target.searchParams.set('form','pet');
    link.href = target.href;
    link.textContent = L('打开同图可动版 ↗', 'Open rigged avatar ↗');
    link.title = name;
    link.setAttribute('aria-label', link.textContent + ' · ' + name);
    $(petMode ? 'performance' : 'status').insertAdjacentElement(petMode ? 'beforeend' : 'afterend', link);
    link.hidden = false;
}

async function findRelatedAvatar(data) {
    const {source_id, pet, layers, assembling} = data.live2d;
    if (assembling || layers.length || pet?.model_id || pet?.rig || !(source_id || pet?.poster_id)) return;
    const response = await fetch('/api/studio/projects?module=live2d', {cache:'no-store'});
    if (!response.ok) return;
    const {projects} = await response.json();
    if (data !== project) return;
    const matches = projects.filter(({id:other, avatar}) => other !== id && avatar &&
        avatar.source_id === (source_id ?? null) && avatar.poster_id === (pet?.poster_id ?? null) &&
        ((!avatar.assembling && avatar.layers) || avatar.pet_layers || avatar.pet_model));
    if (matches.length === 1) {
        relatedAvatar = matches[0];
        showRelatedAvatar();
    }
}

function switchForm(pet, test=false) {
    stillView='';
    petMode=!!(pet && availablePet);
    testBody=petMode && !!test && !availablePet.rig && !availablePet.model_id;
    const poster=petMode && !testBody && !!availablePet.posterUrl && !availablePet.rig && !availablePet.model_id;
    const portrait=!!(rig.source_id || rig.layers.length);
    const playable=rig.layers.length>0 && !rig.assembling;
    const active=petMode && !poster;
    const hasArt=petMode || portrait;
    document.documentElement.classList.toggle('is-pet',petMode);
    document.documentElement.classList.toggle('is-poster',poster);
    canvas.hidden=petMode || !portrait;
    $('petPoster').hidden=!poster;
    if (poster && $('petPoster').getAttribute('src')!==rig.pet.posterUrl) $('petPoster').src=rig.pet.posterUrl;
    companion.configure(active?(testBody?{}:availablePet):null,poster);
    if (overlay) {resize();return;}
    if (petMode && inspecting) $('parameters').click();
    if ((!active && petMode) || (!petMode && !playable) || (petMode && mode!=='face')) setMode(null);
    $('forms').hidden=!availablePet || !portrait;
    $('hostForm').setAttribute('aria-pressed',!petMode);
    $('petForm').setAttribute('aria-pressed',petMode);
    $('sheet').hidden=!sheet();
    $('linkWork').hidden=!petMode;
    $('frameLabel').hidden=petMode || !portrait;
    $('empty').hidden=hasArt;
    $('output').hidden=$('output').disabled=!hasArt;
    $('backdrop').hidden=petMode || !portrait;
    const activeRig = petMode ? availablePet?.rig : rig;
    const marine = activeRig?.landmarks?.sculpt || activeRig?.layers?.some(part=>part.role==='whale_tail');
    document.documentElement.classList.toggle('sea-stage',!!marine && !testBody);
    $('parameters').hidden=petMode || !playable;
    document.querySelector('footer').hidden=!petMode && !playable;
    $('petActions').hidden=!active;
    $('testBody').hidden=!petMode || (!poster && !testBody);
    $('testBody').querySelector('span').textContent=testBody?L('返回立绘','Show artwork'):L('试用 3D 素体','Try 3D mannequin');
    $('performance').hidden=!petMode;
    $('activityLabel').textContent=poster?L('静态立绘','Still artwork'):'';
    $('petHint').textContent=poster?L('可用通用素体试动作，不改变角色','Try motion on a separate mannequin'):
        (availablePet?.rig?L('2.5D 分层 · ','2.5D · '):testBody || !rig.pet?.model_id?L('通用素体 · ','Mannequin · '):'')+L('点空白处跑过去，按住 Shift 慢走，点角色摸头','Click to run, Shift-click to walk, tap to pat');
    if(active && companion.special) $('petHint').textContent=L('2.5D 分层 · 点空地跑动，按 Shift 慢走，摸头或拖动角色','2.5D · Click to run, Shift-click to walk, pat or drag');
    if(active && companion.hasFin)
        $('petHint').textContent=L('点尾鳍摆尾，摸头或拖动，点空地跑动，按 Shift 慢走','Tap fin or head, drag, click to run, Shift-click to walk');
    if(active && companion.hasFin && availablePet.rig.layers.some(p=>p.role==='fin_pin' && p.visible!==false))
        $('petHint').textContent=L('点发饰放泡泡，点尾鳍摆尾，点空地跑动，按 Shift 慢走','Tap pin for bubbles, fin to wag, click to run, Shift-click to walk');
    dialog.querySelector('.sync-note').textContent=poster || (!petMode && !playable)
        ?L('当前显示静态立绘。保持项目页打开可同步切换形态。','Still artwork. Keep the page open to sync form changes.')
        :L('保持角色页打开，表情、动作和口型会实时同步。','Keep the page open to sync gestures, expressions and lip movements.');
    for (const el of [$('output').querySelector('span'),$('heading')]) el.textContent=petMode?L('桌宠浮窗','Companion windows'):L('主播浮窗','Presenter windows');
    document.querySelector('main').classList.toggle('waiting',!hasArt);
    status(!petMode && portrait && !playable?L('静态立绘 · 尚未绑定动作','Still artwork · No rig attached'):'');
    showRelatedAvatar();
    resize();
}

async function display(data) {
    if (data.id !== id || data.module !== 'live2d') throw new Error('项目身份不匹配');
    const next = data.live2d;
    const hasModel = Boolean(next.source_id || next.layers.length);
    const playable = next.layers.length > 0 && !next.assembling;
    // Keep the intact portrait on stage while the Agent collects individual parts.
    if (hasModel && (!rig || next.source_id !== rig.source_id || next.assembling !== rig.assembling ||
        (playable && JSON.stringify([next.layers,next.landmarks,next.width,next.height]) !==
        JSON.stringify([rig.layers,rig.landmarks,rig.width,rig.height])))) {
        const model = playable ? next : {...next,layers:[]};
        await stage.load(model);
        if (pipStage) pipStage.load(model).catch(report);
    }
    if (!localAudio && rig?.audio_id !== next.audio_id) sound.stopFile();
    if (!rig || next.source_id !== rig.source_id) {
        const initialFrame = next.landmarks?.defaultWide ? null : portraitFrame(next);
        controls = {...defaults,...initialFrame,...next.settings,overrides:{...next.settings?.overrides}};
    }
    else {
        for (const key of Object.keys(defaults)) {
            if (key === 'overrides') {
                const before = rig.settings?.overrides ?? {};
                const after = next.settings?.overrides ?? {};
                for (const name of new Set([...Object.keys(before),...Object.keys(after)])) {
                    if (after[name] === before[name]) continue;
                    if (name in after) controls.overrides[name] = after[name];
                    else delete controls.overrides[name];
                }
            } else if (next.settings?.[key] !== rig.settings?.[key]) controls[key] = next.settings?.[key] ?? defaults[key];
        }
    }
    if ((!rig || rig.source_id !== next.source_id || rig.settings?.pose !== next.settings?.pose)
        && ['pointLeft','pointRight'].includes(controls.pose)) {
        poseStart = performance.now()/1000;
        previousPose = 'idle';
    }
    project = data;
    rig = next;
    availablePet=companionConfig(next);
    $('name').textContent = data.name;
    document.title = data.name + ' · ' + L('虚拟形象','Virtual Avatar');
    if (firstDisplay || !hasModel) petMode=!!availablePet && (!hasModel || params.get('form')==='pet');
    firstDisplay=false;
    if (overlay) {switchForm(petMode,testBody);return;}
    relatedAvatar = null;
    findRelatedAvatar(data).catch(() => {}); // A list lookup must not block the stage.
    showZoom();
    $('intensity').value = controls.intensity * 100;
    for (const key of tuning) {
        $(key).value = controls[key] * 100;
        $(key).previousElementSibling.textContent = controls[key].toFixed(2);
    }
    if (playable) inspector?.sync();
    if (!playable && !(petMode && next.pet)) {
        if (inspecting) $('parameters').click();
        else inspector?.close();
        setMode(null);
        sound.stop();
        $('mic').setAttribute('aria-pressed',false);
    }
    $('play').hidden = !next.audio_url && !localAudio;
    ui();
    switchForm(petMode,testBody);
    syncCapture();
}
function connect() {
    socket = new WebSocket(location.origin.replace(/^http/,'ws') + api + '/live?watch=' + overlay);
    socket.onopen = () => {
        if (!overlay && (face?.isRunning() || sound.isRunning() || document.hasFocus())) claim = true;
    };
    socket.onmessage = event => {
        const packet = JSON.parse(event.data);
        if (Number.isFinite(packet.t)) received = {...packet, time:performance.now()};
    };
    socket.onclose = () => { if (!stopped) setTimeout(connect,1800); };
}
// Keep short hand-over-face occlusions from snapping the head to neutral.
// Blink and lip timing pass through directly, only pose angles are damped.
let headPose,headTime=0,seenFace=0;
function followHead(t,face,lean) {
    const dt=clamp(t-headTime,0,.08);
    headTime=t;
    if(face) seenFace=t;
    if(!face && !headPose && lean==null) return null;
    const gain=1-Math.exp(-dt/(face ? .055 : .14));
    const frame={...face};
    for(const key of ['angleX','angleY','angleZ','bodyAngleX','bodyAngleY','bodyAngleZ']){
        const previous=headPose?.[key]??0;
        const next=key==='bodyAngleZ' && lean!=null ? lean : face?.[key]??(t-seenFace<.12?previous:0);
        frame[key]=previous+clamp((next-previous)*gain,-dt*145,dt*145);
    }
    headPose=frame;
    if(!face && lean==null && t-seenFace>1) headPose=null;
    return headPose;
}
function live(t) {
    const values = {...controls,liveHair:true,previousPose,previousExpression,poseMix:clamp((t-poseStart)/.42,0,1),
        expressionMix:clamp((t-expressionStart)/.26,0,1),poseTime:t-poseStart,previousPoseTime:t-previousPoseStart};
    if (mode === 'demo') {
        const elapsed = Math.max(0,t-demoStart);
        const beat = Math.floor(elapsed/3.6);
        const time = elapsed%3.6;
        const [pose,expression] = demoSequence[beat%demoSequence.length];
        const [priorPose,priorExpression] = beat ? demoSequence[(beat-1)%demoSequence.length] : [controls.pose,controls.expression];
        const pointing = pose==='pointRight' || pose==='pointLeft';
        Object.assign(values,{pose,expression,poseTime:time,previousPose:priorPose,previousExpression:priorExpression,
            previousPoseTime:beat ? time+3.6 : t-poseStart,poseMix:Math.min(1,time/.6),expressionMix:Math.min(1,time/.38),
            gazeX:.34*Math.sin(elapsed*1.3),gazeY:.16*Math.sin(elapsed*1.9),angleX:8*Math.sin(elapsed*1.1),angleY:4*Math.sin(elapsed*.85)});
        if (pointing) {
            delete values.gazeX;
            delete values.gazeY;
            values.angleX=values.angleY=0;
        }
    }
    if (mode === 'cursor') {
        const gain = ratio('tracking');
        gaze.x += (pointer.x * gain - gaze.x) * .16;
        gaze.y += (pointer.y * gain - gaze.y) * .16;
        Object.assign(values,{gazeX:gaze.x,gazeY:gaze.y,angleX:16*gaze.x,angleY:-12*gaze.y});
    }
    if (face?.isRunning()) {
        if (hands) {
            try {
                const tracking=hands.step($('facePanel').querySelector('video'),t*1000,pressed('mirror'));
                showTracking(tracking);
                if(!petMode && rig.landmarks?.presenterHands && Object.keys(tracking).length) {
                    values.handTracking=tracking;
                }
            }
            catch (e) {stopHands();report(e);}
        }
        if (handPose && t-handPose.start<2.5 && !petMode && !values.handTracking) {
            const elapsed=t-handPose.start;
            const mix=clamp(Math.min(elapsed,2.5-elapsed)/.32,0,1);
            Object.assign(values,{previousPose:controls.pose,previousExpression:controls.expression,
                pose:handPose.pose,expression:handPose.expression,poseMix:mix,expressionMix:mix,poseTime:elapsed});
        }
        const {params:p, telemetry} = face.step({mirror:pressed('mirror'), headGain:controls.headGain,
            expressionGain:controls.expressionGain, smoothing:controls.smoothing});
        if (pressed('cloud')) {
            const canvas=$('landmarks'),video=$('facePanel').querySelector('video');
            const h=video.videoWidth ? Math.round(canvas.width*video.videoHeight/video.videoWidth) : 480;
            if(h>0 && canvas.height!==h) canvas.height=h;
            face.drawOverlay(canvas,pressed('mirror'),pressed('privacy'));
            hands?.draw(canvas,pressed('mirror'),pressed('privacy'));
        }
        const detected = telemetry.faceDetected;
        if (petMode) companion.presence(detected);
        if ($('calibrate').disabled === detected || $('trackingStatus').dataset.ready !== 'true') {
            $('calibrate').disabled = !detected;
            $('trackingStatus').dataset.ready = 'true';
            $('trackingStatus').textContent = detected ? L('已识别人脸','Face detected') : L('请正对摄像头','Look at the camera');
        }
        const head=followHead(t,detected?p:null,!petMode && hands?.body ? hands.lean : null);
        if(head) Object.assign(values,{face:head,angleX:head.angleX,angleY:head.angleY,angleZ:head.angleZ});
        if (detected && p) Object.assign(values, {
            eyeLOpen:p.eyeLOpen, eyeROpen:p.eyeROpen, gazeX:p.eyeBallX, gazeY:-p.eyeBallY,
            mouth:p.mouthOpenY, mouthForm:p.mouthForm, autoBlink:false});
    }
    if (sound.isRunning()) {
        const sample = sound.sample();
        Object.assign(values,{mouth:sample.open,vowel:sample.vowel,mouthForm:sample.form});
        const level = clamp((sample.open-.035)*2.6,0,1);
        const dt = clamp(t-lastSpeechTime,0,.1);
        speechLevel += (level-speechLevel)*(1-Math.exp(-dt*(level>speechLevel?10:3)));
        lastSpeechTime = t;
        if (!values.face && !values.handTracking) values.speech = speechLevel;
        if (mode === 'face') waveform(sample);
    } else speechLevel = 0;
    const blink = inspector?.blink(t*1000);
    if (blink != null) values.blink = blink;
    if (availablePet) values.companion={active:petMode,testBody,...companion.sample()};
    return values;
}
function transmit(ms, values, sample) {
    if ((!rig?.source_id && !availablePet) || socket?.readyState !== 1 || socket.bufferedAmount >= 8192) return;
    const still=petMode?companion.poster:!rig.layers.length && !sound.isRunning();
    const identity=still?[petMode,values.zoom,values.panX,values.panY,companion.linked,rig.source_id].join('|'):null;
    if (!claim && ms-lastSend < (still && identity===lastStillFrame?500:32)) return;
    lastStillFrame=identity;
    socket.send(JSON.stringify({t:ms/1000,values,claim,sample:sample ?? paramsAt(ms/1000,values)}));
    claim = false;
    lastSend = ms;
}
// Single illustrations have no time-dependent parameters. Avoid redrawing their
// full-size textures at the display refresh rate while the user is working.
let stillView='';
function renderStill(values) {
    const key=[rig.source_id,canvas.width,canvas.height,values.zoom,values.panX,values.panY].join('|');
    if (stillView!==key) {
        stage.render(0,{zoom:values.zoom,panX:values.panX,panY:values.panY,breathing:false,sway:false,physics:false,autoBlink:false});
        stillView=key;
    }
}
let layoutPending = false;
function animate(ms) {
    if (stopped) return;
    if (layoutPending) {
        layoutPending = false;
        resize();
    }
    const t = ms/1000;
    if (overlay) {
        const age = received ? Math.max(0,ms-received.time)/1000 : Infinity;
        const remote=received?.values?.companion;
        if (remote && availablePet && (petMode!==remote.active || testBody!==remote.testBody)) switchForm(remote.active,remote.testBody);
        const values={...(received?.values ?? controls),liveHair:true};
        if (age>=2 && received) {
            // Keep framing if the controller tab is throttled.
            for (const key of ['face','mouth','vowel','blink','eyeLOpen','eyeROpen','gazeX','gazeY','angleX','angleY','angleZ','mouthForm']) delete values[key];
            if (values.handTracking) {
                delete values.handTracking;
                for (const side of ['L','R']) for (const key of ['arm','elbow','wrist']) values[key+side]=controls[key+side];
            }
            values.autoBlink=controls.autoBlink;
            values.poseMix=values.expressionMix=1;
        }
        for (const key of ['poseTime','previousPoseTime']) {
            if (received && Number.isFinite(values[key])) values[key]+=age;
        }
        if (petMode) companion.render(received?received.t+age:t,values,remote);
        else if (rig?.source_id && !rig.layers.length) renderStill(values);
        else stage.render(received?received.t+age:t,values);
    } else {
        const values=live(t);
        if (petMode) {
            const frame=companion.render(t,values);
            transmit(ms,values,frame?.params??{});
        } else if (rig?.source_id && !rig.layers.length) {
            renderStill(values);
            transmit(ms,values,{});
        } else {
            const {frame,sample}=inspector?inspector.render(t,values):{frame:stage.render(t,values)};
            transmit(ms,values,sample);
            inspector?.update(ms,frame);
        }
        drawPip(t,values);
    }
    requestAnimationFrame(animate);
}

function showPanel() {
    $('demo').setAttribute('aria-pressed',mode === 'demo');
    $('controls').hidden = (!mode || mode === 'demo') && !inspecting;
    $('inspector').hidden = !inspecting;
    $('parameters').setAttribute('aria-expanded',inspecting);
    for (const key of ['manual','cursor','face']) {
        $(key + 'Panel').hidden = mode !== key;
        $(key).setAttribute('aria-expanded',mode === key);
    }
    status('');
}
function setMode(next) {
    if (next === 'demo') demoStart = performance.now()/1000;
    if (mode === 'demo') {
        const elapsed = (performance.now()/1000-demoStart);
        [previousPose,previousExpression] = demoSequence[Math.floor(elapsed/3.6)%demoSequence.length];
        previousPoseStart = performance.now()/1000 - elapsed%3.6;
        poseStart = expressionStart = performance.now()/1000;
    }
    if (mode === 'face' && next !== 'face') {
        captureVersion++;
        face?.stop();
        sound.stopMic();
        syncCapture();
    }
    mode = next;
    expressionTiles();
    if (mode && mode !== 'demo') $(mode + 'Panel').scrollTop = 0;
    pointer.x = pointer.y = gaze.x = gaze.y = 0;
    showPanel();
}
function waveform(sample) {
    $('vowel').textContent = sample && sample.vowel !== 'closed' ? sample.vowel : '—';
    for (const [index,bar] of Array.from($('waveform').children).entries()) {
        bar.style.height = 3 + 27*(sample?.bars[index] ?? 0) + 'px';
    }
}
let hands, handToken=0, handPose;
function handLabel(){
    $('hands').querySelector('span').textContent=hands?L('关闭手势跟踪','Stop hand tracking'):
        face?.isRunning()?L('开启手势跟踪','Track hands & arms'):L('开启面捕与手势','Start camera with hands');
}
function showTracking(tracking) {
    const names={wave:L('张掌','Open'),thumb:L('点赞','Thumbs up'),attention:L('指向','Point'),
        peace:L('比耶','V sign'),guard:L('握拳','Fist')};
    const parts=[];
    if(hands.body) parts.push(L('肩部已识别','Shoulders'));
    for(const side of ['R','L']){
        const arm=tracking[side];
        if(!arm?.visible) continue;
        parts.push((side==='R'?L('画面左 · ','Left · '):L('画面右 · ','Right · '))+(names[arm.kind]||L('手掌','Hand')));
    }
    const message=parts.join('　') || L('请把手举到镜头前','Raise your hand into view');
    if ($('handStatus').textContent!==message) $('handStatus').textContent=message;
    const guide=petMode?L('试试挥手、比耶或张掌停留。','Try waving, a V sign or holding an open palm.'):
        !rig.landmarks?.presenterHands?L('当前角色用预设动作回应手势。','This avatar responds with preset poses.'):
        hands.hasPose?L('让双肩和手肘入镜。试试抬手、指向或握拳。','Show shoulders and elbows. Try raising a hand, pointing or making a fist.'):
        L('肩肘跟踪不可用，当前仅跟踪手掌。','Shoulder tracking unavailable. Tracking hands only.');
    if ($('handGuide').textContent!==guide) $('handGuide').textContent=guide;
}
function stopHands() {
    handToken++;
    hands?.close();
    hands=handPose=null;
    $('hands').setAttribute('aria-pressed','false');
    $('handStatus').textContent='';
    $('handHint').hidden=true;
    handLabel();
}
function reactToHand(action) {
    if (petMode) {
        if (companion.special && action==='highfive') companion.greet();
        else companion.perform(action==='thumb'?'jump':action,2.4);
        return;
    }
    if(rig.landmarks?.presenterHands) return;
    const pose={wave:'wave',highfive:'wave',attention:'present',peace:'tilt',heart:'tilt',thumb:'nod'}[action];
    const supported=Array.from($('pose').children).some(b=>b.value===pose);
    handPose={pose:supported?pose:'nod',expression:action==='attention'?'surprised':'happy',start:performance.now()/1000};
}
function syncCapture() {
    const running = face?.isRunning() ?? false;
    const mic = sound.isMicRunning();
    $('face').classList.toggle('recording',running || mic || sound.isFilePlaying());
    $('camera').textContent = running ? L('关闭摄像头','Stop camera') : L('开启摄像头面捕','Start camera tracking');
    $('cameraHint').hidden = running;
    handLabel();
    if (!running) {
        stopHands();
        headPose=null;
        companion.absent=false;
        companion.missingSince=null;
    }
    const video = $('facePanel').querySelector('video');
    video.style.visibility = running && !pressed('privacy') ? 'visible' : 'hidden';
    video.style.transform = pressed('mirror') ? 'scaleX(-1)' : 'none';
    const canvas=$('landmarks');
    canvas.hidden = !running || !pressed('cloud');
    if (canvas.hidden || pressed('privacy')) canvas.getContext('2d').clearRect(0,0,canvas.width,canvas.height);
    if (!running) {
        $('calibrate').disabled = true;
        $('trackingStatus').textContent = mic ? L('麦克风开启','Mic active') : L('待机','Standby');
    }
    $('mic').setAttribute('aria-pressed',mic);
    $('mic').querySelector('span').textContent = mic ? L('关闭麦克风','Stop mic') : L('麦克风','Mic');
    $('play').hidden = !localAudio && !rig?.audio_url;
    $('play').textContent = sound.isFilePlaying() ? L('暂停配音','Pause audio') : L('播放配音','Play audio');
    $('fileName').textContent = localAudio ? sound.getFileName() || '' : '';
    $('clearFile').hidden = !localAudio;
    if (!sound.isRunning()) waveform();
}
async function toggleFace() {
    if (face?.isRunning()) {
        face.stop();
        syncCapture();
        return;
    }
    const version = captureVersion;
    $('trackingStatus').textContent = L('正在启动…','Starting…');
    $('trackingStatus').dataset.ready = 'false';
    try {
        if (!face) {
            const {MediaPipeFaceTracker} = await import('/static/vendor/avatar/faceTracker.js');
            face = new MediaPipeFaceTracker();
        }
        if (version !== captureVersion || stopped) return;
        await face.start($('facePanel').querySelector('video'));
        if (version !== captureVersion || stopped) face.stop();
    } catch (error) {
        face?.stop();
        if (version !== captureVersion) return;
        if (error.name === 'NotAllowedError') throw new Error(L('请允许浏览器使用摄像头，再开启面捕。','Allow camera access and try again.'));
        throw error;
    } finally { syncCapture(); }
}
function portraitFrame(avatar,key='portraitFrame') {
    const frame=avatar?.landmarks?.[key];
    if (!frame || !Number.isFinite(frame.zoom)) return null;
    return {zoom:clamp(frame.zoom,.2,5),panX:clamp(frame.panX??0,-2,2),panY:clamp(frame.panY??0,-2,2)};
}
function showZoom() {
    $('zoomReset').textContent = Math.round(controls.zoom*100) + '%';
    const close=portraitFrame(rig,'closeFrame');
    const medium=portraitFrame(rig);
    $('shots').hidden=!(close && medium);
    $('framing').hidden=!medium || !!close;
    const views={wide:{zoom:1,panX:0,panY:0},medium,close};
    for(const button of $('shots').children) {
        const view=views[button.dataset.shot];
        button.setAttribute('aria-pressed',String(!!view && Object.keys(view).every(k=>Math.abs(controls[k]-view[k])<.001)));
        button.onclick=()=>{
            if(!view) return;
            claim=true;
            Object.assign(controls,view);
            showZoom();
        };
    }
    $('framing').textContent=controls.zoom===1 ? L('切到半身','Portrait') : L('切到全身','Full body');
}
function bind() {
    const select=(pet,trial=false)=>{
        claim=true;
        switchForm(pet,trial);
        const url = new URL(location.href);
        if (petMode) url.searchParams.set('form','pet');
        else url.searchParams.delete('form');
        history.replaceState(history.state, '', url);
    };
    $('hostForm').onclick=()=>select(false);
    $('petForm').onclick=()=>select(true);
    $('testBody').onclick=()=>select(true,!testBody);
    $('sheet').onclick=()=>{
        const ref=sheet();
        if (!ref) return;
        $('sheetTitle').textContent=ref.title;
        $('sheetImage').src=ref.url;
        $('credit').href=ref.source;
        $('credit').textContent=ref.credit+' ↗';
        $('sheetView').showModal();
    };
    $('closeSheet').onclick=()=>$('sheetView').close();
    for (const button of document.querySelectorAll('[data-close-tool]')) {
        const trigger = $(button.dataset.closeTool);
        button.onclick = () => {
            if (trigger.getAttribute('aria-expanded') === 'true') trigger.click();
            trigger.focus({preventScroll:true});
        };
    }
    for (const key of ['manual','cursor','face','demo']) {
        $(key).onclick = () => setMode(mode === key ? null : key);
    }
    $('demo').title = L('循环演示表情与动作，再点一次停止','Play expressions and gestures. Click again to stop.');
    const scenes = {studio:['摄影棚','Studio'],dark:['暗夜棚','Dark'],transparent:['透明','Transparent'],chroma:['绿幕','Green']};
    $('backdrop').title = L('切换本页背景，不影响浮窗和 OBS','Change stage only, independent of OBS and windows');
    $('backdrop').onclick = () => {
        const stage = $('stage');
        const keys = Object.keys(scenes);
        const scene = keys[(keys.indexOf(stage.dataset.scene || 'studio')+1)%keys.length];
        stage.dataset.scene = scene;
        const label = $('backdrop').querySelector('span');
        [label.dataset.zh,label.dataset.en] = scenes[scene];
        label.textContent = L(...scenes[scene]);
    };
    $('hair').onclick = () => {
        if (inspecting && pressed('hair')) return $('parameters').click();
        if (!inspecting) $('parameters').click();
        inspector.hair();
    };
    $('parameters').onclick = () => {
        if (inspecting) inspector.close();
        inspecting = !inspecting;
        showPanel();
    };
    for (const key of tuning) {
        $(key).oninput = () => {
            controls[key] = ratio(key);
            $(key).previousElementSibling.textContent = controls[key].toFixed(2);
        };
    }
    for (const key of ['privacy','mirror','cloud']) {
        $(key).onclick = () => {
            $(key).setAttribute('aria-pressed',!pressed(key));
            syncCapture();
        };
    }
    for (let i=0; i<12; i++) make('i','',$('waveform'));
    $('intensity').oninput = () => { controls.intensity = ratio('intensity'); };
    action($('camera'),async()=>{
        $('hands').disabled=true;
        try { await toggleFace(); }
        finally { $('hands').disabled=false; }
    });
    action($('hands'),async()=>{
        if (hands) return stopHands();
        if (!face?.isRunning()) {
            $('camera').disabled=true;
            try { await toggleFace(); }
            finally { $('camera').disabled=false; }
        }
        if(!face?.isRunning() || mode!=='face' || stopped) return;
        const token=++handToken;
        $('hands').querySelector('span').textContent=L('正在加载本机模型…','Loading local models…');
        try {
            const {createGestures}=await import('/static/live2d/hand-gestures.js');
            if(token!==handToken) return;
            const detector=await createGestures(reactToHand);
            if(token!==handToken) return detector.close();
            hands=detector;
            $('hands').setAttribute('aria-pressed','true');
            $('handHint').hidden=false;
            showTracking({});
        } finally { handLabel(); }
    });
    $('close').onclick = () => dialog.close();
    dialog.onclick = event => {
        if (event.target !== dialog) return;
        const rect = dialog.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right ||
            event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
    };
    canvas.onwheel = event => {
        event.preventDefault();
        controls.zoom = clamp(controls.zoom * Math.exp(-event.deltaY*.001),.2,5);
        showZoom();
    };
    $('zoomReset').title = L('恢复原始大小并居中','Reset zoom and center');
    $('zoomReset').onclick = canvas.ondblclick = () => { controls.zoom = 1; controls.panX = controls.panY = 0; showZoom(); };
    $('framing').onclick = () => {
        claim=true;
        Object.assign(controls, controls.zoom===1 ? portraitFrame(rig) : {zoom:1,panX:0,panY:0});
        showZoom();
    };
    let drag;
    canvas.onpointerdown = e => {
        if (e.button !== 0 || drag) return;
        canvas.setPointerCapture(e.pointerId);
        drag = {x:e.clientX,y:e.clientY,id:e.pointerId};
    };
    canvas.onlostpointercapture = () => { drag = null; showZoom(); };
    canvas.onpointermove = e => {
        if (drag?.id === e.pointerId) {
            const {width,height} = canvas.getBoundingClientRect();
            controls.panX = clamp(controls.panX + 2*(e.clientX-drag.x)/width,-2,2);
            controls.panY = clamp(controls.panY - 2*(e.clientY-drag.y)/height,-2,2);
            drag.x = e.clientX;
            drag.y = e.clientY;
        } else if (mode === 'cursor') {
            const {width,height} = canvas.getBoundingClientRect();
            pointer.x = 2*e.offsetX/width-1;
            pointer.y = 2*e.offsetY/height-1;
        }
    };
    canvas.onpointerleave = () => { pointer.x = pointer.y = 0; };
    window.addEventListener('keydown', e=>{
        if ((!rig?.layers.length && !petMode) || $('sheetView').open || dialog.open || e.altKey || e.ctrlKey || e.metaKey) return;
        if (e.key === 'Escape') return inspecting ? $('parameters').click() : setMode(null);
        if (e.target.matches?.('input,textarea,select')) return;
        if (mode === 'manual' && /^[1-9]$/.test(e.key)) choose('expression',Object.keys(EXPRESSIONS)[Number(e.key)-1]);
    });
    let audioVersion = 0;
    action($('mic'),async () => {
        const version = ++audioVersion;
        const session = captureVersion;
        try {
            if (sound.isMicRunning()) sound.stopMic();
            else {
                if (sound.isFilePlaying()) await sound.toggleFilePlayback();
                await sound.start();
                if (version !== audioVersion || session !== captureVersion || stopped) sound.stopMic();
            }
        } catch (error) {
            sound.stopMic();
            throw error;
        } finally { syncCapture(); }
    });
    sound.setFileStateListener(syncCapture);
    $('audioFile').onclick = () => {
        const file = document.createElement('input');
        file.type = 'file';
        file.accept = 'audio/*';
        file.onchange = async () => {
            if (!file.files.length || stopped || mode !== 'face') return;
            audioVersion++;
            sound.stopMic();
            localAudio = true;
            try { await sound.loadAudioFile(file.files[0]); }
            catch (error) {
                localAudio = false;
                sound.stopFile();
                report(error);
            } finally { syncCapture(); }
        };
        file.click();
    };
    $('clearFile').onclick = () => {
        audioVersion++;
        localAudio = false;
        sound.stopFile();
        syncCapture();
    };
    action($('play'),async () => {
        const version = ++audioVersion;
        sound.stopMic();
        syncCapture();
        if (sound.getFileName()) return sound.toggleFilePlayback();
        const url = rig.audio_url;
        const response = await fetch(url);
        if (!response.ok) throw new Error(L('配音读取失败','Could not load narration'));
        const blob = await response.blob();
        if (!stopped && audioVersion === version && rig.audio_url === url) {
            await sound.loadAudioFile(new File([blob],rig.audio_id,{type:blob.type}));
        }
    });
    $('calibrate').onclick = () => {
        face.calibrateNeutral();
        $('trackingStatus').textContent = L('已校准正脸','Face recentered');
    };
    bindOutput();
}

const backgrounds = {dark:'#181922',light:'#e4e6ea',chroma:'#00ff00'};
let background = 'dark', pipStream, pipContext, pipVideo, pipStage;
function drawPip(t,values) {
    if (!pipContext || (!petMode && !pipStage?.model)) return;
    if (!petMode) pipStage.render(t,values);
    const {width,height} = pipContext.canvas;
    pipContext.fillStyle = backgrounds[background];
    pipContext.fillRect(0,0,width,height);
    const src=petMode?(companion.active?companion.canvas:$('petPoster')):pipStage.canvas;
    const w=src.naturalWidth||src.width, h=src.naturalHeight||src.height;
    if (!w || !h || src.complete===false) return;
    const fit=Math.min(width/w,height/h);
    pipContext.drawImage(src,(width-w*fit)/2,(height-h*fit)/2,w*fit,h*fit);
}
function syncPip(active) {
    $('pip').textContent = active ? L('关闭画中画','Close PiP') : L('弹出画中画','Open PiP');
    $('pip').setAttribute('aria-pressed',active);
}
function releasePip() {
    pipStream?.getTracks().forEach(track=>track.stop());
    if (pipVideo) pipVideo.srcObject = null;
    pipStage?.destroy();
    pipStage = pipVideo = pipStream = pipContext = null;
    syncPip(false);
}
async function startBrowserPip() {
    const surface = document.createElement('canvas');
    surface.width = 720;
    surface.height = 960;
    pipContext = surface.getContext('2d');
    // Use a clean renderer so inspection overlays and solo layers never reach PiP.
    const clean = document.createElement('canvas');
    clean.width = surface.width;
    clean.height = surface.height;
    pipStage = new Live2DStage(clean);
    if (rig.source_id) await pipStage.load(rig.assembling ? {...rig,layers:[]} : rig);
    drawPip(performance.now()/1000,controls);
    pipStream = surface.captureStream(30);
    pipVideo = document.createElement('video');
    pipVideo.muted = true;
    pipVideo.playsInline = true;
    pipVideo.srcObject = pipStream;
    pipVideo.addEventListener('leavepictureinpicture',releasePip,{once:true});
    await pipVideo.play();
    await pipVideo.requestPictureInPicture();
    syncPip(true);
}
function bindWindows() {
    const state = kind => request('/desktop?window=' + kind);
    let previewVersion = 0;
    function syncPreview(running) {
        $('preview').setAttribute('aria-pressed',running);
        $('preview').querySelector('span').textContent = running
            ? L('关闭独立预览窗口','Close preview window')
            : L('打开独立预览窗口','Open preview window');
    }
    syncPreview(false);
    async function refreshPreview() {
        if ($('preview').disabled) return;
        const version = ++previewVersion;
        try {
            const preview = await state('preview');
            if (version === previewVersion) syncPreview(preview.running);
        } catch { /* The desktop monitor reports connection failures. */ }
    }
    async function native(kind, action) {
        const query = new URLSearchParams({window:kind,action,background});
        if (action === 'open' && !(await state(kind)).installed) {
            query.set('install','true');
            $('notice').textContent = L('正在安装窗口运行环境…','Installing window runtime…');
        }
        const result = await request('/desktop?' + query,'POST');
        $('notice').textContent = '';
        if (kind === 'pip') syncPip(result.running);
        if (kind === 'preview' && action !== 'background') syncPreview(result.running);
    }
    action($('preview'),()=> {
        previewVersion++;
        return native('preview',pressed('preview') ? 'close' : 'open');
    });
    action($('pip'),async ()=>{
        if (pipStream) return document.exitPictureInPicture();
        if ((await state('pip')).running) return native('pip','close');
        if (document.pictureInPictureEnabled && HTMLCanvasElement.prototype.captureStream) {
            try { return await startBrowserPip(); }
            catch { releasePip(); }
        }
        await native('pip','open');
    });
    for (const item of $('backgrounds').children) {
        item.onclick = async ()=>{
            background = item.dataset.bg;
            for (const other of $('backgrounds').children) other.setAttribute('aria-pressed',item === other);
            try {
                for (const kind of ['preview','pip']) {
                    if ((await state(kind)).running) await native(kind,'background');
                }
            } catch (error) { report(error); }
        };
    }
    window.addEventListener('pagehide',releasePip,{once:true});
    return refreshPreview;
}

function bindOutput() {
    const url = new URL('/static/live2d.html',location.origin);
    url.searchParams.set('id',id);
    url.searchParams.set('overlay','1');
    const refreshPreview = bindWindows();
    $('obsAddress').value = url.href;
    action($('copyObs'), async () => {
        try {
            await navigator.clipboard.writeText(url.href);
            $('obsAddress').hidden = true;
            $('copyStatus').textContent = L('地址已复制，请粘贴到 OBS 的 URL 栏。','Copied. Paste into the OBS URL field.');
        } catch {
            $('obsAddress').hidden = false;
            $('obsAddress').select();
            $('copyStatus').textContent = L('请手动复制选中的地址。','Copy the selected address manually.');
        }
    });

    const mac = /Mac/.test(navigator.platform);
    let pet, busy = false, version = 0;
    const buttons = ['startPet','toggleMouse','stopPet','recover','petWidth','resetPetSize'];
    const slider = $('petWidth');
    let pendingWidth = null, resizing = false;
    function showDimensions(width, height) {
        $('petDimensions').textContent = width + ' × ' + height;
    }
    async function resizeWindow(width) {
        if (busy || !pet?.running) return;
        pendingWidth = width;
        slider.value = width;
        showDimensions(width,Math.round(width*4/3));
        if (resizing) return;
        resizing = true;
        const token = ++version;
        $('notice').textContent = '';
        try {
            // A rapid drag needs only the latest target after each native acknowledgement.
            while (pendingWidth !== null && version === token) {
                const target = pendingWidth;
                pendingWidth = null;
                const state = await request('/desktop?action=resize&width=' + target,'POST');
                if (version === token && pendingWidth === null) showPet(state);
            }
        } catch (error) {
            if (version === token) {
                showPet(pet);
                report(error);
            }
        } finally {
            resizing = false;
            pendingWidth = null;
        }
    }
    slider.oninput = () => resizeWindow(slider.valueAsNumber);
    $('resetPetSize').onclick = () => resizeWindow(Math.min(360,pet.maxWidth));
    function showPet(state) {
        pet = state;
        const {running,locked,shortcut,installed} = state;
        const width = state.width || state.savedWidth || petFrame.width;
        const height = state.height || Math.round(width*4/3);
        petFrame = {width,height,running:Boolean(running && state.width && state.height)};
        resize();
        $('petSize').hidden = !running || !state.width;
        if (running && state.width) {
            slider.max = state.maxWidth;
            slider.value = state.width;
            showDimensions(state.width,state.height);
        }
        $('startPet').hidden = running;
        $('toggleMouse').hidden = $('stopPet').hidden = !running;
        $('recover').hidden = !locked;
        $('petState').textContent = locked ? L('鼠标穿透中','Click-through on')
            : running ? L('已打开','Open') : '';
        $('startPet').textContent = installed ? L('打开桌宠','Open desktop avatar')
            : L('安装运行环境并打开桌宠','Install runtime and open avatar');
        $('toggleMouse').classList.toggle('primary',locked);
        $('toggleMouse').textContent = locked ? L('恢复鼠标操作','Restore mouse controls')
            : L('开启鼠标穿透','Enable click-through');
        if (!running) {
            $('petHelp').textContent = L('让角色浮在其他窗口上方。拖动可移动，按住 Alt / Option 滚轮缩放。','Keep the avatar above other windows. Drag to move. Alt/Option-scroll to resize.');
        } else if (!state.width) {
            $('petHelp').textContent = L('关闭桌宠再重新打开，即可调节窗口大小。','Close and reopen the avatar to enable resizing.');
        } else if (locked) {
            const keys = mac ? '⌘ + Shift + L' : 'Ctrl + Shift + L';
            const help = L('鼠标会点到桌宠后面的窗口。恢复后即可拖动和右键。','Clicks go to the window behind the avatar. Restore mouse controls below to drag or right-click again.');
            $('petHelp').textContent = help + (shortcut ? L('也可按 ',' You can also press ') + keys.replaceAll(' ','\u00a0') : '');
        } else if (companion.active) {
            $('petHelp').textContent=L('右键选择目标位置，角色会跑过去。拖动可拎起，按住 Alt / Option 滚轮调大小。','Right-click to pick a destination. Drag to lift, Alt/Option-scroll to resize.');
        } else {
            const keys = mac ? '⌘⇧L' : 'Ctrl+Shift+L';
            $('petHelp').textContent = L('拖动可移动，Alt / Option 加滚轮调大小。穿透后可在这里恢复点击。','Drag the avatar to move it. Alt/Option-scroll to resize. Restore clicks here.')
                + (shortcut ? L('也可按 ',' Toggle with ') + keys + L(' 切换。','.') : '');
        }
    }
    async function refreshPet() {
        if (busy || resizing) return;
        const token = ++version;
        try {
            const state = await request('/desktop');
            if (token !== version) return;
            if (!pet || $('petState').dataset.offline || pet.width !== state.width ||
                Object.keys(state).some(key => pet[key] !== state[key])) {
                showPet(state);
                delete $('petState').dataset.offline;
            }
        } catch {
            if (token === version) {
                $('petState').dataset.offline = 'true';
                $('petState').textContent = L('连接中…','Connecting…');
            }
        }
    }
    async function command(name) {
        if (busy) return;
        busy = true;
        version++;
        buttons.forEach(key => { $(key).disabled = true; });
        $('notice').textContent = '';
        const install = name === 'open' && !pet.installed;
        $('petState').textContent = install ? L('正在安装…','Installing…') : L('正在处理…','Working…');
        try {
            const state = await request('/desktop?action=' + name + '&install=' + install,'POST');
            showPet(state);
            status('');
        } catch (error) {
            if (pet) showPet(pet);
            report(error);
        } finally {
            busy = false;
            buttons.forEach(key => { $(key).disabled = false; });
        }
    }
    $('startPet').onclick = () => command('open');
    $('recover').onclick = () => command('unlock');
    $('toggleMouse').onclick = () => command(pet.locked ? 'unlock' : 'lock');
    $('stopPet').onclick = () => command('close');
    $('output').onclick = () => {
        url.searchParams.delete('form');
        if (petMode) url.searchParams.set('form','pet');
        $('obsAddress').value=url.href;
        $('copyStatus').textContent = $('notice').textContent = '';
        $('obsAddress').hidden = true;
        dialog.showModal();
        refreshPet();
        refreshPreview();
    };
    // Right-click, tray and shortcut actions take place outside the browser.
    let timer;
    async function monitor() {
        if (!document.hidden && !stopped) {
            if (dialog.open) refreshPreview();
            await refreshPet();
            if (dialog.open && !pipStream && !$('pip').disabled) {
                try {
                    const state = await request('/desktop?window=pip');
                    if (!pipStream && !$('pip').disabled) syncPip(state.running);
                } catch { /* The desktop monitor reports connection failures. */ }
            }
        }
        if (!stopped) timer = setTimeout(monitor, dialog.open || pet?.running ? 1000 : 4000);
    }
    monitor();
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshPet(); });
    window.addEventListener('pagehide', () => clearTimeout(timer), {once:true});
}

function previewBounds(box, w, h) {
    // The workspace reserves the open panels and footer. Leave 26px for
    // the label, 10px above and below, and 12px on either side.
    const room = Math.max(1, box.width - 24);
    const fitAt = top => Math.min(room / w, Math.max(1, box.height - 46 - top) / h);
    const centerAt = fit => clamp(document.documentElement.clientWidth / 2,
        box.left + 12 + w*fit/2, box.right - 12 - w*fit/2);
    let top = 0;
    let fit = fitAt(top);
    if (matchMedia('(min-width: 761px)').matches) {
        // Use the gap between the two floating header groups when it fits.
        const title = document.querySelector('header .title').getBoundingClientRect();
        const tools = $('tools').getBoundingClientRect();
        const center = centerAt(fit);
        const gap = Math.min(center - Math.max(title.right,$('forms').getBoundingClientRect().right), tools.left - center) - 12;
        const headerBottom = Math.max(title.bottom, tools.bottom);
        if (gap < 128 || box.left>tools.left-w*fit) top = headerBottom;
        else if (gap < w*fit/2) top = headerBottom - 26;
        fit = fitAt(top);
    }
    return {fit, left:centerAt(fit) - (box.left + box.width/2), top:top/2};
}

function resize() {
    if (petMode) {companion.resize();return;}
    const scale = Math.min(devicePixelRatio || 1,2);
    const box = $('workspace').getBoundingClientRect();
    let width = Math.max(1,Math.round(box.width * scale));
    let height = Math.max(1,Math.round(box.height * scale));
    if (!overlay) {
        if (canvas.hidden) return;
        // Preview magnification never changes the pet window or performance zoom.
        const frame = $('stage');
        const {width:w,height:h,running} = petFrame;
        const {fit,left,top} = previewBounds(box,w,h);
        frame.style.left = left + 'px';
        frame.style.top = top + 'px';
        frame.style.width = w*fit + 'px';
        frame.style.height = h*fit + 'px';
        const label = availablePet ? L('主播画面','Presenter') : running ? L('桌宠范围','Desktop avatar') : L('桌宠预览','Avatar preview');
        const factor = fit === 1 ? '1:1' : L('预览 ','Preview ') + Math.round(fit*100) + '%';
        $('frameLabel').textContent = label + '  ' + w + ' × ' + h + '  ·  ' + factor;
        $('frameLabel').title = L('框内是桌宠可见区域。拖动调整位置，滚轮缩放，双击居中复位。',
            'Only the framed area appears in the desktop avatar. Drag to move, scroll to zoom, double-click to reset.');
        const density = Math.max(1,Math.ceil(scale*fit));
        width = w*density;
        height = h*density;
    }
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
}
async function init() {
    if (!id) throw new Error(L('请从虚拟形象项目列表打开角色','Open an avatar from its project card.'));
    if (params.has('desktop')) document.documentElement.classList.add('desktop');
    if (!overlay) {
        bind();
        ui();
        window.lucide?.createIcons();
        const takeControl = () => { claim = true; };
        window.addEventListener('pointerdown',takeControl);
        window.addEventListener('keydown',takeControl);
        canvas.addEventListener('wheel',takeControl);
        try {
            const response = await fetch('/static/live2d/parameters.json');
            inspector = createInspector({groups:await response.json(),stage,L,controls:()=>controls,project:()=>project,report,defaults});
        } catch {
            $('parameters').disabled = true;
            $('parameters').title = L('参数读取失败，请刷新重试','Could not load parameters. Refresh to retry.');
        }
        // Chromium pauses animation frames for hidden tabs. Keep the capture
        // clock separate while the presenter works in another application.
        const timer = new Worker('/static/live2d/capture-clock.js');
        timer.onmessage = () => {
            const now = performance.now();
            if (!stopped && document.hidden && (rig?.layers.length || rig?.pet)) {
                const values = live(now/1000);
                const frame = pipStream && petMode ? companion.render(now/1000,values) : null;
                if (pipStream) drawPip(now/1000,values);
                transmit(now,values,petMode ? frame?.params ?? {} : undefined);
            }
        };
        const visibility = () => timer.postMessage(document.hidden);
        document.addEventListener('visibilitychange',visibility);
        visibility();
        window.addEventListener('pagehide',()=>timer.terminate(),{once:true});
    }
    resize();
    // When a narrow toolbar wraps, resize once before drawing the next frame.
    // Resizing inside the observer can change its own layout and clear the canvas.
    const observer = new ResizeObserver(()=>{layoutPending=true;});
    observer.observe($('workspace'));
    if (!overlay) document.querySelectorAll('header .title, header .toolbar').forEach(el=>observer.observe(el));
    async function refresh() {
        if (loading || stopped) return;
        loading = true;
        try {
            const data = await request();
            if (data.revision !== project?.revision) await display(data);
        } catch (error) { report(error); }
        finally { loading = false; }
    }
    await refresh();
    connect();
    requestAnimationFrame(animate);
    setInterval(refresh,4000);
}
window.addEventListener('pagehide',()=>{
    stopped = true;
    socket?.close();
    sound.stop();
    face?.stop();
    stopHands();
    companion.destroy();
    stage.destroy();
});
init().catch(report);
