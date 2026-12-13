"""One saved rig per Studio project. All image bytes stay in the shared media store."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from threading import RLock
from typing import Annotated, Literal, get_args
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field, field_validator

from studio_projects import _guard_local_write, _raise_store_error, is_local_client, now_ms


PARAMETER_GROUPS = json.loads((Path(__file__).parent / "static/live2d/parameters.json").read_text(encoding="utf-8"))
PARAMETER_LIMITS = {key: item[2:] for group in PARAMETER_GROUPS.values() for key, item in group["items"].items()}
WindowKind = Literal["desktop", "preview", "pip"]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    pose: str = Field(default="idle", pattern="^(idle|wave|explain|present|pointLeft|pointRight|nod|shake|tilt|talk|breeze|bounce)$")
    expression: str = Field(default="neutral", pattern="^(neutral|happy|sad|angry|surprised|wink|shy_puff|sleepy|smirk)$")
    intensity: float = Field(1, ge=0, le=1)
    zoom: float = Field(1, ge=.2, le=5)
    panX: float = Field(0, ge=-2, le=2)
    panY: float = Field(0, ge=-2, le=2)
    armL: float = Field(0, ge=-1, le=1)
    armR: float = Field(0, ge=-1, le=1)
    elbowL: float = Field(0, ge=-1, le=1)
    elbowR: float = Field(0, ge=-1, le=1)
    wristL: float = Field(0, ge=-1, le=1)
    wristR: float = Field(0, ge=-1, le=1)
    breathing: bool = True
    autoBlink: bool = True
    sway: bool = True
    physics: bool = True
    glueEnabled: bool = True
    clippingMasksEnabled: bool = True
    dynamicDrawOrder: bool = True
    bangsShadow: bool = True
    eyeThroughBangs: bool = False
    blinkRate: float = Field(1, ge=.25, le=3)
    headGain: float = Field(1.15, ge=.1, le=2)
    expressionGain: float = Field(1.15, ge=.1, le=2)
    smoothing: float = Field(.4, ge=0, le=1)
    overrides: dict[str, float] = Field(default_factory=dict)

    @field_validator("overrides")
    @classmethod
    def validate_overrides(cls, values):
        for key, value in values.items():
            if key not in PARAMETER_LIMITS:
                raise ValueError(f"未知角色参数 {key}")
            low, high = PARAMETER_LIMITS[key]
            if not low <= value <= high:
                raise ValueError(f"{key} 取值范围 {low} 至 {high}")
        return values


class KeyformOffset(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    offsetX: float | None = None
    offsetY: float | None = None
    scale: float | None = Field(None, ge=0.72, le=1.32)


class DynamicOrder(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    param: Literal["angleX", "angleY"]
    direction: Literal["gt", "lt"]
    threshold: float
    zOffset: int


UVCoordinate = Annotated[float, Field(ge=0, le=1)]


class Layer(KeyformOffset):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)
    id: str = Field(min_length=1, max_length=160)
    media_id: str
    name: str = Field(default="", max_length=200)
    role: str = Field(default="custom", max_length=100)
    group: str | None = None
    bounds: dict[str, float]
    pivot: dict[str, float] | None = None
    zIndex: int | None = None
    dynamicZ: DynamicOrder | None = None
    opacity: float = Field(1, ge=0, le=1)
    visible: bool = True
    meshCols: int | None = Field(None, ge=1, le=100)
    meshRows: int | None = Field(None, ge=1, le=100)
    depth: float | None = None
    followHead: float | None = None
    physicsWeight: float | None = None
    clipBy: str | None = None
    invertMask: bool | None = None
    keyformOffsets: dict[Literal["left", "right", "up", "down"], KeyformOffset] | None = None
    fullCanvas: bool = False
    outline: list[tuple[UVCoordinate, UVCoordinate]] | None = Field(None, min_length=3, max_length=256)


Paint = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


BoneName = Literal["head", "neck", "spine", "hips", "leftUpperArm", "leftLowerArm", "leftHand",
                   "rightUpperArm", "rightLowerArm", "rightHand", "leftUpperLeg", "leftLowerLeg",
                   "leftFoot", "rightUpperLeg", "rightLowerLeg", "rightFoot"]


class LayeredPet(BaseModel):
    """Complete independent texture set. Never guess the coordinate system of a new form."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    width: int = Field(ge=1, le=16384)
    height: int = Field(ge=1, le=16384)
    layers: list[Layer] = Field(min_length=2, max_length=256)
    landmarks: dict[str, dict[str, float] | bool] | None = None
    settings: Settings | None = None

    @field_validator("layers")
    @classmethod
    def layer_ids(cls, parts):
        keys = {part.id for part in parts}
        if len(keys) != len(parts):
            raise ValueError("桌宠部件编号重复")
        for part in parts:
            if part.clipBy and (part.clipBy not in keys or part.clipBy == part.id):
                raise ValueError("桌宠裁剪需要引用同一形态的其他部件")
        return parts


class PetModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    model_id: str | None = Field(None, pattern=r"^mat_[a-zA-Z0-9_-]+$", max_length=96)
    poster_id: str | None = Field(None, max_length=96)
    rig: LayeredPet | None = None
    outfit: Literal["basic", "jacket", "dress"] = "basic"
    hairStyle: Literal["short", "long", "bob"] = "short"
    headScale: float = Field(1, ge=.8, le=1.2)
    bodyScale: float = Field(1, ge=.8, le=1.2)
    modelScale: float = Field(1, ge=.8, le=1.15)
    yawOffset: float = Field(0, ge=-3.142, le=3.142)
    boneMap: dict[BoneName, Annotated[str, Field(min_length=1, max_length=96)]] = Field(default_factory=dict)
    hairColor: Paint = "#6d747d"
    outfitColor: Paint = "#81909f"
    accentColor: Paint = "#bdc8cb"
    skinColor: Paint = "#e5ded3"



class CharacterSheet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    media_id: str = Field(max_length=96)
    title: str = Field(min_length=1, max_length=64)
    credit: str = Field(min_length=1, max_length=100)
    source: str = Field(pattern=r"^https://[a-zA-Z0-9.-]+(?:/[^\s]*)?$", max_length=512)


def validate_pet_model(path):
    """Only embedded glTF 2.0. The renderer must never fetch a model's sidecar URLs."""
    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            header = stream.read(20)
            length = int.from_bytes(header[12:16], "little")
            if (header[:8] != b"glTF\x02\0\0\0" or header[16:20] != b"JSON"
                    or not 20 < size <= 64 * 1024**2 or size != int.from_bytes(header[8:12], "little")
                    or not 0 < length <= min(size-20, 8 * 1024**2)):
                raise ValueError
            doc = json.loads(stream.read(length))
            if (doc["asset"]["version"] != "2.0" or not doc["meshes"] or not doc["nodes"]
                    or any("uri" in entry for key in ("buffers", "images") for entry in doc.get(key, []))):
                raise ValueError
    except (AttributeError, OSError, KeyError, TypeError, ValueError, RecursionError) as exc:
        raise HTTPException(422, "请使用含网格且贴图、缓冲区均内嵌的 GLB 2.0 模型（最大 64 MB）") from exc


class AvatarUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    expected_revision: int = Field(ge=1, strict=True)
    source_id: str | None = None
    audio_id: str | None = None
    layers: list[Layer] | None = Field(None, max_length=256)
    width: int | None = Field(None, ge=1, le=16384)
    height: int | None = Field(None, ge=1, le=16384)
    landmarks: dict[str, dict[str, float] | bool] | None = None
    settings: Settings | None = None
    pet: PetModel | None = None
    references: dict[Literal["presenter", "pet"], CharacterSheet | None] | None = None


class Live2DStore:
    def __init__(self, projects, storage):
        self.projects = projects
        self.storage = storage

    def get(self, project_id):
        try:
            return self.projects.read_live2d_record(project_id)
        except Exception as exc:
            _raise_store_error(exc)

    def image(self, mid):
        if mid.startswith("mat_"):
            path, url = self.storage.material_path(mid), self.storage.material_url(mid)
        elif mid.startswith("res_"):
            path, url = self.storage.result_path(mid), self.storage.result_url(mid)
        else:
            raise HTTPException(422, "请使用素材库图片 ID 或生成结果 ID")
        if not path:
            raise HTTPException(422, "角色图片已不可用，请在素材库核对")
        try:
            with Image.open(path) as image:
                size = image.size
                image.verify()
        except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
            raise HTTPException(422, "角色需要可读取的图片") from exc
        return url, size

    def audio_url(self, mid):
        if mid.startswith("mat_"):
            item = self.storage.get_material(mid)
            path, url = self.storage.material_path(mid), self.storage.material_url(mid)
        elif mid.startswith("res_"):
            item = self.storage.get_result(mid)
            path, url = self.storage.result_path(mid), self.storage.result_url(mid)
        else:
            raise HTTPException(422, "请使用素材库音频 ID 或配音结果 ID")
        if not path or not item or item.get("kind") != "audio":
            raise HTTPException(422, "请在素材库核对配音文件与类型")
        return url

    def layer(self, layer):
        bounds = layer.bounds
        if not {"x", "y", "w", "h"} <= bounds.keys() or min(bounds["w"], bounds["h"]) <= 0:
            raise HTTPException(422, "请核对部件位置和宽高")
        url, _ = self.image(layer.media_id)
        return {**layer.model_dump(exclude_none=True), "url": url}

    def put(self, project_id, change, *, run_id="", original_source=None):
        with self.projects.lock, self.storage._lock:
            record = self.get(project_id)
            rig = record["live2d"]
            if run_id and run_id in rig.get("applied_runs", []):
                return record
            if record["revision"] != change.expected_revision or (
                original_source is not None and (rig.get("source_id") or "") != original_source
            ):
                raise HTTPException(409, {"message": "角色已更新，请重新核对立绘和部件后再保存",
                                          "revision": record["revision"]})
            if change.source_id is not None and change.source_id != rig.get("source_id"):
                url, (width, height) = self.image(change.source_id)
                rig.update(source_id=change.source_id, source_url=url, width=width, height=height, layers=[])
                rig.pop("landmarks", None)
                rig.pop("assembling", None)
            if change.layers is not None:
                if not rig.get("source_id"):
                    raise HTTPException(422, "请先指定角色立绘")
                if len({item.id for item in change.layers}) != len(change.layers):
                    raise HTTPException(422, "部件编号重复")
                existing = {part["id"]: part for part in rig["layers"]}
                layers = []
                for item in change.layers:
                    previous = existing.get(item.id)
                    if previous and previous.get("media_id") == item.media_id:
                        parts = item.model_dump(exclude_none=True)
                        if parts == {k:v for k,v in previous.items() if k != "url"}:
                            layers.append(previous)
                            continue
                    layers.append(self.layer(item))
                building = not rig["layers"] or rig.get("assembling")
                rig["layers"] = layers
                rig.pop("assembling", None)
                if run_id and building:
                    roles = {layer["role"] for layer in layers}
                    if not {"body", "head_base", "mouth_closed", "eye_l_iris", "eye_r_iris"} <= roles:
                        rig["assembling"] = True
                if change.landmarks is not None:
                    rig["landmarks"] = change.landmarks
                if change.width and change.height:
                    rig.update(width=change.width, height=change.height)
            elif change.width or change.height or change.landmarks is not None:
                raise HTTPException(422, "尺寸和绑定点请随完整部件保存")
            if "audio_id" in change.model_fields_set:
                if change.audio_id is None:
                    rig.pop("audio_id", None)
                    rig.pop("audio_url", None)
                else:
                    rig.update(audio_id=change.audio_id, audio_url=self.audio_url(change.audio_id))
            if change.references:
                sheets = rig.setdefault("references", {})
                for role, sheet in change.references.items():
                    if sheet is None:
                        sheets.pop(role, None)
                    else:
                        url, _ = self.image(sheet.media_id)
                        sheets[role] = {**sheet.model_dump(), "url": url}
                if not sheets:
                    rig.pop("references")
            if "pet" in change.model_fields_set:
                if change.pet is None:
                    rig.pop("pet", None)
                else:
                    pet = {**rig.get("pet", {}), **change.pet.model_dump(exclude_unset=True)}
                    if "rig" in change.pet.model_fields_set:
                        if change.pet.rig is None:
                            pet.pop("rig", None)
                        else:
                            if pet.get("model_id"):
                                raise HTTPException(422, "桌宠只能使用一种动态模型，切换前请显式解除原模型")
                            pet["rig"]["layers"] = [self.layer(part) for part in change.pet.rig.layers]
                    elif pet.get("rig"):
                        if pet.get("model_id"):
                            raise HTTPException(422, "桌宠已有分层模型，切换时请显式指定 rig 为 null")
                        if pet.get("poster_id") != rig["pet"].get("poster_id"):
                            raise HTTPException(422, "新立绘需要同时更新桌宠分层模型，或显式指定 rig 为 null")
                    pet.pop("posterUrl", None)
                    if poster := pet.get("poster_id"):
                        pet["posterUrl"], _ = self.image(poster)
                    pet.pop("modelUrl", None)
                    if mid := pet.get("model_id"):
                        validate_pet_model(self.storage.material_path(mid))
                        pet["modelUrl"] = self.storage.material_url(mid)
                    rig["pet"] = pet
            if change.settings:
                rig["settings"] = {**rig.get("settings", {}), **change.settings.model_dump(exclude_unset=True)}
            if run_id:
                rig.setdefault("applied_runs", []).append(run_id)
            record.update(revision=record["revision"] + 1, updated_at=now_ms())
            try:
                return self.projects.write_live2d_record(record)
            except Exception as exc:
                _raise_store_error(exc)

    def associate_generation(self, project_id, *, run_id, accepted_revision, purpose, media, source_id):
        if purpose == "portrait":
            change = AvatarUpdate(expected_revision=accepted_revision, source_id=media["media_id"])
        elif purpose == "part":
            layers = list(self.get(project_id)["live2d"]["layers"])
            index = next((i for i, part in enumerate(layers) if part["id"] == media["id"]), len(layers))
            layers[index:index+1] = [media]
            change = AvatarUpdate(expected_revision=accepted_revision, layers=layers)
        else:
            raise HTTPException(422, "未知角色生成用途")
        return self.put(project_id, change, run_id=run_id, original_source=source_id or "")


class DesktopSession:
    """The native window owns click-through state, including changes made from its tray."""

    def __init__(self, socket):
        self.socket = socket
        self.locked = False
        self.shortcut = False
        self.size = {}
        self.resize_seq = 0
        self.resize_ack = None
        self.changed = asyncio.Event()
        self.commands = asyncio.Lock()

    def update(self, packet):
        self.locked = packet.get("locked") is True
        self.shortcut = packet.get("shortcut") is True
        fields = ("width", "height", "maxWidth")
        if all(type(packet.get(key)) is int and packet[key] > 0 for key in fields):
            self.size = {key: packet[key] for key in fields}
            if "resizeId" in packet:
                self.resize_ack = packet["resizeId"]
        self.changed.set()


class DesktopWindows:
    def __init__(self, root):
        self.root = Path(root)
        self.windows = {}
        self.lock = RLock()

    def saved_pet_width(self, project_id):
        # Read the same per-avatar size as the native window. The display's
        # work-area limit is applied on launch, so this is only a preview.
        path = self.root / "runtime/live2d/sessions" / project_id / "pet-width"
        try:
            width = int(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 360
        return width if 135 <= width <= 1400 else 360

    def executable(self):
        runtime = self.root / "runtime/live2d/node_modules/electron/dist"
        executable = runtime / {"darwin": "Electron.app/Contents/MacOS/Electron",
                                "win32": "electron.exe"}.get(sys.platform, "electron")
        return str(executable) if executable.is_file() else shutil.which("electron")

    def install(self):
        with self.lock:
            if self.executable():
                return
            node, npm = shutil.which("node"), shutil.which("npm")
            if not node or not npm:
                raise HTTPException(422, "请先安装 Node.js 和 npm，再启动透明桌宠")
            runtime = self.root / "runtime/live2d"
            cache = self.root / ".cache/live2d"
            cache.mkdir(exist_ok=True, parents=True)
            env = dict(os.environ, TMPDIR=str(cache), TEMP=str(cache), TMP=str(cache),
                       npm_config_cache=str(cache / "npm"), electron_config_cache=str(cache / "electron"))
            try:
                for args in ([npm, "install", "--prefix", str(runtime), "--no-audit", "--no-fund",
                              "--ignore-scripts", "--save-exact", "electron@45.6.2"],
                             [node, str(runtime / "node_modules/electron/install.js")]):
                    subprocess.run(args, cwd=self.root, env=env, check=True, timeout=900,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except (subprocess.SubprocessError, OSError) as exc:
                raise HTTPException(503, "下载桌宠运行环境失败，请检查网络和磁盘空间后重试") from exc

    def open(self, pid, port, window, background):
        key = (pid, window)
        with self.lock:
            previous = self.windows.get(key)
            if previous and previous.poll() is None:
                return previous
            binary = self.executable()
            if not binary:
                raise HTTPException(409, "请先安装桌宠运行环境")
            url = f"http://127.0.0.1:{port}/static/live2d.html?id={pid}&overlay=1&{window}=1&background={background}"
            self.windows[key] = subprocess.Popen([binary, str(self.root / "static/live2d/desktop.cjs"), url],
                                                 cwd=self.root, stdin=subprocess.DEVNULL)
            return self.windows[key]


def create_live2d_router(store):
    router = APIRouter(prefix="/api/studio/live2d")
    windows = DesktopWindows(store.projects.root)
    listeners = {}
    desktops = {}
    controllers = {}

    def desktop_state(project_id, window="desktop"):
        session = desktops.get((project_id, window))
        return {"installed": bool(windows.executable()), "running": session is not None,
                "locked": bool(session and session.locked), "shortcut": bool(session and session.shortcut),
                **(session.size if session and window == "desktop" else {})}

    @router.get("/{project_id}")
    def read(project_id: str):
        return store.get(project_id)

    @router.put("/{project_id}", dependencies=[Depends(_guard_local_write)])
    def update(project_id: str, payload: AvatarUpdate):
        return store.put(project_id, payload)

    @router.get("/{project_id}/pet-kit")
    def pet_kit(project_id: str):
        from studio_pet_activity import Action, Expression
        record = store.get(project_id)
        return {"project_id": project_id, "revision": record["revision"],
                "pet": PetModel.model_json_schema(), "reference": CharacterSheet.model_json_schema(),
                "actions": get_args(Action), "expressions": get_args(Expression),
                "sample_patch": {"expected_revision": record["revision"], "pet": {"headScale": 1, "modelScale": 1}},
                "layered_pet": "pet.rig = {width, height, layers, landmarks?, settings?}. Use the same layer schema as the presenter, with independent textures, pixel bounds, pivots, masks and depth. Supply the complete rig. Set model_id to null to switch from GLB.",
                "projection": "Optional landmarks.headProjection = {yaw:22, pitch:15, roll:0} in degrees. Yaw and pitch set the rotation at full input. Roll corrects the painted eye line. Use landmarks.restArms = {left:0.7, right:0.7} in radians for outstretched arms. Set landmarks.ground=true for a preview floor shadow and landmarks.idleSmile={amount:0.35} for a periodic smile. Layer outline is a polygon of normalized [u,v] pairs in the source texture.",
                "model": "Self-contained GLB 2.0, <=64 MiB, Y up. Use named humanoid bones for limbs, head and torso.",
                "hand_rig": {
                    "path": "pet.rig.landmarks.handRig",
                    "contract": "For the navy puff sleeve chibi rig with separate arm_l, arm_r, body and mouth_closed layers. x/y locate the chest in normalized artwork units. unit is the fraction of image width per rig unit. shoulder is half the shoulder span. upper/lower are reach limits in rig units. Use the motion check panel to verify contacts.",
                    "textures": "Bind hidden hand_atlas and sleeve_atlas layers by media_id. The chibi hand sheet is a 4-by-3 grid of square cells, row-major: soft, open, point, peace / fist, thumb, keys, pinch / cheek, hold, offer, tap. The paired sleeve/heart sheet uses the same pixel layout as this project's sleeve_atlas. Align the painted wrist seams before using this rig on other characters.",
                    "presenter": "The presenter uses its own hidden hand_atlas in a 3-by-2 grid with 512px cells (open, point, peace / offer, guard, thumb). Enable landmarks.presenterHands only for matching arm geometry and cuff anchors.",
                    "example": {"x": 0.485, "y": 0.575, "unit": 0.001, "shoulder": 100, "upper": 108, "lower": 116},
                },
                "bone_slots": get_args(BoneName),
                "bone_example": {"head": "Head", "leftUpperArm": "LeftArm", "leftLowerArm": "LeftForeArm"},
                "workflow": ["确认正面、侧面和背面设计，提取主色、点缀色、发型与头身比例。同一角色对应一个项目。",
                             "2.5D 桌宠按自己的像素尺寸绑定完整贴图、关节与遮罩。沿用主播分层时可省略 pet 字段。",
                             "素体试动作只用于校验。自定义模型使用命名关节，骨骼别名用 boneMap 映射到模型节点名。",
                             "用 idle、wave、run、land、pat、sleep 验收头颈衔接、摆臂、落脚和朝向。缩到 160px 再检查轮廓。",
                             "用户确认造型和用途后写入指定字段，保留其余字段。透明立绘用 poster_id，3D 骨骼模型用 model_id，2.5D 分层模型用 rig。"],
                "checks": ["Check the silhouette at 160 px and 360 px, front and side.",
                           "Verify idle, wave, walk, run, pat, sleep, jump. Keep feet grounded and hair clear of eyes.",
                           "Only show reference sheets as references. Do not substitute a placeholder for a finished character."]}

    @router.get("/{project_id}/desktop")
    async def available(project_id: str, window: WindowKind = "desktop"):
        record = await run_in_threadpool(store.get, project_id)
        state = desktop_state(project_id, window)
        if window == "desktop" and not state["running"]:
            state["savedWidth"] = await run_in_threadpool(windows.saved_pet_width, record["id"])
        return state

    @router.websocket("/{project_id}/desktop")
    async def desktop_control(socket: WebSocket, project_id: str, window: WindowKind = "desktop"):
        # Electron's main process connects directly. Browser tabs use guarded HTTP actions.
        if (socket.headers.get("origin") or not socket.client
                or not await run_in_threadpool(is_local_client, socket.client.host)):
            await socket.close(code=1008)
            return
        try:
            await run_in_threadpool(store.get, project_id)
        except HTTPException:
            await socket.close(code=1008)
            return
        await socket.accept()
        session = DesktopSession(socket)
        try:
            while True:
                packet = await socket.receive_json()
                if not isinstance(packet, dict) or not isinstance(packet.get("locked"), bool):
                    await socket.close(code=1008)
                    return
                if (project_id, window) in desktops and desktops[project_id, window] is not session:
                    await socket.close(code=1008)
                    return
                session.update(packet)
                desktops[project_id, window] = session
        except (WebSocketDisconnect, ValueError):
            pass
        finally:
            if desktops.get((project_id, window)) is session:
                desktops.pop((project_id, window))
            session.changed.set()

    @router.post("/{project_id}/desktop", dependencies=[Depends(_guard_local_write)])
    async def desktop(project_id: str, request: Request, install: bool = False,
                      window: WindowKind = "desktop", background: Literal["dark", "light", "chroma"] = "dark",
                      width: int | None = Query(None, ge=135, le=1400),
                      action: Literal["open", "lock", "unlock", "close", "background", "resize"] = "open"):
        if action == "resize" and (window != "desktop" or width is None):
            raise HTTPException(422, "请指定桌宠窗口宽度")
        if ((window != "desktop" and action in ("lock", "unlock"))
                or (window == "desktop" and action == "background")):
            raise HTTPException(422, "请核对窗口操作")
        record = await run_in_threadpool(store.get, project_id)
        session = desktops.get((project_id, window))
        if action == "open":
            if not record["live2d"].get("source_id") and "pet" not in record["live2d"]:
                raise HTTPException(422, "请先让 Agent 为项目添加角色")
            if not session:
                if install:
                    await run_in_threadpool(windows.install)
                    await run_in_threadpool(store.get, project_id)
                process = await run_in_threadpool(windows.open, project_id, request.scope["server"][1],
                                                  window, background)
                for _ in range(160):
                    if (project_id, window) in desktops:
                        return desktop_state(project_id, window)
                    if process.poll() is not None:
                        break
                    await asyncio.sleep(.05)
                raise HTTPException(503, "窗口尚未连接，请稍后重试")
            action = "unlock" if window == "desktop" else "focus"
        if not session:
            if action == "close":
                return desktop_state(project_id, window)
            raise HTTPException(409, "窗口未连接，请重新打开")
        async with session.commands:
            try:
                session.changed.clear()
                command = f"{action}:{background}" if action in ("focus", "background") else action
                if action == "resize":
                    if not session.size:
                        raise HTTPException(409, "请关闭桌宠再重新打开，启用窗口大小调节")
                    session.resize_seq += 1
                    command = f"resize:{width}:{session.resize_seq}"
                await session.socket.send_text(command)
                async with asyncio.timeout(3):
                    while desktops.get((project_id, window)) is session:
                        if action == "resize":
                            if session.resize_ack == str(session.resize_seq):
                                break
                        elif action != "close" and session.locked == (action == "lock"):
                            break
                        await session.changed.wait()
                        session.changed.clear()
            except (RuntimeError, OSError, WebSocketDisconnect, TimeoutError):
                raise HTTPException(503, "窗口未响应，请稍后重试")
        return desktop_state(project_id, window)

    @router.get("/{project_id}/performance")
    async def performance(project_id: str):
        record = await run_in_threadpool(store.get, project_id)
        current = controllers.get(project_id)
        active = current is not None and time.monotonic() - current[1] < 2
        return {"project_id": project_id, "revision": record["revision"], "limits": PARAMETER_LIMITS,
                "live": current[2] if active else None}

    @router.websocket("/{project_id}/live")
    async def animate(socket: WebSocket, project_id: str, watch: bool = False):
        origin = urlsplit(socket.headers.get("origin", ""))
        if (origin.netloc != socket.headers.get("host") or not socket.client
                or not await run_in_threadpool(is_local_client, socket.client.host)):
            await socket.close(code=1008)
            return
        try:
            await run_in_threadpool(store.get, project_id)
        except HTTPException:
            await socket.close(code=1008)
            return
        await socket.accept()
        viewers = listeners.setdefault(project_id, set())
        if watch:
            viewers.add(socket)
        try:
            while True:
                message = await socket.receive_text()
                if watch or len(message) > 16384:
                    continue
                frame = json.loads(message)
                if not isinstance(frame, dict) or not isinstance(frame.get("values"), dict):
                    continue
                # Each browser has its own performance clock. Interleaved clocks cause
                # animation jumps even when the two pages have identical settings.
                now = time.monotonic()
                current = controllers.get(project_id)
                if (current and current[0] is not socket and frame.get("claim") is not True
                        and now - current[1] < 2):
                    continue
                sample = frame.get("sample")
                live = None
                if isinstance(sample, dict):
                    live = {k: v for k, v in sample.items() if k in PARAMETER_LIMITS and type(v) in (int, float)
                            and -100 <= v <= 100}
                controllers[project_id] = (socket, now, live)
                for viewer in tuple(listeners.get(project_id, ())):
                    try:
                        await asyncio.wait_for(viewer.send_text(message), timeout=.2)
                    except (RuntimeError, WebSocketDisconnect, OSError, TimeoutError):
                        viewers.discard(viewer)
        except (WebSocketDisconnect, ValueError):
            pass
        finally:
            if controllers.get(project_id, (None,))[0] is socket:
                del controllers[project_id]
            viewers.discard(socket)
            if not viewers and listeners.get(project_id) is viewers:
                listeners.pop(project_id, None)

    return router
