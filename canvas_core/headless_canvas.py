"""无浏览器画布执行器。

这里保留画布 Agent 的数据契约，只负责结构化命令、节点/连线变更和
已有运行回调的编排。真实模型请求、素材落盘和任务生命周期由调用方传入
的 ``submit_run`` / ``cancel_run`` 负责。
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import html
import inspect
import json
import math
import re
import time
import uuid
from collections.abc import Mapping
from typing import Any, Callable

from canvas_core.hypit_config import (
    CANVAS_SETTINGS_CANVAS_ID,
    canvas_port_sources,
    HYPIT_OUTPUT_KINDS,
    HYPIT_SETTINGS_CANVAS_ID,
    MODULE_SETTINGS_CANVAS_OUTPUT_SLOTS,
    SETTINGS_CANVAS_MODULES,
    validate_hypit_settings_canvas,
)
from studio_modules import RESERVED_SETTINGS_CANVAS_IDS
from studio_execution import canvas_model_defaults, recipe as execution_recipe, recipe_signature_matches


class HeadlessCanvasError(ValueError):
    """命令不符合当前画布契约。"""

    def __init__(self, detail: Any, status_code: int = 400):
        self.detail = detail
        self.status_code = int(status_code or 400)
        super().__init__(str(detail))


class HeadlessCanvas:
    """在服务端执行画布 Agent 命令。

    ``load_canvas``、``save_canvas`` 和 ``lock`` 是主程序已有的同步存储
    接口；本类不复制模型适配器、素材存储或任务执行器。
    """

    NODE_TYPES = {
        "material": "smart-material",
        "text": "smart-text-generator",
        "image": "smart-image-generator",
        "video": "smart-video-generator",
        "audio": "smart-audio-generator",
        "music": "smart-music-generator",
        "app": "smart-ai-app",
        "comfy": "smart-comfy-workflow",
    }
    supports_canvas_revision_guard = True
    EXECUTION_TYPES = {
        "smart-text-generator",
        "smart-image-generator",
        "smart-video-generator",
        "smart-audio-generator",
        "smart-music-generator",
        "smart-ai-app",
        "smart-comfy-workflow",
    }
    MATERIAL_TYPES = {"smart-material", "smart-image"}
    MODEL_FIELDS = {
        "text": ("textProvider", "textModel", "textFamilyId", "text_generation"),
        "image": ("provider_id", "model", "imageFamilyId", "image_generation"),
        "video": ("videoProvider", "videoModel", "videoFamilyId", "video_generation"),
        "audio": ("audioProvider", "audioModel", "audioFamilyId", "audio_generation"),
        "music": ("musicProvider", "musicModel", "musicFamilyId", "music_generation"),
    }
    OUTPUT_KINDS = {
        "smart-text-generator": "text",
        "smart-image-generator": "image",
        "smart-video-generator": "video",
        "smart-audio-generator": "audio",
        "smart-music-generator": "audio",
        "smart-ai-app": "dynamic",
        "smart-comfy-workflow": "dynamic",
    }
    TITLES = {
        "smart-text-generator": "文本生成",
        "smart-image-generator": "图片生成",
        "smart-video-generator": "视频生成",
        "smart-audio-generator": "音频生成",
        "smart-music-generator": "音乐生成",
        "smart-ai-app": "RunningHub ComfyUI",
        "smart-comfy-workflow": "本地 ComfyUI",
    }
    APP_RUN_SETTINGS = {"rhAppId", "rhConfigKey", "rhParams"}
    COMFY_RUN_SETTINGS = {"comfyWorkflow", "comfyParams"}
    PRODUCTION_FIELDS = {
        "role",
        "order",
        "sourceNodeId",
        "sourceStart",
        "sourceEnd",
        "imageNodeIds",
        "audioNodeIds",
        "videoNodeIds",
    }
    PRODUCTION_COLUMNS = {
        "imageNodeIds": "image",
        "audioNodeIds": "audio",
        "videoNodeIds": "video",
    }
    TERMINAL_TASK_STATES = {"succeeded", "partially_succeeded", "failed", "cancelled"}
    CONTENT_WRITE_ACTIONS = frozenset({
        "create_node", "update_node", "delete_node", "connect", "disconnect",
        "arrange", "duplicate_node", "group_nodes", "update_nodes",
    })
    MUSIC_MV_ASSET_GROUPS = {
        "character": "人物资产", "prop": "道具资产", "scene": "场景资产", "costume": "服装资产",
        "state": "状态资产", "reference": "静态画面参考", "video": "视频参考", "voice": "声音参考",
        None: "待分类",
    }

    def __init__(
        self,
        load_canvas: Callable[[str], dict[str, Any]],
        save_canvas: Callable[[dict[str, Any]], Any],
        lock: Any,
        submit_run: Callable[[dict[str, Any], dict[str, Any], str], Any],
        cancel_run: Callable[[dict[str, Any], dict[str, Any], str], Any],
        validate_model: Callable[[str, str, str, dict[str, Any]], Mapping[str, Any]],
        notify: Callable[[dict[str, Any]], Any] | None = None,
        *, load_default_graph: Callable[[], dict[str, Any]] | None = None,
    ):
        self.load_canvas = load_canvas
        self.save_canvas = save_canvas
        self.lock = lock
        self.submit_run = submit_run
        self.cancel_run = cancel_run
        self.load_default_graph = load_default_graph
        self.validate_model = validate_model
        self.notify = notify
        self._request_cache: dict[tuple[str, str], tuple[str, Any]] = {}
        self.script_source_status = None
        self.script_import_handler: Callable[[str, Mapping[str, Any], str], Any] | None = None
        self.music_import_handler: Callable[[str, Mapping[str, Any], str], Any] | None = None

    async def execute(
        self,
        canvas_id: str,
        action: str,
        args: Mapping[str, Any] | None,
        request_id: str,
    ) -> dict[str, Any]:
        """执行一个幂等 Agent 命令并持久化画布结果。"""

        canvas_id = str(canvas_id or "").strip()
        action = str(action or "").strip()
        request_id = str(request_id or "").strip()
        if not canvas_id:
            raise HeadlessCanvasError("画布 ID 不能为空")
        if not action:
            raise HeadlessCanvasError("命令 action 不能为空")
        if not request_id:
            raise HeadlessCanvasError("request_id 不能为空")
        if args is None:
            args = {}
        if not isinstance(args, Mapping):
            raise HeadlessCanvasError("命令 args 必须是对象")
        args = copy.deepcopy(dict(args))
        if action in {"import_script_segments", "import_music_mv"}:
            handler, label = (self.script_import_handler, "剧本") if action == "import_script_segments" else (
                self.music_import_handler, "音乐 MV")
            if handler is None:
                raise HeadlessCanvasError(f"{label}导入服务尚未连接")
            value = handler(canvas_id, args, request_id)
            if inspect.isawaitable(value):
                value = await value
            if not isinstance(value, Mapping):
                raise HeadlessCanvasError(f"{label}导入服务返回格式无效")
            return copy.deepcopy(dict(value))
        fingerprint = self._fingerprint(action, args)
        cache_key = (canvas_id, request_id)
        if action in self.CONTENT_WRITE_ACTIONS:
            return await self._execute_content_write(canvas_id, action, args, request_id, fingerprint, cache_key)

        with self.lock:
            cached = self._request_cache.get(cache_key)
            if cached:
                old_fingerprint, result = cached
                if old_fingerprint != fingerprint:
                    raise HeadlessCanvasError("同一 request_id 不能提交不同操作")
                return copy.deepcopy(result)

            canvas = self._load(canvas_id)
            before = copy.deepcopy(canvas)
            numbers_changed = self._ensure_canvas_shape(canvas, canvas_id)

        try:
            if action == "run_node":
                result = await self._run_node(canvas, args, request_id)
            elif action == "cancel_run":
                result = await self._cancel_run(canvas, args)
            else:
                with self.lock:
                    result = self._execute_sync(canvas, action, args)
        except Exception:
            with self.lock:
                self._restore(canvas, before)
            raise

        if action == "production_status" and self.script_source_status:
            # Read the source project after releasing the canvas lock.
            self.script_source_status(canvas, [row for row in result["rows"] if "script" in row])

        should_persist = numbers_changed or action not in {"snapshot", "production_status"} or canvas != before
        if should_persist:
            with self.lock:
                self.save_canvas(canvas)
            await self._notify(canvas)

        result = copy.deepcopy(result)
        with self.lock:
            self._request_cache[cache_key] = (fingerprint, copy.deepcopy(result))
        return result

    async def _execute_content_write(
        self,
        canvas_id: str,
        action: str,
        args: Mapping[str, Any],
        request_id: str,
        fingerprint: str,
        cache_key: tuple[str, str],
    ) -> dict[str, Any]:
        """Run graph content mutations as one read/guard/write transaction."""
        result, candidate = await asyncio.to_thread(self._commit_content_write, canvas_id, action, args, fingerprint, cache_key)
        if candidate is not None:
            await self._notify(candidate)
        return result

    def _commit_content_write(self, canvas_id, action, args, fingerprint, cache_key):
        with self.lock:
            cached = self._request_cache.get(cache_key)
            if cached:
                old_fingerprint, result = cached
                if old_fingerprint != fingerprint:
                    raise HeadlessCanvasError("同一 request_id 不能提交不同操作")
                return copy.deepcopy(result), None

            current = self._load(canvas_id)
            if action == "update_nodes" or "expected_canvas_revision" in args:
                expected = args.get("expected_canvas_revision")
                if type(expected) is not int or expected < 1:
                    raise HeadlessCanvasError({
                        "code": "INVALID_CANVAS_REVISION",
                        "message": "args.expected_canvas_revision 必须是正整数。",
                    })
                actual = self._positive_int(current.get("revision"), 1)
                if expected != actual:
                    raise HeadlessCanvasError({
                        "code": "CANVAS_REVISION_CONFLICT",
                        "message": "画布已更新；本次写入未执行。请重新读取当前画布，再判断目标字段是否与已保存修改冲突。",
                        "expected_revision": expected,
                        "current_revision": actual,
                    }, status_code=409)

            # Guard before legacy shape repairs: a stale command must not alter
            # display numbers or any other data while reporting the conflict.
            candidate = copy.deepcopy(current)
            self._ensure_canvas_shape(candidate, canvas_id)
            result = self._execute_sync(candidate, action, args)
            self.save_canvas(candidate)
            if action == "update_nodes":
                result["canvas_revision"] = candidate["revision"]
            result = copy.deepcopy(result)
            # Save and cache under the same lock so concurrent stale writers
            # cannot pass the check, and retries recover a committed result.
            self._request_cache[cache_key] = (fingerprint, copy.deepcopy(result))

        return result, candidate

    async def import_script_snapshot(
        self,
        canvas_id: str,
        args: Mapping[str, Any],
        request_id: str,
        snapshot: Mapping[str, Any],
        *,
        expected_canvas_revision: int,
    ) -> dict[str, Any]:
        """Commit complete source/segment nodes, production rows and receipt once."""
        import hashlib
        import json
        import re
        import uuid

        from studio_script_import import import_fingerprint

        if canvas_id in RESERVED_SETTINGS_CANVAS_IDS:
            raise HeadlessCanvasError("剧本只能导入普通画布，不能导入模块设置图")
        fingerprint = import_fingerprint("import_script_segments", args)
        with self.lock:
            original = self._load(canvas_id)
            if original.get("id") != canvas_id or str(original.get("kind") or "").lower() != "smart":
                raise HeadlessCanvasError("剧本只能导入智能画布")
            imports = original.get("scriptImports")
            if imports is None:
                imports = {"schema_version": 1, "requests": {}, "snapshots": {}}
            if (not isinstance(imports, dict) or imports.get("schema_version") != 1
                or not isinstance(imports.get("requests"), dict) or not isinstance(imports.get("snapshots"), dict)):
                raise HeadlessCanvasError("画布剧本导入索引格式损坏，拒绝覆盖", status_code=500)
            prior = imports["requests"].get(request_id)
            if prior is not None and isinstance(prior, dict) and prior.get("server_trusted") is True:
                if not isinstance(prior, dict) or prior.get("fingerprint") != fingerprint:
                    raise HeadlessCanvasError("同一 request_id 不能提交不同剧本导入载荷", status_code=409)
                return copy.deepcopy(prior.get("receipt") or {})
            actual_revision = self._positive_int(original.get("revision"), 1)
            if expected_canvas_revision != actual_revision:
                raise HeadlessCanvasError({"code": "CANVAS_REVISION_CONFLICT",
                    "message": f"目标画布已更新，当前 revision 为 {actual_revision}；请重新读取后再导入。",
                    "current_revision": actual_revision}, status_code=409)

            candidate = copy.deepcopy(original)
            self._ensure_canvas_shape(candidate, canvas_id)
            candidate_imports = copy.deepcopy(imports)
            source_project_id = str(snapshot.get("project_id") or "")
            source_revision = self._positive_int(snapshot.get("project_revision"), 0)
            mode = str(args.get("mode") or "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", source_project_id) or not source_revision:
                raise HeadlessCanvasError("来源剧本快照身份无效")
            episodes = snapshot.get("episodes")
            if not isinstance(episodes, list) or not episodes:
                raise HeadlessCanvasError("来源剧本快照没有可导入剧集")

            import_id = "scriptimport_" + uuid.uuid4().hex
            node_by_id = {str(node.get("id")): node for node in candidate.get("nodes") or [] if isinstance(node, dict)}
            segment_orders = [self._positive_int((node.get("production") or {}).get("order"), 0)
                              for node in candidate.get("nodes") or []
                              if isinstance(node, dict) and (node.get("production") or {}).get("role") == "segment"]
            next_order = max(segment_orders + [0]) + 1
            result_episodes = []
            added_count = skipped_count = 0
            warnings = []

            # Portable workflow provenance is advisory. Only snapshots written
            # by this server's atomic import transaction may drive deduplication.
            all_prior_snapshots = [item for item in candidate_imports["snapshots"].values()
                                   if isinstance(item, dict) and item.get("server_trusted") is True]
            # Reserve room below existing work, including expanded asset rows.
            lane_y = max([420] + [float(n.get("y") or 0) + float(n.get("h") or 194) + 64
                                  for n in node_by_id.values()])
            current_import_episodes = []
            for episode_index, episode in enumerate(episodes):
                if not isinstance(episode, Mapping):
                    raise HeadlessCanvasError("来源剧集快照格式无效")
                episode_id = str(episode.get("id") or "")
                episode_hash = str(episode.get("content_sha256") or "")
                episode_body = episode.get("body_markdown")
                if (not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", episode_id)
                    or not isinstance(episode_body, str) or not re.fullmatch(r"[a-f0-9]{64}", episode_hash)
                    or hashlib.sha256(episode_body.encode("utf-8")).hexdigest() != episode_hash):
                    raise HeadlessCanvasError("来源剧集正文或指纹校验失败")
                segment_specs = episode.get("segments")
                if not isinstance(segment_specs, list) or not segment_specs:
                    raise HeadlessCanvasError("来源剧集没有已保存分段")

                matching_episode_snapshots = []
                prior_segments: dict[str, list[dict[str, Any]]] = {}
                for saved in all_prior_snapshots:
                    if not isinstance(saved, dict) or saved.get("source_project_id") != source_project_id:
                        continue
                    for saved_episode in saved.get("episodes") or []:
                        if isinstance(saved_episode, dict) and saved_episode.get("source_episode_id") == episode_id:
                            matching_episode_snapshots.append(saved_episode)
                            for saved_segment in saved_episode.get("segments") or []:
                                if isinstance(saved_segment, dict):
                                    if saved_episode.get("source_content_sha256") == episode_hash:
                                        prior_segments.setdefault(str(saved_segment.get("source_segment_id") or ""), []).append(saved_segment)
                if mode == "append" and matching_episode_snapshots and not any(
                    item.get("source_content_sha256") == episode_hash for item in matching_episode_snapshots
                ):
                    raise HeadlessCanvasError({"code": "SOURCE_SNAPSHOT_CHANGED", "message": "此剧集已有不同来源快照；请明确使用 new_snapshot，旧节点及结果会保留。"}, status_code=409)

                saved_episode = next((item for item in reversed(matching_episode_snapshots)
                    if item.get("source_content_sha256") == episode_hash), None) if mode == "append" else None
                script_node_id = str((saved_episode or {}).get("source_node_id") or "")
                script_node = node_by_id.get(script_node_id)
                if script_node is not None:
                    source_ref = script_node.get("sourceRef")
                    if not isinstance(source_ref, dict) or source_ref.get("projectId") != source_project_id \
                       or source_ref.get("episodeId") != episode_id or source_ref.get("contentSha256") != episode_hash \
                       or self._node_text(script_node) != episode_body:
                        raise HeadlessCanvasError("已导入的完整剧本来源节点已被编辑；请使用 new_snapshot 保留并另建快照。", status_code=409)
                else:
                    script_node_id = ""

                imported_segment_rows = []
                new_specs = []
                for segment in segment_specs:
                    if not isinstance(segment, Mapping):
                        raise HeadlessCanvasError("来源分段快照格式无效")
                    segment_id = str(segment.get("id") or "")
                    body = segment.get("body_markdown")
                    digest = str(segment.get("content_sha256") or "")
                    start, end = segment.get("source_start"), segment.get("source_end")
                    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", segment_id) or not isinstance(body, str)
                        or not body or not re.fullmatch(r"[a-f0-9]{64}", digest)
                        or hashlib.sha256(body.encode("utf-8")).hexdigest() != digest
                        or isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, int)
                        or not isinstance(end, int) or start < 0 or end <= start or end > len(episode_body)
                        or episode_body[start:end] != body):
                        raise HeadlessCanvasError("分段正文与完整剧集的 Unicode 码点范围不一致")
                    part_fingerprint = import_fingerprint("part", {k: segment[k] for k in
                        ("title", "source_spans", "upper_bound_sec", "target_cap_sec", "estimate_min_sec",
                         "estimate_max_sec", "design_note") if k in segment}) if segment.get("part_code") else None
                    old_matches = prior_segments.get(segment_id, []) if mode == "append" else []
                    exact_matches = [row for row in old_matches if row.get("content_sha256") == digest and
                                     row.get("part_fingerprint") == part_fingerprint]
                    if old_matches and not exact_matches:
                        raise HeadlessCanvasError({"code": "SOURCE_SEGMENT_CHANGED", "message": "同一来源分段的正文已变化；请明确使用 new_snapshot。"}, status_code=409)
                    existing = None
                    for row in reversed(exact_matches):
                        mapped_node = node_by_id.get(str(row.get("node_id") or ""))
                        if mapped_node is not None:
                            if self._node_text(mapped_node) != body:
                                raise HeadlessCanvasError("已导入分段已被编辑；请使用 new_snapshot 保留旧内容。", status_code=409)
                            existing = row
                            break
                    if existing:
                        skipped_count += 1
                        imported_segment_rows.append({"source_segment_id": segment_id,
                            "content_sha256": digest, "node_id": existing["node_id"], "order": existing.get("order"),
                            "source_start": start, "source_end": end, "part_fingerprint": part_fingerprint, "status": "skipped"})
                    else:
                        new_specs.append((segment, segment_id, body, digest, start, end, part_fingerprint))

                if new_specs and not script_node_id:
                    x = -400
                    created_source = self._create_node(candidate, {"kind": "material",
                        "title": f"{episode.get('title') or '剧集'} · 完整剧本", "text": episode_body,
                        "source_kind": "input", "x": x, "y": lane_y + (len(new_specs) - 1) * 210})
                    script_node_id = created_source["node_id"]
                    script_node = self._find_node_id(candidate, script_node_id)
                    script_ref = {"module": "script", "projectId": source_project_id,
                        "episodeId": episode_id, "projectRevision": source_revision,
                        "contentSha256": episode_hash, "importId": import_id}
                    self._validate_source_ref(script_ref)
                    script_node["sourceRef"] = script_ref
                    self._update_production(candidate, script_node, {"role": "script"})
                    node_by_id[script_node_id] = script_node
                    added_count += 1
                elif not script_node_id and imported_segment_rows:
                    warnings.append({"code": "MISSING_SOURCE_NODE", "episode_id": episode_id,
                                     "message": "已存在分段的完整来源节点已被删除；此请求保留现有分段。"})

                for segment_index, (segment, segment_id, body, digest, start, end, part_fingerprint) in enumerate(new_specs):
                    segment_title = str(segment.get("title") or "未命名分段")[:160]
                    x = 80
                    y = lane_y
                    lane_y += 420
                    created_segment = self._create_node(candidate, {"kind": "material",
                        "title": f"{episode.get('title') or '剧集'} · {segment.get('scene_title') or '场次'} · {segment_title}",
                        "text": body, "source_kind": "input", "x": x, "y": y})
                    segment_node_id = created_segment["node_id"]
                    segment_node = self._find_node_id(candidate, segment_node_id)
                    segment_ref = {"module": "script", "projectId": source_project_id,
                        "episodeId": episode_id, "sceneId": str(segment.get("scene_id") or ""),
                        "segmentId": segment_id, "projectRevision": source_revision,
                        "contentSha256": digest, "importId": import_id}
                    self._validate_source_ref(segment_ref)
                    segment_node["sourceRef"] = segment_ref
                    if segment.get("part_code"):
                        segment_node["title"] = segment_title
                        segment_node["w"] = 320
                        segment_node["productionAutoPosition"] = [x, y]
                        segment_node["scriptPart"] = {k: copy.deepcopy(segment[k]) for k in
                            ("part_code", "estimate_min_sec", "estimate_max_sec", "upper_bound_sec",
                             "target_cap_sec", "source_spans", "design_note") if k in segment}
                    self._update_production(candidate, segment_node, {"role": "segment", "order": next_order,
                        "sourceNodeId": script_node_id, "sourceStart": start, "sourceEnd": end})
                    self._add_connection(candidate, script_node_id, segment_node_id, "story")
                    node_by_id[segment_node_id] = segment_node
                    row = {"source_segment_id": segment_id, "content_sha256": digest,
                           "node_id": segment_node_id, "order": next_order, "source_start": start,
                           "source_end": end, "scene_id": segment.get("scene_id"), "part_fingerprint": part_fingerprint, "status": "added"}
                    imported_segment_rows.append(row)
                    next_order += 1
                    added_count += 1

                episode_source_ref = {"module": "script", "projectId": source_project_id,
                    "episodeId": episode_id, "projectRevision": source_revision,
                    "contentSha256": episode_hash,
                    "importId": (script_node or {}).get("sourceRef", {}).get("importId", import_id)}
                candidate_episode = {"source_episode_id": episode_id, "source_content_sha256": episode_hash,
                    "source_node_id": script_node_id, "source_ref": episode_source_ref,
                    "segments": imported_segment_rows}
                result_episodes.append({"episode_id": episode_id, "title": episode.get("title"),
                    "source_node_id": script_node_id or None, "segments": imported_segment_rows})
                current_import_episodes.append(candidate_episode)

            candidate_imports["snapshots"][import_id] = {
                "server_trusted": True,
                "source_project_id": source_project_id, "source_project_revision": source_revision,
                "scope": copy.deepcopy(snapshot.get("scope") or {}), "mode": mode,
                "payload_fingerprint": fingerprint, "created_at": int(time.time() * 1000),
                "episodes": current_import_episodes,
            }
            next_revision = actual_revision + 1
            receipt = {"request_id": request_id, "import_id": import_id, "status": "succeeded",
                "canvas_id": canvas_id, "canvas_revision": next_revision,
                "source": {"module": "script", "project_id": source_project_id,
                           "project_revision": source_revision, "scope": copy.deepcopy(snapshot.get("scope") or {})},
                "added_count": added_count, "skipped_count": skipped_count,
                "episodes": result_episodes, "warnings": warnings}
            candidate_imports["requests"][request_id] = {"server_trusted": True,
                "fingerprint": fingerprint, "receipt": copy.deepcopy(receipt)}
            candidate["scriptImports"] = candidate_imports
            self.save_canvas(candidate)
            if self._positive_int(candidate.get("revision"), 0) != next_revision:
                # A saver must advance exactly one revision for this single
                # atomic graph commit. Its mutated object is also the response
                # source of truth.
                raise HeadlessCanvasError("画布保存器返回了意外 revision；导入回执未提交")
        await self._notify(candidate)
        return receipt

    def script_import_receipt(self, canvas_id: str, request_id: str, args: Mapping[str, Any]) -> dict[str, Any] | None:
        """Find a durably committed receipt before rereading a now-changed source."""
        from studio_script_import import import_fingerprint

        fingerprint = import_fingerprint("import_script_segments", args)
        with self.lock:
            canvas = self._load(canvas_id)
            imports = canvas.get("scriptImports") or {}
            requests = imports.get("requests") if isinstance(imports, dict) else None
            prior = requests.get(request_id) if isinstance(requests, dict) else None
            if prior is None or not isinstance(prior, dict) or prior.get("server_trusted") is not True:
                return None
            if not isinstance(prior, dict) or prior.get("fingerprint") != fingerprint:
                raise HeadlessCanvasError("同一 request_id 不能提交不同剧本导入载荷", status_code=409)
            receipt = prior.get("receipt")
            if not isinstance(receipt, dict):
                raise HeadlessCanvasError("已保存的剧本导入回执损坏", status_code=500)
            return copy.deepcopy(receipt)

    def _music_import_target(self, canvas_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        if canvas_id in RESERVED_SETTINGS_CANVAS_IDS:
            raise HeadlessCanvasError("音乐 MV 只能导入普通画布，不能导入模块设置图")
        canvas = self._load(canvas_id)
        if canvas.get("id") != canvas_id or str(canvas.get("kind") or "").lower() != "smart":
            raise HeadlessCanvasError("音乐 MV 只能导入智能画布")
        imports = canvas.get("musicImports")
        if imports is None:
            imports = {"schema_version": 1, "requests": {}, "snapshots": {}}
        if (not isinstance(imports, dict) or imports.get("schema_version") != 1
                or not isinstance(imports.get("requests"), dict) or not isinstance(imports.get("snapshots"), dict)):
            raise HeadlessCanvasError("画布音乐 MV 导入索引格式损坏，拒绝覆盖", status_code=500)
        return canvas, imports

    @staticmethod
    def _music_receipt(imports: Mapping[str, Any], request_id: str, fingerprint: str) -> dict[str, Any] | None:
        if request_id not in imports["requests"]:
            return None
        prior = imports["requests"][request_id]
        if not isinstance(prior, dict) or not isinstance(prior.get("receipt"), dict):
            raise HeadlessCanvasError("已保存的音乐 MV 导入回执损坏", status_code=500)
        if prior.get("fingerprint") != fingerprint:
            raise HeadlessCanvasError("同一 request_id 不能提交不同音乐 MV 导入载荷", status_code=409)
        return copy.deepcopy(prior["receipt"])

    def music_import_receipt(self, canvas_id: str, request_id: str, args: Mapping[str, Any]) -> dict[str, Any] | None:
        fingerprint = self._fingerprint("import_music_mv", args)
        with self.lock:
            _, imports = self._music_import_target(canvas_id)
            return self._music_receipt(imports, request_id, fingerprint)

    async def import_music_mv_snapshot(
        self, canvas_id: str, args: Mapping[str, Any], request_id: str, snapshot: Mapping[str, Any],
        *, expected_canvas_revision: int,
    ) -> dict[str, Any]:
        """Save the source graph and its durable receipt in one revision."""
        receipt, candidate = await asyncio.to_thread(
            self._commit_music_mv_snapshot, canvas_id, args, request_id, snapshot, expected_canvas_revision)
        if candidate is not None:
            await self._notify(candidate)
        return receipt

    def _commit_music_mv_snapshot(self, canvas_id, args, request_id, snapshot, expected_canvas_revision):
        fingerprint = self._fingerprint("import_music_mv", args)
        with self.lock:
            original, imports = self._music_import_target(canvas_id)
            prior = self._music_receipt(imports, request_id, fingerprint)
            if prior is not None:
                return prior, None
            if type(expected_canvas_revision) is not int or expected_canvas_revision < 1:
                raise HeadlessCanvasError("expected_canvas_revision 必须是正整数")
            actual_revision = self._positive_int(original.get("revision"), 1)
            if expected_canvas_revision != actual_revision:
                raise HeadlessCanvasError({
                    "code": "CANVAS_REVISION_CONFLICT",
                    "message": f"目标画布已更新，当前 revision 为 {actual_revision}；请重新读取后再导入。",
                    "expected_revision": expected_canvas_revision, "current_revision": actual_revision,
                }, status_code=409)

            project_id = snapshot["music_project_id"]
            plan_id = snapshot["plan_id"]
            source_revision = snapshot["project_revision"]
            mode = args.get("mode", "append")
            if (project_id != args["music_project_id"] or source_revision != args["source_revision"]
                    or not plan_id or args.get("plan_id") not in (None, plan_id)
                    or mode not in ("append", "new_snapshot")):
                raise HeadlessCanvasError("音乐 MV 快照与导入请求不一致")
            if not snapshot["parts"]:
                raise HeadlessCanvasError({"code": "EMPTY_MV_PART", "message": "没有可导入的 MV 分段。"}, status_code=409)

            candidate = copy.deepcopy(original)
            candidate["revision"] = actual_revision
            self._ensure_canvas_shape(candidate, canvas_id)
            initial_count = len(candidate["nodes"])
            import_id = "musicimport_" + uuid.uuid4().hex
            node_ids, skipped_count = self._add_music_mv_nodes(candidate, snapshot, mode, import_id)
            receipt = {
                "import_id": import_id, "canvas_id": canvas_id, "canvas_revision": actual_revision + 1,
                "source_revision": source_revision, "music_project_id": project_id, "plan_id": plan_id,
                "mode": mode, "added_count": len(candidate["nodes"]) - initial_count,
                "skipped_count": skipped_count, "node_ids": node_ids,
            }
            saved_imports = copy.deepcopy(imports)
            saved_imports["snapshots"][import_id] = {
                "music_project_id": project_id, "plan_id": plan_id, "source_revision": source_revision,
                "mode": mode, "scope": copy.deepcopy(args["scope"]), "created_at": int(time.time() * 1000),
                "node_ids": copy.deepcopy(node_ids),
            }
            saved_imports["requests"][request_id] = {"fingerprint": fingerprint, "receipt": copy.deepcopy(receipt)}
            candidate["musicImports"] = saved_imports
            self.save_canvas(candidate)
        return receipt, candidate

    @staticmethod
    def _mv_timecode(seconds: float) -> str:
        minutes, tenths = divmod(round(seconds * 10), 600)
        return f"{minutes:02d}:{tenths / 10:04.1f}"

    def _add_music_mv_nodes(self, canvas, snapshot, mode, import_id):
        provenance = {"module": "music", "projectId": snapshot["music_project_id"],
                      "planId": snapshot["plan_id"], "projectRevision": snapshot["project_revision"],
                      "importId": import_id}
        existing = {}
        if mode == "append":
            for node in canvas["nodes"]:
                ref = node.get("sourceRef")
                if (node.get("type") == "smart-material" and isinstance(ref, dict)
                        and all(ref.get(field) == provenance[field] for field in ("module", "projectId", "planId"))
                        and isinstance(ref.get("kind"), str) and isinstance(ref.get("itemId"), str)):
                    existing.setdefault((ref["kind"], ref["itemId"]), []).append(node)
        # Leave all previous lanes in place, including user-edited nodes and groups.
        lane_y = max([0] + [float(node.get("y") or 0) + float(node.get("h") or 194) + 160
                            for node in canvas["nodes"]])
        node_ids = {"assets": {}, "parts": {}, "video_prompts": {}, "groups": {}}
        created = []
        skipped_count = 0

        def material(kind, item_id, digest, title, x, y, **content):
            nonlocal skipped_count
            prior = existing.get((kind, item_id), [])
            if prior:
                if any(node["sourceRef"].get("contentSha256") != digest for node in prior):
                    raise HeadlessCanvasError({
                        "code": "MUSIC_MV_SOURCE_CHANGED",
                        "message": "已有导入项的来源已变化。请使用 new_snapshot 保留旧节点并导入新快照。",
                        "kind": kind, "item_id": item_id,
                    }, status_code=409)
                skipped_count += 1
                return prior[-1]["id"], False
            if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise HeadlessCanvasError("音乐 MV 快照缺少有效的内容指纹")
            result = self._create_node(canvas, {"kind": "material", "title": title, "x": x, "y": y, **content},
                                       reconcile=False)
            node = canvas["nodes"][-1]
            node["sourceRef"] = {**provenance, "kind": kind, "itemId": item_id, "contentSha256": digest}
            created.append(node)
            return result["node_id"], True

        def group(key, title, x, kind, members):
            if not members:
                return
            result = self._group_nodes(canvas, {"title": title, "node_ids": members})
            node = canvas["nodes"][-1]
            node["sourceRef"] = {**provenance, "kind": kind, "itemId": f"group:{key}:{import_id}",
                                 "contentSha256": self._fingerprint(title, {"members": members})}
            # Members are inset by the same amount _fit_group uses.
            node["x"] = x
            node_ids["groups"][key] = result["node_id"]

        song_ids = []
        song_y = lane_y + 62
        audio = snapshot.get("audio_media")
        if audio:
            binding = snapshot["audio_binding"]
            audio_id = binding.get("audio_variant_id") or binding.get("reference_audio_id") or audio["id"]
            media = {"kind": "audio", "url": audio["url"], "name": audio.get("name") or snapshot["song_title"]}
            for source_key, media_key in (("asset_id", "assetId"), ("result_id", "resultId"),
                                          ("mime", "mime"), ("duration", "duration")):
                if audio.get(source_key) is not None:
                    media[media_key] = audio[source_key]
            node_ids["audio"], added = material(
                "audio", audio_id, self._fingerprint("audio", media), media["name"] or "绑定音频",
                138, song_y, media=[media])
            if added:
                song_ids.append(node_ids["audio"])
                song_y += 230
        node_ids["lyrics"], added = material(
            "lyrics", "lyrics", snapshot["full_lyrics_sha256"], "歌词与时间轴", 138, song_y,
            text=snapshot["full_lyrics_text"])
        if added:
            song_ids.append(node_ids["lyrics"])
            song_y += 230
        if snapshot.get("visual_anchor_text"):
            node_ids["visual_anchor"], added = material(
                "visual_anchor", "visual_anchor", snapshot["visual_anchor_sha256"], "全片视觉母体锚定", 138, song_y,
                text=snapshot["visual_anchor_text"])
            if added:
                song_ids.append(node_ids["visual_anchor"])
        group("song", "歌曲母源", 120, "lyrics", song_ids)

        assets_by_category = {category: [] for category in self.MUSIC_MV_ASSET_GROUPS}
        for asset in snapshot["assets"]:
            category = asset.get("category")
            assets_by_category[category if category in assets_by_category else None].append(asset)
        asset_y = lane_y + 62
        for category, title in self.MUSIC_MV_ASSET_GROUPS.items():
            members = []
            for asset in assets_by_category[category]:
                asset_title = asset["name"]
                if asset.get("layout_badge"):
                    asset_title += f" · {asset['layout_badge']}"
                node_id, added = material("asset", asset["id"], asset["content_sha256"], asset_title,
                                          578, asset_y, text=asset["body_markdown"])
                node_ids["assets"][asset["id"]] = node_id
                if added:
                    members.append(node_id)
                    asset_y += 230
            if members:
                group(category or "uncategorized", title, 560, "asset", members)
                asset_y += 68

        part_y = lane_y + 62
        for part in sorted(snapshot["parts"], key=lambda item: item["order"]):
            part_id, code = part["id"], part["part_code"]
            start, end = (self._mv_timecode(part[key]) for key in ("start_sec", "end_sec"))
            title = f"{code}｜{start}–{end} ({part['duration_sec']:.1f}s)｜{part['part_title']}"
            info_id, info_added = material("part", part_id, part["content_sha256"], title, 1040, part_y,
                                           text=part["info_markdown"])
            node_ids["parts"][part_id] = info_id
            if info_added:
                created[-1]["musicPart"] = {"order": part["order"], "part_code": code}
                self._add_connection(canvas, node_ids["lyrics"], info_id, "story")
            prompt_added = False
            if part["video_prompt"].strip():
                prompt_id, prompt_added = material(
                    "video_prompt", part_id, part["video_prompt_sha256"], f"{code} · 视频提示词", 1440, part_y,
                    text=part["video_prompt"])
                node_ids["video_prompts"][part_id] = prompt_id
                if prompt_added:
                    self._add_connection(canvas, info_id, prompt_id, "story")
                    for ref in sorted(part["asset_refs"], key=lambda item: item["slot"]):
                        asset_id = node_ids["assets"].get(ref["asset_id"])
                        # Missing or archived slots are retained at the source.
                        if asset_id:
                            self._add_connection(canvas, asset_id, prompt_id, "input",
                                                 target_field_key=f"{ref['media_type']}:{ref['slot']}")
            if info_added or prompt_added:
                part_y += 230
        self._reconcile(canvas, targets=created)
        return node_ids, skipped_count

    @staticmethod
    def _validate_source_ref(value: Mapping[str, Any]) -> None:
        import re

        allowed = {"module", "projectId", "episodeId", "sceneId", "segmentId", "projectRevision", "contentSha256", "importId"}
        required = {"module", "projectId", "episodeId", "projectRevision", "contentSha256", "importId"}
        if set(value) - allowed or required - set(value):
            raise HeadlessCanvasError("剧本来源引用字段不合法")
        if value.get("module") != "script" or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(value.get("projectId") or "")):
            raise HeadlessCanvasError("剧本来源引用身份无效")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(value.get("episodeId") or "")):
            raise HeadlessCanvasError("剧本来源引用集 ID 无效")
        if isinstance(value.get("projectRevision"), bool) or not isinstance(value.get("projectRevision"), int) or value["projectRevision"] < 1:
            raise HeadlessCanvasError("剧本来源引用 revision 无效")
        if not re.fullmatch(r"[a-f0-9]{64}", str(value.get("contentSha256") or "")):
            raise HeadlessCanvasError("剧本来源引用指纹无效")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(value.get("importId") or "")):
            raise HeadlessCanvasError("剧本来源引用导入 ID 无效")
        for key in ("sceneId", "segmentId"):
            if key in value and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(value.get(key) or "")):
                raise HeadlessCanvasError(f"剧本来源引用 {key} 无效")

    def _load(self, canvas_id: str) -> dict[str, Any]:
        canvas = self.load_canvas(canvas_id)
        if not isinstance(canvas, dict):
            raise HeadlessCanvasError("画布数据必须是对象")
        return canvas

    @staticmethod
    def _restore(canvas: dict[str, Any], source: dict[str, Any]) -> None:
        canvas.clear()
        canvas.update(copy.deepcopy(source))

    @staticmethod
    def _fingerprint(action: str, args: Mapping[str, Any]) -> str:
        payload = json.dumps([action, args], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    async def _notify(self, canvas: dict[str, Any]) -> None:
        if self.notify is None:
            return
        value = self.notify(canvas)
        if inspect.isawaitable(value):
            await value

    def _ensure_canvas_shape(self, canvas: dict[str, Any], canvas_id: str) -> bool:
        changed = False
        if canvas.get("id") != canvas_id:
            canvas["id"] = canvas_id
            changed = True
        if not isinstance(canvas.get("nodes"), list):
            canvas["nodes"] = []
            changed = True
        if not isinstance(canvas.get("connections"), list):
            canvas["connections"] = []
            changed = True

        used: set[int] = set()
        next_number = self._positive_int(canvas.get("nextNodeNumber"), 1)
        for node in canvas["nodes"]:
            if not isinstance(node, dict):
                raise HeadlessCanvasError("画布包含无效节点")
            current = self._positive_int(node.get("displayNumber"), 0)
            if not current or current in used:
                while next_number in used:
                    next_number += 1
                node["displayNumber"] = next_number
                current = next_number
                changed = True
            elif node.get("displayNumber") != current:
                node["displayNumber"] = current
                changed = True
            used.add(current)
            next_number = max(next_number, current + 1)
        if self._positive_int(canvas.get("nextNodeNumber"), 0) != next_number:
            canvas["nextNodeNumber"] = next_number
            changed = True
        return changed

    @staticmethod
    def _positive_int(value: Any, default: int = 0) -> int:
        if isinstance(value, bool):
            return default
        try:
            value = int(value)
        except (TypeError, ValueError):
            return default
        return value if value > 0 else default

    def _allocate_display_number(self, canvas: dict[str, Any]) -> int:
        number = self._positive_int(canvas.get("nextNodeNumber"), 1)
        used = {self._positive_int(node.get("displayNumber"), 0) for node in canvas.get("nodes", [])}
        while number in used:
            number += 1
        canvas["nextNodeNumber"] = number + 1
        return number

    def _new_id(self, canvas: dict[str, Any], prefix: str) -> str:
        used = {str(node.get("id")) for node in canvas.get("nodes", [])}
        while True:
            value = f"{prefix}_{uuid.uuid4().hex}"
            if value not in used:
                return value

    def _find_node(self, canvas: dict[str, Any], args: Mapping[str, Any], *, required: bool = True) -> dict[str, Any] | None:
        node_id_present = "node_id" in args
        number_present = "node_number" in args
        by_id = None
        by_number = None
        if node_id_present:
            requested_id = args.get("node_id")
            by_id = next((node for node in canvas["nodes"] if node.get("id") == requested_id), None)
        if number_present:
            number = self._positive_int(args.get("node_number"), 0)
            if not number:
                raise HeadlessCanvasError("node_number 必须是正整数")
            by_number = next((node for node in canvas["nodes"] if node.get("displayNumber") == number), None)
        if node_id_present and number_present and (by_id is None or by_number is None or by_id is not by_number):
            raise HeadlessCanvasError("node_id 与 node_number 指向不同节点")
        node = by_id or by_number
        if node is None and required:
            if node_id_present:
                raise HeadlessCanvasError(f"节点不存在：{args.get('node_id')}")
            raise HeadlessCanvasError(f"节点编号不存在：{args.get('node_number')}")
        return node

    def _find_node_id(self, canvas: dict[str, Any], value: Any) -> dict[str, Any]:
        node = next((item for item in canvas["nodes"] if item.get("id") == value), None)
        if node is None:
            raise HeadlessCanvasError(f"节点不存在：{value}")
        return node

    def _execute_sync(self, canvas: dict[str, Any], action: str, args: Mapping[str, Any]) -> dict[str, Any]:
        if action == "create_node":
            return self._create_node(canvas, args)
        if action == "update_nodes":
            return self._update_nodes(canvas, args)
        if action == "update_node":
            return self._update_node(canvas, args)
        if action == "duplicate_node":
            return self._duplicate_node(canvas, args)
        if action == "group_nodes":
            return self._group_nodes(canvas, args)
        if action == "connect":
            return self._connect(canvas, args)
        if action == "disconnect":
            return self._disconnect(canvas, args)
        if action == "delete_node":
            return self._delete_node(canvas, args)
        if action == "arrange":
            return self._arrange(canvas, args)
        if action == "snapshot":
            return {"canvas": copy.deepcopy(canvas)}
        if action == "production_status":
            return {"rows": self._production_rows(canvas)}
        raise HeadlessCanvasError(f"Unsupported action: {action}")

    async def _run_node(self, canvas: dict[str, Any], args: Mapping[str, Any], request_id: str) -> dict[str, Any]:
        with self.lock:
            node = self._find_node(canvas, args)
            if not self._is_execution(node):
                raise HeadlessCanvasError("请选择执行节点")
            self._reconcile(canvas)
            if node.get("creationOwnerNodeId") != node.get("id"):
                node["creationParentId"] = node.get("creationId")
                node["creationId"] = self._new_creation_id()
                node["creationOwnerNodeId"] = node["id"]
                node["creationRevision"] = self._positive_int(node.get("creationRevision"), 1) + 1

        value = self.submit_run(canvas, node, request_id)
        if inspect.isawaitable(value):
            value = await value
        task_ids, returned_tasks = self._task_result(value)
        tasks = returned_tasks or self._tasks_by_id(canvas, task_ids)
        return {
            "node_id": node["id"],
            "task_ids": task_ids,
            "tasks": tasks,
            "versions": copy.deepcopy(node.get("resultVersions") or []),
        }

    async def _cancel_run(self, canvas: dict[str, Any], args: Mapping[str, Any]) -> dict[str, Any]:
        task_id = str(args.get("task_id") or args.get("node_id") or "").strip()
        if not task_id and "node_number" in args:
            task_id = str(self._find_node(canvas, args)["id"])
        if not task_id:
            raise HeadlessCanvasError("请提供 task_id 或 node_id")
        node = next(
            (
                candidate
                for candidate in canvas["nodes"]
                if any(str(task.get("id")) == task_id for task in candidate.get("creationTasks") or [])
            ),
            None,
        )
        if node is None:
            if "node_id" in args or "node_number" in args:
                node = self._find_node(canvas, args)
            else:
                node = self._find_node_id(canvas, task_id)
        value = self.cancel_run(canvas, node, task_id)
        if inspect.isawaitable(value):
            await value
        return {"cancelled": task_id}

    @staticmethod
    def _task_result(value: Any) -> tuple[list[str], list[dict[str, Any]]]:
        returned_tasks: list[dict[str, Any]] = []
        if isinstance(value, Mapping):
            returned_tasks = [copy.deepcopy(item) for item in value.get("tasks") or [] if isinstance(item, dict)]
            value = value.get("task_ids", value.get("taskIds", []))
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, (list, tuple)):
            raise HeadlessCanvasError("submit_run 必须返回 task_ids 数组")
        task_ids = [str(item.get("id") if isinstance(item, dict) else item) for item in value]
        task_ids = [item for item in task_ids if item]
        return task_ids, returned_tasks

    @staticmethod
    def _tasks_by_id(canvas: dict[str, Any], task_ids: list[str]) -> list[dict[str, Any]]:
        by_id = {
            str(task.get("id")): task
            for node in canvas.get("nodes") or []
            for task in node.get("creationTasks") or []
            if isinstance(task, dict) and task.get("id") is not None
        }
        return [copy.deepcopy(by_id[task_id]) for task_id in task_ids if task_id in by_id]

    def _creation_defaults(self, canvas, kind, args):
        """Resolve a saved port before allocating an ordinary project node."""
        slot = str(args.get("slot") or kind)
        if args.get("slot") and (slot not in HYPIT_OUTPUT_KINDS or
                (kind not in {"app", "comfy", slot} and not (slot == "voice" and kind == "audio"))):
            raise HeadlessCanvasError("节点类型与请求的画布输出用途不匹配")
        if (kind == "material" or canvas.get("id") in RESERVED_SETTINGS_CANVAS_IDS
                or slot not in HYPIT_OUTPUT_KINDS or self.load_default_graph is None):
            return kind, {}, {}
        graph = self.load_default_graph()
        pair = canvas_port_sources(graph).get(slot)
        if not pair:
            if (args.get("defer_configuration") is True and kind in self.MODEL_FIELDS
                    and not args.get("provider_id") and not args.get("model")):
                return kind, {}, {}
            if args.get("slot") and not (args.get("provider_id") and args.get("model")):
                raise HeadlessCanvasError(f"请先在 API 设置 → 画布连接 {slot} 输出端口")
            return kind, {}, {}
        _, source = pair
        source_kind = self._kind_for_node(source)
        explicit_model = any(key in args for key in ("provider_id", "model", "option_id", "operation", "region"))
        if source_kind != kind and (explicit_model or kind in {"app", "comfy"}):
            if args.get("slot"):
                raise HeadlessCanvasError("请求的执行类型与画布输出端口来源不一致")
            return kind, {}, {}
        settings = source.get("runSettings") or {}
        if source_kind in self.MODEL_FIELDS:
            defaults = canvas_model_defaults(source)
            same_selection = all(
                str(args[key] or "") == str(defaults[key] or "")
                for key in ("provider_id", "model", "option_id", "operation", "region") if key in args
            )
            keys = {"count", "videoUseFrameRoles", "textSystemEnabled", "textSystemPrompt"} if same_selection else set()
            if not same_selection:
                defaults = {key: defaults[key] for key in ("provider_id", "model")}
        elif source_kind == "app":
            keys = {"rhConfigKey", "rhAppId", "rhWorkflowId", "rhMode", "rhRegion", "region",
                    "rhPayment", "rhInstanceType", "rhFields", "rhSchemaSnapshot", "rhParams",
                    "rhOptionalImageMode"}
            defaults = {}
        elif source_kind == "comfy":
            keys = {"comfyWorkflow", "comfyMode", "comfyFields", "workflowFields", "comfyParams"}
            defaults = {}
        else:
            raise HeadlessCanvasError(f"{slot} 输出端口需要连接执行节点")
        if source_kind in {"app", "comfy"}:
            identity_keys = ("rhConfigKey", "rhAppId", "rhWorkflowId") if source_kind == "app" else ("comfyWorkflow",)
            if not any(settings.get(key) for key in identity_keys):
                raise HeadlessCanvasError(f"请先配置 {slot} 输出端口所连的应用或工作流")
            overrides = args.get("run_settings") or {}
            if isinstance(overrides, Mapping) and any(key in overrides and overrides[key] != settings.get(key)
                                                      for key in identity_keys):
                raise HeadlessCanvasError("指定的应用或工作流与用途来源不同，请使用明确的 app/comfy 节点配置")
        return source_kind, defaults, {key: copy.deepcopy(settings[key]) for key in keys if key in settings}

    def _create_node(self, canvas: dict[str, Any], args: Mapping[str, Any], *, reconcile: bool = True) -> dict[str, Any]:
        kind = str(args.get("kind") or "").strip()
        if kind == "hypit_output":
            return self._create_hypit_output(canvas, args)

        title = str(args.get("title") or "").strip()
        if not title:
            raise HeadlessCanvasError("请提供有实际意义的节点名称 title")
        kind, defaults, template_settings = self._creation_defaults(canvas, kind, args)
        node_type = self.NODE_TYPES.get(kind)
        if not node_type:
            raise HeadlessCanvasError("kind 必须为 material/text/image/video/audio/music/app/comfy/hypit_output")

        node_id = self._new_id(canvas, "material" if kind == "material" else "run")
        x = self._number(args.get("x", 0), "x")
        y = self._number(args.get("y", 0), "y")
        node = {
            "id": node_id,
            "type": node_type,
            "x": x,
            "y": y,
            "title": title[:160],
            "displayNumber": self._allocate_display_number(canvas),
            "created_at": int(time.time() * 1000),
        }

        needs_configuration = False
        if kind == "material":
            items = args.get("media", [])
            if "text" in args:
                text = str(args.get("text") or "")
                items = [{"kind": "text", "text": text, "content": text, "name": title}]
            if not isinstance(items, list):
                raise HeadlessCanvasError("media must be an array")
            node["sourceKind"] = str(args.get("source_kind") or args.get("sourceKind") or "input")
            node["images"] = copy.deepcopy(items)
            if len(items) > 1:
                node["title"] = title[:160] or "素材组"
                node["scale"] = 0.8
            elif len(items) == 1:
                node["w"] = 316
                node["h"] = 194
                node["mediaSizeMode"] = "auto"
            self._ensure_creation(node)
            configure_args = dict(args)
            configure_args.pop("text", None)
            self._configure_node(canvas, node, configure_args)
        else:
            node.update(
                {
                    "w": 316,
                    "h": 194,
                    "outputKind": self.OUTPUT_KINDS[node_type],
                    "images": [],
                    "promptDraftHtml": "",
                    "promptDraftText": "",
                    "runSettings": {**self._base_run_settings(kind), **template_settings},
                }
            )
            self._ensure_creation(node)
            effective = dict(args)
            if kind in self.MODEL_FIELDS:
                provider = effective.get("provider_id", defaults.get("provider_id"))
                model = effective.get("model", defaults.get("model"))
                if not provider and not model and args.get("defer_configuration"):
                    needs_configuration = True
                    effective.pop("provider_id", None)
                    effective.pop("model", None)
                    effective.pop("parameters", None)
                else:
                    if not provider or not model:
                        raise HeadlessCanvasError("请在 API 设置 → 画布将已配置的执行节点连接到对应用途的输出端口，或明确提供平台和模型")
                    effective["provider_id"] = provider
                    effective["model"] = model
                    for key in ("option_id", "operation", "region"):
                        if defaults.get(key):
                            effective.setdefault(key, defaults[key])
                    default_parameters = defaults.get("parameters") or {}
                    explicit_parameters = effective.get("parameters")
                    if explicit_parameters is not None and not isinstance(explicit_parameters, Mapping):
                        raise HeadlessCanvasError("parameters 必须是对象")
                    changed_model = provider != defaults.get("provider_id") or model != defaults.get("model")
                    merged = {} if changed_model else copy.deepcopy(dict(default_parameters))
                    merged.update(copy.deepcopy(dict(explicit_parameters or {})))
                    effective["parameters"] = merged
            else:
                explicit_settings = effective.get("run_settings", {})
                if not isinstance(explicit_settings, Mapping):
                    raise HeadlessCanvasError("run_settings 必须是对象")
                explicit_settings = dict(explicit_settings)
                param_key = "rhParams" if kind == "app" else "comfyParams"
                if template_settings and param_key in explicit_settings:
                    if not isinstance(explicit_settings[param_key], Mapping):
                        raise HeadlessCanvasError(f"{param_key} 必须是对象")
                    explicit_settings[param_key] = {**(template_settings.get(param_key) or {}),
                                                    **explicit_settings[param_key]}
                effective["run_settings"] = explicit_settings
            self._configure_node(canvas, node, effective)

        if not {"x", "y"}.intersection(args) and any(n.get("scriptPart") for n in canvas["nodes"]):
            node["productionAutoPosition"] = [x, y]
        canvas["nodes"].append(node)
        if reconcile:
            self._reconcile(canvas)
        result = {"node_id": node_id, "node": copy.deepcopy(node)}
        if needs_configuration:
            result["needs_configuration"] = True
        return result

    def _create_hypit_output(self, canvas: dict[str, Any], args: Mapping[str, Any]) -> dict[str, Any]:
        module_id = self._settings_module_id(canvas)
        allowed_slots = MODULE_SETTINGS_CANVAS_OUTPUT_SLOTS.get(module_id, ())
        if not module_id or not allowed_slots:
            raise HeadlessCanvasError("输出端口只能创建在已登记的模块设置图中")
        slot = str(args.get("slot") or args.get("hypitSlot") or "").strip().lower()
        if slot not in allowed_slots:
            raise HeadlessCanvasError(f"{module_id} 设置图仅允许输出用途：{','.join(allowed_slots)}")
        existing = next((node for node in canvas.get("nodes", [])
                         if isinstance(node, dict)
                         and node.get("type") == "smart-hypit-output"
                         and str(node.get("hypitSlot") or "").strip().lower() == slot), None)
        if existing is not None:
            return {
                "node_id": str(existing["id"]),
                "node": copy.deepcopy(existing),
                "existing": True,
                "focus": True,
            }

        titles = {
            "text": "文本输出", "image": "图片输出", "video": "视频输出",
            "audio": "音频输出", "music": "音乐输出", "voice": "语音输出",
        }
        index = allowed_slots.index(slot)
        node = {
            "id": self._new_id(canvas, f"hypit-output-{slot}"),
            "type": "smart-hypit-output",
            "hypitSlot": slot,
            "outputKind": HYPIT_OUTPUT_KINDS[slot],
            "x": self._number(args.get("x", 720), "x"),
            "y": self._number(args.get("y", index * 205), "y"),
            "w": 300,
            "h": 150,
            "title": str(args.get("title") or titles[slot])[:160],
            "images": [],
            "displayNumber": self._allocate_display_number(canvas),
            "created_at": int(time.time() * 1000),
        }
        canvas.setdefault("nodes", []).append(node)
        try:
            validate_hypit_settings_canvas(
                canvas,
                canvas_id=str(canvas.get("id") or ""),
                module_id=module_id,
            )
        except (TypeError, ValueError) as exc:
            raise HeadlessCanvasError(str(exc)) from exc
        return {"node_id": node["id"], "node": copy.deepcopy(node), "existing": False}

    def _base_run_settings(self, kind: str) -> dict[str, Any]:
        settings: dict[str, Any] = {"engine": "api", "apiKind": kind, "capabilityParameters": {}}
        if kind in self.MODEL_FIELDS:
            provider_key, model_key, family_key, _ = self.MODEL_FIELDS[kind]
            settings.update({provider_key: "", model_key: "", family_key: ""})
            if kind == "image":
                settings["count"] = 1
        elif kind == "app":
            settings.update({"engine": "runninghub", "apiKind": "image", "rhMode": "app"})
        elif kind == "comfy":
            settings.update({"engine": "comfy", "apiKind": "image", "comfyMode": "custom"})
        return settings

    def _update_node(self, canvas: dict[str, Any], args: Mapping[str, Any]) -> dict[str, Any]:
        node = self._find_node(canvas, args)
        self._ensure_creation(node)
        self._check_expected_revision(node, args)
        backup = copy.deepcopy(node)
        try:
            self._configure_node(canvas, node, args)
            self._reconcile(canvas)
        except Exception:
            node.clear()
            node.update(backup)
            raise
        return {"node_id": node["id"], "node": copy.deepcopy(node)}

    def _update_nodes(self, canvas: dict[str, Any], args: Mapping[str, Any]) -> dict[str, Any]:
        updates = args.get("updates")
        if set(args) != {"updates", "expected_canvas_revision"} or not isinstance(updates, list) or not 1 <= len(updates) <= 128:
            raise HeadlessCanvasError("update_nodes 需要 expected_canvas_revision 和 1–128 项 updates")
        fields = {"title", "text", "creation_details", "x", "y", "w", "h", "production", "model",
                  "provider_id", "parameters", "run_settings", "hypit_input_locked", "hypitInputLocked",
                  "operation", "option_id", "region"}
        targets = {node["id"]: node for node in canvas["nodes"]}
        updated = []
        positions = {}
        for patch in updates:
            if not isinstance(patch, dict) or not (patch.keys() & fields) or patch.keys() - fields - {"node_id", "expected_revision"}:
                raise HeadlessCanvasError("每项须包含 node_id 和可修改字段")
            node_id = patch.get("node_id")
            if not isinstance(node_id, str) or node_id not in targets or node_id in updated:
                raise HeadlessCanvasError("节点 ID 缺失、不存在或重复")
            node = targets[node_id]
            if patch.keys() & {"operation", "option_id", "region"} and not patch.keys() & {"parameters", "model", "provider_id"}:
                raise HeadlessCanvasError("指定模型选项时，请一并提交 model、provider_id 或 parameters")
            if node.get("type") == "smart-group" and patch.keys() & {"x", "y"}:
                raise HeadlessCanvasError("指定坐标请定位组内节点；自动整理整个组使用 arrange.node_ids")
            if "text" in patch and not (self._is_material(node) or self._is_execution(node)):
                raise HeadlessCanvasError("该节点不支持修改文本")
            self._ensure_creation(node)
            self._check_expected_revision(node, patch)
            self._configure_node(canvas, node, patch)
            if patch.keys() & {"x", "y"}:
                positions[node_id] = [node.get("x", 0), node.get("y", 0)]
            updated.append(node_id)
        if positions:
            self._arrange(canvas, {"positions": positions})
        self._reconcile(canvas)
        return {"node_ids": updated}

    def _configure_node(self, canvas: dict[str, Any], node: dict[str, Any], args: Mapping[str, Any]) -> None:
        lock_keys = [key for key in ("hypitInputLocked", "hypit_input_locked") if key in args]
        if lock_keys:
            if not SETTINGS_CANVAS_MODULES.get(str(canvas.get("id") or "")):
                raise HeadlessCanvasError("hypitInputLocked 仅适用于模块生成设置图")
            if not self._is_material(node) or str(node.get("sourceKind") or "").lower() == "result":
                raise HeadlessCanvasError("只有输入素材可以设置 hypitInputLocked")
            values = [args[key] for key in lock_keys]
            if any(type(value) is not bool for value in values) or any(value != values[0] for value in values[1:]):
                raise HeadlessCanvasError("hypitInputLocked 必须是布尔值")
            node["hypitInputLocked"] = values[0]

        if "creation_details" in args:
            details = args.get("creation_details")
            if not isinstance(details, str):
                raise HeadlessCanvasError("创作说明请填写 Markdown 文本")
            node["creationDetails"] = details
            node["creationRevision"] = self._positive_int(node.get("creationRevision"), 1) + 1

        kind = self._kind_for_node(node)
        if any(key in args for key in ("provider_id", "model", "parameters")):
            if kind not in self.MODEL_FIELDS:
                raise HeadlessCanvasError("此节点请通过 run_settings 配置应用或工作流")
            self._configure_model(node, kind, args, canvas_id=str(canvas.get("id") or ""))

        if "run_settings" in args:
            if kind == "app":
                allowed = self.APP_RUN_SETTINGS
            elif kind == "comfy":
                allowed = self.COMFY_RUN_SETTINGS
            else:
                raise HeadlessCanvasError("普通模型使用 provider_id、model 和 parameters 配置")
            run_settings = args.get("run_settings")
            if not isinstance(run_settings, Mapping):
                raise HeadlessCanvasError("run_settings 必须是对象")
            unsupported = set(run_settings) - allowed
            if unsupported:
                raise HeadlessCanvasError(f"包含未支持的应用设置字段：{sorted(unsupported)}")
            current = node.setdefault("runSettings", {})
            if kind == "app" and ("rhConfigKey" in run_settings or "rhAppId" in run_settings):
                app_id = str(run_settings.get("rhAppId") or "").strip()
                key = str(run_settings.get("rhConfigKey", f"app:{app_id}") or "").strip()
                mode, _, entry = key.partition(":")
                if mode not in {"app", "workflow"} or not entry.strip() or ("rhAppId" in run_settings and key != f"app:{app_id}"):
                    raise HeadlessCanvasError("请核对 rhConfigKey 与应用 ID，二者须指向同一应用")
                old_key = current.get("rhConfigKey") or (f"app:{current['rhAppId']}" if current.get("rhAppId") else "")
                if old_key and old_key != key:
                    canvas["connections"] = [edge for edge in canvas.get("connections") or []
                                             if edge.get("to") != node["id"] or (edge.get("kind") or "flow") not in {"input", "flow"}]
                    node["inputNodeIds"] = []
                    for name in ("rhFields", "rhSchemaSnapshot", "rhInputBindings", "rhRandomActive", "rhParams", "rhWorkflowJson"):
                        current.pop(name, None)
                current.pop("rhAppId" if mode == "workflow" else "rhWorkflowId", None)
                current["rhWorkflowId" if mode == "workflow" else "rhAppId"] = entry
                current.update(rhConfigKey=key, rhMode=mode)
                run_settings = {k: v for k, v in run_settings.items() if k not in {"rhConfigKey", "rhAppId"}}
            current.update(copy.deepcopy(dict(run_settings)))
            if kind == "app":
                node["runSettings"]["engine"] = "runninghub"
                node["runSettings"]["apiKind"] = "image"
            else:
                node["runSettings"]["engine"] = "comfy"
                node["runSettings"]["apiKind"] = "image"

        for key in ("x", "y", "w", "h"):
            if key not in args:
                continue
            value = self._number(args[key], key)
            if key in {"w", "h"} and value <= 0:
                raise HeadlessCanvasError(f"Invalid {key}")
            node[key] = value
        if "title" in args:
            node["title"] = str(args.get("title") or "")[:160]

        if "text" in args:
            text = str(args.get("text") or "")
            if self._is_material(node):
                images = node.get("images") or []
                if images and any(self._media_kind(item) != "text" for item in images):
                    raise HeadlessCanvasError("Only text material accepts text")
                if images:
                    node.setdefault("resultVersions", [self._snapshot(node, f"initial:{node['id']}")])
                    node["creationParentId"] = node.get("creationId")
                    node["creationId"] = self._new_creation_id()
                    node["creationOwnerNodeId"] = node["id"]
                node["images"] = [{"kind": "text", "text": text, "content": text, "name": node.get("title") or "正文.md"}]
                node.setdefault("resultVersions", [])
                node["resultVersions"].append(self._snapshot(node, self._new_id_for_version()))
                node["activeResultVersion"] = len(node["resultVersions"]) - 1
                node["creationRevision"] = self._positive_int(node.get("creationRevision"), 1) + 1
            elif self._is_execution(node):
                node["promptDraftText"] = text
                node["promptDraftHtml"] = html.escape(text, quote=True)
                node["promptDraftTouched"] = True

        if "production" in args:
            self._update_production(canvas, node, args.get("production"))

        if self._is_execution(node):
            node.setdefault("runSettings", {})
            self._normalize_run_settings(node)
        self._ensure_creation(node)

    def _configure_model(self, node: dict[str, Any], kind: str, args: Mapping[str, Any], *, canvas_id="") -> None:
        provider_key, model_key, family_key, api_kind = self.MODEL_FIELDS[kind]
        source = node.setdefault("runSettings", {})
        provider = args.get("provider_id", source.get(provider_key))
        model = args.get("model", source.get(model_key))
        provider = str(provider or "").strip()
        model = str(model or "").strip()
        if not provider or not model:
            raise HeadlessCanvasError("必须明确指定 provider_id 和 model，不能猜测模型")
        if "parameters" in args and args.get("parameters") is not None and not isinstance(args.get("parameters"), Mapping):
            raise HeadlessCanvasError("parameters 必须是对象")
        changed_model = source.get(provider_key) != provider or source.get(model_key) != model
        previous_selection = node.get("modelSelection") if isinstance(node.get("modelSelection"), dict) else {}
        previous_region = previous_selection.get("region_id") or source.get("region") or source.get("rhRegion") or ""
        changed_contract = changed_model or any(
            key in args and str(args[key] or "").strip() != str(previous_selection.get(key) or "")
            for key in ("option_id", "operation")
        ) or ("region" in args and str(args.get("region") or "") != previous_region)
        existing = {}
        if not changed_contract:
            existing = copy.deepcopy((source.get("capabilityParameters") or {}).get(model) or {})
        requested = existing
        if "parameters" in args:
            requested.update(copy.deepcopy(dict(args.get("parameters") or {})))
        inherited = {} if changed_contract else previous_selection
        option_id = str(args.get("option_id") or inherited.get("option_id") or "").strip()
        operation = str(args.get("operation") or inherited.get("operation") or "").strip()
        try:
            signature = inspect.signature(self.validate_model)
            accepts_extra = any(
                parameter.kind == inspect.Parameter.VAR_KEYWORD
                for parameter in signature.parameters.values()
            )
            kwargs = {}
            for key, value in (
                ("canvas_id", canvas_id), ("option_id", option_id), ("operation", operation),
                ("region", str(args.get("region") or source.get("rhRegion") or source.get("region") or "")),
            ):
                if accepts_extra or key in signature.parameters:
                    kwargs[key] = value
        except (TypeError, ValueError):
            kwargs = {}
        profile = self.validate_model(api_kind, provider, model, requested, **kwargs)
        if not isinstance(profile, Mapping):
            raise HeadlessCanvasError("模型能力档案无效")
        if not profile.get("runnable"):
            raise HeadlessCanvasError("模型未启用或适配不可用")
        profile_parameters = profile.get("parameters") or {}
        if not isinstance(profile_parameters, Mapping) or any(key not in profile_parameters for key in requested):
            unsupported = [key for key in requested if key not in profile_parameters]
            raise HeadlessCanvasError(f"模型不支持参数：{', '.join(map(str, unsupported))}")
        source[provider_key] = provider
        source[model_key] = model
        source[family_key] = str(profile.get("family_id") or profile.get("familyId") or "")
        if args.get("region"):
            source["region"] = str(args["region"])
        if option_id or operation:
            node["modelSelection"] = {
                "schema_version": 2,
                "option_id": option_id,
                "connection_id": provider,
                "region_id": str(args.get("region") or source.get("rhRegion") or source.get("region") or ""),
                "operation": str(profile.get("operation") or operation),
                "parameters": copy.deepcopy(requested),
                "revision": int(previous_selection.get("revision") or 0) + 1,
            }
        elif changed_contract:
            node.pop("modelSelection", None)
        source.setdefault("capabilityParameters", {})[model] = requested
        if kind == "image" and "count" in requested:
            value = requested["count"]
            source["count"] = 1 if value == "__canvas_unset__" else value
        source["apiKind"] = "text" if kind == "text" else kind
        source["engine"] = "api"

    @staticmethod
    def _check_expected_revision(node: dict[str, Any], args: Mapping[str, Any]) -> None:
        if "expected_revision" not in args:
            return
        expected = args.get("expected_revision")
        actual = node.get("creationRevision")
        if expected != actual:
            raise HeadlessCanvasError("节点已修改，请重新读取再更新")

    @staticmethod
    def _number(value: Any, name: str) -> int | float:
        if isinstance(value, bool):
            raise HeadlessCanvasError(f"Invalid {name}")
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise HeadlessCanvasError(f"Invalid {name}") from None
        if not math.isfinite(value):
            raise HeadlessCanvasError(f"Invalid {name}")
        return int(value) if value.is_integer() else value

    def _duplicate_node(self, canvas: dict[str, Any], args: Mapping[str, Any]) -> dict[str, Any]:
        source = self._find_node(canvas, args)
        copy_node = copy.deepcopy(source)
        copy_node["id"] = self._new_id(canvas, "run" if self._is_execution(source) else "material")
        copy_node["displayNumber"] = self._allocate_display_number(canvas)
        copy_node["x"] = self._number(source.get("x", 0), "x") + self._number(args.get("dx", 420), "dx")
        copy_node["y"] = self._number(source.get("y", 0), "y") + self._number(args.get("dy", 0), "dy")
        copy_node["running"] = False
        copy_node["pending"] = 0
        copy_node["queued"] = False
        for key in ("jimengPending", "pendingTasks", "_runMetaTargetId", "runStartedAt", "runFinishedAt", "runElapsedMs", "runTimerHidden"):
            copy_node.pop(key, None)
        copy_node.pop("productionAutoPosition", None)
        if not {"dx", "dy"}.intersection(args) and any(n.get("scriptPart") for n in canvas["nodes"]):
            copy_node["productionAutoPosition"] = [copy_node["x"], copy_node["y"]]
        copy_node.pop("creationTasks", None)
        copy_node["creationTemplateNodeId"] = source.get("creationOwnerNodeId") or source["id"]
        if copy_node.get("production", {}).get("role") in {"script", "segment"}:
            copy_node["production"] = {"role": "none"}
        if args.get("title"):
            copy_node["title"] = str(args["title"])[:160]
        canvas["nodes"].append(copy_node)
        for connection in list(canvas.get("connections") or []):
            if connection.get("to") == source.get("id"):
                if connection.get("kind") == "story":
                    parent = self._find_node_id(canvas, connection["from"])
                    if parent.get("scriptPart") and (parent.get("production") or {}).get("role") == "segment":
                        continue
                cloned = copy.deepcopy(connection)
                cloned["to"] = copy_node["id"]
                cloned["id"] = self._new_id_for_edge()
                canvas["connections"].append(cloned)
        self._reconcile(canvas)
        return {"node_id": copy_node["id"], "node": copy.deepcopy(copy_node)}

    def _group_nodes(self, canvas: dict[str, Any], args: Mapping[str, Any]) -> dict[str, Any]:
        raw_ids = args.get("node_ids") or []
        if not isinstance(raw_ids, list) or not raw_ids:
            raise HeadlessCanvasError("请提供 node_ids")
        members = [self._find_node_id(canvas, node_id) for node_id in raw_ids]
        title = str(args.get("title") or "").strip()
        if not title:
            raise HeadlessCanvasError("请提供有实际意义的分组名称")
        if args.get("group_id"):
            group = self._find_node_id(canvas, args["group_id"])
            if group.get("type") != "smart-group":
                raise HeadlessCanvasError("group_id 必须指向已有分组")
        else:
            group = {"id": self._new_id(canvas, "group"), "type": "smart-group",
                     "displayNumber": self._allocate_display_number(canvas),
                     "created_at": int(time.time() * 1000)}
        ids = list(dict.fromkeys(node["id"] for node in members))
        if args.get("group_id") and any(node["type"] == "smart-group" for node in members):
            raise HeadlessCanvasError("已有分组只能重新组织普通节点")
        group.update(title=title[:160], items=ids)
        if not args.get("group_id"):
            canvas["nodes"].append(group)
        self._fit_group(group, members)
        if "bounds" in args:
            bounds = args["bounds"]
            if not isinstance(bounds, list) or len(bounds) != 4:
                raise HeadlessCanvasError("bounds 须为 [x,y,w,h]")
            x, y, width, height = [self._number(v, "bounds") for v in bounds]
            if (x > group["x"] or y > group["y"] or x + width < group["x"] + group["w"]
                    or y + height < group["y"] + group["h"]):
                raise HeadlessCanvasError("分组边框须包含全部成员与标题")
            group.update(x=x, y=y, w=width, h=height)
        return {"node_id": group["id"], "node": copy.deepcopy(group)}

    def _layout_part_lanes(self, canvas: dict[str, Any]) -> None:
        """Only move nodes which still occupy their last automatic position."""
        by_id = {n["id"]: n for n in canvas["nodes"]}
        lanes = sorted((n for n in by_id.values() if n.get("scriptPart") and
                        (n.get("production") or {}).get("role") == "segment"), key=lambda n: n["production"]["order"])
        def place(node, x, y):
            if node.get("productionAutoPosition") == [node["x"], node["y"]]:
                if [x, y] != node["productionAutoPosition"]:
                    moved.add(node["id"])
                node.update(x=x, y=y, productionAutoPosition=[x, y])
        moved = set()
        bottom = 0
        for lane in lanes:
            y = max(bottom, lane["y"])
            place(lane, 80, y)
            y = lane["y"]
            assets_y = y
            right_y = {"video": y, "video_prompt": y}
            right_x = {"video": 1640, "video_prompt": 1220}
            count, band_height = 0, 0
            bottom = y + 420
            for edge in canvas["connections"]:
                if edge.get("kind") != "story" or edge["from"] != lane["id"]:
                    continue
                child = by_id.get(edge["to"])
                if not child:
                    continue
                role = (child.get("production") or {}).get("role")
                kind = self._node_kind_for_production(child)
                height = float(child.get("h") or 194)
                if kind == "video" or role == "video_prompt":
                    column = "video" if kind == "video" else role
                    place(child, right_x[column], right_y[column])
                    right_y[column] = child["y"] + height + 20
                elif kind in {"image", "audio"}:
                    if count and count % 2 == 0:
                        assets_y += band_height + 20
                        band_height = 0
                    place(child, 480 + (count % 2) * 336, assets_y)
                    count += 1
                    band_height = max(band_height, height)
                bottom = max(bottom, child["y"] + height + 64)
        for group in by_id.values():
            if group.get("type") == "smart-group" and group.get("items"):
                members = [by_id[i] for i in group["items"] if i in by_id]
                if members and any(n["id"] in moved for n in members):
                    self._fit_group(group, members)

    def _connect(self, canvas: dict[str, Any], args: Mapping[str, Any]) -> dict[str, Any]:
        source_id = args.get("from")
        target_id = args.get("to")
        source = self._find_node_id(canvas, source_id)
        target = self._find_node_id(canvas, target_id)
        if source["id"] == target["id"]:
            raise HeadlessCanvasError("Cannot connect a node to itself")

        source_is_output = source.get("type") == "smart-hypit-output"
        target_is_output = target.get("type") == "smart-hypit-output"
        if source_is_output:
            raise HeadlessCanvasError("Hypit 输出端口不能作为连线来源")

        relation = str(args.get("relation") or "").strip().lower()
        if relation == "story":
            if target_is_output:
                raise HeadlessCanvasError("Hypit 输出端口只接受生成流程连线")
            added = self._add_connection(canvas, source["id"], target["id"], "story")
            if added and source.get("scriptPart") and target.get("productionAutoPosition") == [target.get("x"), target.get("y")]:
                self._layout_part_lanes(canvas)
            return {"connections": copy.deepcopy(canvas["connections"])}

        if target_is_output:
            module_id = self._settings_module_id(canvas)
            if not module_id:
                raise HeadlessCanvasError("模块输出端口只能连接在已登记的设置图中")
            if not self._can_connect(source, target, hypit_settings=True):
                raise HeadlessCanvasError("模块输出只能连接执行节点")
            kind = self._connection_kind(source, target)
            target_field_key = str(args.get("target_field_key") or args.get("targetFieldKey") or "").strip()
            candidate = copy.deepcopy(canvas)
            candidate["connections"] = [
                connection for connection in candidate.get("connections") or []
                if not (
                    connection.get("to") == target["id"]
                    and str(connection.get("kind") or "input").strip().lower() in {"", "input", "flow"}
                )
            ]
            self._check_cycle(candidate, source["id"], target["id"], kind)
            self._add_connection(
                candidate,
                source["id"],
                target["id"],
                kind,
                source_result_id=str(args.get("source_result_id") or args.get("sourceResultId") or "").strip(),
                source_media_key=str(args.get("source_media_key") or args.get("sourceMediaKey") or "").strip(),
                target_field_key=target_field_key,
            )
            try:
                validate_hypit_settings_canvas(
                    candidate,
                    canvas_id=str(candidate.get("id") or ""),
                    module_id=module_id,
                )
            except (TypeError, ValueError) as exc:
                raise HeadlessCanvasError(str(exc)) from exc
            canvas["connections"] = candidate["connections"]
            target["inputNodeIds"] = [source["id"]]
            self._reconcile(canvas)
            return {"connections": copy.deepcopy(canvas["connections"])}

        dynamic_input = (self._settings_module_id(canvas) and target.get("type") == "smart-ai-app"
                         and source.get("type") == "smart-angle-control")
        if not dynamic_input and not self._can_connect(source, target):
            raise HeadlessCanvasError("Incompatible connection")
        kind = self._connection_kind(source, target)
        self._check_cycle(canvas, source["id"], target["id"], kind)
        target_field_key = str(args.get("target_field_key") or args.get("targetFieldKey") or "").strip()
        incoming = [edge for edge in canvas.get("connections") or []
                    if edge.get("to") == target["id"] and (edge.get("kind") or "flow") in {"input", "flow"}]
        result_id = str(args.get("source_result_id") or args.get("sourceResultId") or "").strip()
        media_key = str(args.get("source_media_key") or args.get("sourceMediaKey") or "").strip()
        if target.get("type") in {"smart-image-compare", "smart-angle-control"}:
            if self._source_kind_for_connection(canvas, source, args) != "image" or not any(
                self._media_kind(item) == "image" and item.get("url")
                and (not result_id or (item.get("resultId") or item.get("result_id")) == result_id)
                and (not media_key or self._media_reference_key(item, source["id"], index) == media_key)
                for index, item in enumerate(source.get("images") or [])
            ):
                raise HeadlessCanvasError("请指定已有图片的来源节点或图片结果")
            if target["type"] == "smart-image-compare":
                target_field_key = self._compare_slot(incoming, target_field_key)
            elif incoming or target_field_key:
                raise HeadlessCanvasError("角度控制只有一个图片输入，请先核对原连接并省略 target_field_key")
        if target.get("type") == "smart-ai-app":
            if dynamic_input and not target_field_key:
                raise HeadlessCanvasError("请明确指定工具输出对应的 target_field_key")
            if not self._is_hypit_settings_canvas(canvas) and not dynamic_input:
                target_field_key = self._resolve_app_field(canvas, source, target, target_field_key, args)
            # Hypit 配置图不靠 Schema 猜测用途或自动绑定字段。明确给出的 key
            # 原样保留；未指定时先保留来源连线，必填与格式在执行预检时核对。
            for edge in incoming:
                if not target_field_key or self._edge_field(edge) != target_field_key:
                    continue
                if (edge.get("from") != source["id"]
                    or (edge.get("sourceResultId") or edge.get("source_result_id") or "") != result_id
                    or (edge.get("sourceMediaKey") or edge.get("source_media_key") or "") != media_key):
                    raise HeadlessCanvasError("该字段已连接其他输入，请先核对并按 target_field_key 断开原连接")
                return {"connections": copy.deepcopy(canvas["connections"])}
        self._add_connection(
            canvas,
            source["id"],
            target["id"],
            kind,
            source_result_id=result_id,
            source_media_key=media_key,
            target_field_key=target_field_key,
        )
        if kind in {"input", "flow"}:
            target["inputNodeIds"] = list(dict.fromkeys([*(target.get("inputNodeIds") or []), source["id"]]))
        self._reconcile(canvas)
        return {"connections": copy.deepcopy(canvas["connections"])}

    @staticmethod
    def _edge_field(edge: Mapping[str, Any]) -> str:
        return str(edge.get("targetFieldKey") or edge.get("target_field_key") or "").strip()

    @classmethod
    def _compare_slot(cls, incoming: list[dict[str, Any]], requested: str) -> str:
        slots = ("left", "right")
        keys = [cls._edge_field(edge).lower() for edge in incoming]
        available = [slot for slot in slots if slot not in keys]
        # Legacy edges without a side occupy remaining slots in connection order.
        available = available[sum(key not in slots for key in keys):]
        if requested and requested.lower() not in slots:
            raise HeadlessCanvasError("图像对比只支持 left 或 right")
        if not available or (requested and requested.lower() not in available):
            raise HeadlessCanvasError("图像对比输入已占用，请先核对并断开原连接")
        return requested.lower() or available[0]

    def _resolve_app_field(
        self,
        canvas: dict[str, Any],
        source: dict[str, Any],
        target: dict[str, Any],
        requested: str,
        args: Mapping[str, Any],
    ) -> str:
        fields = self._official_app_fields(target)
        if not fields:
            raise HeadlessCanvasError("AI 应用缺少官方输入字段，不能猜测 target_field_key")
        source_kind = self._source_kind_for_connection(canvas, source, args)
        matching = [field for field in fields if self._field_kind(field) == source_kind]
        keys = {self._field_key(field): field for field in fields if self._field_key(field)}
        if requested:
            field = keys.get(requested)
            if field is None or self._field_kind(field) != source_kind:
                raise HeadlessCanvasError("target_field_key 不是该 AI 应用的官方输入字段")
            return requested
        occupied = {
            str(connection.get("targetFieldKey") or connection.get("target_field_key") or "").strip()
            for connection in canvas.get("connections") or []
            if connection.get("to") == target.get("id") and (connection.get("kind") or "flow") in {"input", "flow"}
        }
        available = [self._field_key(field) for field in matching if self._field_key(field) not in occupied]
        if len(available) == 1:
            return available[0]
        raise HeadlessCanvasError("请提供官方字段 target_field_key（nodeId::fieldName）")

    @staticmethod
    def _official_app_fields(node: dict[str, Any]) -> list[dict[str, Any]]:
        settings = node.get("runSettings") or {}
        for key in ("rhFields", "rhSchemaSnapshot"):
            fields = settings.get(key)
            if isinstance(fields, list) and fields:
                entries = [field for field in fields if isinstance(field, dict)]
                if any("enabled" in field for field in entries):
                    return [field for field in entries if field.get("enabled") is True]
                return entries
        return []

    @staticmethod
    def _field_key(field: Mapping[str, Any]) -> str:
        if field.get("key"):
            return str(field["key"])
        return f"{field.get('nodeId', '')}::{field.get('fieldName', '')}"

    @staticmethod
    def _field_kind(field: Mapping[str, Any]) -> str:
        raw = str(field.get("fieldType") or field.get("type") or field.get("kind") or "").strip().lower()
        if raw in {"string", "text", "plain-text"}:
            return "text"
        if raw in {"image", "video", "audio"}:
            return raw
        return ""

    def _disconnect(self, canvas: dict[str, Any], args: Mapping[str, Any]) -> dict[str, Any]:
        source = self._find_node(canvas, {"node_id": args.get("from")})
        target = self._find_node(canvas, {"node_id": args.get("to")})
        relation = str(args.get("relation") or "").strip().lower()
        field = str(args.get("target_field_key") or args.get("targetFieldKey") or "").strip()
        if ("target_field_key" in args or "targetFieldKey" in args) and (not field or relation == "story"):
            raise HeadlessCanvasError("按输入断线需指定非空 target_field_key，不能与 story 同用")
        removed = []
        kept = []
        for connection in canvas.get("connections") or []:
            same_endpoints = connection.get("from") == source["id"] and connection.get("to") == target["id"]
            is_story = connection.get("kind", "flow") == "story"
            matches = same_endpoints and (is_story if relation == "story" else not is_story)
            if field:
                matches = matches and (connection.get("kind") or "flow") in {"input", "flow"} and self._edge_field(connection) == field
            if matches:
                removed.append(connection)
            else:
                kept.append(connection)
        canvas["connections"] = kept
        if removed:
            inputs = [edge for edge in kept if edge.get("to") == target["id"] and (edge.get("kind") or "flow") in {"input", "flow"}]
            if any((edge.get("kind") or "flow") in {"input", "flow"} for edge in removed):
                target["inputNodeIds"] = list(dict.fromkeys(edge["from"] for edge in inputs))
                bindings = (target.get("runSettings") or {}).get("rhInputBindings")
                if target.get("type") == "smart-ai-app" and isinstance(bindings, dict):
                    for key in {self._edge_field(edge) for edge in removed} - {self._edge_field(edge) for edge in inputs}:
                        bindings.pop(key, None)
            self._reconcile(canvas)
        return {"removed": len(removed)}

    def _delete_node(self, canvas: dict[str, Any], args: Mapping[str, Any]) -> dict[str, Any]:
        node = self._find_node(canvas, args)
        if node.get("running") or node.get("pending"):
            raise HeadlessCanvasError("请先停止运行再删除")
        if any(task.get("runStatus") not in self.TERMINAL_TASK_STATES for task in node.get("creationTasks") or []):
            raise HeadlessCanvasError("请先停止运行再删除")
        delete_ids = {node["id"]}
        delete_ids.update(
            candidate["id"]
            for candidate in canvas["nodes"]
            if candidate.get("historyFor") == node["id"]
        )
        canvas["nodes"] = [candidate for candidate in canvas["nodes"] if candidate.get("id") not in delete_ids]
        canvas["connections"] = [
            connection
            for connection in canvas.get("connections") or []
            if connection.get("from") not in delete_ids and connection.get("to") not in delete_ids
        ]
        for candidate in canvas["nodes"]:
            candidate["inputNodeIds"] = [
                value for value in candidate.get("inputNodeIds") or [] if value not in delete_ids
            ]
            if candidate.get("type") == "smart-group":
                candidate["items"] = [value for value in candidate.get("items") or [] if value not in delete_ids]
        return {"deleted": node["id"]}

    def _arrange(self, canvas: dict[str, Any], args: Mapping[str, Any]) -> dict[str, Any]:
        if "positions" in args:
            positions = args["positions"]
            if not isinstance(positions, dict) or not positions:
                raise HeadlessCanvasError("positions 须为节点 ID 与 [x, y] 的映射")
            for nid, point in positions.items():
                node = self._find_node_id(canvas, nid)
                if node.get("type") == "smart-group" or not isinstance(point, list) or len(point) != 2:
                    raise HeadlessCanvasError("请提供组内普通节点的画布坐标")
                node["x"], node["y"] = (self._number(v, "coordinate") for v in point)
            for group in canvas["nodes"]:
                if group.get("type") == "smart-group" and any(n in positions for n in group.get("items", []) if isinstance(n, str)):
                    members = [n for n in canvas["nodes"] if n["id"] in group["items"]]
                    self._fit_group(group, members)
            return {"node_ids": list(positions)}
        raw_ids = args.get("node_ids")
        if raw_ids is None:
            requested_ids = [node["id"] for node in canvas["nodes"]]
        else:
            if not isinstance(raw_ids, list):
                raise HeadlessCanvasError("node_ids 必须是数组")
            requested_ids = [self._find_node_id(canvas, node_id)["id"] for node_id in raw_ids]
        requested_ids = list(dict.fromkeys(requested_ids))
        selected_ids = set(requested_ids)
        replacements = {}
        for group in canvas["nodes"]:
            if group.get("type") != "smart-group":
                continue
            members = set(group.get("items") or [])
            if not members.intersection(selected_ids):
                continue
            selected_ids.difference_update(members)
            selected_ids.add(group["id"])
            for member_id in members:
                replacements[member_id] = group["id"]
        nodes = []
        for node_id in requested_ids:
            replacement = replacements.get(node_id, node_id)
            if replacement in selected_ids and replacement not in nodes:
                nodes.append(replacement)
        for node in canvas["nodes"]:
            if node.get("id") in selected_ids and node.get("id") not in nodes:
                nodes.append(node["id"])
        selected = [self._find_node_id(canvas, node_id) for node_id in nodes]
        columns = max(1, int(math.ceil(math.sqrt(len(selected)))))
        base_x = min((float(node.get("x") or 0) for node in selected), default=0)
        base_y = min((float(node.get("y") or 0) for node in selected), default=0)
        for index, node in enumerate(selected):
            target_x = base_x + (index % columns) * 360
            target_y = base_y + (index // columns) * 240
            self._move_node(canvas, node, target_x - float(node.get("x") or 0), target_y - float(node.get("y") or 0))
        return {"node_ids": nodes}

    def _move_node(self, canvas: dict[str, Any], node: dict[str, Any], dx: float, dy: float, seen: set[str] | None = None) -> None:
        seen = seen or set()
        if node.get("id") in seen:
            return
        seen.add(node.get("id"))
        node["x"] = round(float(node.get("x") or 0) + dx)
        node["y"] = round(float(node.get("y") or 0) + dy)
        if node.get("type") == "smart-group":
            for member_id in node.get("items") or []:
                member = next((candidate for candidate in canvas["nodes"] if candidate.get("id") == member_id), None)
                if member:
                    self._move_node(canvas, member, dx, dy, seen)

    @staticmethod
    def _fit_group(group: dict[str, Any], members: list[dict[str, Any]]) -> None:
        if not members:
            return
        left = min(float(member.get("x") or 0) for member in members)
        top = min(float(member.get("y") or 0) for member in members)
        right = max(float(member.get("x") or 0) + float(member.get("w") or 316) for member in members)
        bottom = max(float(member.get("y") or 0) + float(member.get("h") or 194) for member in members)
        group["x"] = round(left - 18)
        group["y"] = round(top - 44 - 18)
        group["w"] = max(150, round(right - left + 36))
        group["h"] = max(130, round(bottom - top + 36 + 44))

    def _can_connect(self, source: dict[str, Any], target: dict[str, Any], *, hypit_settings: bool = False) -> bool:
        if source.get("type") == "smart-hypit-output":
            return False
        if target.get("type") == "smart-hypit-output":
            return hypit_settings and self._is_execution(source)
        if target.get("type") in {"smart-group", "smart-result-group"}:
            return False
        source_type = source.get("type")
        target_type = target.get("type")
        if self._is_material(source):
            if target_type in {"smart-angle-control", "smart-image-compare"}:
                return True
            return self._is_material(target) or self._is_execution(target) or target_type in {
                "smart-prompt",
                "smart-loop",
                "smart-minimax",
                "smart-video-director",
                "smart-minimax-director",
            }
        if self._is_execution(source):
            return self._is_material(target) or self._is_execution(target) or target_type in {
                "smart-angle-control",
                "smart-image-compare",
                "smart-loop",
            }
        if source_type == "smart-angle-control":
            return self._is_material(target) and bool(self._node_text(target) or not target.get("images"))
        if source_type == "smart-result-group":
            return self._is_execution(target) or target_type == "smart-loop"
        if source_type in {"smart-prompt", "smart-loop", "smart-group"}:
            return self._is_execution(target) or target_type in {"smart-loop", "smart-material"}
        return False

    @staticmethod
    def _settings_module_id(canvas: Mapping[str, Any]) -> str:
        if canvas.get("id") == CANVAS_SETTINGS_CANVAS_ID:
            return "canvas"
        return SETTINGS_CANVAS_MODULES.get(str(canvas.get("id") or ""), "")

    @staticmethod
    def _is_hypit_settings_canvas(canvas: Mapping[str, Any]) -> bool:
        return str(canvas.get("id") or "") == HYPIT_SETTINGS_CANVAS_ID

    @staticmethod
    def _connection_kind(source: dict[str, Any], target: dict[str, Any]) -> str:
        if HeadlessCanvas._is_execution(source) and HeadlessCanvas._is_material(target) and target.get("isRunPlaceholder"):
            return "result"
        if source.get("type") in {"smart-angle-control", "smart-image-compare"} and HeadlessCanvas._is_material(target) and HeadlessCanvas._node_text(target):
            return "result"
        return "input"

    @staticmethod
    def _add_connection(
        canvas: dict[str, Any],
        source_id: Any,
        target_id: Any,
        kind: str,
        *,
        source_result_id: str = "",
        source_media_key: str = "",
        target_field_key: str = "",
    ) -> bool:
        candidate = {
            "from": source_id,
            "to": target_id,
            "kind": kind,
        }
        if source_result_id:
            candidate["sourceResultId"] = source_result_id
        if source_media_key:
            candidate["sourceMediaKey"] = source_media_key
        if target_field_key:
            candidate["targetFieldKey"] = target_field_key
        for existing in canvas.get("connections") or []:
            if (
                existing.get("from") == source_id
                and existing.get("to") == target_id
                and existing.get("kind", "flow") == kind
                and str(existing.get("sourceResultId") or existing.get("source_result_id") or "") == source_result_id
                and str(existing.get("sourceMediaKey") or existing.get("source_media_key") or "") == source_media_key
                and str(existing.get("targetFieldKey") or existing.get("target_field_key") or "") == target_field_key
            ):
                return False
        canvas.setdefault("connections", []).append(candidate)
        return True

    @staticmethod
    def _check_cycle(canvas: dict[str, Any], source_id: Any, target_id: Any, kind: str) -> None:
        if kind not in {"input", "flow"}:
            return
        graph: dict[Any, set[Any]] = {}
        for connection in canvas.get("connections") or []:
            if connection.get("kind", "flow") not in {"input", "flow"}:
                continue
            graph.setdefault(connection.get("from"), set()).add(connection.get("to"))
        graph.setdefault(source_id, set()).add(target_id)
        pending = [target_id]
        seen = set()
        while pending:
            current = pending.pop()
            if current == source_id:
                raise HeadlessCanvasError("不能创建循环连线")
            if current in seen:
                continue
            seen.add(current)
            pending.extend(graph.get(current, ()))

    @staticmethod
    def _is_material(node: Mapping[str, Any]) -> bool:
        return node.get("type") in HeadlessCanvas.MATERIAL_TYPES

    @staticmethod
    def _is_execution(node: Mapping[str, Any]) -> bool:
        return node.get("type") in HeadlessCanvas.EXECUTION_TYPES

    def _kind_for_node(self, node: Mapping[str, Any]) -> str:
        node_type = node.get("type")
        if node_type in self.MATERIAL_TYPES:
            return "material"
        for kind, value in self.NODE_TYPES.items():
            if value == node_type:
                return kind
        return ""

    def _source_kind_for_connection(self, canvas: dict[str, Any], node: dict[str, Any], args: Mapping[str, Any]) -> str:
        if self._is_execution(node):
            output = self.OUTPUT_KINDS.get(node.get("type"), "")
            items = node.get("images") or []
            source_result_id = str(args.get("source_result_id") or args.get("sourceResultId") or "").strip()
            if source_result_id:
                items = [
                    item
                    for item in items
                    if str(item.get("resultId") or item.get("result_id") or "") == source_result_id
                ]
                if not items:
                    raise HeadlessCanvasError("source_result_id 不属于来源节点")
            source_key = str(args.get("source_media_key") or args.get("sourceMediaKey") or "").strip()
            if source_key:
                for index, item in enumerate(items):
                    if self._media_reference_key(item, node.get("id"), index) == source_key:
                        return self._media_kind(item)
                raise HeadlessCanvasError("source_media_key 不属于来源节点")
            if len(items) > 1:
                raise HeadlessCanvasError("多个素材必须明确 source_media_key")
            kinds = {self._media_kind(item) for item in items if self._media_kind(item)}
            if len(kinds) == 1:
                return next(iter(kinds))
            if len(kinds) > 1:
                raise HeadlessCanvasError("多个素材必须明确 source_media_key")
            if output == "text" and str(node.get("promptDraftText") or "").strip():
                return "text"
            return ""
        if node.get("type") in {"smart-group", "smart-result-group"}:
            member_ids = [
                item.get("nodeId") if isinstance(item, Mapping) else item
                for item in (node.get("items") or [])
            ]
            members = [
                candidate
                for candidate in canvas.get("nodes") or []
                if candidate.get("id") in member_ids
            ]
            kinds = {self._source_kind_for_connection(canvas, member, args) for member in members}
            kinds.discard("")
            if len(kinds) == 1:
                return next(iter(kinds))
            if len(kinds) > 1:
                raise HeadlessCanvasError("多个素材必须明确 source_media_key")
            return ""
        items = node.get("images") or []
        source_result_id = str(args.get("source_result_id") or args.get("sourceResultId") or "").strip()
        if source_result_id:
            items = [
                item
                for item in items
                if str(item.get("resultId") or item.get("result_id") or "") == source_result_id
            ]
            if not items:
                raise HeadlessCanvasError("source_result_id 不属于来源节点")
        source_key = str(args.get("source_media_key") or args.get("sourceMediaKey") or "").strip()
        if source_key:
            for index, item in enumerate(items):
                candidate = self._media_reference_key(item, node.get("id"), index)
                if candidate == source_key:
                    return self._media_kind(item)
            raise HeadlessCanvasError("source_media_key 不属于来源节点")
        if len(items) > 1:
            raise HeadlessCanvasError("多个素材必须明确 source_media_key")
        kinds = {self._media_kind(item) for item in items if self._media_kind(item)}
        if len(kinds) == 1:
            return next(iter(kinds))
        if not kinds and self._node_text(node):
            return "text"
        if len(kinds) > 1:
            raise HeadlessCanvasError("多个素材必须明确 source_media_key")
        return ""

    @classmethod
    def _media_reference_key(cls, item: Mapping[str, Any], node_id: Any, index: int) -> str:
        explicit = str(item.get("key") or "").strip()
        if explicit:
            return explicit
        result_id = str(item.get("resultId") or item.get("result_id") or "").strip()
        if result_id:
            return f"result:{result_id}"
        item_node_id = str(item.get("nodeId") or item.get("node_id") or node_id or "").strip()
        image_index = item.get("imageIndex", item.get("image_index", index))
        if item_node_id:
            return f"node:{item_node_id}:{image_index}"
        material_id = str(item.get("materialId") or item.get("material_id") or item.get("assetId") or item.get("asset_id") or "").strip()
        if material_id:
            return f"material:{material_id}"
        text = str(item.get("text") if item.get("text") is not None else item.get("content") or "").strip()
        if text:
            return f"text:{text}"
        return f"url:{item.get('url') or item.get('path') or item.get('src') or item.get('uri') or ''}"

    @staticmethod
    def _media_kind(item: Mapping[str, Any] | None) -> str:
        if not isinstance(item, Mapping):
            return ""
        explicit = str(
            item.get("kind")
            or item.get("mediaKind")
            or item.get("media_type")
            or item.get("mediaType")
            or item.get("type")
            or item.get("outputType")
            or ""
        ).lower()
        if explicit in {"image", "video", "audio", "text", "file"}:
            return explicit
        value = str(item.get("url") or item.get("path") or item.get("src") or item.get("uri") or "").lower().split("?")[0]
        if value.endswith((".mp4", ".webm", ".mov", ".m4v", ".avi", ".mkv")):
            return "video"
        if value.endswith((".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac")):
            return "audio"
        if value.endswith((".txt", ".json", ".csv", ".srt", ".vtt", ".md")):
            return "text"
        return "image" if value else ""

    def _node_text(self, node: Mapping[str, Any]) -> str:
        return "\n\n".join(
            str(item.get("text") if item.get("text") is not None else item.get("content") or "")
            for item in node.get("images") or []
            if self._media_kind(item) == "text" and str(item.get("text") if item.get("text") is not None else item.get("content") or "")
        )

    @staticmethod
    def _normalize_run_settings(node: dict[str, Any]) -> None:
        settings = node.setdefault("runSettings", {})
        node_type = node.get("type")
        if node_type == "smart-text-generator":
            settings["apiKind"] = "text"
        elif node_type == "smart-image-generator":
            settings["apiKind"] = "image"
            for key in ("ratio", "resolution", "customRatio", "customRatioWidth", "customRatioHeight", "customSize", "customWidth", "customHeight", "capabilityAspectRatio"):
                settings.pop(key, None)
        elif node_type == "smart-video-generator":
            settings["apiKind"] = "video"
            for key in ("videoDuration", "videoAspect", "videoResolution", "videoEnhancePrompt", "videoEnableUpsample", "videoWatermark", "videoCameraFixed", "videoGenerateAudio"):
                settings.pop(key, None)
        elif node_type == "smart-audio-generator":
            settings.update({"engine": "api", "apiKind": "audio"})
        elif node_type == "smart-music-generator":
            settings.update({"engine": "api", "apiKind": "music"})
        elif node_type == "smart-ai-app":
            settings.update({"engine": "runninghub", "apiKind": "image"})
        elif node_type == "smart-comfy-workflow":
            settings.update({"engine": "comfy", "apiKind": "image", "comfyMode": "custom"})

    def _ensure_creation(self, node: dict[str, Any]) -> None:
        if not (self._is_material(node) or self._is_execution(node)):
            return
        node["creationDetails"] = self._details_markdown(node.get("creationDetails"))
        node.setdefault("creationId", self._new_creation_id())
        node.setdefault("creationOwnerNodeId", node.get("id"))
        node["creationRevision"] = self._positive_int(node.get("creationRevision"), 1)
        node.setdefault("creationSignature", self._stable(self._recipe(node)))

    def _reconcile(self, canvas: dict[str, Any], *, targets: list[dict[str, Any]] | None = None) -> None:
        nodes = canvas.get("nodes") or []
        for node in nodes if targets is None else targets:
            if not (self._is_material(node) or self._is_execution(node)):
                continue
            self._ensure_creation(node)
            first = "creationInputBinding" not in node
            node["creationInputBinding"] = [
                {
                    "source": next(
                        (
                            candidate.get("creationId") or connection.get("from")
                            for candidate in nodes
                            if candidate.get("id") == connection.get("from")
                        ),
                        connection.get("from"),
                    ),
                    "version": connection.get("sourceVersionId") or "",
                    "field": connection.get("targetFieldKey") or connection.get("target_field_key") or "",
                }
                for connection in canvas.get("connections") or []
                if connection.get("to") == node.get("id")
                and connection.get("kind", "flow") not in {"story", "history", "result"}
            ]
            signature = self._stable(self._recipe(node))
            if first:
                node["creationSignature"] = signature
            elif node.get("creationSignature") != signature:
                if recipe_signature_matches(node, node.get("creationSignature")):
                    node["creationSignature"] = signature
                    continue
                node["creationParentId"] = node.get("creationId")
                node["creationId"] = self._new_creation_id()
                node["creationOwnerNodeId"] = node.get("id")
                node["creationSignature"] = signature
                node["creationRevision"] = self._positive_int(node.get("creationRevision"), 1) + 1

    @staticmethod
    def _recipe(node: Mapping[str, Any]) -> dict[str, Any]:
        return execution_recipe(node)

    @staticmethod
    def _stable(value: Any) -> str:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _new_creation_id() -> str:
        return f"creation_{uuid.uuid4().hex}"

    @staticmethod
    def _new_id_for_version() -> str:
        return f"version_{uuid.uuid4().hex}"

    @staticmethod
    def _new_id_for_edge() -> str:
        return f"edge_{uuid.uuid4().hex}"

    def _snapshot(self, node: Mapping[str, Any], node_id: str) -> dict[str, Any]:
        recipe = self._recipe(node)
        return {
            **copy.deepcopy(recipe),
            "type": node.get("creationType") or node.get("type"),
            "id": node_id,
            "creationId": node.get("creationId"),
            "creationOwnerNodeId": node.get("creationOwnerNodeId"),
            "creationDetails": node.get("creationDetails") or "",
            "images": copy.deepcopy(node.get("images") or []),
            "outputKind": node.get("outputKind"),
            "title": node.get("title"),
            "runPrompt": node.get("runPrompt") or node.get("promptDraftText") or "",
            "runModelPrompt": node.get("runModelPrompt") or node.get("runPrompt") or node.get("promptDraftText") or "",
            "promptDraftHtml": node.get("promptDraftHtml") or "",
            "runInputRefs": copy.deepcopy(node.get("runInputRefs") or node.get("manualInputRefs") or []),
            "runPromptRefs": copy.deepcopy(node.get("runPromptRefs") or []),
            "runRef": copy.deepcopy(node.get("runRef")),
            "runSnapshot": copy.deepcopy(node.get("runSnapshot")),
            "createdAt": node.get("runFinishedAt") or node.get("created_at") or int(time.time() * 1000),
        }

    @classmethod
    def _details_markdown(cls, value: Any) -> str:
        if isinstance(value, str):
            return value
        if value is None:
            return ""
        labels = {
            "role": "用途",
            "episode": "集数",
            "scene": "场次",
            "segment_id": "分段编号",
            "source_node_id": "来源节点",
            "source_text": "来源正文",
            "duration": "预计秒数",
            "purpose": "本段作用",
            "direction": "讲戏说明",
            "assets": "资产",
            "start_state": "开始状态",
            "end_state": "结束状态",
            "background": "背景",
            "characters": "人物",
            "notation": "符号说明",
            "asset_category": "资产类别",
            "owner": "归属",
            "base_asset_node_id": "基础资产节点",
            "state": "状态",
            "notes": "补充说明",
            "name": "名称",
            "node_id": "节点",
        }

        def render(item: Any, depth: int = 0) -> str:
            indent = "  " * depth
            if isinstance(item, list):
                return "\n".join(
                    f"{indent}-\n{render(entry, depth + 1)}" if isinstance(entry, (dict, list)) else f"{indent}- {entry}"
                    for entry in item
                )
            if isinstance(item, dict):
                lines = []
                for key, child in item.items():
                    if child in (None, ""):
                        continue
                    label = labels.get(key, key)
                    if isinstance(child, (dict, list)):
                        lines.append(f"{indent}- **{label}**\n{render(child, depth + 1)}")
                    else:
                        lines.append(f"{indent}- **{label}**：{str(child).replace(chr(10), chr(10) + indent + '  ')}")
                return "\n".join(lines)
            return indent + str(item)

        return render(value)

    def _update_production(self, canvas: dict[str, Any], node: dict[str, Any], patch: Any) -> None:
        if not isinstance(patch, Mapping) or isinstance(patch, list):
            raise HeadlessCanvasError("production 必须是关联对象")
        unsupported = set(patch) - self.PRODUCTION_FIELDS
        if unsupported:
            raise HeadlessCanvasError(f"不支持的生产关联字段：{sorted(unsupported)}")
        value = {**copy.deepcopy(node.get("production") or {}), **copy.deepcopy(dict(patch))}
        role = value.get("role")
        if role not in {"script", "segment", "asset", "video_prompt", "video", "none"}:
            raise HeadlessCanvasError("无效的生产角色")
        if role in {"script", "segment"} and self._node_kind_for_production(node) != "text":
            raise HeadlessCanvasError("剧本和分段须使用文本节点")
        if role == "video_prompt" and (not self._is_material(node) or self._node_kind_for_production(node) != "text"):
            raise HeadlessCanvasError("视频提示词须使用文本素材节点")
        if role == "segment":
            order = value.get("order")
            if isinstance(order, bool) or not isinstance(order, int) or order < 1:
                raise HeadlessCanvasError("分段序号须为正整数")
            if any(
                other.get("id") != node.get("id")
                and (other.get("production") or {}).get("role") == "segment"
                and (other.get("production") or {}).get("order") == order
                for other in canvas.get("nodes") or []
            ):
                raise HeadlessCanvasError("分段序号重复")

        for field, wanted in self.PRODUCTION_COLUMNS.items():
            if field not in patch:
                continue
            ids = patch.get(field)
            if not isinstance(ids, list):
                raise HeadlessCanvasError(f"{field} 须为节点 ID 数组")
            unique_ids = list(dict.fromkeys(ids))
            for node_id in unique_ids:
                target = self._find_node_id(canvas, node_id)
                if self._node_kind_for_production(target) != wanted:
                    raise HeadlessCanvasError(f"关联节点不存在或类型不符：{node_id}")
            for index in range(len(canvas.get("connections") or []) - 1, -1, -1):
                connection = canvas["connections"][index]
                if connection.get("kind") == "story" and connection.get("from") == node.get("id"):
                    target = next((item for item in canvas["nodes"] if item.get("id") == connection.get("to")), None)
                    if self._node_kind_for_production(target) == wanted:
                        canvas["connections"].pop(index)
            for node_id in unique_ids:
                self._add_connection(canvas, node["id"], node_id, "story")
            value.pop(field, None)

        source_id = value.get("sourceNodeId")
        if source_id:
            source = self._find_node_id(canvas, source_id)
            if source.get("id") == node.get("id") or self._node_kind_for_production(source) != "text":
                raise HeadlessCanvasError("来源剧本不存在")
            full = self._node_text(source)
            excerpt = self._node_text(node)
            if not excerpt or not full:
                raise HeadlessCanvasError("请先读取完整剧本与分段正文")
            if "sourceStart" not in value and "sourceEnd" not in value:
                start = full.find(excerpt)
                if start < 0 or full.find(excerpt, start + 1) >= 0:
                    raise HeadlessCanvasError("请提供能唯一定位原文的起止范围")
                value["sourceStart"] = len(full[:start])
                value["sourceEnd"] = value["sourceStart"] + len(excerpt)
            start = value.get("sourceStart")
            end = value.get("sourceEnd")
            if (
                isinstance(start, bool)
                or isinstance(end, bool)
                or not isinstance(start, int)
                or not isinstance(end, int)
                or start < 0
                or end <= start
                or end > len(full)
                or full[start:end] != excerpt
            ):
                raise HeadlessCanvasError("分段必须与选取的剧本原文一致，不得改写")
        node["production"] = value
        node["creationRevision"] = self._positive_int(node.get("creationRevision"), 1) + 1

    def _node_kind_for_production(self, node: Mapping[str, Any] | None) -> str:
        if not node:
            return ""
        if self._is_material(node):
            first = (node.get("images") or [None])[0]
            return self._media_kind(first) or str(node.get("outputKind") or "")
        output = self.OUTPUT_KINDS.get(node.get("type"), "")
        if output == "dynamic":
            return self._media_kind((node.get("images") or [None])[0]) or node.get("outputKind") or output
        return output

    def _production_rows(self, canvas: dict[str, Any]) -> list[dict[str, Any]]:
        by_id = {node.get("id"): node for node in canvas.get("nodes") or []}
        rows = []
        segments = [
            node
            for node in canvas.get("nodes") or []
            if (node.get("production") or {}).get("role") == "segment"
        ]
        segments.sort(key=lambda node: (int((node.get("production") or {}).get("order") or 0), str(node.get("id"))))
        for segment in segments:
            spec = segment.get("production") or {}
            source = by_id.get(spec.get("sourceNodeId"))
            source_status = "unlinked"
            if source:
                full = self._node_text(source)
                excerpt = self._node_text(segment)
                source_status = "current" if full and full[spec.get("sourceStart", 0):spec.get("sourceEnd", 0)] == excerpt else "changed"
            elif spec.get("sourceNodeId"):
                source_status = "missing"
            related = {"image": [], "audio": [], "video": []}
            prompts = []
            for connection in canvas.get("connections") or []:
                if connection.get("kind") != "story" or connection.get("from") != segment.get("id"):
                    continue
                target = by_id.get(connection.get("to"))
                kind = self._node_kind_for_production(target)
                if kind == "text" and target and (target.get("production") or {}).get("role") == "video_prompt":
                    prompts.append(self._production_summary(target))
                if kind in related:
                    related[kind].append(self._production_summary(target))
            rows.append(
                {
                    "number": spec.get("order"),
                    "script": self._production_summary(segment),
                    "sourceStatus": source_status,
                    "partCode": (segment.get("scriptPart") or {}).get("part_code"),
                    "promptNodeIds": [p["id"] for p in prompts], "prompts": prompts,
                    "images": related["image"],
                    "audio": related["audio"],
                    "videos": related["video"],
                }
            )
        rows.extend(self._music_production_rows(canvas, by_id))
        return rows

    def _music_production_rows(self, canvas, by_id):
        def is_music_kind(node, kind):
            ref = (node or {}).get("sourceRef")
            return (isinstance(ref, Mapping) and ref.get("module") == "music" and ref.get("kind") == kind
                    and node.get("type") == "smart-material")

        edges = {}
        for edge in canvas.get("connections") or []:
            if isinstance(edge, Mapping) and isinstance(edge.get("from"), str) and isinstance(edge.get("to"), str):
                edges.setdefault(edge["from"], []).append(edge)
        rows = []
        for part in by_id.values():
            if not is_music_kind(part, "part"):
                continue
            part_id = part["id"]
            part_ref = part["sourceRef"]
            part_meta = part.get("musicPart")
            if not isinstance(part_meta, Mapping):
                part_meta = {}
            prompt_ids = []
            for edge in edges.get(part_id, []):
                target = by_id.get(edge["to"])
                if (edge.get("kind") == "story" and is_music_kind(target, "video_prompt")
                        and all(target["sourceRef"].get(key) == part_ref.get(key)
                                for key in ("projectId", "planId", "itemId"))):
                    prompt_ids.append(edge["to"])
            prompt_ids = list(dict.fromkeys(prompt_ids))
            video_ids = {}
            for source_id in [part_id, *prompt_ids]:
                for edge in edges.get(source_id, []):
                    target = by_id.get(edge["to"]) or {}
                    if (edge.get("kind", "flow") in {"story", "input", "flow"}
                            and target.get("type") in {"smart-video-generator", "smart-ai-app", "smart-comfy-workflow"}
                            and self._node_kind_for_production(target) == "video"):
                        video_ids[edge["to"]] = target
            rows.append({
                "module": "music", "number": part_meta.get("order"), "partCode": part_meta.get("part_code"),
                "part": self._production_summary(part), "promptNodeIds": prompt_ids,
                "prompts": [self._production_summary(by_id[node_id]) for node_id in prompt_ids],
                "videos": [self._production_summary(node) for node in video_ids.values()],
            })
        return rows

    def _production_summary(self, node: Mapping[str, Any] | None) -> dict[str, Any]:
        if not node:
            return {"id": "", "title": "", "kind": "", "status": "not_generated", "media": None, "error": "", "creationId": ""}
        media = (node.get("images") or [None])[0]
        active = next(
            (
                task
                for task in node.get("creationTasks") or []
                if task.get("runStatus") not in self.TERMINAL_TASK_STATES
            ),
            None,
        )
        last = (node.get("creationTasks") or [])[-1] if node.get("creationTasks") else None
        if active or node.get("pending") or node.get("running"):
            status = "running"
        elif last and last.get("runStatus") == "failed":
            status = "failed"
        elif media and (media.get("url") or self._media_kind(media) == "text"):
            status = "ready"
        else:
            status = "not_generated"
        return {
            "id": node.get("id"),
            "title": node.get("title") or (media or {}).get("name") or node.get("id"),
            "kind": self._node_kind_for_production(node),
            "status": status,
            "media": copy.deepcopy(media),
            "error": (last or {}).get("runError", "") if last and last.get("runStatus") == "failed" else "",
            "creationId": node.get("creationId") or "",
        }


__all__ = ["HeadlessCanvas", "HeadlessCanvasError"]
