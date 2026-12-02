"""Project-scoped access to the installed laohu-motion workbench."""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
from threading import Event, RLock, Thread

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from project_storage import StorageError, safe_name, sha256_file
from studio_projects import StudioProjectConflict, StudioProjectError, _guard_local_write


def motion_entry():
    override = os.environ.get("LAOHU_MOTION_SKILL_DIR")
    roots = [Path(override).expanduser()] if override else [
        Path.home() / folder / "skills" / "laohu-motion"
        for folder in (".agents", ".codex", ".claude")
    ]
    for root in roots:
        entry = root / "scripts" / "laohu-showreel.mjs"
        if entry.is_file():
            return entry.resolve()
    return None


class Editor:
    def __init__(self, process, full):
        self.process = process
        self.full = full
        self.url = None
        self.error = ""
        self.ready = Event()
        Thread(target=self._read, daemon=True).start()

    def _read(self):
        with self.process.stdout as output:
            for line in output:
                match = re.fullmatch(r"Garden Studio (http://127\.0\.0\.1:\d+/progress)", line.strip())
                if match:
                    self.url = match[1]
                    self.ready.set()
                elif line.strip():
                    self.error = line.strip()[:400]
        self.ready.set()

    def close(self):
        if self.process.poll() is not None:
            return
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(self.process.pid), "/T", "/F"], capture_output=True)
        else:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.process.wait()


class MotionWorkbenches:
    def __init__(self, projects, storage=None):
        self.projects = projects
        self.storage = storage
        self.editors = {}
        self.lock = RLock()
        self._media_locks = {}
        self._scanned = {}
        self._sync_errors = {}
        self._halt = Event()
        self._worker = None

    def start_sync(self):
        if not self._worker or not self._worker.is_alive():
            self._halt.clear()
            self._worker = Thread(target=self._watch, name="motion-library", daemon=True)
            self._worker.start()

    def _watch(self):
        while not self._halt.is_set():
            try:
                directories = self.projects.motion_dir.glob("*")
                for directory in directories:
                    if re.fullmatch(r"[a-f0-9]{32}", directory.name):
                        try:
                            self.sync_media(directory.name)
                        except (OSError, RuntimeError, HTTPException) as exc:
                            logging.getLogger(__name__).warning("动画工程 %s 未同步: %s", directory.name, exc)
            except (OSError, RuntimeError, HTTPException) as exc:
                logging.getLogger(__name__).warning("动画素材同步失败: %s", exc)
            self._halt.wait(5)

    @contextmanager
    def media_directory(self, project_id):
        # Archive takes projects.lock before the same project lock. Release the
        # directory registry before hashing so other projects can keep saving.
        with self.projects.lock:
            directory = self.directory(project_id)
            guard = self._media_locks.setdefault(project_id, RLock())
            guard.acquire()
        try:
            yield directory
        finally:
            guard.release()

    def sync_media(self, project_id):
        with self.media_directory(project_id) as directory:
            errors = []
            files = {}
            for source, name, role, digest in motion_files(directory):
                try:
                    stat = source.stat()
                    signature = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
                    previous = self._scanned.get(source)
                    if previous and previous[0] == signature:
                        files[source] = previous
                        continue
                    immutable_input = role == "input" and source.parent.name == "user-inputs" and bool(digest)
                    # Legacy inputs have editable filenames. Snapshot those bytes so an in-place
                    # edit cannot change another project’s content-addressed material.
                    with tempfile.TemporaryDirectory(dir=directory) as staging:
                        pinned = Path(staging) / source.name
                        if role == "input" and not immutable_input:
                            shutil.copyfile(source, pinned)
                        else:
                            self.storage.link_media(source, pinned)
                        item = self.storage.register_motion_file(pinned, name, project_id=project_id,
                                                               role=role, expected_hash=digest)
                        canonical = self.storage._asset_path(item["path"])
                        # A new final.mp4 may be published at any instant by the
                        # native renderer. Only coalesce immutable hash-named inputs.
                        if immutable_input and not pinned.samefile(canonical) and source.samefile(pinned):
                            alias = Path(staging) / "shared"
                            self.storage.link_media(canonical, alias)
                            os.replace(alias, source)
                            stat = source.stat()
                            signature = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
                    files[source] = (signature, item["id"], role)
                except (OSError, StorageError) as exc:
                    errors.append(f"{name}：{exc}")
            for source in list(self._scanned):
                if source.is_relative_to(directory) and source not in files:
                    del self._scanned[source]
            self._scanned.update(files)
            if errors and errors != self._sync_errors.get(project_id):
                logging.getLogger(__name__).warning("动画工程 %s 有素材待同步：%s", project_id, "、".join(errors))
            self._sync_errors[project_id] = errors
            return {"items": [{"id": value[1], "role":value[2]} for value in files.values()], "errors":errors}


    def directory(self, project_id):
        try:
            self.projects.get(project_id, "motion")
        except StudioProjectError as exc:
            raise HTTPException(exc.status_code, exc.detail) from exc
        directory = self.projects.motion_dir / project_id
        if not directory.is_dir() or directory.resolve() != self.projects.root.resolve() / "workflows" / "motion" / project_id:
            raise HTTPException(409, "动画工作目录缺失或已移动，请检查项目归档。")
        return directory

    def sync_errors(self):
        return {pid: problems for pid, problems in self._sync_errors.copy().items() if problems}

    def archive(self, project_id):
        self.stop(project_id)
        report = self.sync_media(project_id)
        if report["errors"]:
            raise StudioProjectConflict("动画工程仍有素材未入库：" + "、".join(report["errors"]))

    def stop(self, project_id):
        with self.lock:
            editor = self.editors.pop(project_id, None)
            if editor:
                editor.close()

    def close(self):
        self._halt.set()
        if self._worker:
            self._worker.join()
        with self.lock:
            for project_id in list(self.editors):
                self.stop(project_id)

    def open(self, project_id, api_port=None):
        with self.projects.lock, self.lock:
            directory = self.directory(project_id)
            full = any((directory / name).is_file() for name in ("studio/prepare.mjs", "studio/openmotion/project/index.html"))
            editor = self.editors.get(project_id)
            if editor and editor.full != full:
                self.stop(project_id)
                editor = None
            if not editor or editor.process.poll() is not None:
                entry = motion_entry()
                node = shutil.which("node")
                if not entry or not node:
                    raise HTTPException(503, "打开工作台需要本机 Node.js 和动画技能 laohu-motion。可从项目列表的“准备创作技能”查看安装说明。")
                try:
                    proc = subprocess.Popen([node, str(entry), "editor", str(directory)],
                        cwd=self.projects.motion_dir, env={**os.environ, "LAOHU_MOTION_PROJECT_API":
                            f"http://127.0.0.1:{api_port}/api/studio/motion/projects/{project_id}" if api_port else ""},
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True, encoding="utf-8", errors="replace", start_new_session=os.name != "nt")
                except OSError as exc:
                    raise HTTPException(503, "动画工作台未能启动，请检查 Node.js 和工程目录。") from exc
                editor = self.editors[project_id] = Editor(proc, full)
        editor.ready.wait(0.5)
        return self.status(project_id)

    def status(self, project_id):
        with self.projects.lock, self.lock:
            self.directory(project_id)
            editor = self.editors.get(project_id)
            if not editor:
                return {"state": "closed"}
            if editor.process.poll() is not None or editor.ready.is_set() and not editor.url:
                raise HTTPException(503, editor.error or "动画工作台已退出，请重新打开。")
            return {"state": "ready" if editor.url else "starting", "url": editor.url}


class MotionInput(BaseModel):
    asset_id: str | None = Field(default=None, min_length=1, max_length=160)
    result_id: str | None = Field(default=None, min_length=1, max_length=160)


INPUTS = Path(".showreel-progress/user-inputs")
NATIVE_TYPES = set(".png .jpg .jpeg .gif .webp .avif .mp4 .mov .webm .m4v .mp3 .wav .flac .ogg .m4a .aac .txt .srt .md .vtt".split())


def motion_files(directory):
    roots = [directory, *directory.glob(".showreel-progress/revisions/*/project")]
    for work in roots:
        if work.resolve() != work:
            continue
        for file in (work / INPUTS).glob("*"):
            if file.resolve() != file or not file.is_file():
                continue
            match = re.fullmatch(r"([a-f0-9]{64})-(.+)", file.name)
            if match and file.suffix.lower() in NATIVE_TYPES:
                yield file, match[2], "input", match[1]
        for file in configured_inputs(work):
            yield file, file.name, "input", ""
        final = work / "out/final.mp4"
        if final.resolve() == final and final.is_file() and final.stat().st_size:
            yield final, final.name, "export", ""
        for receipt in work.glob(".showreel-editor/exports/*/receipt.json"):
            if receipt.resolve() != receipt or receipt.stat().st_size > 100_000:
                continue
            try:
                data = json.loads(receipt.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            relative = f"out/editor-{receipt.parent.name}.mp4"
            file = work / relative
            if isinstance(data, dict) and data.get("output") == relative and file.resolve() == file and file.is_file():
                yield file, file.name, "export", ""


WORKBENCH_CONFIG = Path(".showreel-progress/workbench.json")


def input_config(directory):
    file = directory / WORKBENCH_CONFIG
    if not file.exists():
        return {}
    if file.resolve() != file:
        raise HTTPException(409, "素材目录已变化")
    return json.loads(file.read_text(encoding="utf-8"))


def configured_inputs(directory):
    for row in input_config(directory).get("userInputs", []):
        rel = row.get("file") if isinstance(row, dict) else None
        if not isinstance(rel, str) or Path(rel).is_absolute() or Path(rel).parent == INPUTS:
            continue
        file = directory / rel
        if (file.resolve() == file and file.is_relative_to(directory) and
                file.suffix.lower() in NATIVE_TYPES and file.is_file()):
            yield file


@lru_cache(maxsize=4096)
def original_digest(file, stamp):
    return sha256_file(file)


def file_stamp(file):
    stat = file.lstat()
    return f"{stat.st_ino}-{stat.st_size}-{stat.st_mtime_ns}"


class RemoveInput(BaseModel):
    file: str = Field(min_length=1, max_length=1024)
    stamp: str = Field(pattern=r"^[0-9]+-[0-9]+-[0-9]+$")


class RestartProduction(BaseModel):
    keep: list[str] = Field(default_factory=list)
    expected_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


def restart_inventory(directory, keep):
    config = input_config(directory)
    originals = [row for row in config.get("userInputs", []) if isinstance(row, dict) and row.get("file")]
    if (directory / WORKBENCH_CONFIG.parent).is_symlink():
        raise HTTPException(409, "制作记录目录不能是符号链接")
    paths = sorted(directory.rglob("*"))
    names = {file.relative_to(directory).as_posix(): file for file in paths}
    if any(name not in names or names[name].is_symlink() for name in keep):
        raise HTTPException(409, "指定的保留项不存在或是符号链接，请重新核对")
    # Preserve files in the raw-input directory and make unlisted legacy inputs visible after a reset.
    listed = {row["file"] for row in originals}
    originals.extend({"file":name, "name":file.name} for name, file in names.items()
                     if name.startswith("input/") and name not in listed and file.resolve() == file
                     and file.is_file() and file.suffix.lower() in NATIVE_TYPES)
    preserved = {name for name in ("input", INPUTS.as_posix()) if name in names}
    preserved.update(row["file"] for row in originals if row["file"] in names)
    preserved.update(keep)
    def retains(name):
        return any(parent.as_posix() in preserved for parent in (Path(name), *Path(name).parents))
    # Move entire discarded subtrees. Only descend where retained inputs share a parent.
    protected = {parent.as_posix() for name in preserved for parent in Path(name).parents}
    protected.update(preserved)
    discarded = []
    excluded_dirs = set()
    for name, file in names.items():
        if retains(name) or name in protected or any(parent in excluded_dirs for parent in file.parents):
            continue
        discarded.append(name)
        excluded_dirs.add(file)
    revision = hashlib.sha256(json.dumps([str(directory), sorted(keep),
        [(name, file_stamp(file)) for name, file in names.items()]], ensure_ascii=False).encode()).hexdigest()
    return dict(revision=revision, keep=sorted(preserved), remove=discarded), originals


def restart_production(manager, project_id, request):
    with manager.projects.lock, manager.media_directory(project_id) as directory:
        plan, originals = restart_inventory(directory, request.keep)
        if request.expected_revision is None:
            return plan
        if plan["revision"] != request.expected_revision:
            raise HTTPException(409, "工程文件或保留范围已变化，请重新读取清理清单")
        for record in directory.glob(".showreel-progress/tasks/*.json"):
            if record.with_suffix(".end").exists():
                continue
            pid = json.loads(record.read_text(encoding="utf-8")).get("ownerPid")
            if isinstance(pid, int) and pid > 0:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    continue
                raise HTTPException(409, "仍有制作任务在运行，请结束该任务后重新核对")
        manager.stop(project_id)
        if restart_inventory(directory, request.keep)[0]["revision"] != plan["revision"]:
            raise HTTPException(409, "工程已更新，请重新核对保留范围")
        clean = {"title":manager.projects.get(project_id, "motion")["name"], "userInputs":[
            {key:row[key] for key in ("file","name") if key in row}
            for row in originals if (directory / row["file"]).is_file() and
                (directory / row["file"]).resolve().is_relative_to(directory)]}
        retained_config = any(WORKBENCH_CONFIG.is_relative_to(Path(name)) for name in plan["keep"])
        # Keep the original tree on this volume until all moves and the replacement config succeed.
        staging = Path(tempfile.mkdtemp(prefix=".motion-restart-", dir=directory.parent))
        moved = []
        try:
            for number, name in enumerate(plan["remove"]):
                source = directory / name
                target = staging / str(number)
                source.rename(target)
                moved.append((source, target))
            if not retained_config:
                target = directory / WORKBENCH_CONFIG
                target.parent.mkdir(parents=True,exist_ok=True)
                fresh = staging / "new-config"
                fresh.write_text(json.dumps(clean,ensure_ascii=False),encoding="utf-8")
                fresh.replace(target)
        except BaseException:
            for source, target in reversed(moved):
                if source.is_dir() and not any(source.iterdir()):
                    source.rmdir()
                target.rename(source)
            if not any(staging.iterdir()):
                staging.rmdir()
            raise
        shutil.rmtree(staging)
        return {**plan, "applied":True}


class BriefWrite(BaseModel):
    expected_sha256: str = Field(pattern=r"^([a-f0-9]{64})?$")
    content: str = Field(max_length=2_000_000)


def brief_info(directory, *, content=False):
    file = directory / "brief.md"
    if file.is_symlink():
        raise HTTPException(409, "brief.md 使用了符号链接，请核对工程目录。")
    if not file.exists():
        data = None
    elif not file.is_file() or file.stat().st_size > 8_000_000:
        raise HTTPException(413, "制作简报不是可读取的文本文件或超过大小限制。")
    else:
        data = file.read_bytes()
    result = {"exists": data is not None, "sha256": hashlib.sha256(data).hexdigest() if data is not None else ""}
    if content:
        try:
            result["content"] = (data or b"").decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(422, "动画简报须使用 UTF-8 编码。") from exc
    return result


def create_motion_router(workbenches):
    router = APIRouter(prefix="/api/studio/motion/projects/{project_id}", dependencies=[Depends(_guard_local_write)])

    @router.get("/workspace")
    def workspace(project_id: str):
        with workbenches.projects.lock:
            directory = workbenches.directory(project_id)
            entry = motion_entry()
            return {"project_id": project_id, "module": "motion", "work_root": str(directory.parent),
                    "project_directory": str(directory), "skill_entry": str(entry) if entry else None,
                    "skill_guide": str(entry.parents[1] / "SKILL.md") if entry else None,
                    "brief": brief_info(directory), "settings_canvas_id": "motion-settings"}

    @router.get("/brief")
    def brief(project_id: str):
        with workbenches.projects.lock:
            return brief_info(workbenches.directory(project_id), content=True)

    @router.put("/brief")
    def save_brief(project_id: str, payload: BriefWrite):
        with workbenches.projects.lock:
            directory = workbenches.directory(project_id)
            previous = brief_info(directory)
            if previous["sha256"] != payload.expected_sha256:
                raise HTTPException(409, "制作简报已更新，请重读后合并。")
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
                name = Path(tmp.name)
                try:
                    tmp.write(payload.content.encode("utf-8"))
                    tmp.close()
                    os.replace(name, directory / "brief.md")
                finally:
                    name.unlink(missing_ok=True)
            return brief_info(directory)

    @router.post("/inputs")
    def add_input(project_id: str, payload: MotionInput):
        if bool(payload.result_id) == bool(payload.asset_id):
            raise HTTPException(422, "请选择一项共享结果或素材")
        storage = workbenches.storage
        if payload.result_id:
            item = storage.get_result(payload.result_id)
            file = storage.result_path(payload.result_id) if item else None
        else:
            item = storage.get_material(payload.asset_id)
            file = storage.material_path(payload.asset_id) if item else None
        if not file or not file.is_file():
            raise HTTPException(404, "共享素材或结果不存在")
        name = safe_name(item.get("display_name") or file.name)
        if not Path(name).suffix:
            name += file.suffix
        if Path(name).suffix.lower() not in NATIVE_TYPES or any(ch in name for ch in "?#"):
            raise HTTPException(422, "动画工作台不支持此文件类型或文件名")
        with workbenches.media_directory(project_id) as directory:
            target = directory / INPUTS / f"{item['sha256']}-{name}"
            if target.resolve() != target or not file.resolve().is_relative_to(storage.assets_dir.resolve()):
                raise HTTPException(409, "素材目录无效")
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                storage.link_media(file, target)
            except StorageError as exc:
                raise HTTPException(409, str(exc)) from exc
            return {"project_id": project_id, "asset_id":payload.asset_id, "result_id":payload.result_id,
                    "file":target.relative_to(directory).as_posix()}

    @router.delete("/inputs")
    def delete_input(project_id: str, payload: RemoveInput):
        with workbenches.projects.lock, workbenches.media_directory(project_id) as directory:
            rel = Path(payload.file)
            target = directory / rel
            uploaded = rel.parent == INPUTS and re.fullmatch(r"[a-f0-9]{64}-.+", rel.name)
            config = input_config(directory)
            listed = any(row.get("file") == payload.file for row in config.get("userInputs", []))
            if not ((uploaded or listed) and not rel.is_absolute() and target.resolve() == target
                    and target.is_relative_to(directory) and target.suffix.lower() in NATIVE_TYPES
                    and target.is_file() and file_stamp(target) == payload.stamp):
                raise HTTPException(409, "素材已变化，请重新查看后删除")
            digest = sha256_file(target)
            storage = workbenches.storage
            with storage._lock, tempfile.TemporaryDirectory(dir=directory) as staging:
                # Detach this one input before the shared reference check. Restore it on failure.
                staged = Path(staging) / "input"
                if file_stamp(target) != payload.stamp:
                    raise HTTPException(409, "素材已变化，请重新查看后删除")
                target.rename(staged)
                retained = False
                config_path = directory / WORKBENCH_CONFIG
                saved_config = None
                try:
                    if listed:
                        original = config_path.read_bytes()
                        if json.loads(original) != config:
                            raise HTTPException(409, "素材配置已更新，请重新核对")
                        updated = {**config, "userInputs":[row for row in config["userInputs"] if row.get("file") != payload.file]}
                        written = Path(staging) / "config"
                        written.write_text(json.dumps(updated, ensure_ascii=False), encoding="utf-8")
                        written.replace(config_path)
                        saved_config = original
                    item = storage.get_material("mat_" + digest[:24])
                    if item and item["sha256"] == digest:
                        retained = True
                        if (item.get("source_module") == "motion" and item.get("scopes") == ["temporary"]
                                and not storage.material_reference_count(item["id"])):
                            try:
                                result = storage.remove_material_scope(item["id"], "temporary")
                                retained = not result["deleted_file"]
                            except HTTPException as exc:
                                if exc.status_code != 409:
                                    raise
                    elif uploaded:
                        retained = any(row.get("sha256") == digest for row in storage.list_results())
                except BaseException:
                    staged.rename(target)
                    if saved_config is not None:
                        rollback = Path(staging) / "config"
                        rollback.write_bytes(saved_config)
                        rollback.replace(config_path)
                    raise
            workbenches._scanned.pop(target, None)
            return {"removed":True, "shared_retained":retained}

    @router.post("/restart")
    def restart(project_id: str, payload: RestartProduction):
        return restart_production(workbenches, project_id, payload)

    @router.post("/media/sync")
    def sync_media(project_id: str):
        return workbenches.sync_media(project_id)

    @router.post("/editor")
    def open_editor(project_id: str, request: Request):
        return workbenches.open(project_id, (request.scope.get("server") or (None, None))[1])

    router.add_api_route("/editor", workbenches.status, methods=["GET"])
    return router
