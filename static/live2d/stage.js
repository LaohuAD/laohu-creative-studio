// Adapted from Return7-T/nano-live2d-studio (ca35275), MIT. See LICENSE.
import { Live2DWebGL2Renderer } from './webgl2Renderer.js';
import { Live2DPhysicsEngine, evaluateMotion } from './physics.js';
import { DEFAULT_RIG_PARAMS, EXPRESSION_PRESETS, MOTION_PRESETS, VOWEL_PRESETS } from './presets.js';

export const POSES = Object.freeze({
  idle: '自然待机',
  wave: '挥手',
  explain: '交替讲解',
  present: '单手展示',
  pointLeft: '指向左上',
  pointRight: '指向右上',
  shake: '摇头',
  ...Object.fromEntries(MOTION_PRESETS.map(({ id, label }) => [id, label])),
});
export const EXPRESSIONS = Object.freeze({
  neutral: '自然',
  happy: '开心',
  sad: '委屈',
  angry: '生气',
  surprised: '惊讶',
  wink: '俏皮眨眼',
  shy_puff: '害羞',
  sleepy: '困倦',
  smirk: '得意',
});

const expressions = Object.fromEntries(EXPRESSION_PRESETS.map(({ id, overrides }) => [id, overrides]));
expressions.neutral = expressions.normal;
expressions.sad = expressions.troubled;
expressions.angry = { ...expressions.tsun, browLAngle: -0.98, browRAngle: -0.98, angleX: -4, eyeBallX: 0.14 };
const vowels = Object.fromEntries(VOWEL_PRESETS.map(({ id, overrides }) => [id, overrides]));
const motions = Object.fromEntries(MOTION_PRESETS.map(({ id, durationMs }) => [id, durationMs / 1000]));
const clamp = (value, min = 0, max = 1) => Math.max(min, Math.min(max, value));
const ease = (value) => clamp(value) ** 2 * (3 - 2 * clamp(value));
const blend = (a, b, t) => a + (b - a) * t;

// A tutorial cue is a single gesture. Look first, lift the arm, leave time
// to read the target and then return to the audience.
function pointAt(direction, t) {
  const gaze = ease(t/.18) * (1-ease((t-2.12)/.32));
  const turn = ease((t-.09)/.38) * (1-ease((t-2.24)/.55));
  const reach = ease((t-.2)/.54) * (1-ease((t-2.38)/.62));
  const side = direction > 0 ? 'L' : 'R';
  return {
    eyeBallX: direction*.86*gaze, eyeBallY: .38*gaze,
    angleX: direction*16*turn, angleY: 6*turn, angleZ: -direction*3*turn,
    bodyAngleX: direction*5*turn, browLY: .19*gaze, browRY: .19*gaze,
    ['arm'+side]: .51*reach, ['elbow'+side]: .78*reach,
    ['wrist'+side]: -.29*reach, ['point'+side]: reach,
  };
}

function poseAt(id, t, speech) {
  const beat = Math.sin(3.45 * t);
  const follow = Math.sin(3.45 * t - 0.65);
  switch (id) {
    case 'pointLeft': return pointAt(-1,t);
    case 'pointRight': return pointAt(1,t);
    case 'wave': {
      const s=t%3.25;
      const hello=ease(s/.52)*(1-ease((s-2.04)/.95));
      const swing=6.65*s+.28*Math.sin(3*s);
      return {
        armL: .34+hello*(.09+.125*Math.sin(swing)),
        elbowL: .86+hello*(.07+.065*Math.sin(swing-.5)),
        wristL: -.16+hello*(.16+.66*Math.sin(swing-1.0)),
        wave: 1,
        angleZ: -4 + beat * 1.5,
        angleY: 3 + follow * 1.5,
        bodyAngleZ: -2.5 + 0.8 * follow,
        browLY: 0.22,
        browRY: 0.17,
      };
    }
    case 'explain': {
      // During a pause keep the wrists soft and lower both elbows.
      const accent = speech == null ? .86 + .14*Math.sin(t*2.4) : clamp(speech);
      // One arm carries a phrase while the other relaxes. Leave a short
      // silence between phrases instead of reversing both elbows together.
      const phrase = t%6.4;
      const emphasis = s=>ease(s/.69)*(1-ease((s-2.15)/.87))*(.9+.1*Math.sin(4.1*s));
      const a = emphasis(phrase)*accent;
      const b = emphasis(phrase-3.18)*accent;
      const lead = a-b;
      return {
        armL: .015 + .22*a, armR: .015 + .22*b,
        elbowL: .045 + .72*a+.045*b, elbowR: .045 + .72*b+.045*a,
        wristL: a*(.12+.16*beat), wristR: b*(.12+.16*follow),
        angleY: accent*(-2 + 3*beat), angleZ: accent*2.8*lead,
        bodyAngleX: accent*3.1*lead, browRY: .15*accent, browLY: .18*accent,
      };
    }
    case 'present':
      return {
        armR: 0.22 + 0.06 * beat,
        elbowR: 0.59 + 0.08 * follow,
        wristR: -0.18 + 0.16 * follow,
        present: 1,
        angleX: -10 + 2.5 * follow,
        angleZ: 4 + beat,
        bodyAngleX: -4,
        browRY: 0.27,
      };
    // Companion gestures share pose interpolation and the fixed-step hair solver.
    case 'petType': {
      const tap=Math.sin(t*12);
      return {angleY:-9+beat*2,angleX:follow*4,elbowL:.47+.09*tap,elbowR:.46-.09*tap,
        wristL:.3*tap,wristR:-.3*tap,bodyAngleY:-4};
    }
    case 'petWrite':
      return {angleY:-12+follow*2,angleZ:4,bodyAngleX:-4,armR:.13+.06*beat,
        elbowR:.53+.08*follow,wristR:.32*Math.sin(t*10),elbowL:.24};
    case 'petDraw':
      return {angleX:-8+beat*6,angleY:-4+follow*4,armR:.26+.12*beat,elbowR:.55+.19*follow,
        wristR:.38*Math.cos(t*6.9),bodyAngleZ:3*follow};
    case 'petMusic':
      return {angleZ:6*beat,angleY:4*Math.cos(t*6.9),bodyAngleZ:4*follow,elbowL:.21+.13*beat};
    case 'petDance':
      return {angleZ:7*follow,bodyAngleZ:-6*beat,bodyPosY:.32*beat*beat,armL:.32+.23*beat,
        armR:.32-.23*beat,elbowL:.41-.34*follow,elbowR:.41+.34*follow,wristR:.3*beat,wristL:-.3*beat};
    case 'petStretch':
      return {angleY:9,armL:.52,armR:.52,elbowL:.62,elbowR:.62,bodyPosY:.16,angleZ:4*beat};
    case 'petNap':
      return {angleY:-9+Math.sin(t*1.6),angleZ:10,bodyAngleZ:3,bodyAngleY:-5};
    case 'shake':
      return { angleX: 16 * Math.sin(t * 5.4), angleZ: 2.5 * Math.cos(t * 5.4), bodyAngleX: 2.6 * beat };
    default:
      if (!Object.hasOwn(motions, id)) return {};
      const phase = (t / motions[id]) % 1;
      const params = evaluateMotion(id, phase);
      if (id === 'bounce') params.bodyPosY = 0.74 * Math.sin(phase * Math.PI) ** 2;
      return params;
  }
}

function blinkAt(t) {
  // Unequal gaps, an occasional double blink and a slower reopening.
  const phase = t % 14.9;
  for (const start of [2.45, 6.82, 7.14, 11.15]) {
    const dt = phase - start;
    if (dt >= 0 && dt < 0.21) return ease(dt / 0.065) * (1 - ease((dt - 0.083) / 0.127));
  }
  return 0;
}

function addPose(params, pose, weight) {
  for (const [key, val] of Object.entries(pose)) {
    const baseline = DEFAULT_RIG_PARAMS[key] ?? 0;
    params[key] = (params[key] ?? baseline) + weight * (val - baseline);
  }
}

export function paramsAt(t, input) {
  const p = { ...DEFAULT_RIG_PARAMS, elbowL: 0, elbowR: 0, wristL: 0, wristR: 0, wave: 0, present: 0 };
  const strength = clamp(input.intensity ?? 1);
  const expressionMix = ease(input.expressionMix ?? input.transition ?? 1);
  const poseMix = ease(input.poseMix ?? input.transition ?? 1);
  const expressionStrength = clamp(input.expressionIntensity ?? strength);
  const poseStrength = clamp(input.poseIntensity ?? strength);
  const from = expressions[input.previousExpression] ?? expressions.neutral;
  const target = expressions[input.expression] ?? expressions.neutral;
  addPose(p, from, (1 - expressionMix) * expressionStrength);
  addPose(p, target, expressionMix * expressionStrength);
  const localTime = Math.max(0, input.poseTime ?? t);
  const previousTime = Math.max(0, input.previousPoseTime ?? t);
  addPose(p, poseAt(input.previousPose, previousTime, input.speech), (1 - poseMix) * poseStrength);
  addPose(p, poseAt(input.pose, localTime, input.speech), poseMix * poseStrength);

  if (input.sway !== false) {
    p.angleX += 2.45 * Math.sin(1.06 * t) + 0.85 * Math.sin(2.1 * t);
    p.angleY += 1.75 * Math.sin(1.48 * t - 0.7);
    p.angleZ += 1.75 * Math.sin(0.92 * t - 0.5);
    p.bodyAngleX += 1.7 * Math.sin(1.06 * t - 0.45);
    p.bodyAngleZ += 1.8 * Math.sin(0.92 * t - 0.88);
    p.armL += 0.045 * Math.sin(1.4 * t - 0.7);
    p.armR += 0.05 * Math.sin(1.13 * t - 1.02);
    const emphasis = 0.08 * Math.sin(t * 2.48) * expressionStrength;
    p.browLY += emphasis;
    p.browRY += emphasis * 0.72;
  }
  p.breath = input.breathing === false ? 0 : 0.45 + 0.34 * Math.sin(t * 1.56) + 0.055 * Math.sin(t * 3.12);
  const blink = input.blink ?? (input.autoBlink === false ? 0 : blinkAt(t * (input.blinkRate ?? 1)));
  for (const side of ['L', 'R']) {
    p['elbowTrim' + side] = clamp(input['elbow' + side] ?? 0, -1, 1);
    for (const joint of ['arm', 'elbow', 'wrist']) {
      const key = joint + side;
      const tracked = input.handTracking?.[side];
      const offset = p[key] + (input[key] ?? 0);
      p[key] = clamp(tracked ? offset*(1-(tracked.weight ?? 1)) + (tracked[joint] ?? 0) : offset, -1, 1);
      if (tracked && joint==='elbow') p['elbowTrim'+side]=p[key];
    }
    const eye = 'eye' + side + 'Open';
    p[eye] = clamp((input[eye] ?? p[eye]) * (1 - clamp(input['blink' + side] ?? blink)), 0, 1.25);
  }
  for (const axis of ['X', 'Y', 'Z']) {
    const key = 'angle' + axis;
    p[key] = clamp(p[key] + (input[key] ?? 0), -30, 30);
  }
  p.eyeBallX = clamp(input.gazeX ?? p.eyeBallX, -1, 1);
  p.eyeBallY = clamp(input.gazeY == null ? p.eyeBallY : -input.gazeY, -1, 1);
  if (input.face) {
    for (const key of ['eyeLSmile', 'eyeRSmile', 'browLY', 'browRY', 'browLAngle', 'browRAngle',
      'browLForm', 'browRForm', 'mouthFunnel', 'mouthPucker', 'mouthX', 'cheekPuff', 'cheekBlush',
      'bodyAngleX', 'bodyAngleY', 'bodyAngleZ', 'bodyPosY']) {
      if (Number.isFinite(input.face[key])) p[key] = input.face[key];
    }
  }
  // A missing capture channel must not propagate NaN into the head mesh.
  const mouth = Number.isFinite(input.mouth) ? input.mouth : undefined;
  const vowel = vowels[input.vowel];
  if (vowel) {
    const amount = clamp((mouth ?? vowel.mouthOpenY) * 3.5);
    for (const [key, value] of Object.entries(vowel)) p[key] = blend(p[key], value, amount);
  }
  p.mouthOpenY = clamp(mouth ?? p.mouthOpenY);
  p.mouthForm = clamp(Number.isFinite(input.mouthForm) ? input.mouthForm : p.mouthForm, -1, 1);
  p.wind = input.physics === false ? 0 : clamp(input.wind ?? p.wind, 0, 2);
  for (const [key, value] of Object.entries(input.overrides ?? {})) {
    if (Object.hasOwn(p, key) && Number.isFinite(value)) p[key] = value;
  }
  for (const side of ['L', 'R']) {
    if (input.overrides?.['elbow' + side] != null) p['elbowTrim' + side] = p['elbow' + side];
  }
  return p;
}

// Resolve the same short, fixed-step pendulum history at every seek position. This
// makes thumbnail capture, single-frame stepping and realtime playback agree.
function physicsAt(engine, t, input, params, travel) {
  engine.reset();
  const dt = 1 / 30;
  if (input.physics === false) return engine.step(params, dt, false);
  const history = 24;
  engine.windPhase = (t - history * dt) * (1.85 + params.wind * 1.4);
  for (let i = history; i > 0; i--) {
    const sampleTime = Math.max(0, t - i * dt);
    const controls = {
      ...input,
      poseTime: (input.poseTime ?? t) - i * dt,
      previousPoseTime: (input.previousPoseTime ?? t) - i * dt,
    };
    engine.step(paramsAt(sampleTime, controls), dt, i !== history, travel);
  }
  return engine.step(params, dt, true, travel);
}

const order = {
  back_hair: 10,
  twin_tail: 14,
  arm: 18,
  body: 20,
  neck_shadow: 22,
  ear: 28,
  head_base: 35,
  nose: 38,
  eye_sclera: 42,
  eye_iris: 44,
  eye_highlight_sub: 46,
  eye_highlight_main: 48,
  eye_lashes_lower: 50,
  eye_lashes_upper: 52,
  eye_crease: 54,
  eye_closed: 56,
  mouth_cavity: 60,
  mouth_tongue: 61,
  mouth_teeth: 62,
  mouth_lip_open: 63,
  mouth_pout: 64,
  mouth_closed: 65,
  brow: 68,
  hair_side: 72,
  front_hair: 76,
  ahoge: 78,
  accessory: 80,
};

function normalizePart({ url, media_id, ...layer }, index) {
  const role = layer.role || layer.id || 'custom';
  const id = layer.id || layer.role || 'part-' + index;
  const imageUrl = url ?? layer.imageUrl;
  if (!imageUrl) throw new Error('图层缺少图片地址 · ' + id);
  const bounds = layer.bounds ?? { x: 0, y: 0, w: 0, h: 0 };
  const family = role.replace(/_[lr](?=_|$)/, '');
  let clipBy;
  if (/^eye_[lr]_(iris|highlight)/.test(role)) clipBy = role.slice(0, 6) + 'sclera';
  if (role === 'mouth_teeth' || role === 'mouth_tongue') clipBy = 'mouth_cavity';
  if (role === 'neck_shadow') clipBy = 'body';
  const arm = role.startsWith('arm_');
  return {
    zIndex: arm ? order.arm : (order[family] ?? 80),
    visible: true,
    opacity: 1,
    meshCols: arm ? 12 : 10,
    meshRows: arm ? 28 : 10,
    depth: 0,
    followHead: 0,
    physicsWeight: 0,
    fullCanvas: !bounds.w || !bounds.h,
    clipBy,
    ...layer,
    id,
    role,
    imageUrl,
    bounds,
  };
}

function locateParts(model) {
  const { width, height, parts } = model;
  const byRole = new Map(parts.map((part) => [part.role, part]));
  function at(part, u, v) {
    const { x, y, w, h } = part.bounds;
    return { x: (x + u * w) / width, y: (y + v * h) / height };
  }
  const head = byRole.get('head_base');
  const headCenter = head ? at(head, 0.5, 0.5) : { x: 0.5, y: 0.26 };
  const rx = head ? head.bounds.w / (2 * width) : 0.16;
  const ry = head ? head.bounds.h / (2 * height) : 0.135;
  const headPivot = head ? at(head, 0.5, 0.89) : { x: 0.5, y: 0.37 };
  function landmark(role, dx, dy, fallbackWidth, fallbackHeight) {
    const part = byRole.get(role);
    const center = part ? at(part, 0.5, 0.5) : { x: headCenter.x + dx * rx, y: headCenter.y + dy * ry };
    if (fallbackWidth) center.w = part ? part.bounds.w / width : fallbackWidth * rx;
    if (fallbackHeight) center.h = part ? part.bounds.h / height : fallbackHeight * ry;
    return center;
  }
  model.landmarks = {
    headCenter,
    headPivot,
    faceRadius: { rx, ry },
    neckPivot: { x: headPivot.x, y: headPivot.y + ry * 0.39 },
    cheekL: { x: headCenter.x + rx * 0.6, y: headCenter.y + ry * 0.49 },
    cheekR: { x: headCenter.x - rx * 0.6, y: headCenter.y + ry * 0.49 },
    eyeL: landmark('eye_l_sclera', 0.48, 0.23, 0.51, 0.29),
    eyeR: landmark('eye_r_sclera', -0.48, 0.23, 0.51, 0.29),
    nose: landmark('nose', 0, 0.47),
    mouth: landmark('mouth_closed', 0, 0.7, 0.41, 0.13),
    browL: landmark('brow_l', 0.5, -0.08, 0.6),
    browR: landmark('brow_r', -0.5, -0.08, 0.6),
    earL: landmark('ear_l', 0.9, 0.36),
    earR: landmark('ear_r', -0.9, 0.36),
    hairRootL: { x: headCenter.x + 1.1 * rx, y: headCenter.y - 0.75 * ry },
    hairRootR: { x: headCenter.x - 1.1 * rx, y: headCenter.y - 0.75 * ry },
    bangsRoot: { x: headCenter.x, y: headCenter.y - ry },
    bustCenter: { x: headCenter.x, y: headPivot.y + ry * 1.45, w: rx * 2.6, h: ry * 1.7 },
    ...model.landmarks,
  };
  for (const part of parts) {
    if (part.pivot) continue;
    const arm = /^arm_([lr])/.exec(part.role);
    if (arm) {
      const base = byRole.get(arm[0]) ?? part;
      part.pivot = base.pivot ?? at(base, arm[1] === 'l' ? 0.24 : 0.76, 0.092);
    } else {
      part.pivot = at(part, 0.5, part.role.includes('hair') || part.role.startsWith('twin_tail') ? 0.1 : 0.5);
    }
  }
}

// Reserve a fixed amount of room for each gesture, independent of its phase.
// This keeps a waving hand inside portrait overlays without pumping the camera.
function gestureFit(model, canvas, input) {
  if (input.soloPartId) return 1;
  // Some rigs already include the full reach of their painted limbs in the artboard.
  if (model.landmarks?.gestureSafeFrame === true) return 1;
  const parts = model.parts;
  if (!parts.some((part) => part.role === 'arm_l' || part.role === 'arm_r')) return 1;
  const room = (id) => {
    if (id === 'wave' && !parts.some((part) => part.role === 'arm_l_wave' && part.visible)) return 0.22;
    if (id === 'present' && !parts.some((part) => part.role === 'arm_r_present' && part.visible)) return 0.36;
    if (id === 'explain' || id === 'pointLeft' || id === 'pointRight') return 0.36;
    return 0;
  };
  // Autonomous gestures must not zoom the whole desktop character in and out.
  const horizontalRoom = Math.max(1, (canvas.width * model.height) / (canvas.height * model.width));
  if (input.fixedGestureFrame) return Math.min(1, horizontalRoom / (1 + room('explain')));
  const mix = ease(input.poseMix ?? input.transition ?? 1);
  const gesture = blend(room(input.previousPose), room(input.pose), mix);
  const lift = Math.max(0, input.overrides?.armL ?? input.armL ?? 0, input.overrides?.armR ?? input.armR ?? 0);
  const flex = Math.max(0, input.overrides?.elbowL ?? input.elbowL ?? 0, input.overrides?.elbowR ?? input.elbowR ?? 0);
  const needed = Math.max(
    gesture * clamp(input.poseIntensity ?? input.intensity ?? 1),
    0.32 * lift,
    0.24 * flex,
  );
  return Math.min(1, horizontalRoom / (1 + needed));
}

async function loadImage(part) {
  const image = new Image();
  image.crossOrigin = 'anonymous';
  image.src = part.imageUrl;
  try {
    await image.decode();
    return image;
  } catch {
    throw new Error('图层图片无法读取 · ' + part.id);
  }
}

export class Live2DStage {
  constructor(canvas) {
    this.canvas = canvas;
    this.renderer = new Live2DWebGL2Renderer(canvas);
    this.backend = this.renderer.gl ? 'webgl2' : 'canvas2d';
    this.physics = new Live2DPhysicsEngine();
    this.generation = 0;
    this.model = null;
  }

  async load(rig) {
    const generation = ++this.generation;
    const layers = Array.isArray(rig) ? rig : (rig.layers ?? rig.parts ?? []);
    const input = layers.length ? layers : [{ id: 'source', url: rig.source_url ?? rig.sourceImageUrl }];
    const parts = input.map(normalizePart);
    if (new Set(parts.map((part) => part.id)).size !== parts.length) throw new Error('角色图层编号重复');
    let images;
    try {
      // A registered portrait can have many meshes in one texture atlas.
      // Decode the original once and share it across all of its UV regions.
      const textures = new Map();
      images = await Promise.all(parts.map(part=>{
        if (!textures.has(part.imageUrl)) textures.set(part.imageUrl,loadImage(part));
        return textures.get(part.imageUrl);
      }));
    } catch (error) {
      if (generation !== this.generation) return false;
      throw error;
    }
    if (generation !== this.generation || !this.renderer) return false;
    const model = {
      width: rig.width || images[0].naturalWidth,
      height: rig.height || images[0].naturalHeight,
      landmarks: rig.landmarks,
      parts,
    };
    this.renderer.syncModel(model, images);
    locateParts(model);
    this.model = model;
    this.lastLiveTime = null;
    return true;
  }

  render(seconds, input = {}, model = this.model) {
    if (!this.model || !this.renderer) return;
    const t = Number.isFinite(seconds) ? Math.max(0, seconds) : 0;
    const params = paramsAt(t, input);
    const strandRig = model.landmarks?.strandDynamics;
    const travel = strandRig ? (input.stride?.facing || 0) * (input.stride?.speed || 0) : undefined;
    const live = strandRig && input.liveHair && input.physics !== false;
    const elapsed = t - this.lastLiveTime;
    let phys;
    if (live && this.lastLiveTime != null && elapsed === 0) {
      phys = this.lastLiveSample;
    } else if (live && this.lastLiveTime != null && elapsed > 0 && elapsed < .2) {
      const steps = Math.ceil(elapsed / .036);
      for (let i = 0; i < steps; i++) phys = this.physics.step(params, elapsed / steps, true, travel);
    } else {
      phys = physicsAt(this.physics, t, input, params, travel);
    }
    this.lastLiveTime = live ? t : null;
    this.lastLiveSample = phys;
    const camera = {
      zoom: clamp(input.zoom ?? 1, 0.2, 5) * gestureFit(model, this.canvas, input),
      panX: input.panX ?? 0,
      panY: input.panY ?? 0,
    };
    this.camera = camera;
    this.renderer.render(model, params, phys, camera, { bangsShadow: true, ...input, time: t });
    return {params, phys};
  }

  destroy() {
    this.generation++;
    this.renderer?.dispose();
    this.renderer = null;
    this.model = null;
  }
}
