"""Project views of the shared material/result indexes. No project media store."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from threading import RLock

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from canvas_core.json_store import read_json
from studio_motion import configured_inputs, file_stamp, original_digest
from studio_modules import PROJECT_MODULE_IDS, RESERVED_SETTINGS_CANVAS_IDS, STUDIO_MODULES
from studio_projects import PROJECT_ID_PATTERN, StudioProjectError, _guard_local_write


class CanvasSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    node_number: int = Field(gt=0)
    version_number: int | None = Field(default=None, gt=0)
    item_number: int | None = Field(default=None, gt=0)
    all_items: bool = False


class CanvasReferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    canvas_id: str = Field(pattern=PROJECT_ID_PATTERN.pattern)
    selections: list[CanvasSelection] = Field(min_length=1, max_length=256)


class CanvasReferenceCommit(CanvasReferences):
    expected_canvas_revision: int = Field(gt=0)
    expected_revision: int = Field(gt=0)
    expected_selection_sha256: str = Field(pattern="^[a-f0-9]{64}$")


def _selected_media(node, selection):
    """只检查节点本次选中的输出。输入、提示词、任务记录中也可能出现其他素材 ID。"""
    number = selection.node_number
    version = selection.version_number
    if version is not None:
        versions = node.get("resultVersions") or []
        if not isinstance(versions, list) or version > len(versions) or not isinstance(versions[version - 1], dict):
            raise HTTPException(404, f"{number} 号没有结果 {version}")
        record = versions[version - 1]
    else:
        record = node
    images = record.get("images")
    if not isinstance(images, list) or not images or record.get("isRunPlaceholder"):
        raise HTTPException(409, f"{number} 号没有可用的已保存素材，请核对结果节点编号")
    index = selection.item_number
    if selection.all_items and index is not None:
        raise HTTPException(422, "指定单项和全部不能同时使用")
    if index and index > len(images):
        raise HTTPException(404, f"{number} 号只有 {len(images)} 项")
    if not selection.all_items and index is None and len(images) > 1:
        raise HTTPException(409, f"{number} 号有 {len(images)} 项，请指明第几项或全部")
    for position in (range(1, len(images) + 1) if selection.all_items else [index or 1]):
        item = images[position - 1]
        if isinstance(item, str):
            item = {"url": item}
        ids = set()
        if isinstance(item, dict):
            for key in ("material_id", "materialId", "asset_id", "assetId", "result_id", "resultId", "url"):
                value = item.get(key)
                if isinstance(value, str):
                    ids.update(media_ids(value, key))
        if len(ids) != 1:
            raise HTTPException(409, f"{number} 号第 {position} 项无法确定唯一的共享素材，请核对来源")
        yield position, ids.pop()


def media_ids(value, key=""):
    """Only interpret structured IDs and complete local media URLs, never prose."""
    if isinstance(value, dict):
        for field, child in value.items():
            yield from media_ids(child, field)
    elif isinstance(value, list):
        for child in value:
            yield from media_ids(child, key)
    elif isinstance(value, str):
        if key in {"asset_id", "result_id", "material_id", "assetId", "materialId", "resultId",
                   "result_ids", "embedded_media_ids"}:
            if re.fullmatch(r"(?:mat|res)_[a-zA-Z0-9_-]+", value):
                yield value
        elif value.startswith(("/api/results/", "/api/materials/")):
            match = re.fullmatch(r"/api/(?:results|materials)/((?:res|mat)_[\w-]+)(?:\?[^\s]*)?", value)
            if match:
                yield match[1]


class ProjectMedia:
    def __init__(self, storage, projects, motion, *, canvas_lock=None):
        self.storage = storage
        self.projects = projects
        self.motion = motion
        self.links = storage.indexes_dir / "project_media.json"
        self.cache = {}
        self.lock = RLock()
        self.canvas_lock = canvas_lock or RLock()

    def _cached(self, file, parse):
        if file.is_symlink():
            raise ValueError("素材引用索引不能使用符号链接")
        stat = file.stat()
        stamp = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
        with self.lock:
            prior = self.cache.get(file)
            if prior and prior[0] == stamp:
                return prior[1]
            data = parse(read_json(file))
            self.cache[file] = (stamp, data)
            return data

    @staticmethod
    def _project(data):
        module = data.get("module", "canvas")
        pid = data.get("id")
        if module not in PROJECT_MODULE_IDS or not pid or pid in RESERVED_SETTINGS_CANVAS_IDS:
            return None
        if module == "canvas" and data.get("kind") != "smart":
            return None
        refs = set(media_ids(data.get("nodes", []) if module == "canvas" else data.get(module, {})))
        if module == "live2d":
            avatar = data.get("live2d", {})
            refs.update(media_ids(avatar.get("source_id"), "asset_id"))
            refs.update(media_ids(avatar.get("pet", {}).get("model_id"), "asset_id"))
            refs.update(media_ids(avatar.get("pet", {}).get("poster_id"), "asset_id"))
            for sheet in avatar.get("references", {}).values():
                refs.update(media_ids(sheet.get("media_id"), "asset_id"))
            for layer in avatar.get("pet", {}).get("rig", {}).get("layers", []):
                refs.update(media_ids(layer.get("media_id"), "asset_id"))
            for layer in avatar.get("layers", []):
                refs.update(media_ids(layer.get("media_id"), "asset_id"))
        return (module, pid), data.get("name") or data.get("title") or pid, refs, bool(data.get("deleted_at"))

    def recoverable_directories(self):
        for entry in self.projects._load_recycle_index()["items"]:
            module = entry.get("module")
            if entry.get("restored_at") or module not in PROJECT_MODULE_IDS:
                continue
            directory = (self.projects.root / entry.get("backup_path", "")).resolve()
            if directory.parent != self.projects.backup_dir.resolve() / module or not (directory / "project.json").is_file():
                raise ValueError("可恢复项目的归档路径无效，请核对后再移除素材")
            yield module, directory

    def documents(self, archived=False):
        root = self.storage.data_dir
        paths = [*(root / "canvases").glob("*.json"), *(root / "studio_projects").glob("*.json")]
        if archived:
            paths.extend(directory / "project.json" for _, directory in self.recoverable_directories())
        for path in paths:
            try:
                doc = self._cached(path, self._project)
            except FileNotFoundError:
                continue
            if doc and (archived or not doc[3]):
                yield doc[:3]

    @staticmethod
    def _runs(data):
        results = []
        for run in data.get("items", []):
            snapshot = run.get("capability_snapshot") or {}
            ctx = snapshot.get("trusted_context") or {}
            key = (ctx.get("module_id"), ctx.get("project_id"))
            if not key[1]:
                key = ("canvas", run.get("canvas_id"))
            if key[0] in PROJECT_MODULE_IDS and key[1] and key[1] not in RESERVED_SETTINGS_CANVAS_IDS:
                for attempt in run.get("attempts", []):
                    results.extend((mid, key) for mid in attempt.get("result_ids", []))
        return results

    def _pins(self):
        return self.storage._load_index(self.links)

    def project(self, module, pid):
        try:
            return self.projects.get(pid, module)
        except StudioProjectError as exc:
            raise HTTPException(exc.status_code, exc.detail) from exc

    def record(self, mid):
        if mid.startswith("res_"):
            return self.storage.get_result(mid)
        if mid.startswith("mat_"):
            return self.storage.get_material(mid)
        return None

    def pin(self, module, pid, mid, add):
        with self.projects.lock, self.canvas_lock, self.storage._lock:
            self.project(module, pid)
            record = self.record(mid)
            if not record or (add and not self.storage._asset_path(record["path"]).is_file()):
                raise HTTPException(404, "共享素材不存在")
            digest = record["sha256"]
            data = self._pins()
            same = [row for row in data["items"] if (row["module"], row["project_id"], row["sha256"]) == (module, pid, digest)]
            if add and not same:
                data["items"].append(dict(module=module, project_id=pid, media_id=mid, sha256=digest))
            elif not add and same:
                data["items"] = [row for row in data["items"] if row not in same]
                # 素材关联独立于作品正文。移除后阻止旧的关联请求重放，把用户删掉的素材加回来。
                removals = data.setdefault("removals", {})
                key = f"{module}/{pid}"
                removals[key] = removals.get(key, 0) + 1
            else:
                return {"linked":add}
            self.storage._save_index(self.links, data)
            return {"linked":add}

    def canvas_references(self, module, pid, request):
        """按编号预检或一次性关联。本操作只增补项目引用，不修改两端作品。"""
        write = isinstance(request, CanvasReferenceCommit)
        with self.projects.lock, self.canvas_lock, self.storage._lock:
            target = self.project(module, pid)
            try:
                canvas = self.projects._canvas_item(request.canvas_id)
            except StudioProjectError as exc:
                raise HTTPException(exc.status_code, exc.detail) from exc
            if not canvas or canvas.get("deleted_at") or canvas.get("id") != request.canvas_id:
                raise HTTPException(404, "找不到指定来源画布")
            revision = canvas.get("revision")
            if not isinstance(revision, int) or revision < 1 or (target["id"], target["module"]) != (pid, module):
                raise HTTPException(409, "无法核实作品身份或修订号")
            if write and (request.expected_canvas_revision != revision or request.expected_revision != target["revision"]):
                raise HTTPException(409, "来源画布或目标项目已更新，请核对原选择后重新预检")
            nodes = {}
            for node in canvas.get("nodes") or []:
                if isinstance(node, dict) and type(node.get("displayNumber")) is int:
                    nodes.setdefault(node["displayNumber"], []).append(node)
            items = []
            for selection in request.selections:
                matches = nodes.get(selection.node_number, [])
                if not matches:
                    raise HTTPException(404, f"来源画布没有 {selection.node_number} 号节点")
                if len(matches) != 1 or not matches[0].get("id"):
                    raise HTTPException(409, f"无法唯一确定 {selection.node_number} 号节点")
                node = matches[0]
                for position, mid in _selected_media(node, selection):
                    record = self.record(mid)
                    path = self.storage._asset_path(record["path"]).resolve() if record and record.get("path") else None
                    if not path or not path.is_relative_to(self.storage.assets_dir.resolve()) or not path.is_file():
                        raise HTTPException(404, f"{selection.node_number} 号第 {position} 项共享文件不存在")
                    ref = {"result_id": mid} if mid.startswith("res_") else {"asset_id": mid}
                    items.append(dict(node_number=selection.node_number, node_id=node["id"], reference=ref,
                                      version_number=selection.version_number, item_number=position,
                                      media_id=mid, sha256=record["sha256"], kind=record["kind"]))
            data = self._pins()
            existing = {row["sha256"] for row in data["items"] if (row["module"], row["project_id"]) == (module, pid)}
            summary = dict(canvas_id=request.canvas_id, canvas_revision=revision,
                           module=module, project_id=pid, revision=target["revision"], items=items)
            baseline = dict(canvas_id=request.canvas_id,
                            selections=[s.model_dump(exclude_defaults=True) for s in request.selections],
                            expected_canvas_revision=revision, expected_revision=target["revision"])
            removal = data.get("removals", {}).get(f"{module}/{pid}", 0)
            signature = hashlib.sha256(json.dumps([summary, baseline, removal], sort_keys=True).encode()).hexdigest()
            if not write:
                return {**summary, "commit": {**baseline, "expected_selection_sha256": signature}}
            if request.expected_selection_sha256 != signature:
                raise HTTPException(409, "所选素材或原有关联发生变化，请重新核对")
            added = 0
            for item in items:
                digest = item["sha256"]
                if digest not in existing:
                    data["items"].append(dict(module=module, project_id=pid, media_id=item["media_id"], sha256=digest))
                    existing.add(digest)
                    added += 1
            if added:
                self.storage._save_index(self.links, data)
            return {**summary, "linked": True, "added": added}

    def catalog(self):
        projects = {}
        media = {}
        by_id = {}
        roles = {}

        def mark(content, key, role):
            if content in media and key in projects:
                roles.setdefault(content, {}).setdefault(key, set()).add(role)

        docs = list(self.documents())
        for key, name, _ in docs:
            projects[key] = dict(module=key[0], project_id=key[1], name=name)
        rows = self.storage.list_materials() + self.storage.list_results()
        for row in sorted(rows, key=lambda r: (int(r.get("created_at") or 0), r["id"])):
            mid = row["id"]
            digest = row.get("sha256") or mid
            by_id[mid] = digest
            item = media.setdefault(digest, dict(sha256=digest, id=mid, name=row["display_name"], kind=row["kind"],
                                    url=row["url"], ids=[], names=[], projects=[], created_at=int(row.get("created_at") or 0)))
            item["ids"].append(mid)
            if row["display_name"] not in item["names"]:
                item["names"].append(row["display_name"])
            # A native input can outlive its originating project link when another project uses it.
            # Native project membership follows the actual workbench file below.
            if row.get("source_module") != "motion" or mid.startswith("res_"):
                mark(digest, (row.get("source_module"), row.get("source_project_id")), "source")
            canvas = row.get("source_canvas") or {}
            if canvas.get("id") not in RESERVED_SETTINGS_CANVAS_IDS:
                mark(digest, ("canvas", canvas.get("id")), "recorded")
            for origin in row.get("project_origins", []):
                mark(digest, (origin.get("source_module"), origin.get("source_project_id")), "generated")
            for pid in row.get("motion_exports", []):
                mark(digest, ("motion", pid), "export")
        for key, name, ids in docs:
            for mid in ids:
                mark(by_id.get(mid), key, "used")
            if key[0] == "motion":
                for digest in self.native_inputs(self.projects.motion_dir / key[1]):
                    mark(digest, key, "used")
        runs = self.storage.run_index_path
        if runs.is_file():
            for mid, key in self._cached(runs, self._runs):
                mark(by_id.get(mid), key, "generated")
        for row in self._pins()["items"]:
            mark(row["sha256"], (row["module"],row["project_id"]), "linked")
        for digest, uses in roles.items():
            media[digest]["projects"] = [{**projects[key], "roles":sorted(kinds)} for key,kinds in uses.items()]
        errors = self.motion.sync_errors()
        return {"sync_errors":errors, "modules":[{"id":key, **mod.label} for key,mod in STUDIO_MODULES.items() if mod.project_module],
                "projects":list(projects.values()), "items":sorted(media.values(), key=lambda row:-row["created_at"])}

    @staticmethod
    def native_inputs(directory):
        for work in [directory, *directory.glob(".showreel-progress/revisions/*/project")]:
            for file in configured_inputs(work):
                yield original_digest(file, file_stamp(file))
            for file in work.glob(".showreel-progress/user-inputs/*"):
                if file.is_file() and file.resolve() == file and re.fullmatch(r"[a-f0-9]{64}-.+", file.name):
                    yield file.name[:64]

    def check_delete(self, ids):
        ids = {mid for mid in ids if isinstance(mid, str) and mid}
        if not ids:
            return
        pins = self._pins()["items"]
        names = set()
        hashes = {row["sha256"] for mid in ids if (row := self.record(mid))}
        for key, name, refs in self.documents(archived=True):
            if refs & ids or any((pin["module"],pin["project_id"]) == key and pin["sha256"] in hashes for pin in pins):
                names.add(name)
            elif key[0] == "motion" and hashes.intersection(self.native_inputs(self.projects.motion_dir / key[1])):
                names.add(name)
        for module, directory in self.recoverable_directories():
            if module == "motion" and hashes.intersection(self.native_inputs(directory / "workflow")):
                names.add(directory.name + "（已归档动画）")
        if names:
            raise HTTPException(409, "这些项目仍在使用所选素材：" + "、".join(sorted(names)) + "。请先移除相应引用。")


def reveal(path, *, select=False):
    if sys.platform == "darwin":
        args = ["open", "-R", str(path)] if select else ["open", str(path)]
    elif os.name == "nt":
        args = ["explorer.exe", "/select," + str(path)] if select else ["explorer.exe", str(path)]
    else:
        args = ["xdg-open", str(path.parent if select else path)]
    try:
        subprocess.Popen(args)
    except OSError as exc:
        raise HTTPException(503, "无法打开本机文件管理器") from exc
    return {"ok":True}


def create_project_media_router(service):
    router = APIRouter(prefix="/api/studio/project-media")
    local = [Depends(_guard_local_write)]

    @router.get("")
    def catalog(module: str = "", project_id: str = ""):
        if module or project_id:
            service.project(module, project_id)
        data = service.catalog()
        if module or project_id:
            data["items"] = [row for row in data["items"] if any((p["module"], p["project_id"]) == (module, project_id) for p in row["projects"])]
        return data

    @router.put("/{module}/{pid}/references/{mid}", dependencies=local)
    def attach(module: str, pid: str, mid: str):
        return service.pin(module,pid,mid,True)

    @router.post("/{module}/{pid}/canvas-references/resolve", dependencies=local)
    def resolve_canvas_references(module: str, pid: str, payload: CanvasReferences):
        return service.canvas_references(module, pid, payload)

    @router.put("/{module}/{pid}/canvas-references", dependencies=local)
    def attach_canvas_references(module: str, pid: str, payload: CanvasReferenceCommit):
        return service.canvas_references(module, pid, payload)

    @router.delete("/{module}/{pid}/references/{mid}", dependencies=local)
    def detach(module: str, pid: str, mid: str):
        return service.pin(module,pid,mid,False)

    @router.post("/files/{mid}/reveal", dependencies=local)
    def reveal_file(mid: str):
        item = service.record(mid)
        file = service.storage._asset_path(item["path"]).resolve() if item else None
        if not file or not file.is_relative_to(service.storage.assets_dir.resolve()) or not file.is_file():
            raise HTTPException(404, "共享素材文件不存在")
        return reveal(file, select=True)

    @router.post("/{module}/{pid}/open-folder", dependencies=local)
    def project_folder(module: str, pid: str):
        service.project(module,pid)
        if module not in {"motion", "hypit"}:
            raise HTTPException(404, "此模块通过项目素材查看共享文件")
        path = service.storage.workflows_dir / module / pid
        if path.resolve() != path or not path.is_dir():
            raise HTTPException(404, "原生工程目录不存在")
        return reveal(path)

    return router
