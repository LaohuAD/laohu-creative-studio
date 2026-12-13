// Adapted from Return7-T/nano-live2d-studio (MIT, see LICENSE)
import { JSZip, readPsd, writePsd } from "./psd-zip.js";
function triggerDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4e3);
}
async function urlToBlob(url) {
  const res = await fetch(url);
  return res.blob();
}
function loadImage(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error(`Unable to load image: ${src}`));
    img.src = src;
  });
}
function safeFileName(name) {
  return name.replace(/[\\/:*?"<>|\s]+/g, "_").slice(0, 48) || "avatar";
}
async function exportRigBundleZip(model) {
  const zip = new JSZip();
  const partsFolder = zip.folder("parts");
  const manifestParts = [];
  const sorted = [...model.parts].sort((a, b) => a.zIndex - b.zIndex);
  for (const [index,part] of sorted.entries()) {
    const filename = `${String(index).padStart(2, "0")}_${safeFileName(part.id)}.png`;
    const blob = await urlToBlob(part.imageUrl);
    partsFolder.file(filename, blob);
    manifestParts.push({
      ...part,
      imageUrl: `parts/${filename}`
    });
  }
  try {
    const srcBlob = await urlToBlob(model.sourceImageUrl);
    zip.file("source.png", srcBlob);
  } catch {
  }
  const manifest = {
    schema: "nanolive2d/v1",
    id: model.id,
    name: model.name,
    version: model.version,
    width: model.width,
    height: model.height,
    createdWith: model.createdWith,
    createdAt: model.createdAt,
    modelNote: model.modelNote,
    landmarks: model.landmarks,
    parts: manifestParts
  };
  zip.file("rig.model.json", JSON.stringify(manifest, null, 2));
  const outBlob = await zip.generateAsync({ type: "blob" });
  triggerDownload(outBlob, `${safeFileName(model.name)}_nanolive2d.zip`);
}
async function exportLayeredPsd(model) {
  const W = model.width || 864;
  const H = model.height || 1152;
  const sorted = [...model.parts].sort((a, b) => a.zIndex - b.zIndex);
  const children = [];
  for (const part of sorted) {
    const img = await loadImage(part.imageUrl);
    const left = Math.round(part.bounds.x);
    const top = Math.round(part.bounds.y);
    const w = Math.max(1, Math.round(part.bounds.w || img.naturalWidth));
    const h = Math.max(1, Math.round(part.bounds.h || img.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(img, 0, 0, w, h);
    children.push({
      name: `${part.id} | ${part.name}`,
      left,
      top,
      right: left + w,
      bottom: top + h,
      opacity: part.opacity,
      hidden: !part.visible,
      clipping: Boolean(part.clipBy),
      canvas
    });
  }
  const psd = {
    width: W,
    height: H,
    channels: 4,
    bitsPerChannel: 8,
    children
  };
  const buffer = writePsd(psd);
  const blob = new Blob([buffer], { type: "application/octet-stream" });
  triggerDownload(blob, `${safeFileName(model.name)}_live2d.psd`);
}
function inferRoleFromLayerName(name) {
  const n = name.toLowerCase();
  if (n.includes("back_hair") || n.includes("\u540E\u53D1") || n.includes("\u5F8C\u308D\u9AEA"))
    return { role: "back_hair", group: "hair", zIndex: 10, depth: -0.55 };
  if (n.includes("twin_tail_r") || n.includes("\u53F3\u53CC\u9A6C\u5C3E"))
    return { role: "twin_tail_r", group: "hair", zIndex: 14, depth: -0.42 };
  if (n.includes("twin_tail_l") || n.includes("\u5DE6\u53CC\u9A6C\u5C3E"))
    return { role: "twin_tail_l", group: "hair", zIndex: 15, depth: -0.42 };
  if (n.includes("neck_shadow") || n.includes("\u9888\u5F71"))
    return { role: "neck_shadow", group: "body", zIndex: 22, depth: -0.06 };
  if (n.includes("body") || n.includes("\u8EAB\u4F53") || n.includes("\u670D") || n.includes("\u8863"))
    return { role: "body", group: "body", zIndex: 20, depth: -0.1 };
  if (n.includes("ear_r") || n.includes("\u53F3\u8033"))
    return { role: "ear_r", group: "head", zIndex: 28, depth: -0.32 };
  if (n.includes("ear_l") || n.includes("\u5DE6\u8033"))
    return { role: "ear_l", group: "head", zIndex: 29, depth: -0.32 };
  if (n.includes("head_base") || n.includes("face_base") || n.includes("\u8138") || n.includes("\u9854"))
    return { role: "head_base", group: "head", zIndex: 35, depth: 0.05 };
  if (n.includes("nose") || n.includes("\u9F3B"))
    return { role: "nose", group: "face", zIndex: 38, depth: 0.88 };
  if (n.includes("eye_r_sclera") || n.includes("\u53F3\u773C") && n.includes("\u767D"))
    return { role: "eye_r_sclera", group: "face", zIndex: 42, depth: 0.72 };
  if (n.includes("eye_l_sclera") || n.includes("\u5DE6\u773C") && n.includes("\u767D"))
    return { role: "eye_l_sclera", group: "face", zIndex: 43, depth: 0.72 };
  if (n.includes("eye_r_iris") || n.includes("\u53F3\u773C\u8679\u819C") || n.includes("\u53F3\u77B3"))
    return { role: "eye_r_iris", group: "face", zIndex: 44, depth: 0.74 };
  if (n.includes("eye_l_iris") || n.includes("\u5DE6\u773C\u8679\u819C") || n.includes("\u5DE6\u77B3"))
    return { role: "eye_l_iris", group: "face", zIndex: 45, depth: 0.74 };
  if (n.includes("eye_r_highlight_main"))
    return { role: "eye_r_highlight_main", group: "face", zIndex: 48, depth: 0.76 };
  if (n.includes("eye_l_highlight_main"))
    return { role: "eye_l_highlight_main", group: "face", zIndex: 49, depth: 0.76 };
  if (n.includes("eye_r_lashes") || n.includes("\u53F3\u773C") && n.includes("\u776B"))
    return { role: "eye_r_lashes_upper", group: "face", zIndex: 52, depth: 0.75 };
  if (n.includes("eye_l_lashes") || n.includes("\u5DE6\u773C") && n.includes("\u776B"))
    return { role: "eye_l_lashes_upper", group: "face", zIndex: 53, depth: 0.75 };
  if (n.includes("eye_r_closed") || n.includes("\u53F3") && n.includes("\u95ED\u773C"))
    return { role: "eye_r_closed", group: "face", zIndex: 56, depth: 0.74 };
  if (n.includes("eye_l_closed") || n.includes("\u5DE6") && n.includes("\u95ED\u773C"))
    return { role: "eye_l_closed", group: "face", zIndex: 57, depth: 0.74 };
  if (n.includes("mouth_cavity") || n.includes("\u53E3\u8154"))
    return { role: "mouth_cavity", group: "face", zIndex: 60, depth: 0.76 };
  if (n.includes("mouth_tongue") || n.includes("\u820C"))
    return { role: "mouth_tongue", group: "face", zIndex: 61, depth: 0.76 };
  if (n.includes("mouth_teeth") || n.includes("\u7259"))
    return { role: "mouth_teeth", group: "face", zIndex: 62, depth: 0.76 };
  if (n.includes("mouth_pout") || n.includes("\u561F\u5634"))
    return { role: "mouth_pout", group: "face", zIndex: 64, depth: 0.77 };
  if (n.includes("mouth_closed") || n.includes("\u95ED\u53E3") || n.includes("\u5634"))
    return { role: "mouth_closed", group: "face", zIndex: 65, depth: 0.76 };
  if (n.includes("brow_r") || n.includes("\u53F3\u7709"))
    return { role: "brow_r", group: "face", zIndex: 68, depth: 0.76 };
  if (n.includes("brow_l") || n.includes("\u5DE6\u7709"))
    return { role: "brow_l", group: "face", zIndex: 69, depth: 0.76 };
  if (n.includes("hair_side_r") || n.includes("\u53F3\u4FA7\u53D1"))
    return { role: "hair_side_r", group: "hair", zIndex: 72, depth: 0.8 };
  if (n.includes("hair_side_l") || n.includes("\u5DE6\u4FA7\u53D1"))
    return { role: "hair_side_l", group: "hair", zIndex: 73, depth: 0.8 };
  if (n.includes("front_hair") || n.includes("bangs") || n.includes("\u5218\u6D77") || n.includes("\u524D\u9AEA"))
    return { role: "front_hair", group: "hair", zIndex: 76, depth: 0.88 };
  if (n.includes("ahoge") || n.includes("\u5446\u6BDB"))
    return { role: "ahoge", group: "hair", zIndex: 78, depth: 0.9 };
  return { role: "custom", group: "accessory", zIndex: 80, depth: 0.5 };
}
async function importAvatarFile(file) {
  const lower = file.name.toLowerCase();
  if (lower.endsWith(".psd")) {
    const ab = await file.arrayBuffer();
    const psd = readPsd(ab);
    const W = psd.width || 864;
    const H = psd.height || 1152;
    const flatLayers = [];
    const walk = (layers) => {
      if (!layers) return;
      for (const l of layers) {
        if (l.children && l.children.length > 0) walk(l.children);
        else if (l.canvas) flatLayers.push(l);
      }
    };
    walk(psd.children);
    const parts2 = [];
    const compositeCanvas = document.createElement("canvas");
    compositeCanvas.width = W;
    compositeCanvas.height = H;
    const compCtx = compositeCanvas.getContext("2d");
    flatLayers.forEach((layer, idx) => {
      if (!layer.canvas) return;
      const left = layer.left ?? 0;
      const top = layer.top ?? 0;
      const w = layer.canvas.width;
      const h = layer.canvas.height;
      if (!layer.hidden) {
        compCtx.globalAlpha = layer.opacity ?? 1;
        compCtx.drawImage(layer.canvas, left, top);
        compCtx.globalAlpha = 1;
      }
      const cleanName = (layer.name || `layer_${idx}`).trim();
      const guessed = inferRoleFromLayerName(cleanName);
      const arm = cleanName.match(/^arm_[lr](?:_wave|_present)?\b/);
      if (arm) {
        guessed.role = arm[0];
        guessed.group = "body";
      }
      const key = cleanName.split("|")[0].trim();
      if (/^(eye_[lr]_(sclera|iris|lashes_upper|lashes_lower|crease|closed|highlight_main|highlight_sub)|mouth_(cavity|closed|pout|teeth|tongue|lip_open))$/.test(key)) {
        guessed.role = key;
        guessed.group = "face";
      }
      const preferredId = cleanName.includes("|") ? key : guessed.role;
      const id = preferredId === "custom" || parts2.some(part => part.id === preferredId)
        ? `psd_${idx}_${guessed.role}` : preferredId;
      parts2.push({
        id,
        name: cleanName.includes("|") ? cleanName.split("|")[1].trim() : cleanName,
        role: guessed.role,
        group: guessed.group,
        imageUrl: layer.canvas.toDataURL("image/png"),
        zIndex: idx,
        visible: !layer.hidden,
        opacity: layer.opacity ?? 1,
        depth: guessed.depth,
        pivot: arm ? undefined : { x: (left + w * 0.5) / W, y: (top + h * 0.5) / H },
        bounds: { x: left, y: top, w, h },
        meshCols: guessed.group === "face" ? 8 : 14,
        meshRows: guessed.group === "face" ? 6 : 14,
        physicsWeight: guessed.group === "hair" ? 0.75 : 0,
        followHead: guessed.group === "body" ? 0.08 : 1,
        clipBy: guessed.role === "eye_l_iris" || guessed.role === "eye_l_highlight_main" ? "eye_l_sclera" : guessed.role === "eye_r_iris" || guessed.role === "eye_r_highlight_main" ? "eye_r_sclera" : guessed.role === "mouth_teeth" || guessed.role === "mouth_tongue" ? "mouth_cavity" : void 0,
        fullCanvas: false,
        source: "psd-import"
      });
    });
    return {
      id: `psd-${Date.now()}`,
      name: file.name.replace(/\.psd$/i, ""),
      version: "1.0.0-psd",
      sourceImageUrl: compositeCanvas.toDataURL("image/png"),
      width: W,
      height: H,
      parts: parts2,
      landmarks: {},
      createdWith: "psd-import",
      createdAt: Date.now(),
      modelNote: `\u4ECE\u5206\u5C42 PSD \u81EA\u52A8\u5BFC\u5165\u5E76\u7ED1\u5B9A\uFF08\u5171 ${parts2.length} \u5C42\uFF09`
    };
  }
  const zip = await JSZip.loadAsync(file);
  const manifestFile = zip.file("rig.model.json") || zip.file("rig.json");
  if (!manifestFile) {
    throw new Error("\u538B\u7F29\u5305\u5185\u672A\u627E\u5230 rig.model.json\uFF0C\u8BF7\u786E\u8BA4\u662F\u5426\u4E3A\u6709\u6548\u7684 Live2D \u8D44\u4EA7\u5305\u3002");
  }
  const manifest = JSON.parse(await manifestFile.async("string"));
  let sourceImageUrl = "";
  const srcEntry = zip.file("source.png");
  if (srcEntry) {
    const b64 = await srcEntry.async("base64");
    sourceImageUrl = `data:image/png;base64,${b64}`;
  }
  const parts = [];
  for (const p of manifest.parts || []) {
    const pathInZip = String(p.imageUrl || p.src || "").replace(/^\.\//, "");
    const entry = zip.file(pathInZip);
    if (!entry) throw new Error("\u7F3A\u5C11\u90E8\u4EF6\u6587\u4EF6 " + pathInZip);
    const b64 = await entry.async("base64");
    parts.push({
      ...p,
      imageUrl: `data:image/png;base64,${b64}`
    });
  }
  return {
    id: manifest.id || `zip-${Date.now()}`,
    name: manifest.name || file.name.replace(/\.zip$/i, ""),
    version: manifest.version || "1.0.0",
    sourceImageUrl: sourceImageUrl || parts[0]?.imageUrl || "",
    width: manifest.width || 864,
    height: manifest.height || 1152,
    parts,
    landmarks: manifest.landmarks,
    createdWith: manifest.createdWith || "nano-banana-3",
    createdAt: manifest.createdAt || Date.now(),
    modelNote: manifest.modelNote
  };
}
export {
  exportLayeredPsd,
  exportRigBundleZip,
  importAvatarFile
};
