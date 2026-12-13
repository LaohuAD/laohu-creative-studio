"""Hypit 配置图的私有依赖闭包执行编排。"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import inspect
import json
import re
import threading
from contextlib import asynccontextmanager, nullcontext
from collections.abc import Mapping
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import HTTPException

from canvas_core.hypit_config import (
    HYPIT_OUTPUT_KINDS,
    HYPIT_SETTINGS_CANVAS_ID,
    SETTINGS_CANVAS_MODULES,
    plan_hypit_slot,
    prepare_hypit_task_canvas,
    verify_hypit_slot_results,
)
from project_storage import StorageError
from studio_app_execution import _ACCEPTED_DYNAMIC_SNAPSHOT_KEY, _REQUEST_DYNAMIC_SNAPSHOT_KEY


_EXECUTABLE_NODE_TYPES = {
    "smart-text-generator", "smart-image-generator", "smart-video-generator",
    "smart-audio-generator", "smart-music-generator", "smart-ai-app", "smart-comfy-workflow",
}
_PASSIVE_NODE_TYPES = {
    "smart-material", "smart-image", "smart-prompt", "smart-hypit-output",
    "smart-group", "smart-result-group", "smart-angle-control", "smart-image-compare",
}
_STATIC_OUTPUT_KIND_BY_NODE = {
    "smart-text-generator": "text",
    "smart-image-generator": "image",
    "smart-video-generator": "video",
    "smart-audio-generator": "audio",
    "smart-music-generator": "audio",
}
_DYNAMIC_OUTPUT_NODE_TYPES = {"smart-ai-app", "smart-comfy-workflow"}
_PRIVATE_SNAPSHOT_DROP_KEYS = {
    "api_key", "authorization", "cookie", "credential", "password", "secret", "signature",
    "signed_url", "token", "access_token", "refresh_token", "workflow", "workflow_json",
    "workflow_definition", "workflow_graph", "raw_workflow", "raw_schema", "schema_json",
}
_PRIVATE_URL_KEYS = {"url", "src", "href", "path"}
_PRIVATE_QUERY_KEYS = {"api_key", "apikey", "auth", "authorization", "key", "password", "secret",
                       "signature", "signed", "token", "access_token", "refresh_token"}
_TRUSTED_CONTEXT_FIELDS = {
    "module_id", "project_id", "purpose", "slot", "accepted_revision", "source_hash",
    "client_operation_id", "source_snapshot", "client_request_sha256", "client_base_revision",
    "settings_revision", "resolved_request", "scope", "source_id", "source_revision",
    "source_sha256", "source_object_sha256", "spoken_cover_ratio", "cover_default_ratio",
}
_ARTICLE_PURPOSES = {"cover", "illustration", "knowledge"}
_MUSIC_PURPOSES = {"song", "cover"}


class AsyncOperationLockRegistry:
    """Serialize one module bridge's read/validate/submit sequence per operation ID.

    Each bridge owns its own registry, so identical IDs in different modules are
    never coupled. Entries are removed after the last holder/waiter exits.
    """

    def __init__(self):
        self._entries: dict[str, dict[str, Any]] = {}
        self._guard = threading.RLock()

    @asynccontextmanager
    async def hold(self, operation_id: str):
        key = str(operation_id or "")
        with self._guard:
            entry = self._entries.get(key)
            if entry is None:
                entry = {"lock": asyncio.Lock(), "references": 0}
                self._entries[key] = entry
            entry["references"] += 1
        acquired = False
        try:
            await entry["lock"].acquire()
            acquired = True
            yield
        finally:
            if acquired:
                entry["lock"].release()
            with self._guard:
                entry["references"] -= 1
                if entry["references"] == 0 and self._entries.get(key) is entry:
                    del self._entries[key]


class HypitFlowRunner:
    """复用已注入的画布、预检、执行、结果收集与 ProjectStorage 服务。"""

    def __init__(
        self,
        load_canvas: Callable[[str], dict[str, Any]],
        storage: Any,
        prepare_node_request: Callable[..., Any],
        preflight_node: Callable[..., Any],
        execute_node: Callable[..., Any],
        collect_results: Callable[..., Any],
        notify: Callable[[str, str, str], Any],
        lock: Any,
        now_ms: Callable[[], int],
        publish_node_result: Callable[[Mapping[str, Any], Mapping[str, Any], list[dict[str, Any]], Mapping[str, Any]], Any] | None = None,
        *,
        canvas_id: str = HYPIT_SETTINGS_CANVAS_ID,
        module_id: str = "hypit",
        bind_execution_auth: Callable[[str, dict[str, Any]], Any] | None = None,
        execution_auth_scope: Callable[[str], Any] | None = None,
        release_execution_auth: Callable[[str], Any] | None = None,
    ):
        canvas_id = str(canvas_id or "").strip()
        module_id = str(module_id or "").strip()
        if SETTINGS_CANVAS_MODULES.get(canvas_id) != module_id:
            raise ValueError("设置流程 runner 的画布 ID 与模块不匹配")
        self.load_canvas = load_canvas
        self.storage = storage
        self.prepare_node_request = prepare_node_request
        self.preflight_node = preflight_node
        self.execute_node = execute_node
        self.collect_results = collect_results
        self.notify = notify
        self.lock = lock
        self.now_ms = now_ms
        self.publish_node_result = publish_node_result
        self.canvas_id = canvas_id
        self.module_id = module_id
        self.bind_execution_auth = bind_execution_auth
        self.execution_auth_scope = execution_auth_scope or (lambda _binding_id: nullcontext())
        self.release_execution_auth = release_execution_auth
        self.flow_kind = f"{module_id}_settings_flow"
        self._active: dict[str, asyncio.Task] = {}
        self._active_guard = threading.RLock()
        self._cancel_requested: set[str] = set()

    def _release_auth_binding_safely(self, binding_id: str) -> None:
        if self.release_execution_auth is None:
            return
        try:
            self.release_execution_auth(str(binding_id))
        except Exception:
            # 凭据清理故障不能改写任务状态，也不能泄露到公开任务错误。
            return

    def _release_auth_if_task_absent(self, run_id: str, binding_ids: list[str]) -> None:
        if self.release_execution_auth is None:
            return
        try:
            task = self.storage.get_canvas_task_summary(str(run_id))
        except Exception:
            # 持久化状态不确定时保留绑定，避免让已创建任务失去原身份。
            return
        if task is None:
            for binding_id in binding_ids:
                self._release_auth_binding_safely(binding_id)

    def _release_auth_if_terminal(self, run_id: str, execution_nodes: list[dict[str, Any]]) -> None:
        if self.release_execution_auth is None:
            return
        try:
            task = self.storage.get_canvas_task_summary(str(run_id))
        except Exception:
            return
        if not isinstance(task, Mapping) or str(task.get("status") or "") not in {"succeeded", "failed", "cancelled"}:
            return
        for node in execution_nodes:
            node_id = str(node.get("id") or node.get("node_id") or "")
            if node_id:
                self._release_auth_binding_safely(f"{run_id}:{node_id}")

    @staticmethod
    def _canonical(value: Any) -> str:
        try:
            return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Hypit 测试请求必须是有效的 JSON 数据") from exc

    def _module_message(self, value: Any) -> str:
        """将共享流程内核的错误名称投影为当前模块的用户用语。"""
        text = str(value or "")
        if self.module_id == "hypit":
            return text
        if self.module_id == "live2d":
            return text.replace("Hypit", "虚拟形象")
        if self.module_id == "music":
            replacements = (
                ("Hypit 测试请求", "音乐生成请求"), ("Hypit 流程请求", "音乐生成请求"),
                ("Hypit 执行快照", "音乐生成执行快照"), ("Hypit 设置流程画布", "音乐配置图"),
                ("Hypit 设置流程", "音乐配置流程"), ("Hypit 参数", "音乐生成参数"),
                ("Hypit 输入", "音乐生成输入"), ("Hypit 输出", "音乐生成输出"),
                ("Hypit 节点", "音乐生成节点"), ("Hypit 流程", "音乐生成流程"),
                ("Hypit 配置", "音乐配置"), ("Hypit", "音乐生成"),
            )
            for old, new in replacements:
                text = text.replace(old, new)
            return text
        if self.module_id == "script":
            for old, new in (("Hypit 测试请求", "剧本优化请求"), ("Hypit 流程请求", "剧本优化请求"),
                             ("Hypit 设置流程画布", "剧本配置图"), ("Hypit 设置流程", "剧本优化流程"),
                             ("Hypit 输出", "剧本文本输出"), ("Hypit 节点", "剧本优化节点"),
                             ("Hypit 参数", "剧本优化参数"), ("Hypit 输入", "剧本优化输入"),
                             ("Hypit", "剧本优化")):
                text = text.replace(old, new)
            return text
        if self.module_id == "novel":
            for old, new in (("Hypit 测试请求", "小说优化请求"), ("Hypit 流程请求", "小说优化请求"),
                             ("Hypit 设置流程画布", "小说配置图"), ("Hypit 设置流程", "小说优化流程"),
                             ("Hypit 输出", "小说文本输出"), ("Hypit 节点", "小说优化节点"),
                             ("Hypit 参数", "小说优化参数"), ("Hypit 输入", "小说优化输入"),
                             ("Hypit", "小说优化")):
                text = text.replace(old, new)
            return text
        replacements = (
            ("Hypit 测试请求", "文章生成请求"),
            ("Hypit 流程请求", "文章生成请求"),
            ("Hypit 执行快照", "文章生成执行快照"),
            ("Hypit 设置流程画布", "文章配置画布"),
            ("Hypit 设置流程", "文章配置流程"),
            ("Hypit 全链", "文章生成全链"),
            ("Hypit 参数", "文章生成参数"),
            ("Hypit 输入", "文章生成输入"),
            ("Hypit 引用", "文章生成引用"),
            ("Hypit 输出", "文章生成输出"),
            ("Hypit 节点", "文章生成节点"),
            ("Hypit 流程", "文章生成流程"),
            ("Hypit 配置", "文章配置"),
            ("Hypit", "文章生成"),
        )
        for old, new in replacements:
            text = text.replace(old, new)
        slot_names = {"text": "文本", "image": "图片", "video": "视频", "audio": "音频",
                      "music": "音乐", "voice": "语音"}
        text = re.sub(
            r"文章生成 (text|image|video|audio|music|voice)\b",
            lambda match: "文章生成" + slot_names[match.group(1)],
            text,
        )
        return text

    @classmethod
    def _request_payload(cls, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise HTTPException(status_code=400, detail="Hypit 流程请求必须是对象")
        nested = payload.get("request")
        source = nested if isinstance(nested, Mapping) else payload
        allowed = {
            "prompt", "system_prompt", "parameters", "inputs", "references",
            "prompt_target_node_id", "promptTargetNodeId", "field_inputs",
        }
        request = {key: copy.deepcopy(source[key]) for key in allowed if key in source}
        if "parameters" in request and not isinstance(request["parameters"], Mapping):
            raise HTTPException(status_code=400, detail="Hypit 参数必须是对象")
        if "inputs" in request and not isinstance(request["inputs"], Mapping):
            raise HTTPException(status_code=400, detail="Hypit 输入必须是对象")
        if "references" in request and not isinstance(request["references"], list):
            raise HTTPException(status_code=400, detail="Hypit 引用必须是数组")
        if "field_inputs" in request:
            if not isinstance(request["field_inputs"], list) or len(request["field_inputs"]) > 64:
                raise HTTPException(status_code=400, detail="Hypit 显式字段输入必须是最多 64 项的数组")
            for entry in request["field_inputs"]:
                if not isinstance(entry, Mapping):
                    raise HTTPException(status_code=400, detail="Hypit 显式字段输入格式无效")
                node_id = str(entry.get("node_id") or "").strip()
                field_key = str(entry.get("targetFieldKey") or "").strip()
                if not node_id or len(node_id) > 160 or not field_key or len(field_key) > 240:
                    raise HTTPException(status_code=400, detail="Hypit 显式字段输入必须提供 node_id 和精确 targetFieldKey")
                if str(entry.get("kind") or "").strip().lower() not in {"text", "audio", "image", "video"}:
                    raise HTTPException(status_code=400, detail="Hypit 显式字段输入媒体类型不受支持")
        cls._canonical(request)
        return request

    @classmethod
    def _safe_snapshot(cls, value: Any, *, field_name: str = "") -> Any:
        """持久化追溯所需的安全快照；剔除凭据、签名链接和原始工作流定义。"""
        if isinstance(value, Mapping):
            item_name = str(value.get("key") or value.get("name") or value.get("field_key") or value.get("field") or "")
            normalized_item = cls._snapshot_key(item_name)
            cleaned = {}
            for key, item in value.items():
                normalized = cls._snapshot_key(key)
                if normalized in _PRIVATE_SNAPSHOT_DROP_KEYS or normalized.endswith("_api_key"):
                    continue
                if normalized in {"default", "value", "options"} and normalized_item in _PRIVATE_SNAPSHOT_DROP_KEYS:
                    continue
                cleaned[str(key)] = cls._safe_snapshot(item, field_name=str(key))
            return cleaned
        if isinstance(value, (list, tuple)):
            return [cls._safe_snapshot(item, field_name=field_name) for item in value]
        normalized_field = cls._snapshot_key(field_name)
        if isinstance(value, str) and (normalized_field in _PRIVATE_URL_KEYS or normalized_field.endswith("_url")):
            try:
                parts = urlsplit(value)
                query = [(key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True)
                         if cls._snapshot_key(key) not in _PRIVATE_QUERY_KEYS]
                return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
            except ValueError:
                return value
        if isinstance(value, str) and value.lower().startswith(("bearer ", "basic ")):
            return "[已隐藏]"
        return value

    @staticmethod
    def _snapshot_key(value: Any) -> str:
        text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(value or "").strip())
        return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")

    @staticmethod
    def _fingerprint(value: Any) -> str:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def _trusted_context(self, value: Any, *, slot: str, request_id: str) -> dict[str, Any]:
        """验证各模块的服务端绑定元数据，防止从请求体伪造作品身份。"""
        if value is None:
            if self.module_id == "live2d":
                raise HTTPException(status_code=400, detail="虚拟形象生成缺少受信关联信息")
            if self.module_id in {"article", "music"}:
                raise HTTPException(status_code=400, detail="文章生成缺少受信关联信息")
            return {}
        if not isinstance(value, Mapping):
            raise HTTPException(status_code=400, detail="受信任务上下文格式无效")
        unknown = set(str(key) for key in value) - _TRUSTED_CONTEXT_FIELDS
        if unknown:
            raise HTTPException(status_code=400, detail="受信任务上下文包含未允许字段")
        context = copy.deepcopy(dict(value))
        if "spoken_cover_ratio" in context and (self.module_id != "article" or context.get("purpose") != "cover"
                or slot != "image" or context["spoken_cover_ratio"] not in ("3:4", "4:3", "16:9")):
            raise HTTPException(status_code=400, detail="口播封面任务归属或尺寸无效")
        if "cover_default_ratio" in context and (self.module_id != "article" or context.get("purpose") != "cover"
                or slot != "image" or context["cover_default_ratio"] != context.get("spoken_cover_ratio", "21:9")):
            raise HTTPException(status_code=400, detail="封面默认比例与任务用途不符")
        if context.get("module_id") != self.module_id:
            raise HTTPException(status_code=400, detail="受信任务模块与配置图不匹配")
        if context.get("slot") != slot:
            raise HTTPException(status_code=400, detail="受信任务用途与输出端口不匹配")
        if context.get("client_operation_id") != request_id:
            raise HTTPException(status_code=400, detail="受信任务操作标识与本次请求不匹配")
        if self.module_id in {"article", "music", "live2d"}:
            project_id = str(context.get("project_id") or "").strip()
            purpose = str(context.get("purpose") or "").strip()
            revision = context.get("accepted_revision")
            source_hash = str(context.get("source_hash") or "").strip().lower()
            if not project_id or len(project_id) > 160:
                raise HTTPException(status_code=400, detail="模块受信上下文缺少有效项目 ID")
            purposes = {"article": _ARTICLE_PURPOSES, "music": _MUSIC_PURPOSES,
                        "live2d": {"portrait", "part", "decompose"}}[self.module_id]
            if purpose not in purposes:
                raise HTTPException(status_code=400, detail="模块生成用途无效")
            if isinstance(revision, bool) or not isinstance(revision, int) or revision <= 0:
                raise HTTPException(status_code=400, detail="模块受信上下文缺少有效修订号")
            if not re.fullmatch(r"[a-f0-9]{64}", source_hash):
                raise HTTPException(status_code=400, detail="模块受信上下文缺少有效来源指纹")
            if self.module_id == "live2d":
                if (slot != "image" or not re.fullmatch(r"[a-f0-9]{64}", str(context.get("client_request_sha256") or ""))
                        or (purpose in {"part", "decompose"} and not context.get("source_id"))
                        or (purpose == "part" and not context.get("scope"))
                        or (purpose == "decompose" and context.get("scope"))):
                    raise HTTPException(status_code=400, detail="虚拟形象生成缺少图片用途、来源或请求指纹")
            if self.module_id == "music":
                wanted_slot = "music" if purpose == "song" else "image"
                snapshot = context.get("source_snapshot")
                if slot != wanted_slot or not isinstance(snapshot, Mapping):
                    raise HTTPException(status_code=400, detail="音乐受信上下文缺少匹配的用途或来源快照")
                context["source_snapshot"] = copy.deepcopy(dict(snapshot))
                for key in ("title", "lyrics", "style_prompt", "notes", "cover_prompt"):
                    value_text = context["source_snapshot"].get(key, "")
                    if not isinstance(value_text, str) or len(value_text.encode("utf-8")) > 2 * 1024 * 1024:
                        raise HTTPException(status_code=400, detail="音乐受信来源快照格式无效")
                references = context["source_snapshot"].get("reference_audio_refs", [])
                if not isinstance(references, list) or len(references) > 64:
                    raise HTTPException(status_code=400, detail="音乐受信来源音频引用格式无效")
                for reference in references:
                    if (not isinstance(reference, Mapping) or reference.get("kind") != "audio"
                            or not str(reference.get("url") or "").startswith(("/api/materials/", "/api/results/"))):
                        raise HTTPException(status_code=400, detail="音乐受信来源音频引用无效")
                score_refs = context["source_snapshot"].get("score_refs", [])
                if not isinstance(score_refs, list) or len(score_refs) > 64:
                    raise HTTPException(status_code=400, detail="音乐受信来源乐谱引用格式无效")
                for reference in score_refs:
                    if (not isinstance(reference, Mapping) or reference.get("kind") not in {"text", "file"}
                            or reference.get("format") not in {"abc", "musicxml", "midi"}
                            or not str(reference.get("url") or "").startswith(("/api/materials/", "/api/results/"))):
                        raise HTTPException(status_code=400, detail="音乐受信来源乐谱引用无效")
                request_hash = str(context.get("client_request_sha256") or "").strip().lower()
                if not re.fullmatch(r"[a-f0-9]{64}", request_hash):
                    raise HTTPException(status_code=400, detail="音乐受信上下文缺少有效的请求指纹")
                settings_revision = context.get("settings_revision")
                resolved_request = context.get("resolved_request")
                client_base_revision = context.get("client_base_revision")
                if (isinstance(settings_revision, bool) or not isinstance(settings_revision, int)
                        or settings_revision <= 0 or not isinstance(resolved_request, Mapping)):
                    raise HTTPException(status_code=400, detail="音乐受信上下文缺少可恢复的执行快照")
                if (client_base_revision is not None and
                        (isinstance(client_base_revision, bool) or not isinstance(client_base_revision, int)
                         or client_base_revision <= 0)):
                    raise HTTPException(status_code=400, detail="音乐受信上下文的内容修订号无效")
            context["project_id"] = project_id
            context["purpose"] = purpose
            context["source_hash"] = source_hash
        elif self.module_id in {"script", "novel"}:
            project_id = str(context.get("project_id") or "").strip()
            scope = str(context.get("scope") or "").strip()
            source_id = str(context.get("source_id") or "").strip()
            revision = context.get("accepted_revision")
            source_revision = context.get("source_revision")
            source_hash = str(context.get("source_hash") or "").strip().lower()
            snapshot = context.get("source_snapshot")
            purposes = {"scene", "segment", "episode_outline"} if self.module_id == "script" else {"chapter", "chapter_outline"}
            if slot != "text" or context.get("purpose") != "optimize" or scope not in purposes:
                raise HTTPException(status_code=400, detail="文本优化任务的模块、范围或输出槽无效")
            if not project_id or len(project_id) > 160 or not source_id or len(source_id) > 160:
                raise HTTPException(status_code=400, detail="文本优化任务缺少项目或来源对象 ID")
            if (isinstance(revision, bool) or not isinstance(revision, int) or revision <= 0
                    or isinstance(source_revision, bool) or not isinstance(source_revision, int) or source_revision < 0):
                raise HTTPException(status_code=400, detail="文本优化任务缺少有效来源修订号")
            if not re.fullmatch(r"[a-f0-9]{64}", source_hash) or not isinstance(snapshot, Mapping):
                raise HTTPException(status_code=400, detail="文本优化任务缺少服务端来源指纹或快照")
            source_text = snapshot.get("text")
            object_hash = str(context.get("source_object_sha256") or "").strip().lower()
            expected_source_hash = str(context.get("source_sha256") or "")
            if (not isinstance(source_text, str) or len(source_text.encode("utf-8")) > 2 * 1024 * 1024
                    or hashlib.sha256(source_text.encode("utf-8")).hexdigest() != object_hash
                    or len(expected_source_hash) > 64
                    or (expected_source_hash and not re.fullmatch(r"[a-f0-9]{64}", expected_source_hash))):
                raise HTTPException(status_code=400, detail="文本优化来源快照格式或指纹无效")
            request_hash = str(context.get("client_request_sha256") or "").strip().lower()
            settings_revision = context.get("settings_revision")
            resolved_request = context.get("resolved_request")
            client_base_revision = context.get("client_base_revision")
            if (not re.fullmatch(r"[a-f0-9]{64}", request_hash)
                    or isinstance(settings_revision, bool) or not isinstance(settings_revision, int)
                    or settings_revision <= 0 or not isinstance(resolved_request, Mapping)
                    or str(resolved_request.get("prompt") or "") == ""):
                raise HTTPException(status_code=400, detail="文本优化任务缺少可恢复的执行快照")
            if client_base_revision is not None and (isinstance(client_base_revision, bool)
                    or not isinstance(client_base_revision, int) or client_base_revision <= 0):
                raise HTTPException(status_code=400, detail="文本优化任务的设置图修订号无效")
            context.update({"project_id": project_id, "scope": scope, "source_id": source_id,
                            "source_hash": source_hash, "source_sha256": expected_source_hash})
        try:
            self._canonical(context)
        except HTTPException as exc:
            raise HTTPException(status_code=400, detail="受信任务上下文不能安全持久化") from exc
        safe = self._safe_snapshot(context)
        if safe != context:
            raise HTTPException(status_code=400, detail="受信任务上下文包含敏感信息")
        return context

    @staticmethod
    async def _await(value: Any) -> Any:
        return await value if inspect.isawaitable(value) else value

    @staticmethod
    def _attempt(run: Mapping[str, Any]) -> dict[str, Any]:
        attempts = run.get("attempts") if isinstance(run.get("attempts"), list) else []
        return dict(attempts[-1]) if attempts and isinstance(attempts[-1], Mapping) else {}

    def _find_operation(self, output_node_id: str, request_id: str) -> dict[str, Any] | None:
        for run in self.storage.list_runs(canvas_id=self.canvas_id, node_id=output_node_id):
            if str(run.get("client_operation_id") or "") == request_id:
                return dict(run)
        return None

    def _saved_trusted_context(self, run: Mapping[str, Any]) -> dict[str, Any]:
        task = self.storage.get_canvas_task(str(run.get("run_id") or "")) or {}
        private = task.get("private_snapshot") if isinstance(task.get("private_snapshot"), Mapping) else {}
        run_snapshot = run.get("capability_snapshot") if isinstance(run.get("capability_snapshot"), Mapping) else {}
        value = private.get("trusted_context") if isinstance(private.get("trusted_context"), Mapping) else None
        if not isinstance(value, Mapping):
            value = run_snapshot.get("trusted_context") if isinstance(run_snapshot.get("trusted_context"), Mapping) else {}
        return copy.deepcopy(dict(value))

    def _ensure_same_operation_context(self, run: Mapping[str, Any], context: Mapping[str, Any]) -> None:
        old_module = str((run.get("capability_snapshot") or {}).get("module_id") or "hypit")
        if old_module != self.module_id or self._saved_trusted_context(run) != dict(context):
            raise HTTPException(status_code=409, detail="同一操作 ID 已绑定到不同模块或原始内容版本")

    def _active_task(self, run_id: str) -> bool:
        with self._active_guard:
            task = self._active.get(run_id)
            return bool(task and not task.done())

    def _submission_response(self, run: Mapping[str, Any], slot: str, output_node_id: str) -> dict[str, Any]:
        attempt = self._attempt(run)
        run_id = str(run.get("run_id") or "")
        status = str(attempt.get("status") or "validated")
        task = self.storage.get_canvas_task_summary(run_id)
        if task:
            status = str(task.get("status") or status)
            if status in {"queued", "running"} and not self._active_task(run_id):
                status = "recoverable"
        if status == "validated" and task is None:
            status = "validated"
        snapshot = run.get("capability_snapshot") if isinstance(run.get("capability_snapshot"), Mapping) else {}
        response = {
            "run_id": run_id,
            "status": status,
            "slot": slot,
            "output_node_id": output_node_id,
            "recipe_fingerprint": str(snapshot.get("recipe_fingerprint") or ""),
        }
        if self.module_id == "hypit":
            response["poll_url"] = f"/api/hypit/settings-canvas/test/{run_id}"
        return response

    @staticmethod
    def _provider_pending(value: Any) -> dict[str, Any] | None:
        if not isinstance(value, Mapping):
            return None
        status = str(value.get("status") or value.get("state") or "").strip().lower()
        pending = bool(value.get("pending") or value.get("jimeng_pending") or status in {
            "pending", "jimeng_pending", "queued", "submitted", "processing", "running", "recoverable",
        })
        if not pending:
            return None
        nested = value.get("jimeng_pending") if isinstance(value.get("jimeng_pending"), Mapping) else {}
        provider_task_id = next((str(value.get(key) or "").strip() for key in (
            "provider_task_id", "providerTaskId", "task_id", "taskId", "submit_id", "submitId", "id",
        ) if str(value.get(key) or "").strip()), "") or next((str(nested.get(key) or "").strip() for key in (
            "provider_task_id", "providerTaskId", "task_id", "taskId", "submit_id", "submitId", "id",
        ) if str(nested.get(key) or "").strip()), "")
        return {"provider_task_id": provider_task_id, "status": status or "pending"}

    @staticmethod
    def _preflight_output_kind(node: Mapping[str, Any]) -> str:
        """预检只声明静态生成器类型；动态来源必须等执行后读取真实结果。"""
        node_type = str(node.get("type") or "")
        if node_type in _DYNAMIC_OUTPUT_NODE_TYPES:
            return "dynamic"
        return _STATIC_OUTPUT_KIND_BY_NODE.get(node_type, "dynamic")

    @staticmethod
    def _group_member_ids(node: Mapping[str, Any]) -> list[str]:
        members = []
        for item in node.get("items") or []:
            if isinstance(item, Mapping):
                node_id = str(item.get("nodeId") or item.get("node_id") or "").strip()
            else:
                node_id = str(item or "").strip()
            if node_id and node_id not in members:
                members.append(node_id)
        return members

    @staticmethod
    def _clear_untrusted_dynamic_snapshots(task_canvas: dict[str, Any]) -> None:
        """Ignore reserved markers copied from a saved/client-controlled graph."""
        for node in task_canvas.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            settings = node.get("runSettings")
            if not isinstance(settings, dict):
                continue
            settings.pop(_ACCEPTED_DYNAMIC_SNAPSHOT_KEY, None)
            settings.pop("_musicSchemaSnapshot", None)

    @staticmethod
    def _install_accepted_dynamic_snapshots(
        task_canvas: dict[str, Any], execution_nodes: list[dict[str, Any]], prepared_requests: Mapping[str, Any],
    ) -> None:
        """Persist server-resolved adapter data on the private task graph only."""
        by_id = {str(node.get("id") or ""): node for node in task_canvas.get("nodes") or [] if isinstance(node, dict)}
        for source_node in execution_nodes:
            if source_node.get("type") not in _DYNAMIC_OUTPUT_NODE_TYPES:
                continue
            node_id = str(source_node.get("id") or "")
            prepared = prepared_requests.get(node_id)
            snapshot = prepared.get(_REQUEST_DYNAMIC_SNAPSHOT_KEY) if isinstance(prepared, Mapping) else None
            if not isinstance(snapshot, Mapping):
                # Test callbacks and injected adapters that do not use the shared app
                # executor remain compatible. Production settings adapters return it.
                continue
            if (snapshot.get("version") != 1 or snapshot.get("node_type") != source_node.get("type")
                    or not isinstance(snapshot.get("fields"), list) or not snapshot.get("fields")):
                raise HTTPException(status_code=422, detail="动态节点预检没有返回有效的服务端 Schema 快照")
            target = by_id.get(node_id)
            if target is None:
                raise HTTPException(status_code=422, detail="动态任务快照中的节点不存在")
            target.setdefault("runSettings", {})[_ACCEPTED_DYNAMIC_SNAPSHOT_KEY] = copy.deepcopy(dict(snapshot))

    @classmethod
    def _execution_dependencies(cls, plan: Mapping[str, Any], nodes: Mapping[str, Mapping[str, Any]],
                                execution_nodes: list[Mapping[str, Any]]) -> dict[str, list[str]]:
        executable_ids = {str(node.get("id") or "") for node in execution_nodes}
        parents: dict[str, list[str]] = {}
        dependency_edges = [*plan.get("connections", []), *plan.get("member_dependencies", [])]
        for edge in dependency_edges:
            if not isinstance(edge, Mapping) or str(edge.get("kind") or "input").lower() in {"story", "history"}:
                continue
            source_id = str(edge.get("from", edge.get("source", "")) or "")
            target_id = str(edge.get("to", edge.get("target", "")) or "")
            if source_id and target_id:
                parents.setdefault(target_id, []).append(source_id)
        dependencies: dict[str, list[str]] = {}
        for target in execution_nodes:
            target_id = str(target.get("id") or "")
            found: list[str] = []
            visited: set[str] = set()
            pending = list(parents.get(target_id, []))
            while pending:
                source_id = pending.pop()
                if source_id in visited:
                    continue
                visited.add(source_id)
                if source_id in executable_ids:
                    if source_id not in found:
                        found.append(source_id)
                    continue
                source = nodes.get(source_id)
                if not isinstance(source, Mapping):
                    continue
                if source.get("type") in {"smart-group", "smart-result-group"}:
                    for member_id in cls._group_member_ids(source):
                        if member_id in executable_ids and member_id not in found:
                            found.append(member_id)
                        elif member_id in nodes:
                            pending.extend(parents.get(member_id, []))
                pending.extend(parents.get(source_id, []))
            dependencies[target_id] = found
        return dependencies

    @staticmethod
    def _set_private_node_output(node: dict[str, Any], media: list[dict[str, Any]], kind: str) -> None:
        node["images"] = copy.deepcopy(media)
        node["outputKind"] = kind
        node["sourceKind"] = "result"

    def _accepted_snapshot(self, canvas: Mapping[str, Any], task_canvas: Mapping[str, Any], plan: Mapping[str, Any],
                           execution_nodes: list[Mapping[str, Any]], request: Mapping[str, Any],
                           prepared_requests: Mapping[str, Any], resolved_nodes: Mapping[str, Any],
                           trusted_context: Mapping[str, Any]) -> dict[str, Any]:
        relevant_ids = set(str(value) for value in plan.get("node_ids") or [])
        accepted_markers = {}
        safe_nodes = []
        for node in task_canvas.get("nodes", []):
            if not isinstance(node, Mapping) or str(node.get("id") or "") not in relevant_ids:
                continue
            node_copy = copy.deepcopy(dict(node))
            settings = node_copy.get("runSettings")
            if isinstance(settings, dict):
                marker = settings.pop(_ACCEPTED_DYNAMIC_SNAPSHOT_KEY, None)
                if isinstance(marker, Mapping):
                    accepted_markers[str(node_copy.get("id") or "")] = copy.deepcopy(dict(marker))
            safe_nodes.append(node_copy)
        safe_canvas = {
            "id": str(canvas.get("id") or self.canvas_id),
            "revision": max(1, int(canvas.get("revision") or 1)),
            "nodes": safe_nodes,
            "connections": [copy.deepcopy(edge) for edge in plan.get("connections", []) if isinstance(edge, Mapping)],
        }
        safe = self._safe_snapshot({
            "module_id": self.module_id,
            "trusted_context": copy.deepcopy(dict(trusted_context)),
            "accepted_revision": safe_canvas["revision"],
            "slot": plan.get("slot"),
            "output_node_id": str((plan.get("output_node") or {}).get("id") or ""),
            "recipe_fingerprint": plan.get("recipe_fingerprint"),
            "canvas": safe_canvas,
            "request": copy.deepcopy(dict(request)),
            "steps": [{
                "node_id": str(node.get("id") or ""),
                "type": str(node.get("type") or ""),
                "request": copy.deepcopy(prepared_requests.get(str(node.get("id") or ""))),
                "resolved": copy.deepcopy(resolved_nodes.get(str(node.get("id") or ""))),
            } for node in execution_nodes],
        })
        safe_canvas_nodes = {
            str(node.get("id") or ""): node
            for node in safe.get("canvas", {}).get("nodes", []) if isinstance(node, dict)
        }
        for node_id, marker in accepted_markers.items():
            target = safe_canvas_nodes.get(node_id)
            if target is not None:
                target.setdefault("runSettings", {})[_ACCEPTED_DYNAMIC_SNAPSHOT_KEY] = marker
        try:
            return json.loads(self._canonical(safe))
        except HTTPException as exc:
            raise HTTPException(status_code=422, detail="Hypit 执行快照不能安全持久化") from exc

    async def estimate(self, canvas, slot, output_node_id, payload, quote_node):
        """Prepare the same private graph as submission, with no task side effects."""
        from canvas_pricing import combine_quotes, unavailable

        revision = max(1, int(canvas.get("revision") or 1))
        if payload.get("base_revision") not in (None, revision):
            raise HTTPException(409, "配置图已变化，请重新读取后估价")
        request = self._request_payload(payload)
        request["_hypit_requested_slot"] = slot
        request["_hypit_output_node_id"] = output_node_id
        try:
            prepared = prepare_hypit_task_canvas(
                canvas, slot, request, output_node_id, canvas_id=self.canvas_id, module_id=self.module_id,
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, self._module_message(exc)) from exc
        private_canvas, plan = prepared["canvas"], prepared["plan"]
        by_id = {str(node["id"]): node for node in private_canvas["nodes"] if node.get("id")}
        executable = [by_id[node_id] for node_id in plan["node_ids"]
                      if by_id.get(node_id, {}).get("type") in _EXECUTABLE_NODE_TYPES]
        dependencies = self._execution_dependencies(plan, by_id, executable)
        slots = asyncio.Semaphore(4)

        async def estimate_step(node):
            node_id = str(node["id"])
            if dependencies.get(node_id):
                quote = unavailable("dependent_inputs", "此步骤依赖尚未生成的上游结果")
            elif node["type"] in {"smart-ai-app", "smart-comfy-workflow"}:
                quote = unavailable("dynamic_workflow", "动态工作流未提供本次报价")
            else:
                try:
                    async with slots:
                        node_request = await self._await(self.prepare_node_request(
                            private_canvas, node, "cost-preview", {}, request, preflight=True,
                        ))
                        quote = await quote_node(node_request)
                except (ValueError, KeyError, TypeError, HTTPException):
                    quote = unavailable("invalid_input", "当前步骤缺少有效模型、输入或参数")
            return {"node_id": node_id, **quote}

        steps = await asyncio.gather(*(estimate_step(node) for node in executable))
        return {**combine_quotes(steps), "steps": steps, "settings_revision": revision}

    async def submit(
        self,
        slot: str,
        output_node_id: str,
        request_id: str,
        payload: Mapping[str, Any],
        test: bool = False,
        *,
        trusted_context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """先完整预检，再把一次流程作为持久任务排入后台执行。"""
        if not isinstance(payload, Mapping):
            raise HTTPException(status_code=400, detail=self._module_message("Hypit 流程请求必须是对象"))
        slot = str(slot or "").strip().lower()
        output_node_id = str(output_node_id or "").strip()
        request_id = str(request_id or payload.get("client_operation_id") or "").strip()
        if slot not in HYPIT_OUTPUT_KINDS:
            raise HTTPException(status_code=400, detail=self._module_message("Hypit 输出用途不受支持"))
        if not output_node_id:
            raise HTTPException(status_code=400, detail=self._module_message("缺少 Hypit 输出节点 ID"))
        if not request_id or len(request_id) > 160:
            raise HTTPException(status_code=400, detail="缺少有效的 client_operation_id")
        try:
            request = self._request_payload(payload)
        except HTTPException as exc:
            raise HTTPException(status_code=exc.status_code, detail=self._module_message(exc.detail)) from exc
        payload_fingerprint = self._fingerprint(request)
        trusted = self._trusted_context(trusted_context, slot=slot, request_id=request_id)
        # 目标用途是服务端路由上下文，不是调用方输入；在用户输入指纹完成后
        # 写入私有请求，供每个执行节点的预检和运行使用。
        request["_hypit_requested_slot"] = slot
        request["_hypit_output_node_id"] = output_node_id

        with self.lock:
            prior = self._find_operation(output_node_id, request_id)
            if prior:
                old_standard = prior.get("standard_request") if isinstance(prior.get("standard_request"), Mapping) else {}
                if (old_standard.get("input_fingerprint") != payload_fingerprint
                        or old_standard.get("slot") != slot
                        or bool(old_standard.get("test")) != bool(test)):
                    raise HTTPException(status_code=409, detail="同一操作 ID 已用于不同的输入或参数")
                self._ensure_same_operation_context(prior, trusted)
                task = self.storage.get_canvas_task_summary(str(prior.get("run_id") or ""))
                if task or self._attempt(prior).get("status") != "validated":
                    return self._submission_response(prior, slot, output_node_id)

        canvas = self.load_canvas(self.canvas_id)
        if not isinstance(canvas, dict) or canvas.get("id") != self.canvas_id:
            raise HTTPException(status_code=404, detail="设置流程配置图不存在")
        base_revision = payload.get("base_revision")
        if base_revision is not None:
            if isinstance(base_revision, bool) or not isinstance(base_revision, int) or base_revision <= 0:
                raise HTTPException(status_code=400, detail="base_revision 必须是大于零的整数")
            if base_revision != max(1, int(canvas.get("revision") or 1)):
                raise HTTPException(status_code=409, detail={
                    "message": "设置流程配置图已更新，请重新读取后重试。",
                    "canvas": copy.deepcopy(canvas),
                    "revision": max(1, int(canvas.get("revision") or 1)),
                })
        try:
            prepared = prepare_hypit_task_canvas(
                canvas, slot, request, output_node_id,
                canvas_id=self.canvas_id, module_id=self.module_id,
            )
            task_canvas = prepared["canvas"]
            self._clear_untrusted_dynamic_snapshots(task_canvas)
            plan = prepared["plan"]
            recipe_fingerprint = str(prepared["recipe_fingerprint"])
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=self._module_message(exc)) from exc

        task_nodes = {str(node.get("id") or ""): node for node in task_canvas.get("nodes", []) if isinstance(node, dict)}
        original_nodes = {str(node.get("id") or ""): node for node in canvas.get("nodes", []) if isinstance(node, dict)}
        ordered_nodes = [task_nodes[node_id] for node_id in plan.get("node_ids", []) if node_id in task_nodes]
        if any(str(node.get("type") or "") == "smart-loop" for node in ordered_nodes):
            raise HTTPException(status_code=422, detail=self._module_message("Hypit 配置暂不支持多轮 Loop；请先改为明确的单轮依赖流程"))
        if any(str(node.get("type") or "") == "smart-image-compare" for node in ordered_nodes):
            raise HTTPException(status_code=422, detail=self._module_message("图像对比节点只用于查看结果，不能作为 Hypit 生成输入步骤"))
        unsupported = [str(node.get("type") or "(未知节点)") for node in ordered_nodes
                       if str(node.get("type") or "") not in (_EXECUTABLE_NODE_TYPES | _PASSIVE_NODE_TYPES)]
        if unsupported:
            raise HTTPException(status_code=422, detail=self._module_message("Hypit 流程包含暂不支持的步骤：" + ", ".join(dict.fromkeys(unsupported))))
        execution_nodes = [node for node in ordered_nodes if str(node.get("type") or "") in _EXECUTABLE_NODE_TYPES]
        if not execution_nodes:
            raise HTTPException(status_code=400, detail=self._module_message(f"Hypit {slot} 流程没有可执行节点"))

        upstream_ids = self._execution_dependencies(plan, task_nodes, execution_nodes)

        expected_kind = HYPIT_OUTPUT_KINDS[slot]
        prepared_requests: dict[str, Any] = {}
        resolved_nodes: dict[str, Any] = {}
        preflight_steps = []
        preflight_canvas = copy.deepcopy(task_canvas)
        preflight_nodes = {str(node.get("id") or ""): node for node in preflight_canvas.get("nodes", [])
                           if isinstance(node, dict)}
        try:
            for node in execution_nodes:
                node_id = str(node["id"])
                preflight_node = preflight_nodes.get(node_id, node)
                placeholders = {}
                for source_id in upstream_ids.get(node_id, []):
                    source = preflight_nodes[source_id]
                    kind = self._preflight_output_kind(source)
                    placeholders[source_id] = {"kind": kind, "upstream_node_id": source_id, "placeholder": True}
                prepared_request = await self._await(self.prepare_node_request(
                    preflight_canvas, preflight_node, request_id, placeholders, request, preflight=True,
                ))
                resolved = await self._await(self.preflight_node(preflight_canvas, preflight_node, prepared_request, request_id))
                prepared_requests[node_id] = prepared_request
                resolved_nodes[node_id] = resolved
                preflight_steps.append({"node_id": node_id, "type": str(node.get("type") or "")})
                preflight_node["images"] = [{
                    "kind": self._preflight_output_kind(preflight_node),
                    "upstream_node_id": node_id,
                    "placeholder": True,
                }]
                preflight_node["outputKind"] = preflight_node["images"][0]["kind"]
                preflight_node["sourceKind"] = "result"
        except HTTPException:
            raise
        except (TypeError, ValueError, KeyError) as exc:
            raise HTTPException(status_code=422, detail=f"Hypit 全链预检失败：{exc}") from exc

        # 预检可能读取远端 Schema；在接受请求前确认整链仍对应本次看到的修订与配方。
        latest = self.load_canvas(self.canvas_id)
        try:
            latest_plan = plan_hypit_slot(
                latest, slot, output_node_id, canvas_id=self.canvas_id, module_id=self.module_id,
            )
        except (TypeError, ValueError, KeyError) as exc:
            raise HTTPException(status_code=409, detail=self._module_message("设置流程在预检期间已变化，请重新读取后重试")) from exc
        if (
            max(1, int(latest.get("revision") or 1)) != max(1, int(canvas.get("revision") or 1))
            or latest_plan.get("recipe_fingerprint") != recipe_fingerprint
        ):
            raise HTTPException(status_code=409, detail={
                "message": "设置流程在预检期间已变化，请重新读取后重试。",
                "canvas": copy.deepcopy(latest),
                "revision": max(1, int(latest.get("revision") or 1)),
            })

        self._install_accepted_dynamic_snapshots(task_canvas, execution_nodes, prepared_requests)

        request_identity = {
            "module_id": self.module_id,
            "slot": slot,
            "output_node_id": output_node_id,
            "recipe_fingerprint": recipe_fingerprint,
            "input_fingerprint": payload_fingerprint,
            "base_revision": max(1, int(canvas.get("revision") or 1)),
            "hypit_flow_test": bool(test),
        }
        step_summary = [{"node_id": str(node["id"]), "type": str(node.get("type") or "")} for node in execution_nodes]
        try:
            with self.lock:
                prior = self._find_operation(output_node_id, request_id)
                if prior:
                    old_standard = prior.get("standard_request") if isinstance(prior.get("standard_request"), Mapping) else {}
                    if (old_standard.get("input_fingerprint") != payload_fingerprint
                            or old_standard.get("recipe_fingerprint") != recipe_fingerprint
                            or old_standard.get("slot") != slot
                            or bool(old_standard.get("test")) != bool(test)):
                        raise HTTPException(status_code=409, detail="同一操作 ID 已用于不同的输入、参数或配置")
                    self._ensure_same_operation_context(prior, trusted)
                    existing_task = self.storage.get_canvas_task_summary(str(prior.get("run_id") or ""))
                    if existing_task or self._attempt(prior).get("status") != "validated":
                        return self._submission_response(prior, slot, output_node_id)

                try:
                    accepted_snapshot = self._accepted_snapshot(
                        canvas, task_canvas, plan, execution_nodes, request,
                        prepared_requests, resolved_nodes, trusted,
                    )
                except HTTPException as exc:
                    raise HTTPException(status_code=exc.status_code, detail=self._module_message(exc.detail)) from exc
                run = self.storage.prepare_run(
                    canvas_id=self.canvas_id,
                    node_id=output_node_id,
                    client_operation_id=request_id,
                    standard_request={
                        "node_type": self.flow_kind,
                        "module_id": self.module_id,
                        "slot": slot,
                        "output_node_id": output_node_id,
                        "recipe_fingerprint": recipe_fingerprint,
                        "input_fingerprint": payload_fingerprint,
                        "expected_kind": expected_kind,
                        "base_revision": request_identity["base_revision"],
                        "test": bool(test),
                    },
                    platform_request={
                        "kind": self.flow_kind,
                        "module_id": self.module_id,
                        "steps": step_summary,
                        "test": bool(test),
                    },
                    capability_snapshot={
                        "node_type": self.flow_kind,
                        "module_id": self.module_id,
                        "trusted_context": copy.deepcopy(trusted),
                        "hypit_output_test": bool(test),
                        "hypit_slot": slot,
                        "output_node_id": output_node_id,
                        "recipe_fingerprint": recipe_fingerprint,
                        "output_kind": expected_kind,
                        "step_count": len(execution_nodes),
                    },
                )
                run_id = str(run.get("run_id") or "")
                existing_task = self.storage.get_canvas_task_summary(run_id)
                if existing_task:
                    return self._submission_response(run, slot, output_node_id)
                attempt_status = str(self._attempt(run).get("status") or "validated")
                if attempt_status != "validated":
                    return self._submission_response(run, slot, output_node_id)

                task_result = {
                    "module_id": self.module_id,
                    "slot": slot,
                    "output_node_id": output_node_id,
                    "recipe_fingerprint": recipe_fingerprint,
                    "input_fingerprint": payload_fingerprint,
                    "expected_kind": expected_kind,
                    "output_kind": "",
                    "test": bool(test),
                    "steps": [{"node_id": item["node_id"], "type": item["type"], "status": "queued"} for item in preflight_steps],
                    "media": [],
                    "result_ids": [],
                    "error_category": "",
                    "error": "",
                }
                bound_auth_ids: list[str] = []
                if self.bind_execution_auth is not None:
                    try:
                        for node in execution_nodes:
                            node_id = str(node.get("id") or "")
                            binding_id = f"{run_id}:{node_id}"
                            bound_auth_ids.append(binding_id)
                            self.bind_execution_auth(binding_id, copy.deepcopy(prepared_requests[node_id]))
                    except Exception:
                        self._release_auth_if_task_absent(run_id, bound_auth_ids)
                        raise HTTPException(
                            status_code=503,
                            detail=self._module_message("无法固定本次任务的账户凭据；任务未提交"),
                        ) from None
                try:
                    self.storage.create_canvas_task({
                        "id": run_id,
                        "canvas_id": self.canvas_id,
                        "module_id": self.module_id,
                        "node_id": output_node_id,
                        "kind": self.flow_kind,
                        "status": "queued",
                        "request": request_identity,
                        "private_snapshot": accepted_snapshot,
                        "result": task_result,
                    })
                except Exception:
                    self._release_auth_if_task_absent(run_id, bound_auth_ids)
                    raise
                self.storage.update_run_status(run_id, "queued")
                task = asyncio.create_task(self._execute(
                    run_id,
                    slot,
                    output_node_id,
                    request_id,
                    bool(test),
                    copy.deepcopy(canvas),
                    task_canvas,
                    plan,
                    execution_nodes,
                    upstream_ids,
                    prepared_requests,
                    resolved_nodes,
                    request,
                    expected_kind,
                ))
                with self._active_guard:
                    self._active[run_id] = task
                task.add_done_callback(lambda done, key=run_id: self._forget_task(key, done))
        except StorageError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        response = {
            "run_id": run_id,
            "status": "queued",
            "slot": slot,
            "output_node_id": output_node_id,
            "recipe_fingerprint": recipe_fingerprint,
        }
        if self.module_id == "hypit":
            response["poll_url"] = f"/api/hypit/settings-canvas/test/{run_id}"
        return response

    def _forget_task(self, run_id: str, task: asyncio.Task) -> None:
        try:
            task.exception()
        except (asyncio.CancelledError, Exception):
            pass
        with self._active_guard:
            if self._active.get(run_id) is task:
                self._active.pop(run_id, None)

    def _update_task(self, run_id: str, **changes: Any) -> None:
        # 流程只需写入进度。虚拟形象的状态联动还需要原快照中的拆件用途。
        self.storage.update_canvas_task(run_id, include_snapshot=self.module_id == "live2d", **changes)

    def _save_task_result(self, run_id: str, result: dict[str, Any], *, status: str | None = None, error: str = "") -> None:
        changes: dict[str, Any] = {"result": self._safe_snapshot(result)}
        if status:
            changes["status"] = status
        if error:
            changes["error"] = error
        self._update_task(run_id, **changes)

    def _safe_error(self, value: Any) -> str:
        text = str(value or "执行失败").replace("\x00", " ").strip()
        text = re.sub(r"(?i)\bBearer\s+\S+", "Bearer [隐藏]", text)
        text = re.sub(r"(?i)(api[_-]?key|access[_-]?token|refresh[_-]?token|secret|password|authorization)(\s*[:=]\s*)[^\s,;]+", r"\1\2[隐藏]", text)
        return self._module_message(text[:1000] or "执行失败")

    def _mark_submitted(self, run_id: str, provider_task_id: str = "") -> None:
        run = self.storage.get_run(run_id)
        if not run:
            raise StorageError("Hypit 流程运行记录不存在")
        current = str(self._attempt(run).get("status") or "validated")
        if current == "queued":
            self.storage.update_run_status(run_id, "submitted", provider_task_id=provider_task_id)
        elif current == "submitted" and provider_task_id:
            self.storage.update_run_status(run_id, "submitted", provider_task_id=provider_task_id)

    def _set_step(self, run_id: str, node_id: str, *, status: str, media: list[dict[str, Any]] | None = None,
                  error_category: str = "", error: str = "", provider_task_id: str = "",
                  settled_usage: dict[str, Any] | None = None) -> None:
        task = self.storage.get_canvas_task_summary(run_id)
        if not task:
            return
        result = copy.deepcopy(task.get("result") if isinstance(task.get("result"), dict) else {})
        for step in result.get("steps") or []:
            if str(step.get("node_id") or "") != node_id:
                continue
            step["status"] = status
            if media is not None:
                step["media"] = copy.deepcopy(media)
            if settled_usage is not None:
                step["settled_usage"] = settled_usage
            if error_category:
                step["error_category"] = error_category
            if error:
                step["error"] = error
            if provider_task_id:
                step["provider_task_id"] = provider_task_id
            step["updated_at"] = int(self.now_ms())
            break
        task_status = "running" if status in {"running", "succeeded"} else "recoverable" if status == "recoverable" else None
        self._save_task_result(run_id, result, status=task_status, error=error if status == "recoverable" else "")
        if provider_task_id:
            self._update_task(run_id, upstream_task_id=provider_task_id)

    @staticmethod
    def _upstream_values(node_id: str, upstream_ids: Mapping[str, list[str]], collected: Mapping[str, list[dict[str, Any]]],
                         task_nodes: Mapping[str, Mapping[str, Any]], placeholders: bool) -> dict[str, Any]:
        values = {}
        for source_id in upstream_ids.get(node_id, []):
            if placeholders:
                source = task_nodes[source_id]
                kind = HypitFlowRunner._preflight_output_kind(source)
                values[source_id] = {"kind": kind, "upstream_node_id": source_id, "placeholder": True}
            else:
                values[source_id] = copy.deepcopy(collected.get(source_id) or [])
        return values

    @staticmethod
    def _media_refs(value: Any) -> list[dict[str, Any]]:
        if isinstance(value, list):
            items = value
        elif isinstance(value, Mapping):
            if value.get("kind") or value.get("media_type"):
                items = [value]
            else:
                items = []
                for key in ("images", "videos", "audios", "texts", "files"):
                    group = value.get(key)
                    if isinstance(group, list):
                        items.extend(group)
                    elif group:
                        items.append(group)
        else:
            items = []
        return [copy.deepcopy(dict(item)) for item in items if isinstance(item, Mapping)]

    @staticmethod
    def _result_ids(media: list[Mapping[str, Any]]) -> list[str]:
        return list(dict.fromkeys(str(item.get("resultId") or item.get("result_id") or "").strip()
                                  for item in media if str(item.get("resultId") or item.get("result_id") or "").strip()))

    def _has_accessible_managed_result(self, item: Mapping[str, Any]) -> bool:
        """确认媒体结果由共享结果存储登记且文件仍可读取。"""
        result_id = str(item.get("resultId") or item.get("result_id") or "").strip()
        if not result_id:
            url = str(item.get("url") or "").strip()
            try:
                path = urlsplit(url).path
            except ValueError:
                path = ""
            prefix = "/api/results/"
            if path.startswith(prefix):
                result_id = path[len(prefix):].strip("/").split("/")[0]
        if not result_id:
            return False
        record = self.storage.get_result(result_id)
        if not isinstance(record, Mapping):
            return False
        path = self.storage.result_path(result_id)
        if path is None or not path.is_file():
            return False
        item_kind = str(item.get("kind") or item.get("media_type") or "").strip().lower()
        stored_kind = str(record.get("kind") or "").strip().lower()
        return bool(item_kind and stored_kind == item_kind)

    def _usable_slot_result(self, item: Mapping[str, Any]) -> dict[str, Any] | None:
        kind = str(item.get("kind") or item.get("media_type") or "").strip().lower()
        if kind == "text" and str(item.get("text") or item.get("content") or "").strip():
            value = copy.deepcopy(dict(item))
            if self._has_accessible_managed_result(item):
                result_id = str(item.get("resultId") or item.get("result_id") or "").strip()
                value["url"] = self.storage.result_url(result_id)
                value["resultId"] = result_id
            else:
                value.pop("url", None)
                value.pop("resultId", None)
                value.pop("result_id", None)
            return value
        if not self._has_accessible_managed_result(item):
            return None
        result_id = str(item.get("resultId") or item.get("result_id") or "").strip()
        record = self.storage.get_result(result_id) or {}
        value = copy.deepcopy(dict(item))
        value["url"] = self.storage.result_url(result_id)
        value["resultId"] = result_id
        value.setdefault("name", str(record.get("display_name") or ""))
        return value

    async def _notify(self, run_id: str, status: str) -> None:
        try:
            await self._await(self.notify(self.canvas_id, run_id, status))
        except Exception:
            # 广播失败不得重做或重复提交生成任务。
            return

    async def _execute(
        self,
        run_id: str,
        slot: str,
        output_node_id: str,
        request_id: str,
        test: bool,
        canvas_snapshot: dict[str, Any],
        task_canvas: dict[str, Any],
        plan: Mapping[str, Any],
        execution_nodes: list[dict[str, Any]],
        upstream_ids: Mapping[str, list[str]],
        preflight_requests: Mapping[str, Any],
        preflight_resolved: Mapping[str, Any],
        user_request: Mapping[str, Any],
        expected_kind: str,
    ) -> None:
        by_id = {str(node.get("id") or ""): node for node in task_canvas.get("nodes", []) if isinstance(node, dict)}
        original_by_id = {str(node.get("id") or ""): node for node in canvas_snapshot.get("nodes", []) if isinstance(node, dict)}
        collected: dict[str, list[dict[str, Any]]] = {}
        last_error_category = ""
        try:
            self._update_task(run_id, status="running")
            await self._notify(run_id, "running")
            for node in execution_nodes:
                node_id = str(node.get("id") or "")
                auth_binding_id = f"{run_id}:{node_id}"
                self._set_step(run_id, node_id, status="running")
                actual_upstream = self._upstream_values(node_id, upstream_ids, collected, by_id, placeholders=False)
                try:
                    with self.execution_auth_scope(auth_binding_id):
                        request = await self._await(self.prepare_node_request(
                            task_canvas, node, request_id, actual_upstream, user_request, preflight=False,
                        ))
                        resolved = await self._await(self.preflight_node(task_canvas, node, request, request_id))
                except Exception as exc:
                    last_error_category = "input_validation"
                    raise RuntimeError(f"节点 {node_id} 的运行时输入校验失败：{self._safe_error(getattr(exc, 'detail', exc))}") from exc

                def on_submitted(value: Any = "") -> None:
                    if isinstance(value, Mapping):
                        provider_task_id = str(value.get("provider_task_id") or value.get("task_id") or value.get("id") or "")
                    else:
                        provider_task_id = str(value or "")
                    self._mark_submitted(run_id, provider_task_id)
                    self._set_step(run_id, node_id, status="running", provider_task_id=provider_task_id)

                try:
                    with self.execution_auth_scope(auth_binding_id):
                        raw = await self._await(self.execute_node(
                            task_canvas, node, request, request_id, resolved, on_submitted,
                        ))
                    pending = self._provider_pending(raw)
                    self._mark_submitted(run_id, pending["provider_task_id"] if pending else "")
                except Exception as exc:
                    last_error_category = "execution_failed"
                    raise RuntimeError(f"节点 {node_id} 执行失败：{self._safe_error(getattr(exc, 'detail', exc))}") from exc

                if pending:
                    provider_task_id = pending["provider_task_id"]
                    message = "上游仍在运行；已保留原任务标识，系统不会自动重新提交。"
                    self._set_step(
                        run_id, node_id, status="recoverable", error_category="upstream_pending",
                        error=message, provider_task_id=provider_task_id,
                    )
                    task_record = self.storage.get_canvas_task_summary(run_id) or {}
                    result = copy.deepcopy(task_record.get("result") if isinstance(task_record.get("result"), dict) else {})
                    for item in result.get("steps") or []:
                        if str(item.get("node_id") or "") == node_id:
                            safe_response = {
                                "status": pending["status"],
                                "provider_task_id": provider_task_id,
                            }
                            if isinstance(raw, Mapping):
                                safe_response.update({
                                    "queue_info": raw.get("queue_info"),
                                    "message": raw.get("message"),
                                })
                            item["provider_response"] = self._safe_snapshot(safe_response)
                    result.update({
                        "error_category": "upstream_pending",
                        "error": message,
                        "provider_task_id": provider_task_id,
                    })
                    self._save_task_result(run_id, result, status="recoverable", error=message)
                    self.storage.update_run_status(run_id, "recoverable", provider_task_id=provider_task_id, error=message)
                    await self._notify(run_id, "recoverable")
                    return

                from canvas_pricing import execution_settlement
                charge = execution_settlement(request, raw)
                if charge:
                    self._set_step(run_id, node_id, status="running", settled_usage=charge)
                try:
                    collect_task = {
                        "id": run_id,
                        "creationId": run_id,
                        "title": str(node.get("title") or node.get("type") or self._module_message("Hypit 流程结果")),
                        "test": test,
                    }
                    with self.execution_auth_scope(auth_binding_id):
                        media = self._media_refs(await self._await(self.collect_results(raw, request, collect_task)))
                    if not media:
                        raise ValueError("节点没有返回可收集的媒体结果")
                    ids = self._result_ids(media)
                    if ids:
                        self.storage.append_run_results(run_id, ids)
                    collected[node_id] = media
                    actual_kind = next((str(item.get("kind") or item.get("media_type") or "").strip().lower()
                                        for item in media if str(item.get("kind") or item.get("media_type") or "").strip()),
                                       self._preflight_output_kind(node))
                    self._set_private_node_output(node, media, actual_kind)
                    task_record = self.storage.get_canvas_task_summary(run_id) or {}
                    result = copy.deepcopy(task_record.get("result") if isinstance(task_record.get("result"), dict) else {})
                    result["result_ids"] = list(dict.fromkeys([*(result.get("result_ids") or []), *ids]))
                    self._save_task_result(run_id, result)
                    self._set_step(run_id, node_id, status="succeeded", media=media)
                except Exception as exc:
                    last_error_category = "result_collection_failed"
                    raise RuntimeError(f"节点 {node_id} 结果收集失败：{self._safe_error(getattr(exc, 'detail', exc))}") from exc

            output_edge = next((edge for edge in plan.get("connections", [])
                                if isinstance(edge, Mapping)
                                and str(edge.get("to", edge.get("target", "")) or "") == output_node_id
                                and str(edge.get("kind") or "input") not in {"story", "history", "result"}), None)
            final_source_id = str((output_edge or {}).get("from", (output_edge or {}).get("source", "")) or "")
            try:
                final_media = verify_hypit_slot_results(slot, collected.get(final_source_id) or [])
            except (TypeError, ValueError) as exc:
                last_error_category = "output_mismatch"
                raise RuntimeError(str(exc)) from exc
            final_media = [usable for item in final_media
                           if (usable := self._usable_slot_result(item)) is not None]
            if not final_media:
                last_error_category = "output_unavailable"
                raise RuntimeError(self._module_message(f"Hypit {slot} 流程没有返回正文或可访问的受管结果"))

            task_record = self.storage.get_canvas_task_summary(run_id) or {}
            result = copy.deepcopy(task_record.get("result") if isinstance(task_record.get("result"), dict) else {})
            result.update({"media": final_media, "output_kind": expected_kind, "error_category": "", "error": ""})
            self._save_task_result(run_id, result, status="succeeded")
            self.storage.update_run_status(run_id, "succeeded")
            if self.publish_node_result:
                source_node = original_by_id.get(final_source_id)
                if source_node:
                    try:
                        persisted_task = self.storage.get_canvas_task(run_id) or {}
                        private_snapshot = (persisted_task.get("private_snapshot")
                                            if isinstance(persisted_task.get("private_snapshot"), Mapping) else {})
                        trusted_context = (private_snapshot.get("trusted_context")
                                           if isinstance(private_snapshot.get("trusted_context"), Mapping) else {})
                        if not trusted_context:
                            persisted_run = self.storage.get_run(run_id) or {}
                            run_snapshot = (persisted_run.get("capability_snapshot")
                                            if isinstance(persisted_run.get("capability_snapshot"), Mapping) else {})
                            trusted_context = (run_snapshot.get("trusted_context")
                                               if isinstance(run_snapshot.get("trusted_context"), Mapping) else {})
                        await self._await(self.publish_node_result(
                            canvas_snapshot, source_node, copy.deepcopy(final_media),
                            {"run_id": run_id, "canvas_id": self.canvas_id, "module_id": self.module_id,
                             "slot": slot, "output_node_id": output_node_id,
                             "recipe_fingerprint": plan.get("recipe_fingerprint"), "test": test,
                             "status": "succeeded", "output_kind": expected_kind,
                             "media": copy.deepcopy(final_media),
                             "trusted_context": copy.deepcopy(dict(trusted_context))},
                        ))
                    except Exception:
                        # 失败只影响图内关联；已完成任务和结果仍可查询并供关联恢复使用。
                        pass
            await self._notify(run_id, "succeeded")
        except asyncio.CancelledError:
            with self._active_guard:
                explicit_cancel = run_id in self._cancel_requested
                self._cancel_requested.discard(run_id)
            message = ("已取消当前优化等待；上游服务可能仍在继续。" if explicit_cancel
                       else "服务中断，保留原任务供查询；系统不会自动重新提交。")
            task_record = self.storage.get_canvas_task_summary(run_id) or {}
            result = copy.deepcopy(task_record.get("result") if isinstance(task_record.get("result"), dict) else {})
            result.update({"error_category": "cancelled" if explicit_cancel else "interrupted", "error": message})
            final_status = "cancelled" if explicit_cancel else "recoverable"
            self._save_task_result(run_id, result, status=final_status, error=message)
            run = self.storage.get_run(run_id)
            if run and self._attempt(run).get("status") in {"queued", "submitted", "processing"}:
                self.storage.update_run_status(run_id, final_status, error=message)
            await self._notify(run_id, final_status)
            raise
        except Exception as exc:
            error = self._safe_error(exc)
            if not last_error_category:
                last_error_category = "execution_failed"
            task_record = self.storage.get_canvas_task_summary(run_id) or {}
            result = copy.deepcopy(task_record.get("result") if isinstance(task_record.get("result"), dict) else {})
            result.update({"error_category": last_error_category, "error": error})
            self._save_task_result(run_id, result, status="failed", error=error)
            run = self.storage.get_run(run_id)
            if run:
                current = str(self._attempt(run).get("status") or "validated")
                if current not in {"failed", "cancelled", "succeeded"}:
                    self.storage.update_run_status(run_id, "failed", error=error)
            await self._notify(run_id, "failed")
        finally:
            self._release_auth_if_terminal(run_id, execution_nodes)

    async def cancel(self, run_id: str) -> dict[str, Any]:
        """Cancel only this runner's persistent task, preserving service-restart recovery semantics."""
        run_id = str(run_id or "").strip()
        flow = self.get(run_id)
        if not isinstance(flow, Mapping):
            raise HTTPException(status_code=404, detail="模块文本优化任务不存在")
        status = str(flow.get("status") or "")
        if status in {"succeeded", "failed", "cancelled"}:
            task_record = self.storage.get_canvas_task(run_id) or {}
            private_snapshot = task_record.get("private_snapshot") if isinstance(task_record.get("private_snapshot"), Mapping) else {}
            step_summaries = private_snapshot.get("steps") if isinstance(private_snapshot.get("steps"), list) else []
            self._release_auth_if_terminal(run_id, [item for item in step_summaries if isinstance(item, dict)])
            return {"task_id": run_id, "status": status, "cancelled": status == "cancelled"}
        with self._active_guard:
            active = self._active.get(run_id)
            if active and not active.done():
                self._cancel_requested.add(run_id)
                active.cancel()
                return {"task_id": run_id, "status": "cancelling", "cancelled": False}
        message = "已取消；未在此进程中运行的上游调用不会自动重试。"
        task = self.storage.get_canvas_task(run_id) or {}
        result = copy.deepcopy(task.get("result") if isinstance(task.get("result"), Mapping) else {})
        result.update({"error_category": "cancelled", "error": message})
        self._update_task(run_id, status="cancelled", error=message, result=result)
        task_snapshot = task.get("private_snapshot") if isinstance(task.get("private_snapshot"), Mapping) else {}
        step_summaries = task_snapshot.get("steps") if isinstance(task_snapshot.get("steps"), list) else []
        self._release_auth_if_terminal(run_id, [item for item in step_summaries if isinstance(item, dict)])
        run = self.storage.get_run(run_id)
        if run and self._attempt(run).get("status") not in {"succeeded", "failed", "cancelled"}:
            self.storage.update_run_status(run_id, "cancelled", error=message)
        await self._notify(run_id, "cancelled")
        return {"task_id": run_id, "status": "cancelled", "cancelled": True}

    def get(self, run_id: str) -> dict[str, Any] | None:
        """从 ProjectStorage 读取任务，不依赖 runner 进程内存。"""
        run_id = str(run_id or "").strip()
        if not run_id:
            return None
        run = self.storage.get_run(run_id)
        task = self.storage.get_canvas_task_summary(run_id)
        if not run or not task or run.get("canvas_id") != self.canvas_id or task.get("canvas_id") != self.canvas_id:
            return None
        snapshot = run.get("capability_snapshot") if isinstance(run.get("capability_snapshot"), Mapping) else {}
        task_module = str(task.get("module_id") or snapshot.get("module_id") or "hypit")
        if task_module != self.module_id:
            return None
        task_result = task.get("result") if isinstance(task.get("result"), Mapping) else {}
        attempt = self._attempt(run)
        status = str(task.get("status") or attempt.get("status") or "recoverable")
        if status in {"queued", "running"} and not self._active_task(run_id):
            status = "recoverable"
        slot = str(snapshot.get("hypit_slot") or task_result.get("slot") or "")
        output_node_id = str(snapshot.get("output_node_id") or task_result.get("output_node_id") or "")
        fingerprint = str(snapshot.get("recipe_fingerprint") or task_result.get("recipe_fingerprint") or "")
        current_matches = False
        if slot and output_node_id and fingerprint:
            try:
                current_canvas = self.load_canvas(self.canvas_id)
                current_plan = plan_hypit_slot(
                    current_canvas, slot, output_node_id,
                    canvas_id=self.canvas_id, module_id=self.module_id,
                )
                current_matches = current_plan.get("recipe_fingerprint") == fingerprint
            except (HTTPException, TypeError, ValueError, KeyError, OSError):
                current_matches = False
        media = copy.deepcopy(task_result.get("media") if isinstance(task_result.get("media"), list) else [])
        result_ids = list(self._attempt(run).get("result_ids") or task_result.get("result_ids") or [])
        provider_task_id = str(attempt.get("provider_task_id") or task.get("upstream_task_id") or task.get("submit_id") or "")
        error = str(task_result.get("error") or attempt.get("error") or task.get("error") or "")
        # 提交时同时固定到运行记录。只有旧记录缺此字段才读取完整任务快照。
        trusted_context = snapshot.get("trusted_context")
        if self.module_id != "hypit" and not isinstance(trusted_context, Mapping):
            trusted_context = self._saved_trusted_context(run)
        response = {
            "run_id": run_id,
            "status": status,
            "slot": slot,
            "output_node_id": output_node_id,
            "recipe_fingerprint": fingerprint,
            "current_recipe_matches": current_matches,
            "output_kind": str(task_result.get("output_kind") or ""),
            "result_ids": result_ids,
            "provider_task_id": provider_task_id,
            "media": self._safe_snapshot(media),
            "steps": self._safe_snapshot(copy.deepcopy(task_result.get("steps") or [])),
            "error_category": str(task_result.get("error_category") or ""),
            "error": self._safe_error(error) if error else "",
            "test": bool(snapshot.get("hypit_output_test")),
        }
        if self.module_id != "hypit":
            response.update({
                "canvas_id": self.canvas_id,
                "module_id": self.module_id,
                "trusted_context": self._safe_snapshot(copy.deepcopy(dict(trusted_context))),
            })
        return response
