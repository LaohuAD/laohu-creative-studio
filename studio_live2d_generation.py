"""虚拟形象的立绘生成、按部件图生图和受管透明图层关联。"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from PIL import Image, ImageChops, ImageDraw, ImageOps
from pydantic import BaseModel, ConfigDict, Field, model_validator

from canvas_core.hypit_config import plan_hypit_slot
from laohu_protocols import NANO_BANANA_3_LAYERS, NANO_BANANA_3_MODELS, layer_descriptions
from model_capabilities import ai_money_profile_from_model_id
from studio_execution import FIELDS, canvas_model_defaults
from studio_hypit_flow import AsyncOperationLockRegistry
from studio_hypit_models import _reject_secrets
from studio_modules import studio_module_identity
from studio_projects import _guard_local_write


CANVAS_ID = studio_module_identity("live2d").settings_canvas_id

# 左右以角色自身为准。部件 ID 同时决定舞台的变形、遮罩和互斥表情。
_PARTS = {
    "back_hair": ("后发", "Back hair", "头后方的发片，补全遮挡区域，保留原发长，不含侧发、刘海或双马尾"),
    "body": ("躯干", "Torso", "脖子、肩、完整上衣和躯干，补全被手臂和头发挡住的衣服，颈部向上补到下巴后方，去掉双臂和头"),
    "head_base": ("脸部底图", "Face base", "脸部皮肤、脸型和原有腮红，补全刘海下的额头，去除五官、耳朵、眉毛、头发和脖子"),
    "nose": ("鼻子", "Nose", "鼻尖的轮廓线、高光和阴影，去掉脸部肤色底"),
    "mouth_closed": ("闭嘴", "Closed mouth", "自然闭合的嘴唇线条和唇影，去掉脸部肤色底"),
    "mouth_cavity": ("张嘴", "Open mouth", "同一位置自然说话时张开的完整嘴唇、口腔、上牙和舌头，去掉脸部肤色底"),
    "mouth_pout": ("嘟嘴", "Pursed lips", "同一位置发 U 音时收拢的圆唇和口腔，去掉脸部肤色底"),
    "front_hair": ("刘海", "Bangs", "刘海和前额发片，保留分缝，去掉头顶呆毛、耳侧长发、五官及皮肤"),
}
for side, screen, label in (("r", "画面左侧", "right"), ("l", "画面右侧", "left")):
    for pattern, name, english, detail in (
        ("arm_{}", "手臂", "arm", "从肩部到指尖的完整手臂和衣袖，肩关节保留搭接，去掉躯干"),
        ("ear_{}", "耳朵", "ear", "完整耳朵及耳饰，补全被头发遮住的部分"),
        ("eye_{}_sclera", "眼白", "sclera", "眼睑内的完整眼白，补全虹膜下方，去掉瞳孔、虹膜、睫毛及眼皮"),
        ("eye_{}_iris", "虹膜", "iris", "完整圆形虹膜、瞳孔和眼中高光，补全眼睑遮住的边缘，去掉睫毛和眼白"),
        ("eye_{}_lashes_upper", "上睫毛", "upper lashes", "睁眼状态的上眼线和上睫毛，去掉眼球和皮肤"),
        ("eye_{}_lashes_lower", "下睫毛", "lower lashes", "睁眼状态的下眼线和下睫毛，去掉眼球和皮肤"),
        ("eye_{}_crease", "双眼皮", "eyelid crease", "上眼皮褶皱线和自然阴影，去掉眼球、睫毛和皮肤底色"),
        ("eye_{}_closed", "闭眼", "closed eye", "该眼睛闭合时的单条闭眼线和睫毛，去掉眼球和皮肤"),
        ("brow_{}", "眉毛", "eyebrow", "完整眉毛，补全刘海挡住的部分，去掉眼睛和皮肤"),
        ("hair_side_{}", "侧发", "side lock", "完整鬓发和垂在脸侧的发束，去掉刘海、双马尾、后发和皮肤"),
        ("twin_tail_{}", "马尾", "ponytail", "从发根到发梢的完整马尾和发绳，去掉其余头发"),
    ):
        _PARTS[pattern.format(side)] = (screen + name, label.capitalize() + " " + english, screen + "的" + detail)
_PARTS.update({
    "ahoge": ("呆毛", "Cowlick", "头顶翘起的独立发束"),
    "arm_l_wave": ("招手", "Wave", "画面右侧整条手臂和衣袖，固定肩膀，屈肘向观众挥手，掌心朝前，手指自然展开"),
    "arm_r_present": ("介绍", "Present", "画面左侧整条手臂和衣袖，固定肩膀，屈肘向外做介绍动作，掌心朝上"),
})
_OPTIONAL = {"ahoge", "twin_tail_r", "twin_tail_l", "arm_l_wave", "arm_r_present",
             "eye_r_crease", "eye_l_crease", "eye_r_lashes_lower", "eye_l_lashes_lower"}


class AvatarGeneration(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    purpose: Literal["portrait", "part", "decompose"]
    output_node_id: str = Field(min_length=1, max_length=160)
    client_operation_id: str = Field(min_length=1, max_length=160)
    expected_revision: int = Field(ge=1)
    settings_revision: int | None = Field(default=None, ge=1)
    part_id: str = ""
    prompt: str = Field(default="", max_length=12000)
    parameters: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_purpose(self):
        if self.purpose == "part" and self.part_id not in _PARTS:
            raise ValueError("请从部件目录中指定 part_id")
        if self.purpose == "portrait" and (not self.prompt or self.part_id):
            raise ValueError("生成立绘需要描述，且不能同时指定拆件")
        if self.purpose == "decompose":
            if self.part_id:
                raise ValueError("整图拆分不能指定单个部件")
            count = self.parameters.get("num_layers")
            if "num_layers" in self.parameters and (type(count) is not int or not 3 <= count <= 6):
                raise ValueError("整图拆分需要 3–6 层，包含背景")
            if "layers" in self.parameters:
                rows = layer_descriptions(self.parameters["layers"])
                if count is not None and count != len(rows):
                    raise ValueError("图层数与描述条数不一致，请包含背景层")
                self.parameters = {**self.parameters, "layers": "\n".join(rows)}
        return self


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _open_image(path):
    if not path:
        raise HTTPException(422, "找不到受管图片，请检查原任务的结果文件")
    try:
        with Image.open(path) as image:
            if image.width * image.height > 8192 * 8192:
                raise HTTPException(422, "图层分辨率超出 8K 处理范围")
            return ImageOps.exif_transpose(image).convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "受管结果无法解码为图片，请检查原任务返回的文件") from exc


def _clean_layer(image, size):
    """在整张原画的坐标系内抠底，再裁切。纯色兜底只清除与外边界连通的区域。"""
    if abs(image.width * size[1] / (image.height * size[0]) - 1) > 0.06:
        raise HTTPException(422, "部件与原画宽高比不符，请检查图片模型的画幅设置")
    alpha = image.getchannel("A").point(lambda a: 0 if a < 16 else a)
    if alpha.getextrema()[0] > 0:
        rgb = image.convert("RGB")
        corners = [rgb.getpixel((x, y)) for x in (0, image.width - 1) for y in (0, image.height - 1)]
        # 身体可能接触底边，允许一个角落被衣服占据。
        background = tuple(sorted(values)[1] for values in zip(*corners))
        if sum(max(abs(a - b) for a, b in zip(corner, background)) < 35 for corner in corners) < 3:
            raise HTTPException(422, "部件没有透明通道或可分离的纯色背景，请检查原任务图片")
        r, g, b = ImageChops.difference(rgb, Image.new("RGB", rgb.size, background)).split()
        distance = ImageChops.lighter(ImageChops.lighter(r, g), b)
        if background[0] > 190 and background[1] < 65 and background[2] > 190:
            # 指定的品红色幕布也会透过发丝间隙，需清掉封闭空洞和边缘的溢色。
            matte = distance.point(lambda d: min(255, max(0, (d - 32) * 3)))
            red, green, blue = rgb.split()
            spill = ImageChops.invert(matte)
            image = Image.merge("RGBA", (ImageChops.subtract(red, spill), green,
                                         ImageChops.subtract(blue, spill), alpha))
        else:
            field = ImageOps.expand(distance.point(lambda d: 255 if d > 32 else 0), border=1, fill=0)
            ImageDraw.floodfill(field, (0, 0), 128)
            matte = ImageOps.crop(field, border=1).point(lambda p: 0 if p == 128 else 255)
        alpha = ImageChops.darker(alpha, matte)
    image.putalpha(alpha)
    if image.size != size:
        image = image.resize(size, Image.Resampling.LANCZOS)
    mask = image.getchannel("A").point(lambda a: 255 if a >= 16 else 0)
    box = mask.getbbox()
    if not box or mask.histogram()[0] < image.width * image.height * 0.01:
        raise HTTPException(422, "返回图片为空或未分离出可用部件，请预览原任务结果")
    x, y = max(0, box[0] - 4), max(0, box[1] - 4)
    right, bottom = min(size[0], box[2] + 4), min(size[1], box[3] + 4)
    data = io.BytesIO()
    image.crop((x, y, right, bottom)).save(data, "PNG")
    return data.getvalue(), {"x": x, "y": y, "w": right - x, "h": bottom - y}


def _part_parameters(port, source, path, overrides):
    """标准版默认生成正方形。按原画选择受支持的画幅，估价和提交共用同一份临时参数。"""
    parameters = dict(overrides)
    if port["model"] not in NANO_BANANA_3_MODELS:
        return parameters
    profile = ai_money_profile_from_model_id(port["model"], "image_generation")
    limit = profile["inputs"]["reference"].get("max_bytes")
    if limit and path.stat().st_size > limit:
        raise HTTPException(422, "当前图片模型的参考图上限为 10 MB，请先核对立绘文件")
    ratios = profile["parameters"]["aspect_ratio"]["options"]
    aspect = source["width"] / source["height"]

    def difference(value):
        w, h = map(int, value.split(":"))
        return abs(w / h / aspect - 1)

    if "aspect_ratio" not in parameters:
        parameters["aspect_ratio"] = "auto" if "auto" in ratios else min(ratios, key=difference)
    ratio = parameters["aspect_ratio"]
    if ratio not in ratios or (ratio != "auto" and difference(ratio) > 0.06):
        raise HTTPException(422, "所选画幅与立绘比例不符，请使用匹配原图的画幅或支持自动比例的图片模型")
    return parameters


def _image_port(canvas, output_node_id=""):
    try:
        plan = plan_hypit_slot(canvas, "image", output_node_id, canvas_id=CANVAS_ID, module_id="live2d")
    except ValueError as exc:
        raise HTTPException(422, str(exc).replace("Hypit", "虚拟形象")) from exc
    steps = [node for node in plan["nodes"] if node.get("type") in FIELDS]
    if len(steps) != 1 or steps[0]["type"] != "smart-image-generator":
        raise HTTPException(422, "请将一个图片创作模型直接连到虚拟形象的图片创作输出，以便逐层生成和估价")
    node = steps[0]
    model = canvas_model_defaults(node)
    if not model["model"] or not model["provider_id"]:
        raise HTTPException(422, "请在虚拟形象的图片创作节点选择平台和模型")
    if model["model"] in NANO_BANANA_3_LAYERS and model["provider_id"] == "ai-money":
        model["operation"] = "layer_decomposition"
    elif model["operation"] == "layer_decomposition" or "layer-decomposition" in model["model"]:
        raise HTTPException(422, "按部件提取需要能按提示词编辑图片的模型，通用图层拆分无法指定眼睛或嘴型")
    return {"purposes": ["decompose"] if model["operation"] == "layer_decomposition" else ["portrait", "part"],
            "output_node_id": plan["output_node"]["id"], "source_node_id": node["id"],
            "settings_revision": canvas["revision"], "recipe_fingerprint": plan["recipe_fingerprint"],
            "provider_id": model["provider_id"], "model": model["model"], "operation": model["operation"]}


class StudioLive2DGenerationBridge:
    def __init__(self, *, store, storage, runner, load_canvas, quote_node):
        self.store = store
        self.storage = storage
        self.runner = runner
        self.load_canvas = load_canvas
        self.quote_node = quote_node
        self.locks = AsyncOperationLockRegistry()

    def settings(self):
        try:
            return self.load_canvas(CANVAS_ID)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise HTTPException(422, "请在 API 设置 → 虚拟形象连接图片创作输出") from exc
            raise

    def _request(self, project, payload, port):
        source = project["live2d"]
        if payload.purpose not in port["purposes"]:
            if payload.purpose == "decompose":
                raise HTTPException(422, "整图拆分需要连接 Nano Banana 3 图层拆分模型")
            raise HTTPException(422, "当前端口用于整图拆分。生成立绘或提取单个部件请连接文生图 / 图生图模型")
        if payload.purpose == "portrait":
            prompt = ("为二维角色动画绘制一张正面单人半身立绘。目视前方，神态自然，嘴巴轻闭，双臂与躯干稍分开，"
                      "头顶、发梢、肩膀和手指完整入画。使用干净的纯色背景，无文字、水印、拼图或多视图。\n"
                      + payload.prompt)
            return {"prompt": prompt, "parameters": payload.parameters}
        source_id = source.get("source_id") or ""
        is_result = source_id.startswith("res_")
        path = self.storage.result_path(source_id) if is_result else self.storage.material_path(source_id)
        if not source_id or not path or not path.is_file():
            raise HTTPException(422, "拆件前请先将立绘设为本作品的原图")
        if source["width"] * source["height"] > 8192 * 8192:
            raise HTTPException(422, "立绘分辨率超出 8K 拆件范围，请先缩小原图")
        url = self.storage.result_url(source_id) if is_result else self.storage.material_url(source_id)
        if payload.purpose == "decompose":
            return {"prompt": payload.prompt, "parameters": payload.parameters, "inputs": {"reference": [url]}}
        prompt = ("将参考立绘拆为动画图层，本次只输出这一层：" + _PARTS[payload.part_id][2] +
                  "。严格保持输入的整幅画布、比例、部件原始位置、大小、轮廓、线条、光影和画风。补绘被遮挡的部分。"
                  "禁止裁切、缩放、居中放大或添加文字。清除其他内容，导出真正的透明 PNG；"
                  "若无法输出透明通道，空白区域统一填入纯品红色 #FF00FF，禁止棋盘格、渐变和投影。")
        if payload.prompt:
            prompt += "\n该部件的补充要求：" + payload.prompt
        params = _part_parameters(port, source, path, payload.parameters)
        return {"prompt": prompt, "parameters": params, "inputs": {"reference": [url]}}

    async def submit(self, project_id, payload, *, estimate=False):
        _reject_secrets(payload.parameters)
        operation = payload.client_operation_id
        fingerprint = _digest(payload.model_dump())
        async with self.locks.hold("submit:" + operation):
            if not estimate:
                for run in self.storage.list_runs(canvas_id=CANVAS_ID):
                    if run.get("client_operation_id") != operation:
                        continue
                    prior = (run.get("capability_snapshot") or {}).get("trusted_context") or {}
                    if prior.get("project_id") != project_id or prior.get("client_request_sha256") != fingerprint:
                        raise HTTPException(409, "此操作 ID 已用于另一作品或不同的请求")
                    if self.storage.get_canvas_task_summary(run["run_id"]):
                        return await self.get(project_id, run["run_id"])
                    break
            project = self.store.get(project_id)
            if project["revision"] != payload.expected_revision:
                raise HTTPException(409, "作品已更新，请重新读取原图和图层后再提交")
            canvas = self.settings()
            port = _image_port(canvas, payload.output_node_id)
            if payload.settings_revision not in (None, port["settings_revision"]):
                raise HTTPException(409, "模型配置已更新，请重新核对端口和报价")
            request = self._request(project, payload, port)
            body = {"request": request, "base_revision": port["settings_revision"]}
            if estimate:
                return await self.runner.estimate(canvas, "image", payload.output_node_id, body, self.quote_node)
            source = project["live2d"]
            context = {
                "module_id": "live2d", "project_id": project_id, "purpose": payload.purpose,
                "slot": "image", "accepted_revision": project["revision"], "source_hash": _digest(source),
                "scope": payload.part_id, "source_id": source.get("source_id") or "",
                "client_operation_id": operation, "client_request_sha256": fingerprint,
                "settings_revision": port["settings_revision"],
            }
            result = await self.runner.submit("image", payload.output_node_id, operation, body,
                                              test=False, trusted_context=context)
            return {**result, "project_id": project_id, "part_id": payload.part_id, "purpose": payload.purpose,
                    "client_operation_id": operation}

    def _associate(self, flow):
        context = flow["trusted_context"]
        run_id = flow["run_id"]
        task = self.storage.get_canvas_task_summary(run_id)
        result = task["result"]
        if result.get("live2d_association"):
            return result["live2d_association"]
        project = self.store.get(context["project_id"])
        if run_id in project["live2d"].get("applied_runs", []):
            # 作品已落盘而任务回执写入中断时，只补回该次关联的记录，避免恢复之后已删除的部件。
            return {"revision": context["accepted_revision"] + 1, "media": result["live2d_prepared_media"]}
        if project["revision"] != context["accepted_revision"] or _digest(project["live2d"]) != context["source_hash"]:
            raise HTTPException(409, "作品在生成期间已修改，已保留原任务图片。请核对当前原图和图层后再采用")
        images = [item for item in flow["media"] if item.get("kind") == "image"]
        if context["purpose"] == "decompose":
            if not 3 <= len(images) <= 6:
                raise HTTPException(422, "整图拆分应返回 3–6 张图层，请检查原任务")
            layers = []
            for index, item in enumerate(images):
                media_id = item.get("resultId") or item.get("result_id")
                url, (width, height) = self.store.image(media_id)
                if layers and (width, height) != (layers[0]["width"], layers[0]["height"]):
                    raise HTTPException(422, "拆分结果的画幅不一致，请检查原任务")
                layers.append({"media_id": media_id, "url": url, "width": width, "height": height,
                               "zIndex": index, "background": index == 0})
            # 分层结果没有角色骨骼语义。保留受管结果，核对部件后再按作品修订采用。
            receipt = {"revision": project["revision"], "source_id": context["source_id"],
                       "layers": layers, "applied": False}
            self.storage.update_canvas_task(run_id, result={**result, "live2d_association": receipt})
            return receipt
        if len(images) != 1:
            raise HTTPException(422, "本次任务需要一张结果图，请核对原任务的图片数量")
        result_id = images[0].get("resultId") or images[0].get("result_id")
        if context["purpose"] == "portrait":
            url, (width, height) = self.store.image(result_id)
            media = {"id": result_id, "media_id": result_id, "url": url, "width": width, "height": height}
        else:
            part_id = context["scope"]
            source = project["live2d"]
            image = _open_image(self.storage.result_path(result_id))
            data, bounds = _clean_layer(image, (source["width"], source["height"]))
            material = self.storage.store_material_bytes(data, part_id + ".png", scope="asset", content_type="image/png")
            media = {"id": part_id, "role": part_id, "name": _PARTS[part_id][0], "media_id": material["id"],
                     "url": material["url"], "bounds": bounds}
        result["live2d_prepared_media"] = media
        self.storage.update_canvas_task(run_id, result=result, include_snapshot=False)
        saved = self.store.associate_generation(
            context["project_id"], run_id=run_id, purpose=context["purpose"], source_id=context["source_id"],
            accepted_revision=context["accepted_revision"], media=media,
        )
        receipt = {"revision": saved["revision"], "media": media}
        result.pop("live2d_prepared_media", None)
        self.storage.update_canvas_task(run_id, result={**result, "live2d_association": receipt}, include_snapshot=False)
        return receipt

    async def _finish(self, flow):
        async with self.locks.hold("associate:" + flow["run_id"]):
            try:
                return {"association": await asyncio.to_thread(self._associate, flow)}
            except HTTPException as exc:
                return {"association_error": {"status": exc.status_code, "message": exc.detail}}
            except Exception:
                return {"association_error": {"status": 500, "message": "图片已生成，关联作品时出错，请重新查询本次任务"}}

    async def publish_node_result(self, canvas_snapshot, source_node, media, task):
        # 生成图归本作品。往配置图回填图层会改变端口修订号，使同一批次的后续部件失效。
        if task.get("status") == "succeeded" and (task.get("trusted_context") or {}).get("module_id") == "live2d":
            await self._finish({**task, "media": media})

    def _flow(self, project_id, run_id):
        flow = self.runner.get(run_id)
        context = (flow or {}).get("trusted_context") or {}
        if (not project_id or context.get("project_id") != project_id or context.get("module_id") != "live2d"
                or flow.get("canvas_id") != CANVAS_ID or context.get("slot") != "image"):
            raise HTTPException(404, "本作品没有此生成任务")
        return flow

    async def get(self, project_id, run_id):
        self.store.get(project_id)
        flow = self._flow(project_id, run_id)
        context = flow.pop("trusted_context")
        association = {}
        if flow["status"] == "succeeded":
            association = await self._finish({**flow, "trusted_context": context})
        return {**flow, **association, "project_id": project_id, "purpose": context["purpose"],
                "error_message": flow.get("error") or "",
                "part_id": context["scope"], "client_operation_id": context["client_operation_id"]}


def create_studio_live2d_generation_router(*, bridge):
    router = APIRouter(prefix="/api/studio/live2d/{project_id}/generations")
    guard = [Depends(_guard_local_write)]

    @router.get("/parts")
    def parts(project_id: str):
        project = bridge.store.get(project_id)
        existing = {layer["id"] for layer in project["live2d"].get("layers", [])}
        return {"revision": project["revision"], "parts": [
            {"id": key, "name": name, "name_en": english, "optional": key in _OPTIONAL, "ready": key in existing}
            for key, (name, english, _) in _PARTS.items()
        ]}

    @router.get("/outputs")
    def outputs(project_id: str):
        bridge.store.get(project_id)
        return _image_port(bridge.settings())

    @router.post("/estimate", dependencies=guard)
    async def estimate(project_id: str, payload: AvatarGeneration):
        return await bridge.submit(project_id, payload, estimate=True)

    @router.post("", dependencies=guard)
    async def submit(project_id: str, payload: AvatarGeneration):
        return await bridge.submit(project_id, payload)

    @router.get("")
    def history(project_id: str):
        bridge.store.get(project_id)
        runs = []
        for run in bridge.storage.list_runs(canvas_id=CANVAS_ID):
            context = (run.get("capability_snapshot") or {}).get("trusted_context") or {}
            if context.get("module_id") == "live2d" and context.get("project_id") == project_id:
                status = run["attempts"][-1]["status"]
                if status not in {"succeeded", "failed", "cancelled"}:
                    flow = bridge.runner.get(run["run_id"])
                    status = flow["status"] if flow else "recoverable"
                runs.append({"run_id": run["run_id"], "client_operation_id": run["client_operation_id"],
                             "purpose": context["purpose"], "part_id": context["scope"],
                             "status": status})
        return {"generations": runs}

    @router.get("/{run_id}")
    async def status(project_id: str, run_id: str):
        return await bridge.get(project_id, run_id)

    @router.post("/{run_id}/cancel", dependencies=guard)
    async def cancel(project_id: str, run_id: str):
        bridge.store.get(project_id)
        bridge._flow(project_id, run_id)
        return await bridge.runner.cancel(run_id)

    return router


def generation_guide(api, english=False):
    """给项目接入说明附加可直接执行的模型和拆件契约。"""
    base = api.rstrip("/") + "/generations"
    if english:
        return f"""
### Presenter, layered 2.5D and 3D companions
Read GET {api}/pet-kit for the current revision, colors, proportions and action list. One project contains the host (source_id and layers) and a separate pet. Upload a self-contained rigged GLB via POST /api/local-assets/upload (files) and update only the intended fields via PUT {api} with expected_revision and pet.model_id (mat_…). pet.rig stores a complete independent 2.5D texture rig (width, height, layers, optional landmarks and settings) using the presenter layer schema. Clear the other dynamic type explicitly when switching. When pet is absent, a complete presenter rig with a head_base layer is reused. pet.poster_id is a still image, references.presenter and references.pet store approved source sheets per the kit schema. Never pass back computed URLs. A pet with neither model nor poster is the neutral motion dummy. Check scale, feet, gesture silhouettes and expressions on the actual model before delivery. Keep the approved source identity and credit, and check the terms separately for redistribution.
### Generate and rig an avatar
“Make an animated host from this picture” means use the supplied portrait as the project source and extract the visible parts. “Design a host and make it speak” starts with a new portrait. Only run the steps the user requested. Opening, reading or editing the project never authorizes generation.
1. Read GET {base}/outputs for the actual image output_node_id, settings_revision, provider_id, model and recipe_fingerprint in live2d-settings. Use the configured image model. Check purposes before quoting. Single-part extraction needs prompt-guided image editing with a reference. Match the original aspect ratio and request one image. No separate key is required by this module.
   When purposes contains decompose, use only the saved portrait and POST {base}/estimate then POST {base} with purpose="decompose", the same ID and revision fields as below, no part_id and optional prompt. Set parameters.num_layers to 3–6 (default 4), or supply parameters.layers as 3–6 descriptions, background first, one per line. Counts must agree. Poll GET {base}/{{run_id}} and inspect association.layers in bottom-to-top order. These results are stored with the task. Verify roles and alignment before applying any media_id to the character with a revision guard. Skip steps 2–4.
2. For a new portrait, POST {base} with {{"purpose":"portrait","prompt":"front-facing presenter in a blue jacket","output_node_id":"<actual output>","client_operation_id":"<new UUID>","expected_revision":1,"settings_revision":3}}. Replace both revisions with the values just read. Pass parameters only for supported model overrides. For a supplied portrait, set it as the source first and skip portrait generation.
3. GET {base}/parts lists part IDs in extraction order. For each applicable missing part POST {base} with {{"purpose":"part","part_id":"head_base","output_node_id":"<actual output>","client_operation_id":"<new UUID>","expected_revision":2,"settings_revision":3}}. The server reads the saved source and supplies the extraction prompt. A prompt can add part-specific direction. Each part runs the model once and can incur a charge. Estimate each request with the identical body at POST {base}/estimate. Include optional hair and poses only when applicable.
4. Poll GET {base}/{{run_id}} until terminal. Require status=succeeded and association.media. Check the transparent preview and bounds, then read the updated project and output before the next part. Stop on source or recipe changes. Verify blinking, mouth shapes and arm movements in the stage. Report the actual saved parts and any gaps.
5. Use GET {base} to recover a run_id by client_operation_id. An identical POST with the original ID retrieves the accepted task. For association_error, inspect the existing media and retry the original query. On 409 compare current source and saved layers first. For recoverable or uncertain acceptance, check the original task before any further submission. POST {base}/{{run_id}}/cancel stops local waiting. A new paid run needs explicit user authorization.
"""
    return f"""
### 主播、2.5D 分层桌宠与 3D 桌宠
“把我选的两张设定分别用作主播和桌宠”在同一个项目中完成。先 GET {api}/pet-kit 读角色约束、参数范围、动作和验收清单。社区形象先核对具体来源、造型与使用范围，按角色分别将 references.presenter、references.pet 的 media_id、title、credit、source 写入。只写已确认的字段。主播沿用 source_id 和 layers。未设置 pet 且主播已有含 head_base 的完整分层时，桌宠复用该套部件。Q 版另有造型时，静态图用 pet.poster_id，独立 2.5D 贴图绑定用 pet.rig，骨骼 GLB 用 pet.model_id。后两种不可同时启用。更新前比较原有模型，换类型须明确置空旧字段。
分层桌宠的 pet.rig 一次提交完整 width、height、layers 和可选 landmarks、settings。沿用主播部件结构，每层使用本形态的透明素材、像素 bounds、pivot、depth 和 clipBy，不能借用另一形态的尺寸或坐标。贴图须补全转头后露出的脸底、眼白、发根和颈部。检查左右转头的远近视差、闭眼无残留、元音口型、头发回摆和抬手接缝。缺件时只报告静态图或实际完成的层数，不把素体演示当成角色动画。
带骨骼模型用 Y 轴向上、双脚落地的自包含 GLB 2.0，贴图内嵌，POST /api/local-assets/upload（files），核对返回的 mat_…，按素材库流程归档。重读原项目并比较本次修改字段后 PUT {api}，例如 {{"expected_revision":当前修订,"pet":{{"model_id":"mat_…","modelScale":1}}}}。不写回派生 URL。pet 只更新指定项，pet:null 清除独立桌宠配置，符合条件时恢复复用主播分层。无模型和立绘的 pet 仅为通用动作素体，需用户明确要求才能用作模板。用正侧面、小窗口和透明浮窗验收挥手、跑停、触摸和休息，确认头发不遮眼、脚底不漂移，按实际绑定报告缺失动作。
### 生成立绘与拆件
用户说「用我发的这张图做个能说话的虚拟形象」，将原图设为本作品立绘，直接拆件。用户说「设计一个穿蓝夹克的主持人，做好能动的形象」，先生成立绘，再逐层拆件。只执行用户授权的范围，接入、查看、编辑作品均不触发生成。
1. GET {base}/outputs 读取 live2d-settings 实际图片输出 output_node_id、settings_revision、provider_id、model 和 recipe_fingerprint。使用 API 设置 → 虚拟形象已连接的图片创作模型，可选择老胡的模型小屋。先核对端口的 purposes。逐部件提取需支持参考图与文字指令编辑，画幅与原图一致，每次输出一张。
   若端口支持 decompose，只用本作品已保存的一张原图。按下例填写节点、操作 ID 和修订号，purpose 改为 decompose，省略 part_id，prompt 可选。parameters.num_layers 为 3–6，默认 4。也可用 parameters.layers 从背景开始逐行写 3–6 条描述，同时传数量时须一致。相同请求体先 POST {base}/estimate 估价，经授权再 POST {base}。轮询 GET {base}/{{run_id}}，成功后按从底到顶的顺序检查 association.layers。结果保存在原任务中，核对部件用途、尺寸和位置后再带修订号按 media_id 采用，不自动覆盖角色。此流程跳过第 2–4 步。
2. 新立绘用 POST {base}，示例 {{"purpose":"portrait","prompt":"穿蓝夹克的正面主持人","output_node_id":"实际输出节点ID","client_operation_id":"新UUID","expected_revision":1,"settings_revision":3}}。两个修订号分别替换为刚读到的作品和设置图修订号。模型参数沿用节点设置，临时调整仅传实际支持的 parameters。已有指定原图时跳过这一步。
3. GET {base}/parts 按顺序读取部件目录。逐个提交符合角色特征且尚未完成的部件，POST {base}，示例 {{"purpose":"part","part_id":"head_base","output_node_id":"实际输出节点ID","client_operation_id":"另一个新UUID","expected_revision":2,"settings_revision":3}}。服务端取本作品原图并加入对应部件的提取指令，prompt 可补充该部件的要求。每个部件各调用一次模型，可能分别计费。估价用相同请求体 POST {base}/estimate。按实际发型和动作需求选择 optional 部件。
4. 轮询 GET {base}/{{run_id}}。确认 status=succeeded 且有 association.media，检查透明图层和位置，再读取作品新修订和输出端口，继续下一层。原图或配方变化时先核对。完成后在舞台检查眨眼、口型和手臂动作，按实际已存部件数和缺项报告。
5. 回执不明先 GET {base}，按 client_operation_id 找回 run_id。原 ID 配原请求体可恢复已受理任务。出现 association_error 时检查已生成的图片，重新查询原任务恢复关联。409 时先对照当前原图和已有图层。recoverable 或受理未知时先核查原任务，避免重复付费。POST {base}/{{run_id}}/cancel 可停止本地等待。
"""
