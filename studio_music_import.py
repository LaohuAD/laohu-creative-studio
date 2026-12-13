"""Bridge saved music MV snapshots into ordinary canvases."""
from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException

from canvas_core.headless_canvas import HeadlessCanvas, HeadlessCanvasError
from canvas_core.json_store import DataFileError
from studio_modules import RESERVED_SETTINGS_CANVAS_IDS
from studio_projects import StudioProjectError


_ID = re.compile(r"[A-Za-z0-9_-]{1,160}")
_REQUIRED = {"music_project_id", "source_revision", "expected_canvas_revision", "scope"}
_OPTIONAL = {"plan_id", "mode"}


class StudioMusicImport:
    """Read the saved source outside the canvas lock and commit one snapshot."""

    def __init__(self, music_store, canvas: HeadlessCanvas):
        self.music_store = music_store
        self.canvas = canvas

    async def execute(self, canvas_id: str, args: Mapping[str, Any], request_id: str) -> dict[str, Any]:
        if not isinstance(args, Mapping):
            raise HeadlessCanvasError("import_music_mv.args 必须是对象")
        if canvas_id in RESERVED_SETTINGS_CANVAS_IDS:
            raise HeadlessCanvasError("音乐 MV 只能导入普通画布，不能导入模块设置图")
        if not isinstance(request_id, str) or not _ID.fullmatch(request_id):
            raise HeadlessCanvasError("request_id 只能包含英文字母、数字、下划线和连字符")

        prior = await asyncio.to_thread(self.canvas.music_import_receipt, canvas_id, request_id, args)
        if prior is not None:
            return prior

        unknown = set(args) - _REQUIRED - _OPTIONAL
        missing = _REQUIRED - set(args)
        if unknown or missing:
            details = []
            if unknown:
                details.append("未知字段：" + ", ".join(sorted(unknown)))
            if missing:
                details.append("缺少字段：" + ", ".join(sorted(missing)))
            raise HeadlessCanvasError("；".join(details))
        project_id = args["music_project_id"]
        if not isinstance(project_id, str) or not _ID.fullmatch(project_id):
            raise HeadlessCanvasError("music_project_id 不合法")
        plan_id = args.get("plan_id")
        if plan_id is not None and (not isinstance(plan_id, str) or not _ID.fullmatch(plan_id)):
            raise HeadlessCanvasError("plan_id 不合法")
        for field in ("source_revision", "expected_canvas_revision"):
            if type(args[field]) is not int or args[field] < 1:
                raise HeadlessCanvasError(f"{field} 必须是正整数")
        if args.get("mode", "append") not in ("append", "new_snapshot"):
            raise HeadlessCanvasError("mode 必须是 append 或 new_snapshot")
        scope = args["scope"]
        if not isinstance(scope, Mapping):
            raise HeadlessCanvasError("scope 必须是对象")
        scope_type = scope.get("type")
        if scope_type == "parts":
            ids = scope.get("ids")
            if (set(scope) != {"type", "ids"} or not isinstance(ids, list)
                    or any(not isinstance(item, str) or not _ID.fullmatch(item) for item in ids)):
                raise HeadlessCanvasError("scope.ids 必须是有效分段 ID 的数组")
        elif scope_type != "plan" or set(scope) != {"type"}:
            raise HeadlessCanvasError("scope.type 必须是 plan 或 parts")

        try:
            snapshot = await asyncio.to_thread(self.music_store.build_mv_import_snapshot, project_id, args)
        except (StudioProjectError, HTTPException) as exc:
            raise HeadlessCanvasError(exc.detail, status_code=exc.status_code) from exc
        except DataFileError as exc:
            raise HeadlessCanvasError(str(exc), status_code=500) from exc
        return await self.canvas.import_music_mv_snapshot(
            canvas_id, args, request_id, snapshot, expected_canvas_revision=args["expected_canvas_revision"],
        )
