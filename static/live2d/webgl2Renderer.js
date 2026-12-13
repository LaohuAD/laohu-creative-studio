// Adapted from Return7-T/nano-live2d-studio (ca35275), MIT. See LICENSE.
import {composeHands,presenterPalms} from './pet-performance.js';
import {registeredSurface} from './registered-portrait.js';

const VERT_SRC = `#version 300 es
precision highp float;
layout(location = 0) in vec2 a_pos;
layout(location = 1) in vec2 a_uv;

uniform vec2 u_canvasSize;
uniform vec2 u_viewportSize;
uniform float u_zoom;
uniform vec2 u_pan;
uniform vec2 u_offsetPx;

out vec2 v_uv;

void main() {
  v_uv = a_uv;
  float modelAspect = u_canvasSize.x / max(1.0, u_canvasSize.y);
  float viewAspect = u_viewportSize.x / max(1.0, u_viewportSize.y);

  float scaleX = 0.94;
  float scaleY = 0.94;
  if (viewAspect > modelAspect) {
    scaleX *= modelAspect / viewAspect;
  } else {
    scaleY *= viewAspect / modelAspect;
  }

  vec2 norm = ((a_pos + u_offsetPx) / u_canvasSize) * 2.0 - 1.0;
  norm.y = -norm.y;

  vec2 fitted = vec2(norm.x * scaleX, norm.y * scaleY) * u_zoom + u_pan;
  gl_Position = vec4(fitted, 0.0, 1.0);
}
`;

const FRAG_SRC = `#version 300 es
precision highp float;
in vec2 v_uv;

uniform sampler2D u_tex;
uniform bool u_premultiplied;
uniform float u_opacity;
uniform float u_alphaCutoff;
uniform float u_cheekBlush;
uniform vec2 u_cheekL;
uniform vec2 u_cheekR;
uniform float u_sparkleBoost;
uniform vec4 u_wireColor;
uniform int u_mode; // 0 = normal, 1 = wireframe, 2 = stencil mask, 3 = dynamic bangs cast shadow

out vec4 outColor;

void main() {
  if (u_mode == 1) {
    outColor = u_wireColor;
    return;
  }

  vec4 c = texture(u_tex, v_uv);

  if (u_mode == 2) {
    if (c.a < u_alphaCutoff) discard;
    outColor = vec4(1.0);
    return;
  }

  if (c.a <= 0.003) discard;
  // Filter cutouts with premultiplied alpha to avoid dark seams around
  // lashes and lips. Lighting below expects straight RGB.
  if (u_premultiplied) c.rgb /= c.a;

  // Dynamic anime bangs cast shadow onto face_base (soft warm-lavender tint)
  if (u_mode == 3) {
    float sa = c.a * u_opacity;
    vec3 shadowCol = vec3(0.32, 0.22, 0.36);
    outColor = vec4(shadowCol * sa, sa);
    return;
  }

  // Glossy eye jelly & specular highlight boost
  if (u_sparkleBoost > 0.001) {
    c.rgb = min(vec3(1.0), c.rgb * (1.0 + u_sparkleBoost * 0.28));
  }

  // Dynamic rosy cheek blush directly on face_base UVs (zero extra draw calls / zero GC)
  if (u_cheekBlush > 0.001) {
    float dL = length((v_uv - u_cheekL) * vec2(1.0, 1.55));
    float dR = length((v_uv - u_cheekR) * vec2(1.0, 1.55));
    float blush = (smoothstep(0.24, 0.02, dL) + smoothstep(0.24, 0.02, dR)) * u_cheekBlush * 0.42;
    c.rgb = mix(c.rgb, vec3(1.0, 0.42, 0.52), clamp(blush, 0.0, 0.50));
  }

  float finalA = c.a * u_opacity;
  outColor = vec4(c.rgb * finalA, finalA);
}
`;

// Limit combined skull + torso roll. Pivot the lean closer to the shoulders
// so looking sideways doesn't push the head out of a close shot.
function jointAngles(lm,p) {
  const portrait = lm.registeredPortrait === true;
  const roll = portrait ? 14 * Math.tanh(p.angleZ / 16) : p.angleZ;
  const lean = portrait ? 7 * Math.tanh((p.bodyAngleZ + roll*.23) / 9) : p.bodyAngleZ;
  return {portrait,azRad:roll*Math.PI/180,bodyZRad:lean*Math.PI/180};
}

function compileShader(gl, type, src) {
  const sh = gl.createShader(type);
  if (!sh) throw new Error('Unable to create WebGL2 shader');
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
    const info = gl.getShaderInfoLog(sh);
    gl.deleteShader(sh);
    throw new Error(`WebGL2 shader compile error: ${info}`);
  }
  return sh;
}

function cubicBasis(t) {
  const mt = 1 - t;
  const mt2 = mt * mt;
  const t2 = t * t;
  return [mt2 * mt, 3 * mt2 * t, 3 * mt * t2, t2 * t];
}

function evalBezier1D(t, p0, p1, p2, p3) {
  const [b0, b1, b2, b3] = cubicBasis(t);
  return b0 * p0 + b1 * p1 + b2 * p2 + b3 * p3;
}

function evalBezier4x4(u, v, dx, dy) {
  const bu = cubicBasis(u);
  const bv = cubicBasis(v);
  let ox = 0;
  let oy = 0;
  for (let r = 0; r < 4; r++) {
    const wv = bv[r];
    const rowIdx = r * 4;
    for (let c = 0; c < 4; c++) {
      const w = wv * bu[c];
      ox += w * dx[rowIdx + c];
      oy += w * dy[rowIdx + c];
    }
  }
  return [ox, oy];
}

function rotate2D(x, y, px, py, rad) {
  const c = Math.cos(rad);
  const s = Math.sin(rad);
  const dx = x - px;
  const dy = y - py;
  return [px + dx * c - dy * s, py + dx * s + dy * c];
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function smooth5(t) {
  const c = clamp(t, 0, 1);
  return c * c * c * (c * (c * 6 - 15) + 10);
}

/**
 * Prepare texture source, compute tight alpha bounds if fullCanvas, and build a compact
 * cell-occupancy alpha mask so ArtMesh triangles strictly hug painted pixels (Live2D ArtMesh pruning).
 */
function prepareTextureSource(img, part, canvasW, canvasH, cols, rows, region) {
  const w = region ? Math.ceil(region.w) : img.naturalWidth || img.width || canvasW;
  const h = region ? Math.ceil(region.h) : img.naturalHeight || img.height || canvasH;
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  const ctx = c.getContext('2d', { willReadFrequently: true });
  if (!ctx) {
    const fallbackBounds =
      !part.fullCanvas && part.bounds.w > 0 && part.bounds.h > 0
        ? part.bounds
        : { x: 0, y: 0, w: canvasW, h: canvasH };
    return { source: img, bounds: fallbackBounds, cellActive: null };
  }
  // A hand cutout may include hair behind the fingers. Apply its mesh
  // boundary before computing triangle occupancy, for both renderers.
  const clipped = part.outline?.length >= 3;
  if (clipped) {
    ctx.beginPath();
    for (const [u, v] of part.outline) ctx.lineTo(u * w, v * h);
    ctx.closePath();
    ctx.clip();
  }
  if(region) ctx.drawImage(img,region.x,region.y,region.w,region.h,0,0,w,h);
  else ctx.drawImage(img, 0, 0, w, h);
  let d;
  try {
    d = ctx.getImageData(0, 0, w, h).data;
  } catch {
    const fallbackBounds =
      !part.fullCanvas && part.bounds.w > 0 && part.bounds.h > 0
        ? part.bounds
        : { x: 0, y: 0, w: canvasW, h: canvasH };
    return { source: img, bounds: fallbackBounds, cellActive: null };
  }

  let source = clipped || region ? c : img;
  let bounds = part.bounds;
  let cropX0 = 0;
  let cropY0 = 0;
  let cropW = w;
  let cropH = h;

  if (part.fullCanvas || !(part.bounds.w > 0 && part.bounds.h > 0)) {
    let minX = w;
    let minY = h;
    let maxX = -1;
    let maxY = -1;
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        if (d[(y * w + x) * 4 + 3] >= 16) {
          if (x < minX) minX = x;
          if (x > maxX) maxX = x;
          if (y < minY) minY = y;
          if (y > maxY) maxY = y;
        }
      }
    }
    if (maxX >= minX && maxY >= minY) {
      const pad = 4;
      cropX0 = Math.max(0, minX - pad);
      cropY0 = Math.max(0, minY - pad);
      const x1 = Math.min(w - 1, maxX + pad);
      const y1 = Math.min(h - 1, maxY + pad);
      cropW = x1 - cropX0 + 1;
      cropH = y1 - cropY0 + 1;

      const crop = document.createElement('canvas');
      crop.width = cropW;
      crop.height = cropH;
      const cctx = crop.getContext('2d');
      cctx.drawImage(c, cropX0, cropY0, cropW, cropH, 0, 0, cropW, cropH);

      const sx = canvasW / Math.max(1, w);
      const sy = canvasH / Math.max(1, h);
      source = crop;
      bounds = {
        x: cropX0 * sx,
        y: cropY0 * sy,
        w: cropW * sx,
        h: cropH * sy,
      };
    } else {
      bounds = { x: 0, y: 0, w: canvasW, h: canvasH };
    }
  }

  // Compute alpha-aware ArtMesh occupancy per grid cell (with safe 1-cell border dilation)
  const rawActive = new Uint8Array(cols * rows);
  const stepX = Math.max(1, Math.floor(cropW / (cols * 4)));
  const stepY = Math.max(1, Math.floor(cropH / (rows * 4)));
  let activeCount = 0;
  for (let r = 0; r < rows; r++) {
    const py0 = cropY0 + Math.floor((r / rows) * cropH);
    const py1 = Math.min(h - 1, cropY0 + Math.ceil(((r + 1) / rows) * cropH));
    for (let col = 0; col < cols; col++) {
      const px0 = cropX0 + Math.floor((col / cols) * cropW);
      const px1 = Math.min(w - 1, cropX0 + Math.ceil(((col + 1) / cols) * cropW));
      let hasPixel = false;
      for (let py = py0; py <= py1 && !hasPixel; py += stepY) {
        const rowOff = py * w;
        for (let px = px0; px <= px1; px += stepX) {
          if (d[(rowOff + px) * 4 + 3] >= 6) {
            hasPixel = true;
            break;
          }
        }
      }
      if (hasPixel) {
        rawActive[r * cols + col] = 1;
        activeCount++;
      }
    }
  }

  if (activeCount === 0) {
    return { source, bounds, cellActive: null };
  }

  // Dilate by 1 cell in 4-neighborhood so anti-aliased silhouettes and soft shadows never clip
  const cellActive = new Uint8Array(cols * rows);
  for (let r = 0; r < rows; r++) {
    for (let col = 0; col < cols; col++) {
      if (
        rawActive[r * cols + col] ||
        (col > 0 && rawActive[r * cols + col - 1]) ||
        (col + 1 < cols && rawActive[r * cols + col + 1]) ||
        (r > 0 && rawActive[(r - 1) * cols + col]) ||
        (r + 1 < rows && rawActive[(r + 1) * cols + col])
      ) {
        cellActive[r * cols + col] = 1;
      }
    }
  }

  return { source, bounds, cellActive };
}

function strandWeights(uvs, outline) {
  // Adjacent pieces share a few rows of identical mesh deformation. Their
  // painted edge stays sealed while the length of each curl can flex freely.
  const edges = outline.map((a, i) => [a, outline[(i + 1) % outline.length]])
    .filter(([[x,y],[xx,yy]]) => !(x === xx && (x === 0 || x === 1) || y === yy && (y === 0 || y === 1)));
  const weights = new Float32Array(uvs.length / 2);
  for (let i = 0; i < weights.length; i++) {
    const u = uvs[2*i], v = uvs[2*i+1];
    let distance = 1;
    for (const [[x,y],[xx,yy]] of edges) {
      const dx = xx-x, dy = yy-y;
      const t = clamp(((u-x)*dx + (v-y)*dy) / (dx*dx + dy*dy || 1), 0, 1);
      distance = Math.min(distance, Math.hypot(u-x-t*dx, v-y-t*dy));
    }
    weights[i] = smooth5((distance-.035)/.085);
  }
  return weights;
}

// The lid and the white share an aperture throughout a blink and a head turn.
function eyelidTexture(role) {
  const kind = role.slice(6);
  if (!['sclera','lashes_upper','lashes_lower','closed'].includes(kind)) return;
  const surface = document.createElement('canvas');
  surface.width = 300;
  surface.height = 180;
  const c = surface.getContext('2d');
  c.scale(3,3);
  if (role.startsWith('eye_r')) { c.translate(100,0); c.scale(-1,1); }
  const paint = (d, color) => {
    c.fillStyle = color;
    c.fill(new Path2D(d));
  };
  if (kind === 'sclera') {
    const white = c.createLinearGradient(0,15,0,48);
    white.addColorStop(0,'#9e90af');
    white.addColorStop(.55,'#faf7ff');
    white.addColorStop(1,'#fffaf7');
    paint('M13 37 C22 13 64 9 84 25 C80 46 43 53 13 37',white);
  } else if (kind === 'lashes_upper') {
    paint('M12 35 C19 13 56 0 81 18 Q56 7 29 21 Z','#b77c7259');
    paint('M17 24 Q33 5 64 8 Q34 9 17 26','#9e5e5c');
    paint('M12 38 C20 14 58 4 82 18 L91 16 L85 21 L97 20 Q85 25 82 34 L80 27 C67 14 30 14 12 38','#2a1726');
    paint('M65 16 L73 10 L71 17 M72 17 L82 12 L78 19 M78 19 L90 14 L82 22','#2a1726');
    paint('M19 28 Q34 14 55 15 Q39 14 19 26','#a66358');
  } else if (kind === 'lashes_lower') {
    paint('M20 40 C46 52 79 43 84 24 C83 44 48 53 20 40','#86525a');
    paint('M74 37 L81 39 L76 35 M68 40 L72 43 L70 39','#5c3640');
  } else {
    paint('M12 34 Q42 14 82 28 L92 26 L85 31 L95 32 C75 38 54 16 12 34','#361f30');
  }
  return surface;
}

export class Live2DWebGL2Renderer {
  canvas;
  gl;
  program;

  uCanvasSize;
  uViewportSize;
  uZoom;
  uPan;
  uOffsetPx;
  uTex;
  uOpacity;
  uAlphaCutoff;
  uCheekBlush;
  uCheekL;
  uCheekR;
  uSparkleBoost;
  uWireColor;
  uMode;

  deformerPosBuffer = null;
  deformerUvBuffer = null;
  deformerVerts = new Float32Array(2048);
  deformerUvs = new Float32Array(2048);
  explodeMix = 0;
  activeDynamicZIds = [];

  partCache = new Map();
  cachedPartsRef = null;
  cachedSortedParts = [];
  loadedById = new Map();
  loadedByRole = new Map();
  activeOrdered = [];
  stateMap = new Map();
  warpDx = new Float32Array(16);
  warpDy = new Float32Array(16);
  headWarpDx = new Float32Array(16);
  headWarpDy = new Float32Array(16);
  headBoundsRef = null;

  constructor(canvas) {
    this.canvas = canvas;
    const gl = canvas.getContext('webgl2', {
      alpha: true,
      antialias: true,
      premultipliedAlpha: true,
      stencil: true,
      preserveDrawingBuffer: true,
      powerPreference: 'high-performance',
    });
    if (!gl) {
      this.ctx = canvas.getContext('2d');
      if (!this.ctx) throw new Error('浏览器无法初始化角色预览画布');
      return;
    }
    this.gl = gl;

    const vs = compileShader(gl, gl.VERTEX_SHADER, VERT_SRC);
    const fs = compileShader(gl, gl.FRAGMENT_SHADER, FRAG_SRC);
    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      throw new Error(`WebGL2 program link error: ${gl.getProgramInfoLog(prog)}`);
    }
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    this.program = prog;
    gl.useProgram(prog);

    this.uCanvasSize = gl.getUniformLocation(prog, 'u_canvasSize');
    this.uViewportSize = gl.getUniformLocation(prog, 'u_viewportSize');
    this.uZoom = gl.getUniformLocation(prog, 'u_zoom');
    this.uPan = gl.getUniformLocation(prog, 'u_pan');
    this.uOffsetPx = gl.getUniformLocation(prog, 'u_offsetPx');
    this.uTex = gl.getUniformLocation(prog, 'u_tex');
    this.uPremultiplied = gl.getUniformLocation(prog, 'u_premultiplied');
    this.uOpacity = gl.getUniformLocation(prog, 'u_opacity');
    this.uAlphaCutoff = gl.getUniformLocation(prog, 'u_alphaCutoff');
    this.uCheekBlush = gl.getUniformLocation(prog, 'u_cheekBlush');
    this.uCheekL = gl.getUniformLocation(prog, 'u_cheekL');
    this.uCheekR = gl.getUniformLocation(prog, 'u_cheekR');
    this.uSparkleBoost = gl.getUniformLocation(prog, 'u_sparkleBoost');
    this.uWireColor = gl.getUniformLocation(prog, 'u_wireColor');
    this.uMode = gl.getUniformLocation(prog, 'u_mode');

    this.deformerPosBuffer = gl.createBuffer();
    this.deformerUvBuffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, this.deformerUvBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, this.deformerUvs, gl.STATIC_DRAW);
  }

  syncModel(model, images) {
    // Commit the entire rig atomically. A decoding or upload failure leaves the previous model usable.
    const next = new Map();
    try {
      for (const [index, part] of model.parts.entries()) {
        const lid = model.landmarks?.naturalEyes && !model.landmarks.sculpt && part.role.startsWith('eye_') ? eyelidTexture(part.role) : null;
        const gpu = this.createPartGPU(part.id, part, lid ?? images[index], model.width, model.height, model.landmarks?.presenterHands,model.landmarks);
        gpu.segmented = (!!model.landmarks?.strandDynamics && /^(back_hair|inner_hair|front_hair|ahoge|ear_[lr])/.test(part.role))
          || (!!model.landmarks?.costume && ['body','skirt','stockings','whale_tail'].includes(part.role));
        if (part.outline && /^(back_hair|front_hair)_/.test(part.role)) {
          gpu.strandWeights = strandWeights(gpu.uvs, part.outline);
        }
        part.bounds = { ...gpu.bounds };
        next.set(part.id, gpu);
      }
    } catch (error) {
      for (const gpu of next.values()) this.disposePart(gpu);
      throw error;
    }
    for (const gpu of this.partCache.values()) this.disposePart(gpu);
    this.partCache = next;
    if (this.contacts) this.disposePart(this.contacts);
    this.contacts = this.contactCanvas = null;
  }

  createPartGPU(key, part, img, canvasW, canvasH, presenterHands = false, landmarks) {
    const gl = this.gl;
    const cols = Math.max(2, Math.min(32, part.meshCols || 10));
    const rows = part.role.startsWith('arm_') ? 32 : Math.max(2, Math.min(32, part.meshRows || 10));
    const region = landmarks?.registeredPortrait === true && !part.fullCanvas && !part.role.endsWith('_atlas') ? part.bounds : null;
    const { source, bounds, cellActive } = prepareTextureSource(img, part, canvasW, canvasH, cols, rows, region);
    // WebGL drops the decoded source after upload. Keep a small preview
    // of the actual cutout so shared media have distinguishable thumbnails.
    if ((region || part.outline?.length >= 3) && source instanceof HTMLCanvasElement) {
      const thumb = document.createElement('canvas');
      const xs = part.outline?.map(p=>p[0]) ?? [0,1], ys = part.outline?.map(p=>p[1]) ?? [0,1];
      const x = part.fullCanvas ? 0 : Math.min(...xs)*source.width;
      const y = part.fullCanvas ? 0 : Math.min(...ys)*source.height;
      const w = part.fullCanvas ? source.width : Math.max(1, Math.max(...xs)*source.width-x);
      const h = part.fullCanvas ? source.height : Math.max(1, Math.max(...ys)*source.height-y);
      const scale = Math.min(72/w,80/h);
      thumb.width = Math.max(1,Math.round(w*scale));
      thumb.height = Math.max(1,Math.round(h*scale));
      thumb.getContext('2d').drawImage(source,x,y,w,h,0,0,thumb.width,thumb.height);
      part.thumbnail = thumb.toDataURL();
    }

    const numVerts = (cols + 1) * (rows + 1);
    const basePositions = new Float32Array(numVerts * 2);
    const deformedPositions = new Float32Array(numVerts * 2);
    const uvs = new Float32Array(numVerts * 2);

    let k = 0;
    for (let r = 0; r <= rows; r++) {
      const v = r / rows;
      const py = bounds.y + v * bounds.h;
      for (let c = 0; c <= cols; c++) {
        const u = c / cols;
        const px = bounds.x + u * bounds.w;
        basePositions[k] = px;
        basePositions[k + 1] = py;
        deformedPositions[k] = px;
        deformedPositions[k + 1] = py;
        uvs[k] = u;
        uvs[k + 1] = v;
        k += 2;
      }
    }

    let cuffSource;
    if (presenterHands && ['arm_l', 'arm_r'].includes(part.role)) {
      // Clip along the painted sleeve seam before deformation. The same cut
      // follows the forearm in both renderers without stretching old fingers.
      cuffSource = document.createElement('canvas');
      cuffSource.width = source.width;
      cuffSource.height = source.height;
      const c = cuffSource.getContext('2d');
      const left = part.role === 'arm_l';
      const hand = landmarks?.[left?'wristL':'wristR'];
      const slope = hand?.slope ?? (left ? -.19 : .19);
      const center = hand?.u ?? (left ? .692 : .293);
      const seam = hand?.v ?? (left ? .744 : .734);
      c.scale(source.width, source.height);
      c.beginPath();
      c.moveTo(0, 0);
      c.lineTo(1, 0);
      c.lineTo(1, seam + slope * (1 - center));
      c.lineTo(0, seam - slope * center);
      c.closePath();
      c.clip();
      c.drawImage(source, 0, 0, 1, 1);
    }
    if (!gl) return { meta: part, source, cuffSource, bounds, cols, rows, cellActive, basePositions, deformedPositions, uvs };
    const upload = image => {
      const texture = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, !!region);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
      if (region) gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
      gl.generateMipmap(gl.TEXTURE_2D);
      return texture;
    };
    const texture = upload(source);
    const cuffTexture = cuffSource && upload(cuffSource);

    const triIndices = [];
    const wireIndices = [];
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        if (cellActive && !cellActive[r * cols + c]) continue;
        const tl = r * (cols + 1) + c;
        const tr = tl + 1;
        const bl = tl + (cols + 1);
        const br = bl + 1;
        triIndices.push(tl, bl, tr, tr, bl, br);
        wireIndices.push(tl, tr, tr, br, br, bl, bl, tl, tl, br);
      }
    }

    const vertexBuffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vertexBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, deformedPositions, gl.DYNAMIC_DRAW);

    const uvBuffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, uvBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, uvs, gl.STATIC_DRAW);

    const indexBuffer = gl.createBuffer();
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, indexBuffer);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(triIndices), gl.STATIC_DRAW);

    const wireIndexBuffer = gl.createBuffer();
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, wireIndexBuffer);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(wireIndices), gl.STATIC_DRAW);

    return {
      key,
      source: part.role.endsWith('_atlas') ? source : undefined,
      meta: part,
      texture, cuffTexture,
      premultiplied: !!region,
      bounds,
      cols,
      rows,
      basePositions,
      deformedPositions,
      uvs,
      vertexBuffer,
      uvBuffer,
      indexBuffer,
      wireIndexBuffer,
      indexCount: triIndices.length,
      wireIndexCount: wireIndices.length,
    };
  }

  disposePart(gpu) {
    const gl = this.gl;
    if (!gl) return;
    gl.deleteTexture(gpu.texture);
    if (gpu.cuffTexture) gl.deleteTexture(gpu.cuffTexture);
    gl.deleteBuffer(gpu.vertexBuffer);
    gl.deleteBuffer(gpu.uvBuffer);
    gl.deleteBuffer(gpu.indexBuffer);
    gl.deleteBuffer(gpu.wireIndexBuffer);
  }

  updateBounds(gpu, bounds) {
    const old = gpu.bounds;
    if (old.x === bounds.x && old.y === bounds.y && old.w === bounds.w && old.h === bounds.h) return;
    gpu.bounds = { ...bounds };
    for (let i = 0; i < gpu.uvs.length; i += 2) {
      gpu.basePositions[i] = bounds.x + gpu.uvs[i] * bounds.w;
      gpu.basePositions[i + 1] = bounds.y + gpu.uvs[i + 1] * bounds.h;
    }
  }

  getEffectiveZ(part, params, dynamicDrawOrder) {
    if (!dynamicDrawOrder) return { z: part.zIndex, swapped: false };
    if (part.dynamicZ) {
      const val = part.dynamicZ.param === 'angleY' ? params.angleY : params.angleX;
      const hit = part.dynamicZ.direction === 'gt' ? val > part.dynamicZ.threshold : val < part.dynamicZ.threshold;
      return hit ? { z: part.zIndex + part.dynamicZ.zOffset, swapped: true } : { z: part.zIndex, swapped: false };
    }

    // Built-in Live2D anatomical Dynamic Draw Order:
    // L = character's left (viewer's RIGHT), R = character's right (viewer's LEFT).
    // When looking viewer-RIGHT (angleX > 11°), far-side viewer-RIGHT ear/side-hair (ear_l / hair_side_l)
    // gracefully step behind head_base (Z35) while near-side (hair_side_r) stays in front!
    const ax = params.angleX;
    if (ax > 11) {
      if (part.role === 'hair_side_l') return { z: 28, swapped: true };
      if (part.role === 'ear_l') return { z: 16, swapped: true };
      if (part.role === 'hair_side_r') return { z: part.zIndex + 2, swapped: true };
    } else if (ax < -11) {
      if (part.role === 'hair_side_r') return { z: 28, swapped: true };
      if (part.role === 'ear_r') return { z: 16, swapped: true };
      if (part.role === 'hair_side_l') return { z: part.zIndex + 2, swapped: true };
    }
    return { z: part.zIndex, swapped: false };
  }

  drawPerformance(model, control) {
    const gl = this.gl;
    const {width, height} = model;
    // A wrist can extend beyond the painted canvas into the side margins
    // of a 3:4 output. Keep that area on the contact texture in both paths.
    const pad=model.landmarks?.registeredPortrait ? Math.min(width*.1,Math.max(0,(height*.75-width)/2)) : 0;
    const span=width+2*pad;
    if (!this.contactCanvas) {
      const surface = document.createElement('canvas');
      // Preserve the canvas aspect and native detail of fingers in close
      // shots. Cap both dimensions for large imported illustrations.
      const scale=Math.min(1,1536/Math.max(span,height));
      surface.width = Math.ceil(span*scale);
      surface.height = Math.ceil(height*scale);
      this.contactCanvas = surface;
      if (gl) {
        // Use a complete quad even when the initial pose has transparent cells.
        const seed = document.createElement('canvas');
        seed.width = seed.height = 2;
        seed.getContext('2d').fillRect(0, 0, 2, 2);
        const meta = {role:'contacts', bounds:{x:-pad,y:0,w:span,h:height},meshCols:2,meshRows:2};
        this.contacts = this.createPartGPU('contacts', meta, seed, 2, 2);
        gl.bindTexture(gl.TEXTURE_2D, this.contacts.texture);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,surface.width,surface.height,0,gl.RGBA,gl.UNSIGNED_BYTE,null);
      }
    }
    const surface = this.contactCanvas;
    const ctx = surface.getContext('2d');
    ctx.setTransform(surface.width/span,0,0,surface.height/height,pad*surface.width/span,0);
    ctx.clearRect(-pad,0,span,height);
    if (control.palms) presenterPalms(ctx,this.loadedByRole,control);
    else this.joints = composeHands(ctx, model, this.loadedByRole, control);
    if (!gl) {
      this.ctx.globalAlpha = 1;
      this.ctx.drawImage(surface,-pad,0,span,height);
      return;
    }
    gl.bindTexture(gl.TEXTURE_2D, this.contacts.texture);
    gl.texSubImage2D(gl.TEXTURE_2D,0,0,0,gl.RGBA,gl.UNSIGNED_BYTE,surface);
    this.drawMesh(this.contacts,1,0,0,[0,0],[0,0],0);
  }

  render(model, params, phys, camera, options) {
    const gl = this.gl;
    const W = model.width || 864;
    const H = model.height || 1152;
    const vw = this.canvas.width;
    const vh = this.canvas.height;
    if (vw === 0 || vh === 0) return;

    this.explodeMix = options.explodedView ? 1 : 0;
    if (gl) {
      gl.viewport(0, 0, vw, vh);
      gl.clearStencil(0);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.STENCIL_BUFFER_BIT);
      gl.useProgram(this.program);

      gl.uniform2f(this.uCanvasSize, W, H);
      gl.uniform2f(this.uViewportSize, vw, vh);
      gl.uniform1f(this.uZoom, camera.zoom);
      gl.uniform2f(this.uPan, camera.panX, camera.panY);
      gl.uniform1i(this.uTex, 0);

      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    } else {
      this.ctx.clearRect(0, 0, vw, vh);
    }
    if (this.cachedPartsRef !== model.parts) {
      this.cachedPartsRef = model.parts;
      this.cachedSortedParts = [...model.parts].sort((a, b) => a.zIndex - b.zIndex);
    }

    const loadedById = this.loadedById;
    const loadedByRole = this.loadedByRole;
    const activeOrdered = this.activeOrdered;
    loadedById.clear();
    loadedByRole.clear();
    activeOrdered.length = 0;

    const dynamicDrawOrder = options.dynamicDrawOrder ?? true;
    const dynamicSwapped = [];
    const effZMap = new Map();

    for (let i = 0; i < this.cachedSortedParts.length; i++) {
      const part = this.cachedSortedParts[i];
      const gpu = this.partCache.get(part.id);
      if (!gpu) continue;
      this.updateBounds(gpu, part.bounds);
      gpu.meta = part;
      loadedById.set(part.id, gpu);
      loadedByRole.set(part.role, gpu);
      activeOrdered.push(gpu);
      const ez = this.getEffectiveZ(part, params, dynamicDrawOrder);
      const trackedArm = model.landmarks.registeredPortrait && /^arm_[lr]$/.test(part.role)
        && options.handTracking?.[part.role.slice(-1).toUpperCase()]?.weight > .12;
      effZMap.set(part.id, trackedArm ? 1000 : ez.z);
      if (trackedArm) dynamicSwapped.push(part.id);
      if (ez.swapped) dynamicSwapped.push(part.id);
    }
    this.activeDynamicZIds = dynamicSwapped;

    if (activeOrdered.length === 0) return;

    if (dynamicSwapped.length > 0) {
      activeOrdered.sort(
        (a, b) => (effZMap.get(a.meta.id) ?? a.meta.zIndex) - (effZMap.get(b.meta.id) ?? b.meta.zIndex),
      );
    }

    const nowSec = options.time;
    const waveActive = params.wave >= 0.5 && loadedByRole.get('arm_l_wave')?.meta.visible;
    const presentActive = params.present >= 0.5 && loadedByRole.get('arm_r_present')?.meta.visible;
    const inactiveArms = new Set([waveActive ? 'arm_l' : 'arm_l_wave', presentActive ? 'arm_r' : 'arm_r_present']);
    this.joints = null;
    if (model.landmarks.presenterHands && loadedByRole.has('hand_atlas') && !options.soloPartId && !options.explodedView) {
      const palms = {};
      for (const side of ['L','R']) {
        if (!loadedByRole.get('arm_'+side.toLowerCase())?.meta.visible) continue;
        const hand = options.handTracking?.[side];
        const bend = params['elbow'+side];
        if (hand && bend > .12) {
          const kind = {attention:'point',guard:'guard',thumb:'thumb',peace:'peace'}[hand.kind] || 'open';
          palms[side] = {kind,size:hand.size,rotation:hand.wrist*.43,
            direction:hand.direction,fan:hand.fan,thumb:hand.thumb,bends:hand.bends};
        } else if (params['point'+side]>.32 && bend>.22) {
          palms[side] = {kind:'point',size:1,rotation:side==='L'?.22:-.22};
        } else if (bend>.25 && (params.wave>.2 || params.present>.2 || options.pose==='explain')) {
          const presenting=options.pose==='explain' || params.present>.2;
          palms[side] = {kind:presenting?'offer':'open',size:presenting?.88:1,
            fan:.48+.34*params['wrist'+side],thumb:.55+.18*params['wrist'+side],
            rotation:params['wrist'+side]*.44+(presenting?(side==='L'?-.62:.62):0)};
        }
      }
      if (Object.keys(palms).length) options.performanceRig={palms,landmarks:model.landmarks};
    }
    for (const side of ['L','R']) {
      const arm = loadedByRole.get('arm_' + side.toLowerCase());
      if (arm) arm.showCuff = !!options.performanceRig?.palms?.[side];
    }
    if (options.performanceRig && !options.performanceRig.palms) {
      inactiveArms.add('arm_l');
      inactiveArms.add('arm_r');
    }
    const hasPoutLayer = loadedByRole.has('mouth_pout');
    const hasScleraL = loadedByRole.has('eye_l_sclera');
    const hasScleraR = loadedByRole.has('eye_r_sclera');
    const hasClosedL = loadedByRole.has('eye_l_closed');
    const hasClosedR = loadedByRole.has('eye_r_closed');
    const hasArms = loadedByRole.has('arm_l') || loadedByRole.has('arm_r');
    const glueEnabled = options.glueEnabled ?? true;
    const clippingMasksEnabled = options.clippingMasksEnabled ?? true;
    const soloPartId = options.soloPartId ?? null;

    // Pre-compute head_base 4x4 spherical Warp Deformer lattice so Glue seam welding & Deformer visualizer share it!
    this.populateHeadWarp(W, params);
    const headBaseGpu = loadedByRole.get('head_base');
    this.headBoundsRef = headBaseGpu ? headBaseGpu.bounds : null;

    // Step 1: Deform visible meshes once & upload VBO ONCE per frame
    const stateMap = this.stateMap;
    stateMap.clear();

    const deformFlags = {
      stride: options.stride,
      tailFlick: options.tailFlick || 0,
      crouch: options.crouch || 0,
      physicsEnabled: options.physics !== false,
      hasPoutLayer,
      hasOpenMouth: loadedByRole.has('mouth_cavity') || loadedByRole.has('mouth_lip_open'),
      hasScleraL,
      hasScleraR,
      hasClosedL,
      hasClosedR,
      hasArms,
      handTracking:options.handTracking,
      glueEnabled,
      explodeMix: this.explodeMix,
      soloPartId,
    };

    for (let i = 0; i < activeOrdered.length; i++) {
      const gpu = activeOrdered[i];
      if (soloPartId !== gpu.meta.id && (!gpu.meta.visible || inactiveArms.has(gpu.meta.role))) continue;
      const st = this.deformPart(gpu, model.landmarks, W, H, params, phys, nowSec, deformFlags);
      stateMap.set(gpu.meta.id, st);
      if (gl && (st.opacity > 0.004 || soloPartId === gpu.meta.id)) {
        gl.bindBuffer(gl.ARRAY_BUFFER, gpu.vertexBuffer);
        gl.bufferSubData(gl.ARRAY_BUFFER, 0, gpu.deformedPositions);
      }
    }

    if (!gl) {
      this.drawCanvas(model, camera, options);
      return;
    }

    const yawNorm = params.angleX / 30;
    const frontHair = activeOrdered.filter(part => /^front_hair(?:_|$)/.test(part.meta.role) && part.meta.visible);

    // Step 2: Render in z-order with 3-pass WebGL2 Stencil Buffer magic
    for (const gpu of activeOrdered) {
      const meta = gpu.meta;
      if (soloPartId && meta.id !== soloPartId) continue;
      if (!soloPartId && !meta.visible) continue;
      const st = stateMap.get(meta.id);
      if (!st) continue;
      const drawOpacity = soloPartId === meta.id ? Math.max(0.85, st.opacity) : st.opacity;
      if (drawOpacity <= 0.004) continue;

      if (meta.clipBy && clippingMasksEnabled && !soloPartId && this.explodeMix < 0.15) {
        const maskGpu = loadedById.get(meta.clipBy) || loadedByRole.get(meta.clipBy);
        const maskSt = maskGpu ? stateMap.get(maskGpu.meta.id) : null;
        if (maskGpu && maskGpu.meta.visible && maskSt && maskSt.opacity > 0.01) {
          gl.enable(gl.STENCIL_TEST);
          gl.clear(gl.STENCIL_BUFFER_BIT);
          gl.colorMask(false, false, false, false);
          gl.stencilFunc(gl.ALWAYS, 1, 0xff);
          gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE);
          this.drawMesh(maskGpu, 1, 0, 0, st.cheekL, st.cheekR, 2);

          gl.colorMask(true, true, true, true);
          gl.stencilFunc(meta.invertMask ? gl.NOTEQUAL : gl.EQUAL, 1, 0xff);
          gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);
          this.drawMesh(gpu, drawOpacity, st.cheekBlush, st.sparkleBoost, st.cheekL, st.cheekR, 0);
          gl.disable(gl.STENCIL_TEST);
        } else {
          this.drawMesh(gpu, drawOpacity, st.cheekBlush, st.sparkleBoost, st.cheekL, st.cheekR, 0);
        }
      } else {
        this.drawMesh(gpu, drawOpacity, st.cheekBlush, st.sparkleBoost, st.cheekL, st.cheekR, 0);
      }

      // Pass A: Dynamic anime bangs cast shadow onto head_base (clipped strictly inside face skin!)
      if (
        !soloPartId &&
        this.explodeMix < 0.15 &&
        options.bangsShadow &&
        clippingMasksEnabled &&
        meta.role === 'head_base' &&
        frontHair.length
      ) {
        for (const frontHairGpu of frontHair) {
          const fhSt = stateMap.get(frontHairGpu.meta.id);
          if (!fhSt || fhSt.opacity <= .02) continue;
          gl.enable(gl.STENCIL_TEST);
          gl.clear(gl.STENCIL_BUFFER_BIT);
          gl.colorMask(false, false, false, false);
          gl.stencilFunc(gl.ALWAYS, 1, 0xff);
          gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE);
          this.drawMesh(gpu, 1, 0, 0, st.cheekL, st.cheekR, 2);

          gl.colorMask(true, true, true, true);
          gl.stencilFunc(gl.EQUAL, 1, 0xff);
          gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);
          this.drawMesh(
            frontHairGpu,
            0.13 * fhSt.opacity,
            0,
            0,
            st.cheekL,
            st.cheekR,
            3,
            -yawNorm * (W * 0.0046),
            H * 0.0085,
          );
          gl.disable(gl.STENCIL_TEST);
        }
      }

      // Pass B: Classic anime "Eye Lashes & Brows Through Bangs" semi-transparent overlay
      if (
        !soloPartId &&
        this.explodeMix < 0.15 &&
        options.eyeThroughBangs &&
        clippingMasksEnabled &&
        /^front_hair(?:_|$)/.test(meta.role)
      ) {
        gl.enable(gl.STENCIL_TEST);
        gl.clear(gl.STENCIL_BUFFER_BIT);
        gl.colorMask(false, false, false, false);
        gl.stencilFunc(gl.ALWAYS, 1, 0xff);
        gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE);
        this.drawMesh(gpu, 1, 0, 0, st.cheekL, st.cheekR, 2);

        gl.colorMask(true, true, true, true);
        gl.stencilFunc(gl.EQUAL, 1, 0xff);
        gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);

        const lashRoles = [
          'eye_r_lashes_upper',
          'eye_l_lashes_upper',
          'eye_r_crease',
          'eye_l_crease',
          'eye_r_closed',
          'eye_l_closed',
        ];
        for (const r of lashRoles) {
          const target = loadedByRole.get(r);
          const tSt = target ? stateMap.get(target.meta.id) : null;
          if (target && target.meta.visible && tSt && tSt.opacity > 0.02) {
            this.drawMesh(target, tSt.opacity * 0.18, 0, 0, st.cheekL, st.cheekR, 0);
          }
        }
        for (const r of ['brow_r', 'brow_l']) {
          const target = loadedByRole.get(r);
          const tSt = target ? stateMap.get(target.meta.id) : null;
          if (target && target.meta.visible && tSt && tSt.opacity > 0.02) {
            this.drawMesh(target, tSt.opacity * 0.52, 0, 0, st.cheekL, st.cheekR, 0);
          }
        }
        gl.disable(gl.STENCIL_TEST);
      }
    }

    if (options.performanceRig) this.drawPerformance(model, options.performanceRig);
    // Step 3: Wireframe ArtMesh overlay & selected-part highlight
    if (options.showMesh || options.highlightedPartId) {
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
      for (const gpu of activeOrdered) {
        const isHi = options.highlightedPartId === gpu.meta.id;
        if (soloPartId && gpu.meta.id !== soloPartId) continue;
        if (!options.showMesh && !isHi) continue;
        if (!gpu.meta.visible && !soloPartId) continue;
        const st = stateMap.get(gpu.meta.id);
        if (!st || (st.opacity <= 0.04 && !soloPartId)) continue;
        if (isHi) {
          gl.uniform4f(this.uWireColor, 0.96, 0.42, 0.14, 0.9);
        } else if (gpu.meta.group === 'face') {
          gl.uniform4f(this.uWireColor, 0.16, 0.66, 0.98, 0.46);
        } else if (gpu.meta.group === 'hair') {
          gl.uniform4f(this.uWireColor, 0.36, 0.48, 0.96, 0.38);
        } else {
          gl.uniform4f(this.uWireColor, 0.14, 0.72, 0.54, 0.34);
        }
        this.drawMesh(gpu, 1, 0, 0, st.cheekL, st.cheekR, 1);
      }
    }

    // Step 4: Live2D Warp Deformer (4x4 lattice) & Rotation Deformer (bone axes & pivot rings) overlay!
    if (options.showDeformers) {
      this.drawDeformerOverlay(model.landmarks, W, H, params, phys, headBaseGpu ?? null, glueEnabled);
    }
  }

  // Fit an affine transform to each face part. At the elbow, map both triangles
  // of each strip to their deformed corners so a bent sleeve stays connected.
  paintPart(ctx, part) {
    const { cols, rows, deformedPositions: points } = part;
    const source = part.showCuff && part.cuffSource || part.source;
    const stride = 2 * (cols + 1);
    const width = source.width;
    const height = source.height;
    if (part.segmented || part.meta.role === 'arm_l' || part.meta.role === 'arm_r') {
      const triangle = (start, across, along, x, y, w, h) => {
        const x0 = points[start],
          y0 = points[start + 1];
        const x1 = points[across],
          y1 = points[across + 1];
        const x2 = points[along],
          y2 = points[along + 1];
        const cx = (x0 + x1 + x2) / 3,
          cy = (y0 + y1 + y2) / 3;
        ctx.save();
        ctx.beginPath();
        const expand = 1 + Math.min(0.2, 2 / Math.abs(h));
        ctx.moveTo(cx + (x0 - cx) * expand, cy + (y0 - cy) * expand);
        ctx.lineTo(cx + (x1 - cx) * expand, cy + (y1 - cy) * expand);
        ctx.lineTo(cx + (x2 - cx) * expand, cy + (y2 - cy) * expand);
        ctx.closePath();
        ctx.clip();
        ctx.transform((x1 - x0) / w, (y1 - y0) / w, (x2 - x0) / h, (y2 - y0) / h, x0, y0);
        ctx.drawImage(source, -x, -y);
        ctx.restore();
      };
      const rowStep = part.segmented ? Math.max(1, Math.round(rows / 6)) : 1;
      const colStep = part.segmented ? Math.max(1, Math.round(cols / 8)) : cols;
      for (let r = 0; r < rows; r += rowStep) {
        const rr = Math.min(rows, r + rowStep);
        for (let col = 0; col < cols; col += colStep) {
          const cc = Math.min(cols, col + colStep);
          if (part.segmented && part.cellActive) {
            let visible = false;
            for (let row = r; row < rr && !visible; row++)
              for (let k = col; k < cc; k++) if (part.cellActive[row*cols+k]) { visible = true; break; }
            if (!visible) continue;
          }
          const tl = r*stride + 2*col, tr = r*stride + 2*cc;
          const bl = rr*stride + 2*col, br = rr*stride + 2*cc;
          const x = col*width/cols, y = r*height/rows;
          const w = (cc-col)*width/cols, h = (rr-r)*height/rows;
          triangle(tl,tr,bl,x,y,w,h);
          triangle(br,bl,tr,x+w,y+h,-w,-h);
        }
      }
      return;
    }
    const top = 2 * Math.floor(cols / 2);
    const bottom = top + stride * rows;
    const left = stride * Math.round(rows / 2);
    const right = left + 2 * cols;
    ctx.save();
    ctx.transform(
      (points[right] - points[left]) / width,
      (points[right + 1] - points[left + 1]) / width,
      (points[bottom] - points[top]) / height,
      (points[bottom + 1] - points[top + 1]) / height,
      points[top],
      points[top + 1],
    );
    ctx.drawImage(source, (-width * Math.floor(cols / 2)) / cols, 0);
    ctx.restore();
  }

  drawCanvas(model, camera, options) {
    const { width, height } = this.canvas;
    const ctx = this.ctx;
    const scale = 0.94 * camera.zoom * Math.min(width / model.width, height / model.height);
    ctx.save();
    ctx.translate((width * (1 + camera.panX)) / 2, (height * (1 - camera.panY)) / 2);
    ctx.scale(scale, scale);
    ctx.translate(-model.width / 2, -model.height / 2);
    for (const part of this.activeOrdered) {
      const { meta } = part;
      const state = this.stateMap.get(meta.id);
      if (!state || (options.soloPartId && meta.id !== options.soloPartId)) continue;
      ctx.globalAlpha = options.soloPartId ? 1 : state.opacity;
      if (ctx.globalAlpha <= 0.004) continue;
      const mask = this.loadedById.get(meta.clipBy) || this.loadedByRole.get(meta.clipBy);
      if (mask && this.stateMap.get(mask.meta.id)?.opacity > 0.01 && !options.soloPartId && !options.explodedView && options.clippingMasksEnabled !== false) {
        this.maskCanvas ??= document.createElement('canvas');
        if (this.maskCanvas.width !== width || this.maskCanvas.height !== height) {
          this.maskCanvas.width = width;
          this.maskCanvas.height = height;
        }
        const buffer = this.maskCanvas.getContext('2d');
        buffer.clearRect(0, 0, width, height);
        buffer.save();
        buffer.setTransform(ctx.getTransform());
        this.paintPart(buffer, part);
        buffer.globalCompositeOperation = meta.invertMask ? 'destination-out' : 'destination-in';
        this.paintPart(buffer, mask);
        buffer.restore();
        ctx.save();
        ctx.resetTransform();
        ctx.drawImage(this.maskCanvas, 0, 0);
        ctx.restore();
      } else {
        this.paintPart(ctx, part);
      }
      if (options.showMesh || options.highlightedPartId === meta.id) {
        ctx.lineWidth = 0.7 / scale;
        ctx.strokeStyle = options.highlightedPartId === meta.id ? '#ff873b' : 'rgba(40,176,189,0.65)';
        const { cols, rows, deformedPositions: vertices } = part;
        const stride = 2 * (cols + 1);
        ctx.beginPath();
        for (let row = 0; row <= rows; row++) {
          for (let col = 0; col <= cols; col++) {
            const offset = row * stride + col * 2;
            ctx.moveTo(vertices[offset], vertices[offset + 1]);
            if (col) ctx.lineTo(vertices[offset - 2], vertices[offset - 1]);
            ctx.moveTo(vertices[offset], vertices[offset + 1]);
            if (row) ctx.lineTo(vertices[offset - stride], vertices[offset - stride + 1]);
          }
        }
        ctx.stroke();
      }
    }
    if (options.performanceRig) this.drawPerformance(model, options.performanceRig);
    ctx.restore();
  }

  drawDeformerLines(verts, vertexCount, r, g, b, a) {
    if (vertexCount <= 0 || !this.deformerPosBuffer || !this.deformerUvBuffer) return;
    const gl = this.gl;
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.deformerPosBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, verts.subarray(0, vertexCount * 2), gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

    gl.bindBuffer(gl.ARRAY_BUFFER, this.deformerUvBuffer);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 0, 0);

    gl.uniform2f(this.uOffsetPx, 0, 0);
    gl.uniform4f(this.uWireColor, r, g, b, a);
    gl.uniform1i(this.uMode, 1);
    gl.drawArrays(gl.LINES, 0, vertexCount);
  }

  drawDeformerOverlay(lm, W, H, p, phys, headGpu, glueEnabled) {
    const scale = W / 864;
    const verts = this.deformerVerts;
    let ptr = 0;
    const pushLine = (x1, y1, x2, y2) => {
      if (ptr + 4 > verts.length) return;
      verts[ptr++] = x1;
      verts[ptr++] = y1;
      verts[ptr++] = x2;
      verts[ptr++] = y2;
    };
    const pushDiamond = (cx, cy, rad) => {
      pushLine(cx, cy - rad, cx + rad, cy);
      pushLine(cx + rad, cy, cx, cy + rad);
      pushLine(cx, cy + rad, cx - rad, cy);
      pushLine(cx - rad, cy, cx, cy - rad);
    };
    const pushRing = (cx, cy, rad) => {
      const segs = 14;
      for (let i = 0; i < segs; i++) {
        const a0 = (i / segs) * Math.PI * 2;
        const a1 = ((i + 1) / segs) * Math.PI * 2;
        pushLine(
          cx + Math.cos(a0) * rad,
          cy + Math.sin(a0) * rad,
          cx + Math.cos(a1) * rad,
          cy + Math.sin(a1) * rad,
        );
      }
    };

    // 1) Cyan 4x4 Face Warp Deformer Lattice (mirrors exact live deformed head_base grid!)
    if (headGpu) {
      const cols = headGpu.cols;
      const rows = headGpu.rows;
      const dp = headGpu.deformedPositions;
      const sampleGrid = (gx, gy) => {
        const ci = Math.round((gx / 3) * cols);
        const ri = Math.round((gy / 3) * rows);
        const idx = (ri * (cols + 1) + ci) * 2;
        return [dp[idx], dp[idx + 1]];
      };
      const pts = [];
      for (let gy = 0; gy < 4; gy++) {
        for (let gx = 0; gx < 4; gx++) {
          pts.push(sampleGrid(gx, gy));
        }
      }
      for (let gy = 0; gy < 4; gy++) {
        for (let gx = 0; gx < 3; gx++) {
          const [x1, y1] = pts[gy * 4 + gx];
          const [x2, y2] = pts[gy * 4 + gx + 1];
          pushLine(x1, y1, x2, y2);
        }
      }
      for (let gx = 0; gx < 4; gx++) {
        for (let gy = 0; gy < 3; gy++) {
          const [x1, y1] = pts[gy * 4 + gx];
          const [x2, y2] = pts[(gy + 1) * 4 + gx];
          pushLine(x1, y1, x2, y2);
        }
      }
      for (const [px, py] of pts) {
        pushDiamond(px, py, 5.2 * scale);
      }
      this.drawDeformerLines(verts, ptr / 2, 0.06, 0.68, 0.96, 0.92);
    }

    // 2) Vibrant Orange Rotation Deformer Axes & Pivots (Spine -> Neck -> Head -> Crown)
    ptr = 0;
    const ax = p.angleX / 30;
    const ay = p.angleY / 30;
    const {portrait,azRad,bodyZRad} = jointAngles(lm,p);
    const bodyX = p.bodyAngleX / 15;
    const bodyY = p.bodyAngleY / 10;
    const breath = p.breath;
    const spineX = lm.headPivot.x * W;
    const spineY = H * 0.92;
    const neckX = lm.neckPivot.x * W;
    const neckY = lm.neckPivot.y * H;
    const headPivotX = lm.headPivot.x * W;
    const headPivotY = lm.headPivot.y * H;
    const bounceY = phys.bounceOffsetY * H * 0.042;
    const bounceSquash = 1 + phys.bounceOffsetY * 0.032;
    const subtleFloatY = -clamp(p.bodyPosY ?? 0, -1, 1) * H * 0.015;
    const postY = (y) => H * 0.95 + (y - H * 0.95) * bounceSquash + bounceY + subtleFloatY;

    const twN = clamp((spineY - neckY) / Math.max(40, spineY - headPivotY), 0, 1.08);
    const nx0 = neckX + bodyX * 16.5 * scale * twN;
    const ny0 = neckY - bodyY * 9.5 * scale * twN - breath * 10.5 * scale * twN;
    const nRot = bodyZRad * 0.54 * Math.min(1, 0.32 + 0.68 * twN);
    const [dnx, dny] = rotate2D(
      spineX + (nx0 - spineX) * (1 - Math.abs(bodyX) * 0.048 * twN),
      ny0,
      spineX,
      portrait ? neckY + (spineY-neckY)*.29 : spineY,
      nRot,
    );
    const [dhx, dhy] = rotate2D(
      dnx + (headPivotX - neckX) + ax * 6.5 * scale,
      dny + (headPivotY - neckY) * (1 + ay * 0.12),
      dnx,
      dny,
      nRot + azRad * 0.3,
    );
    const headLen = Math.max(90, (headPivotY - lm.headCenter.y * H) * 1.9);
    const totalRot = nRot + azRad * 0.78;
    const [topX, topY] = rotate2D(0, -headLen, 0, 0, totalRot);

    pushLine(dnx, postY(dny), dhx, postY(dhy));
    pushLine(dhx, postY(dhy), dhx + topX, postY(dhy + topY));
    pushRing(dnx, postY(dny), 9 * scale);
    pushRing(dhx, postY(dhy), 11 * scale);
    pushDiamond(dhx + topX, postY(dhy + topY), 6 * scale);

    // Glue indicator stitch across chin-neck junction when Glue is active
    if (glueEnabled) {
      const gw = 26 * scale;
      pushLine(dhx - gw, postY(dhy + 6 * scale), dhx + gw, postY(dhy + 6 * scale));
      pushLine(dnx - gw * 0.85, postY(dny), dnx + gw * 0.85, postY(dny));
    }

    this.drawDeformerLines(verts, ptr / 2, 0.98, 0.45, 0.12, 0.95);
  }

  drawMesh(gpu, opacity, cheekBlush, sparkleBoost, cheekL, cheekR, mode, offsetX = 0, offsetY = 0) {
    const gl = this.gl;
    gl.bindBuffer(gl.ARRAY_BUFFER, gpu.vertexBuffer);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

    gl.bindBuffer(gl.ARRAY_BUFFER, gpu.uvBuffer);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 0, 0);

    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, gpu.showCuff && gpu.cuffTexture || gpu.texture);

    gl.uniform2f(this.uOffsetPx, offsetX, offsetY);
    gl.uniform1f(this.uOpacity, opacity);
    gl.uniform1f(this.uAlphaCutoff, 0.28);
    gl.uniform1f(this.uCheekBlush, cheekBlush);
    gl.uniform2f(this.uCheekL, cheekL[0], cheekL[1]);
    gl.uniform2f(this.uCheekR, cheekR[0], cheekR[1]);
    gl.uniform1f(this.uSparkleBoost, sparkleBoost);
    gl.uniform1i(this.uPremultiplied, gpu.premultiplied ? 1 : 0);
    gl.uniform1i(this.uMode, mode);

    if (mode === 1) {
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gpu.wireIndexBuffer);
      gl.drawElements(gl.LINES, gpu.wireIndexCount, gl.UNSIGNED_SHORT, 0);
    } else {
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gpu.indexBuffer);
      gl.drawElements(gl.TRIANGLES, gpu.indexCount, gl.UNSIGNED_SHORT, 0);
    }
  }

  /**
   * Populate shared 4x4 Cubic Bezier Face Warp Deformer lattice (Live2D Warp Deformer + Bilinear Corner Synthesis).
   * Inner facial columns (eyes/nose/mouth) displace further than outer jaw contours so sideways turns look spherical,
   * and the ax*ay diagonal coupling term synthesizes natural 4-corner poses (UL/UR/DL/DR) without flat shearing!
   */
  populateHeadWarp(W, p) {
    const scale = W / 864;
    const ax = p.angleX / 30;
    const ay = p.angleY / 30;
    const diag = ax * ay; // Bilinear 4-corner synthesis cross-term
    const cheekPuff = clamp(p.cheekPuff, 0, 1);
    const mouthOpenY = clamp(p.mouthOpenY, 0, 1);

    this.headWarpDx.fill(0);
    this.headWarpDy.fill(0);

    const puffPx = cheekPuff * 13 * scale;
    const jawDropPx = mouthOpenY * 6.5 * scale;
    const centerYawPx = ax * 10.2 * scale; // Center facial zone moves more than contour ("目と口ほど大きく")
    const edgeYawPx = ax * 3.4 * scale;
    const farCompressL = Math.max(0, -ax) * 5.2 * scale; // Viewer-left cheek compresses when looking left
    const farCompressR = Math.max(0, ax) * 5.2 * scale; // Viewer-right cheek compresses when looking right
    const pitchLiftPx = -ay * 5.5 * scale;

    // Row 0 (forehead / crown): stays locked near top, gentle spherical tilt & diagonal twist
    this.headWarpDx[0] = edgeYawPx * 0.45 + farCompressL * 0.35 - diag * 2.4 * scale;
    this.headWarpDx[1] = centerYawPx * 0.42 - diag * 1.4 * scale;
    this.headWarpDx[2] = centerYawPx * 0.42 - diag * 1.4 * scale;
    this.headWarpDx[3] = edgeYawPx * 0.45 - farCompressR * 0.35 - diag * 2.4 * scale;
    this.headWarpDy[0] = pitchLiftPx * 0.25 + diag * 2.6 * scale;
    this.headWarpDy[1] = pitchLiftPx * 0.65;
    this.headWarpDy[2] = pitchLiftPx * 0.65;
    this.headWarpDy[3] = pitchLiftPx * 0.25 - diag * 2.6 * scale;

    // Row 1 (eyes & temples): strongest 3D spherical center displacement!
    this.headWarpDx[4] = edgeYawPx * 0.65 + farCompressL * 0.75;
    this.headWarpDx[5] = centerYawPx * 1.08;
    this.headWarpDx[6] = centerYawPx * 1.08;
    this.headWarpDx[7] = edgeYawPx * 0.65 - farCompressR * 0.75;
    this.headWarpDy[4] = pitchLiftPx * 0.35 + diag * 3.4 * scale;
    this.headWarpDy[5] = pitchLiftPx * 0.92 + diag * 0.8 * scale;
    this.headWarpDy[6] = pitchLiftPx * 0.92 - diag * 0.8 * scale;
    this.headWarpDy[7] = pitchLiftPx * 0.35 - diag * 3.4 * scale;

    // Row 2 (cheeks & mouth): volumetric cheek wrap + cheek puff + diagonal corner coupling
    this.headWarpDx[8] = -puffPx + edgeYawPx * 0.78 + farCompressL * 0.85 + diag * 1.6 * scale;
    this.headWarpDx[9] = -puffPx * 0.3 + centerYawPx * 1.12;
    this.headWarpDx[10] = puffPx * 0.3 + centerYawPx * 1.12;
    this.headWarpDx[11] = puffPx + edgeYawPx * 0.78 - farCompressR * 0.85 + diag * 1.6 * scale;
    this.headWarpDy[8] = cheekPuff * 2.5 * scale + pitchLiftPx * 0.25 + diag * 2.2 * scale;
    this.headWarpDy[9] = pitchLiftPx * 0.65;
    this.headWarpDy[10] = pitchLiftPx * 0.65;
    this.headWarpDy[11] = cheekPuff * 2.5 * scale + pitchLiftPx * 0.25 - diag * 2.2 * scale;

    // Row 3 (chin & jaw): tapers cleanly to stay anchored over neck plug
    this.headWarpDx[12] = -puffPx * 0.4 + edgeYawPx * 0.32 + farCompressL * 0.4 + diag * 1.8 * scale;
    this.headWarpDx[13] = centerYawPx * 0.34 + diag * 1.1 * scale;
    this.headWarpDx[14] = centerYawPx * 0.34 + diag * 1.1 * scale;
    this.headWarpDx[15] = puffPx * 0.4 + edgeYawPx * 0.32 - farCompressR * 0.4 + diag * 1.8 * scale;
    this.headWarpDy[13] = jawDropPx + pitchLiftPx * 0.2;
    this.headWarpDy[14] = jawDropPx + pitchLiftPx * 0.2;
  }

  deformPart(gpu, lm, W, H, p, phys, nowSec, flags) {
    const role = gpu.meta.role;
    const rearLock = role.startsWith('back_hair_');
    const forelock = role.startsWith('front_hair_');
    const rear = role === 'back_hair' || rearLock || (lm.strandDynamics && role === 'inner_hair');
    const fringe = role === 'front_hair' || forelock;
    const outer = rearLock && role.includes('_outer_');
    const left = role.endsWith('_l');
    const handed = left ? 1 : -1;
    const chain1 = left ? phys.twinTailL1 : phys.twinTailR1;
    const chain2 = left ? phys.twinTailL2 : phys.twinTailR2;
    const B = gpu.bounds;
    const base = gpu.basePositions;
    const out = gpu.deformedPositions;
    const uvs = gpu.uvs;

    const ax = p.angleX / 30;
    const ay = p.angleY / 30;
    const diag = ax * ay;
    const {portrait,azRad,bodyZRad} = jointAngles(lm,p);
    const bodyX = p.bodyAngleX / 15;
    const bodyY = p.bodyAngleY / 10;
    const breath = p.breath;

    const scale = W / 864; // Scale pixel displacements proportionally to canvas width

    const spineX = lm.headPivot.x * W;
    const spineY = H * 0.92;
    const neckX = lm.neckPivot.x * W;
    const neckY = lm.neckPivot.y * H;
    const headPivotX = lm.headPivot.x * W;
    const headPivotY = lm.headPivot.y * H;
    const headCenterY = lm.headCenter.y * H;
    const faceRxPx = Math.max(40, lm.faceRadius.rx * W);
    const faceRyPx = Math.max(40, lm.faceRadius.ry * H);

    const torsoWeightFn = (py) => clamp((spineY - py) / Math.max(40, spineY - headPivotY), 0, 1.08);

    const transformBodyPoint = (x, y, amp = 1, applyBreath = true) => {
      const tw = torsoWeightFn(y);
      let nx = x + bodyX * 16.5 * scale * tw * amp;
      let ny = y - bodyY * 9.5 * scale * tw * amp - (applyBreath ? breath * 10.5 * scale * tw : 0);
      nx = spineX + (nx - spineX) * (1 - Math.abs(bodyX) * 0.048 * tw);
      const rot = bodyZRad * 0.54 * Math.min(1, 0.32 + 0.68 * tw);
      const pivotY = portrait ? neckY + (spineY-neckY)*.29 : spineY;
      return rotate2D(nx, ny, spineX, pivotY, rot);
    };

    // Compute deformed neck & head pivot anchors
    const [deformedNeckX, deformedNeckY] = transformBodyPoint(neckX, neckY, 1, true);
    const neckTw = torsoWeightFn(neckY);
    const neckBodyRot = bodyZRad * 0.52 * Math.min(1, 0.32 + 0.68 * neckTw);
    const neckHeadRot = azRad * 0.3;
    const headShiftX = ax * 6.5 * scale;
    const headScaleY = 1 + ay * 0.12;
    const [deformedHeadX, deformedHeadY] = rotate2D(
      deformedNeckX + (headPivotX - neckX) + headShiftX,
      deformedNeckY + (headPivotY - neckY) * headScaleY,
      deformedNeckX,
      deformedNeckY,
      neckBodyRot + neckHeadRot,
    );
    const totalHeadRot = neckBodyRot + azRad * 0.78;
    const projection = lm.headProjection;
    const yaw = ax * clamp(projection?.yaw ?? 0, 0, 35) * Math.PI / 180;
    const pitch = ay * clamp(projection?.pitch ?? 0, 0, 25) * Math.PI / 180;
    const restRoll = clamp(projection?.roll ?? 0, -20, 20) * Math.PI / 180;
    const sinYaw = Math.sin(yaw), cosYaw = Math.cos(yaw);
    const sinPitch = Math.sin(pitch), cosPitch = Math.cos(pitch);
    const headCenterX = lm.headCenter.x * W;
    const isRear = rear || role.startsWith('twin_tail');

    // 2.5D Spherical Head Projection + Bilinear 4-Corner Synthesis (ax * ay coupling)
    const transformHeadPoint = (x, y, depthX, depthY, foreshorten = 0.055) => {
      if (projection) {
        // Rotate in the portrait's local frame. Depth falls away at the
        // temples. Crown and back locks share their root but not their tips.
        const [px, py] = rotate2D(x, y, headCenterX, headCenterY, restRoll);
        const dx = px - headCenterX, dy = py - headCenterY;
        const radius = Math.hypot(dx / faceRxPx, dy / faceRyPx);
        const curvature = 1 - 0.38 * smooth5(radius / 1.4);
        const root = isRear ? smooth5(dy / (1.25 * faceRyPx) + 0.64) : 1;
        const depth = faceRxPx * curvature * (depthX * root + 0.4 * (1 - root));
        const side = dx * cosYaw + depth * sinYaw;
        const z = depth * cosYaw - dx * sinYaw;
        const vertical = dy * cosPitch - z * sinPitch;
        const perspective = 1 / (1 - clamp((z * cosPitch + dy * sinPitch - depth) / (faceRxPx * 9), -.12, .12));
        const horizontal = headCenterX + side * perspective;
        const elevation = headCenterY + vertical * perspective;
        const [rx, ry] = rotate2D(horizontal, elevation, headPivotX, headPivotY, totalHeadRot);
        return [deformedHeadX + rx - headPivotX, deformedHeadY + ry - headPivotY];
      }
      const rawLx = x - headPivotX;
      const rawLy = y - headCenterY;
      // Near-side expands slightly while far-side compresses on a true 3D sphere
      const sideSign = rawLx * ax;
      const asymScale =
        sideSign > 0 ? 1 - Math.abs(ax) * foreshorten * 1.45 : 1 - Math.abs(ax) * foreshorten * 0.55;
      let lx = rawLx * asymScale + ax * 16.2 * scale * depthX;
      let ly = y - headPivotY - ay * 11.6 * scale * depthY;
      // Spherical cheek curvature + diagonal 4-corner cross-coupling (UL / UR / DL / DR)
      const nx = clamp(rawLx / Math.max(80, faceRxPx * 1.25), -1.6, 1.6);
      const ny = clamp(rawLy / Math.max(80, faceRyPx * 1.25), -1.6, 1.6);
      const curveY = -nx * nx * ay * 2.8 * scale * depthX;
      const diagX = diag * ny * 3.4 * scale * depthX;
      const diagY = -diag * nx * 3.1 * scale * depthY;
      lx += diagX;
      ly += curveY + diagY;
      const [rx, ry] = rotate2D(lx, ly, 0, 0, totalHeadRot);
      return [deformedHeadX + rx, deformedHeadY + ry];
    };

    // Boundary Seam Glue: smooth C2 quintic neck-to-jawline weld when glueEnabled is true;
    // unblended rigid transform when Glue is toggled OFF (matches Live2D Glue A/B behavior!).
    const transformNeckPoint = (x, y) => {
      if (!flags.glueEnabled) {
        return transformBodyPoint(x, y, 1, true);
      }
      const neckZoneBottom = neckY + (neckY - headPivotY) * 0.58;
      const t = clamp((neckZoneBottom - y) / Math.max(24, neckZoneBottom - headPivotY), 0, 1.38);
      if (t <= 1e-4) return transformBodyPoint(x, y, 1, true);
      const t01 = Math.min(1, t);
      const smooth = smooth5(t01);
      const over = Math.max(0, t - 1);
      let lx = x - neckX;
      let ly = y - neckY;
      lx *= 1 - over * (0.14 + Math.abs(ax) * 0.16);
      ly *= 1 + ay * 0.12 * t01;
      lx += headShiftX * smooth;
      const rot = neckHeadRot * smooth + azRad * 0.36 * over;
      const [rx, ry] = rotate2D(lx, ly, 0, 0, rot);
      const [bx, by] = rotate2D(rx, ry, 0, 0, neckBodyRot);
      const gluedNeckX = deformedNeckX + bx;
      const gluedNeckY = deformedNeckY + by;
      // Blend smoothly with transformBodyPoint across the lower collar boundary so collar never kinks
      const [bodyPx, bodyPy] = transformBodyPoint(x, y, 1, true);
      return [bodyPx + (gluedNeckX - bodyPx) * smooth, bodyPy + (gluedNeckY - bodyPy) * smooth];
    };

    // Eye & Mouth crossfade states
    const eyeLOpen = clamp(p.eyeLOpen, 0, 1.25);
    const eyeROpen = clamp(p.eyeROpen, 0, 1.25);
    const eyeLSmile = clamp(p.eyeLSmile, 0, 1);
    const eyeRSmile = clamp(p.eyeRSmile, 0, 1);
    const mouthOpenY = flags.hasOpenMouth ? clamp(p.mouthOpenY, 0, 1) : 0;
    const mouthForm = clamp(p.mouthForm, -1, 1);
    const mouthFunnel = clamp(p.mouthFunnel, 0, 1);
    const mouthPucker = clamp(p.mouthPucker, 0, 1);
    const mouthX = clamp(p.mouthX, -1, 1);
    const cheekPuff = clamp(p.cheekPuff, 0, 1);

    // Crisp zero-grey eye-close handoff: open eye stays 100% opaque all the way down to 0.11,
    // then eye_closed fades IN fully (0.11 -> 0.05) BEFORE open lashes fade OUT (0.07 -> 0.02)
    // so total black lash alpha NEVER dips to grey during handoff!
    const closeAmtL = Math.max(
      eyeLOpen < 0.11 ? clamp((0.11 - eyeLOpen) / 0.06, 0, 1) : 0,
      eyeLSmile > 0.82 && eyeLOpen < 0.28 ? clamp((eyeLSmile - 0.82) / 0.18, 0, 1) : 0,
    );
    const closeAmtR = Math.max(
      eyeROpen < 0.11 ? clamp((0.11 - eyeROpen) / 0.06, 0, 1) : 0,
      eyeRSmile > 0.82 && eyeROpen < 0.28 ? clamp((eyeRSmile - 0.82) / 0.18, 0, 1) : 0,
    );
    const openKeepL = flags.hasClosedL ? clamp(1 - Math.max(0, (closeAmtL - 0.55) / 0.45), 0, 1) : 1;
    const openKeepR = flags.hasClosedR ? clamp(1 - Math.max(0, (closeAmtR - 0.55) / 0.45), 0, 1) : 1;

    let opacity = gpu.meta.opacity;
    let cheekBlush = 0;
    let sparkleBoost = 0;

    if (role === 'eye_l_closed') opacity *= clamp(closeAmtL, 0, 1);
    else if (role === 'eye_r_closed') opacity *= clamp(closeAmtR, 0, 1);
    else if (
      role === 'eye_l_sclera' ||
      role === 'eye_l_iris' ||
      role === 'eye_l_highlight_main' ||
      role === 'eye_l_highlight_sub'
    ) {
      opacity *= flags.hasClosedL ? Math.max(0, 1 - closeAmtL * 1.15) : 1;
    } else if (role === 'eye_l_lashes_upper' || role === 'eye_l_lashes_lower') {
      opacity *= openKeepL;
    } else if (
      role === 'eye_r_sclera' ||
      role === 'eye_r_iris' ||
      role === 'eye_r_highlight_main' ||
      role === 'eye_r_highlight_sub'
    ) {
      opacity *= flags.hasClosedR ? Math.max(0, 1 - closeAmtR * 1.15) : 1;
    } else if (role === 'eye_r_lashes_upper' || role === 'eye_r_lashes_lower') {
      opacity *= openKeepR;
    } else if (role === 'eye_l_crease') {
      opacity *= Math.max(0.22, 1 - closeAmtL * 0.75);
    } else if (role === 'eye_r_crease') {
      opacity *= Math.max(0.22, 1 - closeAmtR * 0.75);
    }

    // Mutually exclusive, razor-clean mouth layer transitions (ZERO double-mouth ghosting EVER!)
    const poutScore = Math.max(mouthPucker, mouthFunnel * 0.88);
    const poutRaw = flags.hasPoutLayer ? clamp((poutScore - 0.46) / 0.12, 0, 1) : 0;
    const poutBlend = poutRaw * poutRaw * (3 - 2 * poutRaw);

    const openRaw = mouthOpenY <= 0.025 ? 0 : clamp((mouthOpenY - 0.025) / 0.055, 0, 1);
    const openAlpha = openRaw * openRaw * (3 - 2 * openRaw);
    const closedRaw = clamp((mouthOpenY - 0.015) / 0.042, 0, 1);
    const closedAlpha = 1 - closedRaw * closedRaw * (3 - 2 * closedRaw);

    if (role === 'mouth_closed') opacity *= closedAlpha;
    else if (role === 'mouth_pout') opacity *= openAlpha * poutBlend;
    else if (
      role === 'mouth_cavity' ||
      role === 'mouth_tongue' ||
      role === 'mouth_teeth' ||
      role === 'mouth_lip_open'
    ) {
      // Goes ALL the way to 0.0 when poutBlend = 1 (zero faint cavity ghost behind O/U/Surprised mouth!)
      opacity *= openAlpha * (1 - poutBlend);
      if (role === 'mouth_teeth') {
        opacity *=
          clamp((mouthOpenY - 0.12) / 0.2, 0.18, 1) * Math.max(0.2, 1 - mouthPucker * 0.65 - mouthFunnel * 0.35);
      }
    } else if (role === 'neck_shadow') {
      opacity *= clamp(0.75 - ay * 0.35, 0.3, 1);
    }

    if (role === 'head_base') {
      cheekBlush = clamp(p.cheekBlush, 0, 1);
    }
    if (
      role === 'eye_l_highlight_main' ||
      role === 'eye_r_highlight_main' ||
      role === 'eye_l_highlight_sub' ||
      role === 'eye_r_highlight_sub'
    ) {
      sparkleBoost = 0.55 + (eyeLSmile + eyeRSmile) * 0.35 + p.eyeSparkle * 0.6;
    }

    // Compute cheek UV coordinates inside head_base tight bounds for shader blush
    const cheekL = [
      clamp((lm.cheekL.x * W - B.x) / Math.max(1, B.w), 0.05, 0.95),
      clamp((lm.cheekL.y * H - B.y) / Math.max(1, B.h), 0.05, 0.95),
    ];
    const cheekR = [
      clamp((lm.cheekR.x * W - B.x) / Math.max(1, B.w), 0.05, 0.95),
      clamp((lm.cheekR.y * H - B.y) / Math.max(1, B.h), 0.05, 0.95),
    ];

    if (lm.registeredPortrait === true) {
      if (/^eye_[lr]_(sclera|iris)$/.test(role)) {
        const open = role.startsWith('eye_l') ? p.eyeLOpen : p.eyeROpen;
        opacity = gpu.meta.opacity * smooth5(open / .22);
      }
      if (role.endsWith('_closed') && role.startsWith('eye_')) opacity=gpu.meta.opacity;
      if (role==='mouth_closed') opacity=gpu.meta.opacity;
      if (role==='mouth_cavity') opacity=gpu.meta.opacity*smooth5(mouthOpenY/.11);
    }
    if (opacity <= 0.004 && flags.soloPartId !== gpu.meta.id) {
      return { opacity: 0, cheekBlush, sparkleBoost, cheekL, cheekR };
    }

    // Populate 4x4 Cubic Bezier control grid for volumetric warping
    if (role === 'head_base') {
      this.warpDx.set(this.headWarpDx);
      this.warpDy.set(this.headWarpDy);
    } else if (rear) {
      this.warpDx.fill(0);
      this.warpDy.fill(0);
      const s1 = phys.hairBack1 * 22 * scale;
      const s2 = phys.hairBack2 * 40 * scale;
      const breathFlare = breath * 5.2 * scale;
      for (let c = 0; c < 4; c++) {
        const cn = (c - 1.5) / 1.5;
        this.warpDx[4 + c] = s1 * 0.5;
        this.warpDx[8 + c] = s1 * 0.95 + cn * breathFlare * 0.5;
        this.warpDx[12 + c] = s2 + cn * breathFlare;
        this.warpDy[8 + c] = -Math.abs(s1) * 0.14;
        this.warpDy[12 + c] = -Math.abs(s2) * 0.2;
      }
    }

    // Mouth vowel shape scaling: starts from a crisp parted slit anchored on the upper lip
    const mouthScaleX = Math.max(0.52, 0.86 + mouthForm * 0.22 - mouthFunnel * 0.22 - mouthPucker * 0.28);
    const mouthScaleY = 0.12 + Math.pow(mouthOpenY, 0.86) * 0.96 + mouthFunnel * 0.12 - mouthPucker * 0.08;
    const mouthShiftX = mouthX * 7.5 * scale;

    // Click-to-bounce ("ぴょん") global hop & subtle vertical float (bodyPosY: gentle ±1.5% canvas height)
    const bounceY = phys.bounceOffsetY * H * 0.042;
    const bounceSquash = 1 + phys.bounceOffsetY * 0.032;
    const subtleFloatY = -clamp(p.bodyPosY ?? 0, -1, 1) * H * 0.015;

    const bustCx = lm.bustCenter.x * W;
    const bustCy = lm.bustCenter.y * H;
    const bustRx = Math.max(40, lm.bustCenter.w * W * 0.65);
    const bustRy = Math.max(40, lm.bustCenter.h * H * 0.65);

    const neckZoneBottom = neckY + (neckY - headPivotY) * 0.58;

    // Multi-angle Keyform Calibration + Automatic 4-Corner Bilinear Synthesis (#07 & #08)
    let kfOx = 0;
    let kfOy = 0;
    let kfScaleDelta = 0;
    const kf = gpu.meta.keyformOffsets;
    if (kf) {
      const wL = clamp(-ax, 0, 1);
      const wR = clamp(ax, 0, 1);
      const wU = clamp(ay, 0, 1);
      const wD = clamp(-ay, 0, 1);
      // Automatic bilinear 4-corner synthesis boost when diagonal (both X and Y active)
      const cornerFactor = 1 + 0.12 * (wL + wR) * (wU + wD);
      if (kf.left && wL > 0.001) {
        kfOx += (kf.left.offsetX ?? 0) * wL * cornerFactor;
        kfOy += (kf.left.offsetY ?? 0) * wL * cornerFactor;
        kfScaleDelta += ((kf.left.scale ?? 1) - 1) * wL;
      }
      if (kf.right && wR > 0.001) {
        kfOx += (kf.right.offsetX ?? 0) * wR * cornerFactor;
        kfOy += (kf.right.offsetY ?? 0) * wR * cornerFactor;
        kfScaleDelta += ((kf.right.scale ?? 1) - 1) * wR;
      }
      if (kf.up && wU > 0.001) {
        kfOx += (kf.up.offsetX ?? 0) * wU * cornerFactor;
        kfOy += (kf.up.offsetY ?? 0) * wU * cornerFactor;
        kfScaleDelta += ((kf.up.scale ?? 1) - 1) * wU;
      }
      if (kf.down && wD > 0.001) {
        kfOx += (kf.down.offsetX ?? 0) * wD * cornerFactor;
        kfOy += (kf.down.offsetY ?? 0) * wD * cornerFactor;
        kfScaleDelta += ((kf.down.scale ?? 1) - 1) * wD;
      }
    }

    // Optional user fine-tune micro-adjustment (center base + live interpolated keyform calibration!)
    const adjOx = ((gpu.meta.offsetX ?? 0) + kfOx) * scale;
    const adjOy = ((gpu.meta.offsetY ?? 0) + kfOy) * scale;
    const adjScale = clamp((gpu.meta.scale ?? 1) + kfScaleDelta, 0.72, 1.32);
    const adjPivX = gpu.meta.pivot.x * W;
    const adjPivY = gpu.meta.pivot.y * H;
    const hasPartAdj = Math.abs(adjOx) > 0.001 || Math.abs(adjOy) > 0.001 || Math.abs(adjScale - 1) > 0.0005;

    // Exploded Layer View radial separation vector (#01 素材分け live exploded preview!)
    let explodeDx = 0;
    let explodeDy = 0;
    if (flags.explodeMix > 0.002) {
      const em = flags.explodeMix * scale;
      if (fringe) {
        explodeDy = -64 * em;
        if (forelock) explodeDx = handed * 52 * em;
      } else if (role === 'ahoge') {
        explodeDy = -98 * em;
      } else if (role === 'twin_tail_r') {
        explodeDx = -72 * em;
        explodeDy = -18 * em;
      } else if (role === 'twin_tail_l') {
        explodeDx = 72 * em;
        explodeDy = -18 * em;
      } else if (role === 'hair_side_r') {
        explodeDx = -48 * em;
        explodeDy = -10 * em;
      } else if (role === 'hair_side_l') {
        explodeDx = 48 * em;
        explodeDy = -10 * em;
      } else if (role === 'ear_r') {
        explodeDx = -36 * em;
      } else if (role === 'ear_l') {
        explodeDx = 36 * em;
      } else if (role === 'arm_r') {
        explodeDx = -58 * em;
        explodeDy = 36 * em;
      } else if (role === 'arm_l') {
        explodeDx = 58 * em;
        explodeDy = 36 * em;
      } else if (role === 'skirt') {
        explodeDy = 84 * em;
      } else if (role === 'stockings') {
        explodeDy = 112 * em;
      } else if (role === 'body' || role === 'neck_shadow') {
        explodeDy = 56 * em;
      } else if (role.startsWith('eye_r_') || role === 'brow_r') {
        explodeDx = -22 * em;
        explodeDy = -16 * em;
      } else if (role.startsWith('eye_l_') || role === 'brow_l') {
        explodeDx = 22 * em;
        explodeDy = -16 * em;
      } else if (role.startsWith('mouth_')) {
        explodeDy = 14 * em;
      } else if (rear) {
        explodeDy = -36 * em;
        if (rearLock) explodeDx = handed * (outer ? 100 : 48) * em;
      }
    }

    // Helper: sample head_base 4x4 Warp displacement at any world coordinate for seamless Glue seam welding!
    const sampleHeadGlueWarp = (px, py) => {
      if (!flags.glueEnabled || !this.headBoundsRef) return [0, 0];
      const hb = this.headBoundsRef;
      const hu = clamp((px - hb.x) / Math.max(1, hb.w), 0, 1);
      const hv = clamp((py - hb.y) / Math.max(1, hb.h), 0, 1);
      return evalBezier4x4(hu, hv, this.headWarpDx, this.headWarpDy);
    };

    const portraitEye = lm.naturalEyes && role.startsWith('eye_');
    const leftEye = role.startsWith('eye_l_');
    const eye = leftEye ? lm.eyeL : lm.eyeR;
    const aperture = Math.min(1.12, leftEye ? eyeLOpen : eyeROpen);
    const binding = lm.costume;
    const cloth = binding && binding.hem > binding.waist &&
      [binding.waist,binding.hem,binding.forkX,binding.forkY,binding.tailEnd].every(Number.isFinite) &&
      binding.forkY !== binding.tailEnd ? binding : null;
    const stride = flags.stride;
    const power = flags.physicsEnabled ? clamp(p.physicsStrength,0,1.6) : 0;
    const step = stride ? Math.sin(stride.phase) * stride.speed : 0;
    const train = phys.hairBack1*.5 + phys.hairBack2*.28;
    const hemSwing = clamp(train + .22*step - .28*bodyZRad,-1,1);
    const torsoLayer = role === 'body' || (cloth && (role === 'skirt' || role === 'stockings'));
    const painted = lm.registeredPortrait === true && registeredSurface({
      lm,role,p,phys,power,W,H,B,scale,transformBodyPoint,transformHeadPoint,breath,nowSec,tracking:flags.handTracking
    });
    for (let i = 0; i < base.length; i += 2) {
      let bx = base[i];
      let by = base[i + 1];
      if (hasPartAdj) {
        bx = adjPivX + (bx - adjPivX) * adjScale + adjOx;
        by = adjPivY + (by - adjPivY) * adjScale + adjOy;
      }
      const u = uvs[i];
      const v = uvs[i + 1];
      let x = bx;
      let y = by;

      if (role === 'source') {
        out[i] = bx;
        out[i + 1] = by;
        continue;
      }
      if (painted) {
        [x,y]=painted(bx,by,u,v);
      } else if (torsoLayer) {
        if (role === 'skirt' && power) {
          const drop = smooth5((v-cloth.waist)/(cloth.hem-cloth.waist));
          const side = 2*u-1;
          const flutter = Math.sin(phys.windPhase-v*4+side*2)*p.wind;
          const spread = Math.abs(step)*.018 + Math.abs(hemSwing)*.024;
          x += power*B.w*drop*(hemSwing*.064 + side*spread + .009*flutter);
          y += power*B.w*drop*(side*hemSwing*.038 - spread*side*side + .006*flutter);
        }
        if (by < neckZoneBottom) {
          [x, y] = transformNeckPoint(x, y);
        } else {
          // Breathing chest expansion + subtle shoulder buoyancy + bust secondary spring bounce
          const chestBand = Math.sin(clamp((by - neckZoneBottom) / (H * 0.26), 0, 1) * Math.PI);
          x += (u - 0.5) * chestBand * breath * 9.8 * scale;
          y -= chestBand * breath * 2.4 * scale;
          // Graceful fallback arm-breathing sway for legacy single-layer body models without split arm_l/arm_r
          if (!flags.hasArms) {
            const sideDist = Math.abs(u - 0.5);
            if (sideDist > 0.24 && v > 0.14 && v < 0.82) {
              const armW = clamp((sideDist - 0.24) / 0.24, 0, 1);
              const armV = Math.pow(clamp((v - 0.14) / 0.58, 0, 1), 1.35);
              const isLeftSide = u > 0.5;
              const paramSwing = isLeftSide ? (p.armL ?? 0) : (p.armR ?? 0);
              const dir = isLeftSide ? 1 : -1;
              x += dir * ((breath - 0.46) * 5.2 + paramSwing * 14.0) * scale * armW * armV;
              y -= ((breath - 0.46) * 2.8 + paramSwing * 5.5) * scale * armW * armV;
            }
          }
          const dbx = (bx - bustCx) / bustRx;
          const dby = (by - bustCy) / bustRy;
          const d2 = dbx * dbx + dby * dby;
          if (d2 < 2.8) {
            const inf = Math.exp(-d2 * 1.45);
            x += phys.bustOffsetX * 36 * scale * inf;
            y += phys.bustOffsetY * 42 * scale * inf;
          }
          [x, y] = transformBodyPoint(x, y, 1, true);
        }
      } else if (role.startsWith('arm_')) {
        const isL = role.startsWith('arm_l'); // Character's Left (viewer's RIGHT)
        const sign = isL ? -1 : 1; // Outward lift: arm_l rotates CCW (-rad), arm_r rotates CW (+rad)
        const pivX = gpu.meta.pivot.x * W;
        const pivY = gpu.meta.pivot.y * H;

        // 1) Organic breathing buoyancy + active arm swing + subtle gravity/pendulum inertia
        const breathRot = (breath - 0.46) * 0.068 * sign;
        const paramArm = clamp(isL ? (p.armL ?? 0) : (p.armR ?? 0), -1, 1);
        const armPend = isL ? phys.armL : phys.armR;
        const elbow = isL ? p.elbowL : p.elbowR;
        const wrist = isL ? p.wristL : p.wristR;
        const variant = role === 'arm_l_wave' || role === 'arm_r_present';
        const elbowJoint = isL ? lm.elbowL : lm.elbowR;
        const wristJoint = isL ? lm.wristL : lm.wristR;
        const rest = isL ? lm.restArms?.left : lm.restArms?.right;
        const reach = smooth5(Math.max(paramArm * 1.6, elbow * 1.7));
        const restAngle = variant ? 0 : (rest ?? 0) * (1 - reach);
        const tuck = variant ? 0 : (elbowJoint?.tuck ?? 0) * smooth5(elbow / .5);
        const swingRot = breathRot + (paramArm * (variant ? 0.19 : 0.49) - restAngle) * sign
          + armPend * 0.095 - bodyZRad * 0.12 - tuck * sign;
        // Bend distal joints first so the shoulder transform carries the entire chain.
        // A painted raised hand already contains the elbow bend; retain its silhouette.
        if (!variant && elbowJoint?.bend && elbowJoint.x != null && elbowJoint.y != null &&
            wristJoint?.x != null && wristJoint.y != null) {
          // A foreshortened, outstretched arm bends along its painted axis.
          // Project vertices onto the forearm so the cuff stays with the hand.
          const ex = elbowJoint.x * W, ey = elbowJoint.y * H;
          const wx = wristJoint.x * W, wy = wristJoint.y * H;
          const dx = wx - ex, dy = wy - ey;
          const lengthSq = Math.max(1, dx * dx + dy * dy);
          const along = ((bx - ex) * dx + (by - ey) * dy) / lengthSq;
          const handWeight = smooth5((along - 0.7) / 0.55);
          const forearmWeight = smooth5((along + 0.57) / 1.2);
          [x, y] = rotate2D(x, y, wx, wy, sign * wrist * 0.58 * handWeight);
          // A presenting forearm reaches toward the camera. Compress the
          // sleeve along its own axis, leaving the painted palm intact.
          const depth = (elbowJoint.reach ?? 0) * smooth5(elbow / .32) * (1 - smooth5((elbow - .68) / .24));
          const shortening = depth * clamp(along, 0, 1);
          x -= dx * shortening;
          y -= dy * shortening;
          [x, y] = rotate2D(x, y, ex, ey, sign * (elbow * elbowJoint.bend + tuck) * forearmWeight);
        } else if (variant) {
          const outer = isL ? u : 1 - u;
          const hand = role === 'arm_l_wave' ? 1 - v : outer;
          const wristX = B.x + B.w * (isL ? 0.68 : 0.29);
          const wristY = B.y + B.h * (isL ? 0.34 : 0.45);
          [x, y] = rotate2D(x, y, wristX, wristY, sign * wrist * 0.42 * smooth5((hand - 0.54) / 0.24));
          const elbowTrim = isL ? p.elbowTrimL : p.elbowTrimR;
          const forearm = smooth5((outer - 0.25) / 0.4);
          const elbowX = B.x + B.w * (isL ? 0.65 : 0.51);
          const elbowY = B.y + B.h * 0.82;
          [x, y] = rotate2D(x, y, elbowX, elbowY, sign * elbowTrim * 0.45 * forearm);
        } else {
          const elbowX = B.x + B.w * (isL ? 0.56 : 0.44);
          const wristX = B.x + B.w * (isL ? 0.75 : 0.25);
          const wristWeight = smooth5((v - 0.73) / 0.16);
          [x, y] = rotate2D(x, y, wristX, B.y + B.h * 0.81, sign * wrist * 0.56 * wristWeight);
          // Bend the sleeve around a circular centreline. Rotating each ring
          // around a single hinge instead pinches the outer cuff into a point.
          const bend = sign * elbow * 2.37;
          const startY = B.y + B.h * 0.36;
          if (Math.abs(bend) > 0.0001 && by > startY) {
            const length = 0.29 * B.h;
            const radius = length / bend;
            const angle = bend * Math.min(1, (by - startY) / length);
            const along = y - Math.min(by, startY + length);
            const across = x - elbowX + radius;
            x = elbowX - radius + across * Math.cos(angle) - along * Math.sin(angle);
            y = startY + across * Math.sin(angle) + along * Math.cos(angle);
          }
        }

        // 2) Supple sleeve/wrist follow-through bend down the arm length (0 at shoulder -> smooth at cuff/hand)
        const distT = Math.pow(clamp((v - 0.08) / 0.92, 0, 1), 1.75);
        x += armPend * 7.8 * scale * distT;
        y -= (breath - 0.46) * 2.2 * scale * Math.pow(v, 0.85);

        [x, y] = rotate2D(x, y, pivX, pivY, swingRot);

        // 3) Pin shoulder socket to exact breathing-expanded torso shoulder point (zero raglan seam slip!)
        const chestBandPiv = Math.sin(clamp((pivY - neckZoneBottom) / (H * 0.26), 0, 1) * Math.PI);
        const shoulderExpandX = (isL ? 1 : -1) * chestBandPiv * breath * 3.1 * scale;
        const shoulderLiftY = -chestBandPiv * breath * 2.4 * scale;
        const [deformedShoulderX, deformedShoulderY] = transformBodyPoint(
          pivX + shoulderExpandX,
          pivY + shoulderLiftY,
          1,
          true,
        );
        const shoulderBodyRot = bodyZRad * 0.54 * Math.min(1, 0.32 + 0.68 * torsoWeightFn(pivY));
        const [rx, ry] = rotate2D(x - pivX, y - pivY, 0, 0, shoulderBodyRot);
        x = deformedShoulderX + rx;
        y = deformedShoulderY + ry;
        // Boundary Seam Glue: weld upper raglan shoulder band smoothly onto torso surface
        if (!variant && flags.glueEnabled && v < 0.18) {
          const gw = 1 - smooth5(v / 0.18);
          const chestBandV = Math.sin(clamp((by - neckZoneBottom) / (H * 0.26), 0, 1) * Math.PI);
          const [tx, ty] = transformBodyPoint(
            bx + (isL ? 1 : -1) * chestBandV * breath * 3.1 * scale,
            by - chestBandV * breath * 2.4 * scale,
            1,
            true,
          );
          x = x + (tx - x) * gw * 0.65;
          y = y + (ty - y) * gw * 0.65;
        }
      } else if (role === 'leg_l' || role === 'leg_r') {
        if (stride) {
          const phase = stride.phase + (role === 'leg_l' ? Math.PI : 0);
          const weight = smooth5(v / 0.84) * stride.speed;
          const lift = Math.max(0, Math.sin(phase));
          const knee = Math.sin(Math.PI*v) * lift * stride.speed;
          // During contact the foot moves back at the same rate as the body
          // travels forward. Ease through the air on the return stroke.
          const cycle = phase % (2*Math.PI);
          const swing = cycle < Math.PI ? -Math.cos(cycle) : 3 - 2*cycle/Math.PI;
          x += stride.facing * B.h * (.11*knee + .32*weight*swing);
          y -= lift * weight * B.h * 0.22;
          [x, y] = rotate2D(x, y, B.x + B.w / 2, B.y + B.h * 0.72,
            -stride.facing * weight * lift * 0.28);
        }
        [x, y] = transformBodyPoint(x, y);
      } else if (role === 'whale_tail') {
        // Phase delay grows from the pelvis to the flukes. Keep the root welded
        // to the body while a turn, hop or arm gesture adds secondary motion.
        const px = gpu.meta.pivot.x * W, py = gpu.meta.pivot.y * H;
        const reach = Math.max(B.w, B.h);
        const distal = smooth5(Math.hypot(bx - px, by - py) / reach);
        const weight = clamp(gpu.meta.physicsWeight ?? 1, 0, 1.5);
        const effort = Math.max(Math.abs(p.armL), Math.abs(p.armR), Math.abs(p.bodyPosY));
        const phase = nowSec * (1.25 + weight * 0.72) - distal * 1.4;
        const angle = Math.sin(phase) * (0.073 + effort * 0.12) + phys.accessory * 0.16;
        const bend = flags.physicsEnabled ? weight * distal * angle * clamp(p.physicsStrength, 0, 2) : 0;
        if (cloth && power) {
          const forkX = B.x + B.w*cloth.forkX, forkY = B.y + B.h*cloth.forkY;
          const tip = smooth5((v-cloth.forkY)/(cloth.tailEnd-cloth.forkY));
          const fin = Math.tanh((u-cloth.forkX)*14);
          const fan = .08*Math.sin(phase-.65) + .14*train + .055*step + .23*flags.tailFlick;
          [x,y] = rotate2D(x,y,forkX,forkY,power*tip*(fan*fin + train*.16));
        }
        [x, y] = rotate2D(x, y, px, py, bend - .48*distal*flags.tailFlick);
        [x, y] = transformBodyPoint(x, y);
      } else if (role === 'neck_shadow') {
        [x, y] = transformNeckPoint(x + ax * 4.8 * scale, y - ay * 4.8 * scale);
      } else if (rear) {
        const [wx, wy] = evalBezier4x4(u, v, this.warpDx, this.warpDy);
        x += wx;
        y += wy;
        if (gpu.strandWeights && flags.physicsEnabled) {
          const free = gpu.strandWeights[i/2] * smooth5((v-.19)/.78);
          const wave = Math.sin(phys.windPhase * (outer ? 1.2 : .87) - v*3.1 + handed*.73);
          const bend = (outer ? chain2 : chain1) * (outer ? .088 : .053)
            + wave * .038 * p.wind * p.physicsStrength;
          x += B.w * free * bend;
          y += B.h * free * (handed*bend*.44 + Math.abs(chain1-chain2)*.018);
        }
        [x, y] = transformHeadPoint(x, y, -0.45, -0.32, 0.04);
      } else if (role === 'twin_tail_l' || role === 'twin_tail_r') {
        const isL = role === 'twin_tail_l';
        const pivX = gpu.meta.pivot.x * W + adjOx;
        const pivY = gpu.meta.pivot.y * H + adjOy;
        const s1 = isL ? phys.twinTailL1 : phys.twinTailR1;
        const s2 = isL ? phys.twinTailL2 : phys.twinTailR2;
        // Pin the ribbon tie knot (v < 0.13) strictly to the skull crown so big head turns/tilts NEVER open a gap!
        const rootPin = Math.pow(clamp((v - 0.12) / 0.88, 0, 1), 1.38);
        const midCurve = Math.sin(v * Math.PI * 0.85) * rootPin;
        const tipCurve = Math.pow(v, 1.75) * rootPin;
        const windFlutter =
          p.wind > 0.04
            ? Math.sin(phys.windPhase * 2.1 + v * 6.5 + (isL ? 0 : 1.1)) * 4.5 * scale * p.wind * tipCurve
            : 0;
        x +=
          (s1 * 22 * midCurve + s2 * 44 * tipCurve) * scale +
          windFlutter +
          (isL ? 1 : -1) * breath * 4.8 * scale * tipCurve;
        y -= Math.abs(s2) * 8.5 * scale * tipCurve;
        [x, y] = rotate2D(x, y, pivX, pivY, s1 * 0.13 * rootPin);
        // Boundary Seam Glue: weld ribbon tie knot directly to the deformed head_base skull warp!
        if (flags.glueEnabled && v < 0.24) {
          const gw = 1 - smooth5(v / 0.24);
          const [gwx, gwy] = sampleHeadGlueWarp(pivX, pivY);
          x += gwx * gw * 0.85;
          y += gwy * gw * 0.85;
        }
        // Ribbon knot stays locked at exact skull-crown depth (+0.40, +0.36) matching front_hair crown,
        // then smoothly drapes behind shoulders (-0.36, -0.22) down the hanging tail!
        const tailNorm = clamp((v - 0.14) / 0.28, 0, 1);
        const tailBlend = tailNorm * tailNorm * (3 - 2 * tailNorm);
        const tailDepthX = (flags.glueEnabled ? 0.4 : 0.12) * (1 - tailBlend) + -0.36 * tailBlend;
        const tailDepthY = (flags.glueEnabled ? 0.36 : 0.1) * (1 - tailBlend) + -0.22 * tailBlend;
        [x, y] = transformHeadPoint(x, y, tailDepthX, tailDepthY, 0.048);
      } else if (role === 'ear_l' || role === 'ear_r') {
        const isL = role === 'ear_l'; // ear_l = viewer's RIGHT (+1), ear_r = viewer's LEFT (-1)
        const side = isL ? 1 : -1;
        // Anchor horizontal foreshortening directly on the INNER cheek-attachment edge so the ear NEVER separates!
        const anchorX = isL ? B.x : B.x + B.w;
        const attachT = isL ? 1 - u : u; // 1 at cheek attachment edge, 0 at outer ear tip
        const isNearEar = ax * side < 0;
        const earScaleX = clamp(1 - ax * side * 0.28, 0.56, 1.06);
        x = anchorX + (x - anchorX) * earScaleX;
        // Tuck near ear firmly behind head_base cheek contour (zIndex 28 < head_base 35 -> ZERO overlap, ZERO white gap!)
        const cheekTuck = -side * Math.abs(ax) * (isNearEar ? 9.5 : 5.2) * scale;
        const [gwx, gwy] = sampleHeadGlueWarp(bx, by);
        const glueW = flags.glueEnabled ? 0.65 + 0.35 * attachT : 0;
        if (lm.strandDynamics && flags.physicsEnabled) {
          const edge = smooth5(1-attachT);
          const flick = phys.accessory*.17 + p.wind*p.physicsStrength*.027*Math.sin(phys.windPhase*1.45+side*.4);
          [x,y] = rotate2D(x,y,anchorX,gpu.meta.pivot.y*H,side*edge*flick);
        }
        x += cheekTuck + gwx * glueW;
        y += gwy * glueW;
        // Match head_base cheek depth (+0.42) on the inner seam so EVERY model (painterly & cel) stays 100% sealed at ±30°!
        const outerDepthX = flags.glueEnabled ? (isNearEar ? 0.34 : 0.16) : -0.18;
        const earDepthX = outerDepthX + (0.42 - outerDepthX) * attachT;
        const earDepthY = 0.28 + 0.08 * attachT;
        [x, y] = transformHeadPoint(x, y, earDepthX, earDepthY, 0.055);
      } else if (role === 'head_base') {
        const [wx, wy] = evalBezier4x4(u, v, this.warpDx, this.warpDy);
        x += wx;
        y += wy;
        // Taper chin depth slightly so jawline stays locked over neck plug (strengthened by Glue)
        const depthTaper = flags.glueEnabled ? 1 - Math.pow(Math.max(0, (v - 0.56) / 0.44), 1.45) * 0.68 : 1;
        [x, y] = transformHeadPoint(x, y, 0.42 * depthTaper, 0.36 * depthTaper, 0.055);
      } else if (lm.sculpt && (role === 'fin_pin' || role === 'fin_pendant')) {
        // The pin rides the temple, while the suspended gem seeks gravity.
        const ax = B.x+B.w/2, ay=B.y-B.h*.28448;
        [x,y] = transformHeadPoint(x,y,.61,.56);
        if (role==='fin_pendant' && flags.physicsEnabled) {
          const [pinX,pinY]=transformHeadPoint(ax,ay,.61,.56);
          const swing=(phys.accessory*.54 + phys.hairSide2*.32 +
            .045*Math.sin(phys.windPhase*2.1-v*.6) + step*.14)*lm.sculpt.earSwing;
          [x,y]=rotate2D(x,y,pinX,pinY,clamp((swing-totalHeadRot*.84-restRoll)*power,-.62,.62));
        }
      } else if (lm.sculpt && (role==='cheek_l' || role==='cheek_r')) {
        y-=B.h*.116*(role==='cheek_l'?eyeLSmile:eyeRSmile);
        [x,y] = transformHeadPoint(x,y,.61,.58);
      } else if (role === 'nose') {
        // Highest positive foreground parallax for crisp 2.5D head turn
        [x, y] = transformHeadPoint(x, y, 0.88, 0.78, 0.04);
      } else if (portraitEye) {
        const cx = eye.x*W, cy = eye.y*H;
        const width = eye.w*W, height = eye.h*H;
        const side = leftEye ? 1 : -1;
        const eyeKind = role.slice(6);
        const closed = eyeKind === 'closed';
        const iris = eyeKind === 'iris' || eyeKind.startsWith('highlight');
        const openness = closed ? 1 : aperture;
        if (iris) {
          x += width*.108*p.eyeBallX + phys.eyeJellyX*.35*scale;
          y += -height*.13*p.eyeBallY + phys.eyeJellyY*.32*scale;
          if (lm.sculpt && eyeKind.startsWith('highlight')) {
            x-=width*.049*(p.eyeBallX+ax)*lm.sculpt.glint;
            y+=height*.075*(p.eyeBallY+ay)*lm.sculpt.glint;
          }
        } else {
          const arch = Math.max(0,1-((x-cx)/(.54*width))**2);
          const lidLine = cy + height*(.23 - .14*arch);
          y = lidLine + (y-lidLine)*openness;
          if (eyeKind === 'lashes_upper' && openness < .6)
            y += (.6-openness)*(v-.35)*height*.77;
          if (closed) y += height*(.26 - .36*(leftEye ? eyeLSmile : eyeRSmile));
        }
        x = cx + (x-cx)*(1-Math.max(0,ax*side)*.08);
        [x,y] = rotate2D(x,y,cx,cy,-restRoll+.022*side);
        [x,y] = transformHeadPoint(x,y,.72,.68,.05);
      } else if (role === 'eye_l_sclera' || role === 'eye_r_sclera') {
        const isL = role === 'eye_l_sclera';
        const openVal = isL ? eyeLOpen : eyeROpen;
        const smileVal = isL ? eyeLSmile : eyeRSmile;
        const cx = B.x + B.w * 0.5;
        // Anatomical eyelid close: upper lid sweeps down toward the STATIONARY lower lid (68% height)!
        const closeLineY = B.y + B.h * 0.68;
        const openScale = 0.04 + Math.max(0.02, openVal) * 0.96;
        y = closeLineY + (y - closeLineY) * openScale;
        if (smileVal > 0.01 && v > 0.5) {
          const arch = evalBezier1D(u, 0, 1, 1, 0);
          y -= smileVal * 4.5 * scale * arch * ((v - 0.5) / 0.5);
        }
        const side = isL ? 1 : -1; // Far eye (ax * side > 0) foreshortens horizontally on 3D turn!
        x = cx + (x - cx) * (1 - Math.max(0, ax * side) * 0.11);
        [x, y] = transformHeadPoint(x, y, 0.72, 0.68, 0.05);
      } else if (role === 'eye_l_iris' || role === 'eye_r_iris') {
        const isL = role === 'eye_l_iris';
        const openVal = isL ? eyeLOpen : eyeROpen;
        const hasSclera = isL ? flags.hasScleraL : flags.hasScleraR;
        const cx = B.x + B.w * 0.5;
        const cy = B.y + B.h * 0.5;
        const gazeX = p.eyeBallX * Math.max(7, B.w * 0.19) + phys.eyeJellyX * 1.5 * scale;
        const gazeY = -p.eyeBallY * Math.max(5, B.h * 0.14) + phys.eyeJellyY * 1.2 * scale;
        const wideShrink = openVal > 1.02 ? 1 - (openVal - 1.02) * 0.18 : 1;
        const jellySX = 1 + phys.eyeJellyX * 0.04 - phys.eyeJellyY * 0.028;
        const jellySY = 1 - phys.eyeJellyX * 0.028 + phys.eyeJellyY * 0.045;
        x = cx + (x - cx) * wideShrink * jellySX + gazeX;
        y = cy + (y - cy) * wideShrink * jellySY + gazeY;
        // If no separate sclera mask exists (fallback mode), gently squash iris during blink
        if (!hasSclera) {
          const blinkCy = B.y + B.h * 0.56;
          y = blinkCy + (y - blinkCy) * (0.08 + 0.92 * Math.min(1, openVal));
        }
        const side = isL ? 1 : -1;
        x = cx + (x - cx) * (1 - Math.max(0, ax * side) * 0.09);
        [x, y] = transformHeadPoint(x, y, 0.74, 0.69, 0.05);
      } else if (role === 'eye_l_highlight_main' || role === 'eye_r_highlight_main') {
        const isL = role === 'eye_l_highlight_main';
        const openVal = isL ? eyeLOpen : eyeROpen;
        const cx = B.x + B.w * 0.5;
        const cy = B.y + B.h * 0.5;
        const gx = p.eyeBallX * Math.max(7.5, B.w * 0.21) + phys.eyeJellyX * 4.2 * scale;
        const gy = -p.eyeBallY * Math.max(5.5, B.h * 0.15) + phys.eyeJellyY * 3.4 * scale;
        const pulse = 1 + Math.sin(nowSec * 4.2 + (isL ? 0.6 : 0)) * 0.03 * p.eyeSparkle;
        const sy = (0.68 + Math.min(1, openVal) * 0.32) * pulse;
        const sx = (1 + (1 - Math.min(1, openVal)) * 0.18) * pulse;
        x = cx + (x - cx) * sx + gx;
        y = cy + (y - cy) * sy + gy;
        const side = isL ? 1 : -1;
        x = cx + (x - cx) * (1 - Math.max(0, ax * side) * 0.09);
        [x, y] = transformHeadPoint(x, y, 0.76, 0.7, 0.05);
      } else if (role === 'eye_l_highlight_sub' || role === 'eye_r_highlight_sub') {
        const isL = role === 'eye_l_highlight_sub';
        const cx = B.x + B.w * 0.5;
        x += p.eyeBallX * Math.max(6.5, B.w * 0.18) - phys.eyeJellyX * 2.1 * scale;
        y += -p.eyeBallY * Math.max(4.8, B.h * 0.13) + phys.eyeJellyY * 2.5 * scale;
        const side = isL ? 1 : -1;
        x = cx + (x - cx) * (1 - Math.max(0, ax * side) * 0.09);
        [x, y] = transformHeadPoint(x, y, 0.75, 0.7, 0.05);
      } else if (role === 'eye_l_lashes_upper' || role === 'eye_r_lashes_upper') {
        const isL = role === 'eye_l_lashes_upper';
        const openVal = isL ? eyeLOpen : eyeROpen;
        const smileVal = isL ? eyeLSmile : eyeRSmile;
        const cx = B.x + B.w * 0.5;
        const eyeH = (isL ? lm.eyeL.h : lm.eyeR.h) * H;
        const closeT = Math.max(0, 1 - openVal);
        const wideT = Math.max(0, openVal - 1);
        // Upper lash arch sweeps cleanly down to meet the STATIONARY lower lash at 68% lower-lid line,
        // and lifts fully with wide-open surprised eyes so sclera never pokes above the upper lash!
        const arch = evalBezier1D(u, 0.48, 1.12, 1.12, 0.48);
        y += closeT * Math.max(12 * scale, eyeH * 0.58) * arch - wideT * Math.max(9.2 * scale, eyeH * 0.34) * arch;
        if (smileVal > 0.01) {
          const smileArch = evalBezier1D(u, 0.15, -0.45, -0.45, 0.15);
          y += smileVal * 3.0 * scale * smileArch;
        }
        const outerTip = Math.pow(isL ? u : 1 - u, 2.2);
        y += phys.lashWiggle * 2.8 * scale * outerTip;
        x += phys.lashWiggle * 1.0 * scale * outerTip * (isL ? 1 : -1);
        const side = isL ? 1 : -1;
        x = cx + (x - cx) * (1 - Math.max(0, ax * side) * 0.1);
        [x, y] = transformHeadPoint(x, y, 0.73, 0.69, 0.05);
      } else if (role === 'eye_l_lashes_lower' || role === 'eye_r_lashes_lower') {
        const isL = role === 'eye_l_lashes_lower';
        const smileVal = isL ? eyeLSmile : eyeRSmile;
        const cx = B.x + B.w * 0.5;
        const arch = evalBezier1D(u, 0.1, 1.0, 1.0, 0.1);
        // Anatomically accurate: lower eyelashes stay 100% STATIONARY during normal blink
        // and ONLY curve gently upward when smiling (never moves down or up with upper lid)!
        y -= smileVal * 4.2 * scale * arch;
        const side = isL ? 1 : -1;
        x = cx + (x - cx) * (1 - Math.max(0, ax * side) * 0.1);
        [x, y] = transformHeadPoint(x, y, 0.72, 0.68, 0.05);
      } else if (role === 'eye_l_crease' || role === 'eye_r_crease') {
        const isL = role === 'eye_l_crease';
        const openVal = isL ? eyeLOpen : eyeROpen;
        const smileVal = isL ? eyeLSmile : eyeRSmile;
        const cx = B.x + B.w * 0.5;
        const arch = evalBezier1D(u, 0.45, 1.05, 1.05, 0.45);
        y +=
          Math.max(0, 1 - openVal) * 10.5 * scale * arch -
          Math.max(0, openVal - 1) * 8.5 * scale * arch -
          smileVal * 1.8 * scale * arch;
        const side = isL ? 1 : -1;
        x = cx + (x - cx) * (1 - Math.max(0, ax * side) * 0.1);
        [x, y] = transformHeadPoint(x, y, 0.74, 0.7, 0.05);
      } else if (role === 'eye_l_closed' || role === 'eye_r_closed') {
        const isL = role === 'eye_l_closed';
        const smileVal = isL ? eyeLSmile : eyeRSmile;
        const cx = B.x + B.w * 0.5;
        const arch = evalBezier1D(u, 0.25, 1.08, 1.08, 0.25);
        // Align neutral closed lash right on the 68% stationary lower-lid meeting line, lifting into "^ ^" arc on smile!
        y += (1.38 - smileVal * 1.48) * 9.5 * scale * arch;
        const side = isL ? 1 : -1;
        x = cx + (x - cx) * (1 - Math.max(0, ax * side) * 0.1);
        [x, y] = transformHeadPoint(x, y, 0.73, 0.69, 0.05);
      } else if (role === 'brow_l' || role === 'brow_r') {
        const isL = role === 'brow_l';
        const byVal = isL ? p.browLY : p.browRY;
        const baVal = isL ? p.browLAngle : p.browRAngle;
        const bfVal = isL ? p.browLForm : p.browRForm;
        const cx = B.x + B.w * 0.5;
        const cy = B.y + B.h * 0.5;
        const arch = evalBezier1D(u, -0.3, 1.0, 1.0, -0.3);
        y -= bfVal * 4.2 * scale * arch;
        const tiltRad = baVal * 0.24 * (isL ? -1 : 1);
        [x, y] = rotate2D(x, y, cx, cy, tiltRad);
        y -= byVal * 11 * scale;
        [x, y] = transformHeadPoint(x, y, 0.76, 0.74, 0.05);
      } else if (role === 'mouth_closed') {
        const cx = B.x + B.w * 0.5;
        const cy = B.y + B.h * 0.5;
        const cornerCurve = evalBezier1D(u, 1.0, -0.22, -0.22, 1.0);
        const sx = Math.max(0.55, 0.94 + mouthForm * 0.18 - mouthPucker * 0.3);
        x = cx + (x - cx) * sx + mouthShiftX;
        y = cy + (y - cy) * (1 + Math.min(0.08, mouthOpenY) * 1.2) - mouthForm * 4.8 * scale * cornerCurve;
        y -= mouthX * (u - 0.5) * 5.2 * scale;
        [x, y] = transformHeadPoint(x, y, 0.76, 0.7, 0.05);
      } else if (role === 'mouth_pout') {
        const cx = B.x + B.w * 0.5;
        const cy = B.y + B.h * 0.48;
        const sx = 0.72 + mouthFunnel * 0.32 - mouthPucker * 0.16;
        const sy = 0.34 + Math.pow(mouthOpenY, 0.82) * 0.6 + mouthFunnel * 0.14 - mouthPucker * 0.12;
        x = cx + (x - cx) * sx + mouthShiftX * 0.8;
        y = cy + (y - cy) * sy;
        [x, y] = transformHeadPoint(x, y, 0.77, 0.71, 0.05);
      } else if (role === 'mouth_cavity' || role === 'mouth_lip_open') {
        const cx = B.x + B.w * 0.5;
        // Anchor opening cleanly along the upper lip (B.y + B.h * 0.24, matching LangCore)
        // so upper lip stays rock-steady under the nose while lower jaw opens downward!
        const cy = B.y + B.h * 0.24;
        const cornerCurve = evalBezier1D(u, 1.0, -0.1, -0.1, 1.0) * (1 - v * 0.65);
        x = cx + (x - cx) * mouthScaleX + mouthShiftX;
        y = cy + (y - cy) * mouthScaleY - mouthForm * 4.4 * scale * cornerCurve;
        y -= mouthX * (u - 0.5) * 4.5 * scale;
        [x, y] = transformHeadPoint(x, y, 0.76, 0.7, 0.05);
      } else if (role === 'mouth_teeth') {
        const cx = B.x + B.w * 0.5;
        const cy = B.y + B.h * 0.22;
        x = cx + (x - cx) * Math.max(0.58, mouthScaleX * 0.94) + mouthShiftX * 0.85;
        y = cy + (y - cy) * (0.45 + mouthOpenY * 0.55) - mouthForm * 1.4 * scale;
        [x, y] = transformHeadPoint(x, y, 0.76, 0.7, 0.05);
      } else if (role === 'mouth_tongue') {
        const cx = B.x + B.w * 0.5;
        const cy = B.y + B.h * 0.28;
        x = cx + (x - cx) * Math.max(0.54, mouthScaleX * 0.94) + mouthShiftX * 0.8;
        y = cy + (y - cy) * (0.24 + mouthOpenY * 0.88) + mouthOpenY * 2.5 * scale;
        [x, y] = transformHeadPoint(x, y, 0.76, 0.7, 0.05);
      } else if (role === 'hair_side_l' || role === 'hair_side_r') {
        const isL = role === 'hair_side_l';
        const pivX = gpu.meta.pivot.x * W;
        const pivY = gpu.meta.pivot.y * H;
        const rootPin = Math.pow(clamp(v, 0, 1), 0.9);
        const midCurve = Math.sin(v * Math.PI * 0.85) * rootPin;
        const tipCurve = Math.pow(v, 1.75);
        const asym = isL ? 1.05 : 0.95;
        x += (phys.hairSide1 * 16 * midCurve + phys.hairSide2 * 32 * tipCurve) * scale * asym;
        y -= Math.abs(phys.hairSide2) * 6.2 * scale * tipCurve;
        [x, y] = rotate2D(x, y, pivX, pivY, phys.hairSide1 * 0.075 * rootPin);
        if (flags.glueEnabled && v < 0.22) {
          const gw = 1 - smooth5(v / 0.22);
          const [gwx, gwy] = sampleHeadGlueWarp(bx, by);
          x += gwx * gw * 0.65;
          y += gwy * gw * 0.65;
        }
        const depthT = clamp((v - 0.1) / 0.55, 0, 1);
        const sideDepthX = 0.44 + depthT * (0.34 + ax * (isL ? 1 : -1) * 0.12);
        const sideDepthY = 0.38 + depthT * 0.38;
        [x, y] = transformHeadPoint(x, y, sideDepthX, sideDepthY, 0.05);
      } else if (fringe) {
        const bend = Math.pow(Math.max(0, (v - 0.2) / 0.8), 1.65);
        if (forelock && gpu.strandWeights && flags.physicsEnabled) {
          const free = gpu.strandWeights[i/2] * smooth5((v-.39)/.56);
          const sway = phys.hairSide2*.062 + Math.sin(phys.windPhase*1.4-v*2.3+handed*.65)*p.wind*p.physicsStrength*.022;
          x += B.w * free * sway;
          y += B.h * free * handed * sway * .43;
        }
        x += phys.hairFront * 16 * scale * bend;
        y -= Math.abs(phys.hairFront) * 3.0 * scale * bend;
        // Subtle spherical 4x4 wrap inherited from head warp so bangs curve organically on 3D diagonal turns
        const [hwx, hwy] = sampleHeadGlueWarp(bx, by);
        x += hwx * 0.28;
        y += hwy * 0.22;
        // Top crown hugs skull depth (+0.40, +0.36) so it NEVER separates from twin-tails or ears;
        // front bang tips smoothly project forward (+0.84, +0.78) for lush 2.5D parallax!
        const bangNorm = clamp((v - 0.22) / 0.55, 0, 1);
        const bangT = bangNorm * bangNorm * (3 - 2 * bangNorm);
        const fhDepthX = 0.4 + bangT * 0.44;
        const fhDepthY = 0.36 + bangT * 0.42;
        [x, y] = transformHeadPoint(x, y, fhDepthX, fhDepthY, 0.05);
      } else if (role === 'ahoge') {
        const pivX = gpu.meta.pivot.x * W;
        const pivY = gpu.meta.pivot.y * H;
        const tip = lm.strandDynamics ? smooth5((pivX-bx)/B.w*1.1+(pivY-by)/B.h*.36) : 1-v;
        if (lm.strandDynamics && flags.physicsEnabled) {
          const flex = phys.ahoge*.20 + Math.sin(phys.windPhase*1.73-tip*2)*p.wind*p.physicsStrength*.061;
          y += B.h * flex * tip * 1.25;
          x += B.w * flex * Math.sin(tip*Math.PI) * .36;
        }
        x += phys.ahoge * 14 * scale * tip * tip;
        [x, y] = rotate2D(x, y, pivX, pivY, phys.ahoge * 0.42 * tip);
        // Root at v=1 locks directly to skull crown (+0.40, +0.36)
        [x, y] = transformHeadPoint(x, y, 0.4 + tip * 0.16, 0.36 + tip * 0.24, 0.045);
      } else {
        // Generic accessory or imported custom PSD layer
        if (gpu.meta.physicsWeight > 0.05) {
          const tip = Math.pow(v, 1.5);
          x += phys.accessory * 22 * scale * tip * gpu.meta.physicsWeight;
        }
        if (gpu.meta.followHead >= 0.5) {
          [x, y] = transformHeadPoint(x, y, gpu.meta.depth, gpu.meta.depth * 0.85, 0.05);
        } else {
          [x, y] = transformBodyPoint(x, y, 1, true);
        }
      }

      // Global click bounce elastic hop + subtle vertical body float + optional Exploded View offset
      y = H * 0.95 + (y - H * 0.95) * bounceSquash + bounceY + subtleFloatY + explodeDy;
      if (flags.crouch) {
        const leg = role === 'leg_l' || role === 'leg_r';
        const flex = leg ? smooth5(v) : 0;
        y += flags.crouch * H * .105 * (1 - flex);
        if (leg) x += (role === 'leg_l' ? 1 : -1) * H * .05 * flex * flags.crouch;
      }
      x += explodeDx;

      out[i] = x;
      out[i + 1] = y;
    }

    return { opacity, cheekBlush, sparkleBoost, cheekL, cheekR };
  }

  dispose() {
    if (this.contacts) this.disposePart(this.contacts);
    for (const gpu of this.partCache.values()) {
      this.disposePart(gpu);
    }
    this.partCache.clear();
    if (this.deformerPosBuffer) this.gl.deleteBuffer(this.deformerPosBuffer);
    if (this.deformerUvBuffer) this.gl.deleteBuffer(this.deformerUvBuffer);
    this.gl?.deleteProgram(this.program);
  }
}
