"""Local reference catalogs, personal picks and production preferences for Motion."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from functools import cache
import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path, PureWindowsPath
from threading import RLock
from typing import Literal, get_args
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from canvas_core.json_store import read_json, write_json
from project_storage import safe_name
from studio_motion import motion_entry
from studio_projects import StudioProjectError, _guard_local_write


PREFIX = "/api/studio/motion/library"
PICKS_SCHEMA = "laohu.motion.personal-picks/1"
STATE_SCHEMA = "laohu.motion.library-user-state/1"
MAX_BASKET = 8
MAX_UPLOAD_BYTES = 300 * 1024 * 1024
START_MARKER = "<!-- studio-motion-preferences:start -->"
END_MARKER = "<!-- studio-motion-preferences:end -->"
DEMUXERS = {".mp4": "mov", ".mov": "mov", ".m4v": "mov", ".webm": "matroska"}
UPLOAD_EXTENSIONS = set(DEMUXERS) | {".gif", ".png", ".jpg", ".jpeg", ".webp"}
MEDIA_TYPES = {
    ".mjs": "text/javascript; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
    ".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".png": "image/png", ".gif": "image/gif",
    ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf", ".otf": "font/otf",
    ".json": "application/json; charset=utf-8",
}
LIBRARY_SCOPES = frozenset({"openmotion", "styles", "motion-vocabulary", "personal-picks"})
ReferenceSource = Literal["personal-picks", "openmotion", "motion-prompt", "styles", "atlas", "overlay", "typography"]
ItemSource = Literal[ReferenceSource, "favorites"]
CATEGORY_SOURCES = ("openmotion", "motion-prompt", "styles", "atlas", "typography")
CATALOG_GROUPS = {
    "openmotion": "openmotion", "motion-prompt": "styles", "styles": "styles",
    "atlas": "styles", "overlay": "styles", "typography": "typography",
}
CATALOG_ROWS = {"motion-prompt": "motionPromptItems", "atlas": "atlasResources",
                "overlay": "expressionCapabilities"}
PREVIEW_FOLDERS = {"styles": "previews", "overlay": "overlay-previews", "atlas": "atlas-previews"}
POSTER_EXTENSIONS = (".jpg", ".jpeg", ".webp", ".png")
LOGGER = logging.getLogger(__name__)


class PersonalPickPatch(BaseModel):
    title: str | None = None
    tags: list[str] | str | None = None
    notes: str | None = None
    source_url: str | None = None


class ReferenceID(BaseModel):
    id: str = Field(min_length=1)


class BasketItem(ReferenceID):
    source: ReferenceSource
    title: str
    note: str = ""


class LibraryState(BaseModel):
    favorites: list[str] = Field(default_factory=list)
    basket: list[BasketItem] = Field(default_factory=list, max_length=MAX_BASKET)


class Preferences(BaseModel):
    model_config = ConfigDict(extra="ignore")

    preference_prompt: str = Field(default="", strict=True)
    updated_at: str = ""


class AgentPromptRequest(BaseModel):
    project_id: str | None = None
    extra_instruction: str = ""
    lang: str = "zh"


def _confined_path(root: Path, relpath: str) -> Path:
    relative = Path(relpath)
    if (not relpath or "\x00" in relpath or "\\" in relpath or relative.is_absolute()
            or PureWindowsPath(relpath).drive or ".." in relative.parts):
        raise HTTPException(403, "素材路径超出允许的目录")
    try:
        resolved = (root / relative).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(404, "参考素材不存在") from exc
    if not resolved.is_relative_to(root):
        raise HTTPException(403, "素材路径超出允许的目录")
    return resolved


def _fixed_path(root: Path, relpath: str) -> Path:
    path = _confined_path(root, relpath)
    if path != root / relpath:
        raise HTTPException(403, "参考库目录或配置文件不能重定向")
    return path


def _tags(values: list[str] | str) -> list[str]:
    if isinstance(values, str):
        values = re.split(r"[,，\n]+", values)
    return list(dict.fromkeys(value for part in values if (value := part.strip())))


def _pick_metadata(values: dict) -> dict:
    return {key: _tags(value) if key == "tags" else value.strip()
            for key, value in values.items() if value is not None}


def _nested_asset(path: str | None, folder: str) -> str | None:
    if not path:
        return None
    prefix, found, suffix = path.rpartition(f"/{folder}/")
    if (found and not path.startswith("/") and not PureWindowsPath(path).drive
            and "\\" not in path and "\x00" not in path and ".." not in Path(prefix).parts):
        return f"{folder}/{suffix}"
    return path if path.startswith(f"{folder}/") else None


def _reference(source: str, row: dict, *, title: str = "", name_en: str = "",
               summary: str = "", notes: str = "", tags=None, details=None, **assets) -> dict:
    item = {
        "id": row["id"], "source": source, "title": title or row["id"], "name_en": name_en,
        "category": row.get("category") or "", "summary": summary, "notes": notes,
        "tags": tags or [], "source_url": row.get("source_url") or row.get("sourceUrl") or "",
        "details": details or {}, "assets": assets,
    }
    item["search"] = "\n".join([
        item["id"], item["title"], name_en, item["category"], summary, notes,
        *item["tags"], *(row.get("aliases") or []), *(row.get("searchTerms") or []),
        row.get("categoryZh") or "", row.get("slug") or "", row.get("family") or "",
    ]).casefold()
    return item


def _pick_reference(row: dict) -> dict:
    return _reference("personal-picks", row, title=row.get("title", ""), tags=row.get("tags"),
                      notes=row.get("notes", ""), preview=row.get("media"), frames=row.get("frames", []),
                      details={"filename": row.get("filename", "")})


def _catalog_preview_assets(source: str, row: dict) -> dict:
    folder = PREVIEW_FOLDERS[source]
    slug = row["id"].split(":", 1)[-1]
    stem = f"{folder}/{slug}" if re.fullmatch(r"[a-zA-Z0-9_-]+", slug) else None
    video = row.get("videoPreviewPath")
    if video:
        video = _nested_asset(video, folder) or video
    elif stem:
        video = f"{stem}.mp4"
    image = row.get("previewPath") if source == "styles" else None
    return {
        "video": video,
        "preview": (_nested_asset(image, folder) or image) if image else None,
        "poster_stem": stem,
    }


def _catalog_references(source: str, catalog: dict) -> list[dict]:
    if source == "openmotion":
        descriptions = catalog.get("categoryDescriptions", {})
        return [
            _reference(source, row, title=row.get("title", ""), summary=row.get("summary", ""),
                       notes=row.get("guide", ""), tags=row.get("tags"), preview=row.get("preview"),
                       poster=row.get("contactSheet"),
                       details={"hasProjectFiles": row.get("hasProjectFiles", False),
                                "guide": row.get("guide", ""), "source": row.get("source", ""),
                                "categoryDescription": descriptions.get(row.get("category"), "")})
            for row in catalog.get("entries", [])
        ]
    if source == "styles":
        entries = {row["id"]: row for row in catalog.get("entries", []) if row.get("sourceType") == "style"}
        items = []
        for rich in catalog.get("richStyles", []):
            row = {**entries.get(rich["id"], {}), **rich}
            visual = row.get("catalog", {}).get("visual", {})
            summary = visual.get("summary", "") if isinstance(visual, dict) else visual
            items.append(_reference(
                source, row, title=row.get("name", ""), summary=summary or row.get("summary", ""),
                details={key: row[key] for key in ("sourceSet", "catalog", "appearance", "renderBackend") if key in row},
                **_catalog_preview_assets(source, row),
            ))
        return items
    if source == "typography":
        items = []
        for row in catalog.get("entries", []):
            copies = row.get("copies") or []
            file = copies[0].get("file", {}) if copies else {}
            items.append(_reference(
                source, row, title=row.get("name", ""), name_en=row.get("family", ""),
                summary=row.get("summary", ""), tags=row.get("aliases"),
                font_path=file.get("url") or _nested_asset(file.get("path"), "vendor"),
                font={"family": row.get("family", ""), "format": file.get("format", ""),
                      "scripts": row.get("scripts", []), "weight_range": row.get("weight")},
                details={key: row[key] for key in ("style", "axes", "scripts", "weight") if key in row},
            ))
        return items
    if source == "motion-prompt":
        items = []
        for row in catalog.get(CATALOG_ROWS[source], []):
            dims = row.get("dimensions") or {}
            items.append(_reference(
                source, row, title=row.get("nameZh", ""), name_en=row.get("nameEn", ""),
                summary=row.get("meaningZh", ""), notes=row.get("askExampleZh", ""), tags=row.get("tags"),
                runtime_path=Path(row.get("runtimePath") or "").name,
                runtime={"local_number": row.get("localNumber"), "width": dims.get("width"),
                         "height": dims.get("height"), "cycle_seconds": row.get("cycleSeconds"),
                         "availability": row.get("availability")},
                details={key: row[key] for key in (
                    "number", "globalId", "categoryZh", "askExampleZh", "whatHappensZh",
                    "motionSpecZh", "whenToUseZh", "availability",
                ) if key in row},
            ))
        return items
    if source == "atlas":
        return [
            _reference(source, row, title=row.get("nameZh", ""), name_en=row.get("nameEn", ""),
                       summary=row.get("summaryZh", ""), tags=row.get("visualDimensions"),
                       details={key: row[key] for key in (
                           "familyId", "familyNameZh", "visualContributionZh", "useConditionsZh",
                           "limitationsZh", "availability",
                       ) if key in row}, **_catalog_preview_assets(source, row))
            for row in catalog.get(CATALOG_ROWS[source], [])
        ]
    return [
        _reference(source, row, title=row.get("name", ""), name_en=row.get("nameEn", ""),
                   summary=row.get("summary", ""), tags=row.get("tags"),
                   details={key: row[key] for key in (
                       "visualContribution", "useConditions", "limitations", "availability", "canExecute",
                   ) if key in row}, **_catalog_preview_assets(source, row))
        for row in catalog.get(CATALOG_ROWS[source], [])
    ]


def _extract_frames(media: Path, target: Path, demuxer: str) -> list[Path]:
    ffprobe, ffmpeg = shutil.which("ffprobe"), shutil.which("ffmpeg")
    if not ffprobe or not ffmpeg:
        return []
    deadline = time.monotonic() + 30
    # Restrict both programs to video containers. Uploaded playlists and network
    # protocols are never used to resolve media dependencies.
    inputs = ["-protocol_whitelist", "file", "-f", demuxer]
    try:
        probe = subprocess.run(
            [ffprobe, "-v", "error", *inputs, "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(media)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=30,
        )
        duration = float(probe.stdout.strip())
        if not math.isfinite(duration) or duration <= 0:
            return []
        target.mkdir()
        for index in range(6):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(ffmpeg, 30)
            frame = target / f"frame-{index + 1:02}.jpg"
            subprocess.run(
                [ffmpeg, "-nostdin", "-v", "error", *inputs, "-ss", f"{duration * (index + 0.5) / 6:.6f}",
                 "-i", str(media), "-map", "0:V:0", "-frames:v", "1", "-vf",
                 "scale=w='min(iw,640)':h=-1", "-q:v", "3", str(frame)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=remaining,
            )
        return sorted(target.glob("frame-*.jpg"))
    except (OSError, ValueError, subprocess.SubprocessError):
        shutil.rmtree(target, ignore_errors=True)
        return []


def _preferences_markdown(prompt: str, newline: str) -> str:
    normalized = prompt.strip().replace("\r\n", "\n")
    lines = normalized.split("\n") if normalized else []
    return newline.join([START_MARKER, *lines, END_MARKER])


def _preference_block(markdown: str) -> tuple[int, int] | None:
    counts = markdown.count(START_MARKER), markdown.count(END_MARKER)
    if counts == (0, 0):
        return None
    start = re.search(rf"(?m)^{re.escape(START_MARKER)}(?=\r?$)", markdown)
    end = re.search(rf"(?m)^{re.escape(END_MARKER)}(?=\r?$)", markdown)
    if counts != (1, 1) or not start or not end or start.start() >= end.start():
        raise HTTPException(409, "动画创作偏好的同步标记不完整或重复，请先核对 Markdown。")
    return start.start(), end.end()


def _legacy_preference_notes(stored: dict) -> str:
    notes = stored.get("custom_aesthetic_notes")
    if not isinstance(notes, str):
        return ""
    for marker in (START_MARKER, END_MARKER):
        notes = notes.replace(marker, marker.replace("<", "&lt;", 1))
    return notes.strip()


def _read_preference_block(knowledge: str) -> tuple[str | None, str]:
    try:
        span = _preference_block(knowledge)
    except HTTPException:
        return None, ""
    if not span:
        return None, ""
    body = knowledge[span[0] + len(START_MARKER):span[1] - len(END_MARKER)]
    body = body.replace("\r\n", "\n").strip()
    legacy = re.fullmatch(r"```json[^\S\n]*\n(.*)\n```", body, re.DOTALL)
    if legacy:
        try:
            data = json.loads(legacy[1])
        except ValueError:
            data = None
        if isinstance(data, dict) and "custom_aesthetic_notes" in data:
            return None, _legacy_preference_notes(data)
    return body, ""


def _replace_file(path: Path, content: bytes, *, previous: bytes | None = None) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            if previous is not None and path.read_bytes() != previous:
                raise HTTPException(409, "动画创作偏好 Markdown 已更新，请重读后再保存。")
            tmp.chmod(path.stat().st_mode & 0o777)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _replace_markdown(path: Path, content: str, previous: str) -> None:
    _replace_file(path, content.encode("utf-8"), previous=previous.encode("utf-8"))


class MotionLibraryService:
    def __init__(self, base_dir, workbenches=None, *, typography_dir=None, knowledge_path=None):
        self.base_dir = Path(base_dir).resolve()
        self.library_root = self.base_dir / "data" / "motion-reference-library"
        self.workbenches = workbenches
        entry = motion_entry() if typography_dir is None or knowledge_path is None else None
        self.typography_dir = (Path(typography_dir).resolve() if typography_dir is not None else
                               (entry.parents[1] / "assets/typography").resolve() if entry else None)
        self.knowledge_path = (
            Path(knowledge_path).resolve() if knowledge_path is not None else self._knowledge_path(entry)
        )
        self.lock = RLock()
        self._catalogs = {}

    @staticmethod
    def _knowledge_path(entry):
        if not entry:
            return None
        parent = entry.parents[3]
        path = parent / "knowledge/动画创作偏好.md"
        # A repo-installed skill lives inside .agents/skills, one level below
        # the repository's shared knowledge directory.
        if not path.is_file() and parent.name == ".agents":
            return parent.parent / "knowledge/动画创作偏好.md"
        return path

    def _library_path(self, relpath):
        return _fixed_path(self.base_dir, f"data/motion-reference-library/{relpath}")

    def _scope_root(self, scope):
        if scope == "typography" and self.typography_dir:
            return self.typography_dir
        if scope in LIBRARY_SCOPES:
            return self._library_path(scope)
        raise HTTPException(404, "参考素材目录不存在")

    def media_path(self, scope, relpath):
        path = _confined_path(self._scope_root(scope), relpath)
        if path.suffix.lower() not in MEDIA_TYPES or not path.is_file():
            raise HTTPException(404, "参考素材不存在")
        return path

    def _media_urls(self):
        # Reuse only within this response. Each file request still checks its
        # own path, and the next listing sees assets added or removed on disk.
        roots = {}

        @cache
        def verified_url(scope, relpath):
            try:
                if scope not in roots:
                    roots[scope] = self._scope_root(scope)
                path = _confined_path(roots[scope], relpath)
                if path.suffix.lower() in MEDIA_TYPES and path.is_file():
                    return f"{PREFIX}/media/{scope}/{quote(relpath, safe='/')}"
            except HTTPException:
                pass
            return None

        def url(scope, relpath, extensions):
            if relpath and Path(relpath).suffix.lower() in extensions:
                return verified_url(scope, relpath)
            return None

        return url

    def _catalog(self, group):
        with self.lock:
            if group != "typography":
                path = self._library_path(f"{group}/catalog.json")
            else:
                path = _confined_path(self.typography_dir, "fonts.json") if self.typography_dir else None
            try:
                stat = path.stat() if path else None
            except FileNotFoundError:
                stat = None
            signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino) if stat else None
            cached = self._catalogs.get(group)
            if cached and cached[0] == signature:
                return cached[1]
            data = read_json(path) if stat else {}
            indexed = {source: _catalog_references(source, data)
                       for source, catalog_group in CATALOG_GROUPS.items() if catalog_group == group}
            if group == "openmotion":
                indexed["categories"] = list(data.get("categoryDescriptions", {}))
            self._catalogs[group] = signature, indexed
            return indexed

    def warm_catalogs(self):
        for group in dict.fromkeys(CATALOG_GROUPS.values()):
            try:
                self._catalog(group)
            except (HTTPException, OSError, KeyError, TypeError, ValueError):
                LOGGER.warning("动画参考库 %s 目录未能预加载", group)

    def _picks(self):
        return read_json(self._library_path("personal-picks/index.json"), {"schema": PICKS_SCHEMA, "items": []})

    def _source_items(self, source):
        if source != "personal-picks":
            return self._catalog(CATALOG_GROUPS[source])[source]
        return [_pick_reference(row) for row in self._picks()["items"]]

    def _state(self):
        return read_json(self._library_path("user-state.json"), {"schema": STATE_SCHEMA, "favorites": [], "basket": []})

    @staticmethod
    def _indicators(state):
        return set(state["favorites"]), {item["id"] for item in state["basket"]}

    def _public_item(self, item, favorites, basket, media_url):
        source, assets = item["source"], item["assets"]
        preview = poster = runtime = font = None
        frames = []
        kind = "text"
        if source == "openmotion":
            kind = "video"
            preview = media_url(source, assets["preview"], DEMUXERS)
            poster = media_url(source, assets["poster"], {".webp", ".jpg", ".jpeg", ".png"})
        elif source in PREVIEW_FOLDERS:
            preview = media_url("styles", assets["video"], DEMUXERS)
            stem = assets["poster_stem"]
            if preview:
                kind = "video"
                poster = media_url("styles", assets["preview"], POSTER_EXTENSIONS)
                if stem and not poster:
                    poster = next((url for ext in POSTER_EXTENSIONS
                                   if (url := media_url("styles", f"{stem}{ext}", POSTER_EXTENSIONS))), None)
            elif source == "styles":
                preview = media_url("styles", assets["preview"], {".jpg", ".jpeg"})
            elif stem:
                preview = media_url("styles", f"{stem}.jpg", {".jpg"})
            if preview and kind == "text":
                kind = "image"
        elif source == "motion-prompt":
            module = media_url("motion-vocabulary", assets["runtime_path"], {".mjs"})
            if module:
                kind = "canvas"
                runtime = {**assets["runtime"], "module_url": module}
        elif source == "typography":
            kind = "font"
            file = media_url(source, assets["font_path"], {".woff", ".woff2", ".ttf", ".otf"})
            if file:
                font = {**assets["font"], "file_url": file}
        elif source == "personal-picks":
            path = assets["preview"]
            kind = "video" if path and Path(path).suffix.lower() in DEMUXERS else "image"
            preview = media_url(source, path, UPLOAD_EXTENSIONS)
            frames = [url for frame in assets["frames"] if (url := media_url(source, frame, {".jpg"}))]
            poster = frames[0] if frames else preview if kind == "image" else None

        return {**{key: value for key, value in item.items() if key not in {"assets", "search"}},
                "favorited": item["id"] in favorites, "in_basket": item["id"] in basket,
                "preview_kind": kind, "preview_url": preview, "poster_url": poster,
                "frames": frames, "runtime": runtime, "font": font}

    def overview(self):
        sources = get_args(ReferenceSource)
        rows = {source: self._source_items(source) for source in sources}
        categories = {
            source.replace("-", "_"): list(dict.fromkeys(row["category"] for row in rows[source] if row["category"]))
            for source in CATEGORY_SOURCES
        }
        descriptions = self._catalog("openmotion")["categories"]
        if descriptions:
            categories["openmotion"] = list(dict.fromkeys([*descriptions, *categories["openmotion"]]))
        state = self._state()
        return {"library_root": str(self.library_root),
                "counts": {source.replace("-", "_"): len(rows[source]) for source in sources},
                "categories": categories, "favorites_count": len(state["favorites"]),
                "basket_count": len(state["basket"])}

    def items(self, source="personal-picks", category=None, q=None, page=1, page_size=24):
        state = self._state()
        favorites, basket = self._indicators(state)
        if source == "favorites":
            found = {row["id"]: row for group in get_args(ReferenceSource)
                     for row in self._source_items(group) if row["id"] in favorites}
            rows = [found[item_id] for item_id in state["favorites"] if item_id in found]
        else:
            rows = self._source_items(source)
        search = (q or "").strip().casefold()
        filtered = [row for row in rows if (not category or row["category"] == category) and search in row["search"]]
        start = (page - 1) * page_size
        media_url = self._media_urls()
        return {"source": source, "total": len(filtered), "page": page, "page_size": page_size,
                "items": [self._public_item(row, favorites, basket, media_url)
                          for row in filtered[start:start + page_size]]}

    def create_pick(self, upload, metadata):
        filename = safe_name(upload.filename or "")
        extension = Path(filename).suffix.lower()
        if extension not in UPLOAD_EXTENSIONS:
            raise HTTPException(422, "不支持此参考素材文件类型")
        if upload.size is not None and upload.size > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "参考素材不能超过 300 MB")
        pick_id = uuid.uuid4().hex
        parent = self._scope_root("personal-picks")
        parent.mkdir(parents=True, exist_ok=True)
        media = f"media/{pick_id}-{filename}"
        final_media = _fixed_path(parent, media)
        final_frames = _fixed_path(parent, f"frames/{pick_id}")
        row = {"id": pick_id, "filename": filename, "media": media, "frames": [], **metadata}
        row["title"] = row.get("title") or Path(filename).stem

        with tempfile.TemporaryDirectory(dir=parent) as temporary:
            staging = Path(temporary)
            staged_media = staging / filename
            size = 0
            with staged_media.open("wb") as stream:
                while chunk := upload.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise HTTPException(413, "参考素材不能超过 300 MB")
                    stream.write(chunk)
            staged_frames = staging / "keyframes"
            frames = _extract_frames(staged_media, staged_frames, DEMUXERS[extension]) if extension in DEMUXERS else []
            row["frames"] = [f"frames/{pick_id}/{frame.name}" for frame in frames]
            with self.lock:
                index = self._picks()
                state = self._state()
                final_media.parent.mkdir(parents=True, exist_ok=True)
                os.replace(staged_media, final_media)
                try:
                    if frames:
                        final_frames.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(staged_frames, final_frames)
                    index["items"].append(row)
                    write_json(self._library_path("personal-picks/index.json"), index)
                except BaseException:
                    final_media.unlink(missing_ok=True)
                    if frames and final_frames.exists():
                        shutil.rmtree(final_frames)
                    raise
        return self._pick_result(row, state)

    def _pick_result(self, row, state):
        return {"item": self._public_item(_pick_reference(row), *self._indicators(state), self._media_urls())}

    @staticmethod
    def _find_pick(index, pick_id):
        for row in index["items"]:
            if row["id"] == pick_id:
                return row
        raise HTTPException(404, "个人参考素材不存在")

    def patch_pick(self, pick_id, metadata):
        with self.lock:
            index = self._picks()
            row = self._find_pick(index, pick_id)
            state = self._state()
            row.update(metadata)
            write_json(self._library_path("personal-picks/index.json"), index)
            return self._pick_result(row, state)

    def delete_pick(self, pick_id):
        with self.lock:
            index = self._picks()
            row = self._find_pick(index, pick_id)
            state = self._state()
            new_state = {**state, "favorites": [key for key in state["favorites"] if key != pick_id],
                         "basket": [item for item in state["basket"] if item["id"] != pick_id]}
            parent = self._scope_root("personal-picks")
            media = _fixed_path(parent, row["media"])
            frames = _fixed_path(parent, f"frames/{pick_id}")
            if (media.parent != parent / "media" or not media.name.startswith(f"{pick_id}-")
                    or frames != parent / "frames" / pick_id):
                raise HTTPException(409, "个人参考素材路径无效")
            remaining = {**index, "items": [item for item in index["items"] if item["id"] != pick_id]}
            # Move assets aside until both JSON updates succeed. A failed write
            # restores their original locations and the original selection.
            with tempfile.TemporaryDirectory(dir=parent) as temporary:
                moved = []
                state_saved = False
                try:
                    for path in (media, frames):
                        if path.exists():
                            staged = Path(temporary) / path.name
                            os.replace(path, staged)
                            moved.append((path, staged))
                    if state != new_state:
                        write_json(self._library_path("user-state.json"), new_state)
                        state_saved = True
                    write_json(self._library_path("personal-picks/index.json"), remaining)
                except BaseException:
                    for path, staged in moved:
                        os.replace(staged, path)
                    if state_saved:
                        write_json(self._library_path("user-state.json"), state)
                    raise
        return {"deleted": True, "id": pick_id}

    def state(self):
        with self.lock:
            return self._state()

    def put_state(self, payload):
        with self.lock:
            state = {"schema": STATE_SCHEMA, **payload.model_dump()}
            state["favorites"] = list(dict.fromkeys(state["favorites"]))
            state["basket"] = list({item["id"]: item for item in state["basket"]}.values())
            return self._save_state(state)

    def _save_state(self, state):
        write_json(self._library_path("user-state.json"), state)
        return state

    def toggle_favorite(self, item_id):
        with self.lock:
            state = self._state()
            if item_id in state["favorites"]:
                state["favorites"].remove(item_id)
            else:
                state["favorites"].append(item_id)
            return self._save_state(state)

    def put_basket_item(self, item):
        with self.lock:
            state = self._state()
            basket = {row["id"]: row for row in state["basket"]}
            if item.id not in basket and len(basket) >= MAX_BASKET:
                raise HTTPException(409, "参考篮最多容纳 8 项")
            basket[item.id] = item.model_dump()
            state["basket"] = list(basket.values())
            return self._save_state(state)

    def remove_basket_item(self, item_id=None):
        with self.lock:
            state = self._state()
            state["basket"] = [row for row in state["basket"] if item_id is not None and row["id"] != item_id]
            return self._save_state(state)

    def _knowledge(self):
        if self.knowledge_path:
            try:
                return self.knowledge_path.read_bytes().decode("utf-8")
            except FileNotFoundError:
                pass
        return None

    def _preferences_result(self, stored, knowledge):
        markdown_prompt, legacy_notes = _read_preference_block(knowledge) if knowledge is not None else (None, "")
        prompt = stored.get("preference_prompt")
        updated_at = stored.get("updated_at")
        prompt = (prompt.strip() if isinstance(prompt, str) else "") or markdown_prompt or legacy_notes
        prompt = prompt or _legacy_preference_notes(stored)
        return {
            "preference_prompt": prompt,
            "updated_at": updated_at if isinstance(updated_at, str) else "",
            "knowledge_path": str(self.knowledge_path) if knowledge is not None else None,
            "knowledge_synced": markdown_prompt == prompt.replace("\r\n", "\n"),
        }

    def preferences(self):
        with self.lock:
            stored = read_json(self._library_path("preferences.json"), {})
            return self._preferences_result(stored, self._knowledge())

    def put_preferences(self, payload):
        with self.lock:
            if "preference_prompt" not in payload.model_fields_set:
                return self.preferences()
            prompt = payload.preference_prompt.strip()
            if START_MARKER in prompt or END_MARKER in prompt:
                raise HTTPException(422, "审美偏好提示词不能包含 Markdown 同步标记。")
            path = self._library_path("preferences.json")
            updated = {"preference_prompt": prompt, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            knowledge = self._knowledge()
            replacement = knowledge
            if knowledge is not None:
                span = _preference_block(knowledge)
                if span:
                    after_start = span[0] + len(START_MARKER)
                    newline = "\r\n" if knowledge.startswith("\r\n", after_start) else "\n"
                    block = _preferences_markdown(prompt, newline)
                    replacement = knowledge[:span[0]] + block + knowledge[span[1]:]
                else:
                    first_newline = re.search(r"\r?\n", knowledge)
                    newline = first_newline[0] if first_newline else "\n"
                    block = _preferences_markdown(prompt, newline)
                    trailing = re.search(r"(?:\r?\n){1,2}\Z", knowledge)
                    blanks = trailing[0].count("\n") if trailing else 0
                    replacement = knowledge + (newline * (2 - blanks) if knowledge else "") + block + newline

            try:
                previous = path.read_bytes()
            except FileNotFoundError:
                previous = None
            if previous is not None:
                # Keep the shared JSON store's protection against overwriting unreadable data.
                read_json(path)
            write_json(path, updated)
            try:
                if replacement != knowledge:
                    _replace_markdown(self.knowledge_path, replacement, knowledge)
            except BaseException:
                if previous is not None:
                    _replace_file(path, previous)
                else:
                    path.unlink(missing_ok=True)
                raise
            return self._preferences_result(updated, replacement)

    def _agent_asset(self, row, media_url):
        item = self._public_item(row, (), (), media_url)
        url = (item["preview_url"] or (item["runtime"] or {}).get("module_url")
               or (item["font"] or {}).get("file_url"))
        if url:
            # Use the verified media scope. Overlay and atlas videos live in styles.
            scope, encoded_path = url.removeprefix(f"{PREFIX}/media/").split("/", 1)
            path = unquote(encoded_path)
            if scope == "typography":
                return str(self.typography_dir / path)
            return f"data/motion-reference-library/{scope}/{path}"
        if item["source"] == "typography":
            return str(self.typography_dir / "fonts.json")
        if item["source"] != "personal-picks":
            return f"data/motion-reference-library/{CATALOG_GROUPS[item['source']]}/catalog.json"
        return None

    def agent_prompt(self, request, base_url=""):
        en = request.lang.lower().startswith("en")
        project = None
        if request.project_id and self.workbenches is not None:
            try:
                project = self.workbenches.projects.get(request.project_id, "motion")
            except StudioProjectError as exc:
                if exc.status_code not in {400, 404}:
                    raise
        lines = ["Use these references to plan and produce the motion project." if en else
                 "根据这些参考规划并制作动画。"]
        if project:
            project_id = quote(project["id"], safe="")
            context = f"{base_url}/api/studio/projects/{project_id}/agent-context?module=motion&lang={'en' if en else 'zh'}"
            lines.append(f"{'Project' if en else '目标项目'}：{project['name']} ({project['id']})")
            lines.append(f"GET {context}")
        elif request.project_id:
            lines.append("Verify the target Motion project before making edits." if en else
                         "制作前先核实指定的动画项目。")
        with self.lock:
            state = self._state()
            preferences = self.preferences()
            basket = state["basket"]
            media_url = self._media_urls()
            lines.append(f"\n{'Reference basket' if en else '参考篮'} ({len(basket)}/{MAX_BASKET})")
            for selection in basket:
                item_id, source = selection["id"], selection["source"]
                row = next((row for row in self._source_items(source) if row["id"] == item_id), None)
                path = self._agent_asset(row, media_url) if row else None
                title = selection["title"]
                reference = path or ("reference file unavailable" if en else "参考文件不可用")
                note = selection.get("note")
                lines.append(f"- {title} [{source} / {item_id}] · {reference}" + (f" · {note}" if note else ""))
        lines.extend(["", *_preference_instructions(preferences, en)])
        if request.extra_instruction.strip():
            lines.extend(["", f"{'Task instruction' if en else '本轮要求'}：{request.extra_instruction.strip()}"])
        return {"prompt": "\n".join(lines), "basket_count": len(basket), "project_id": request.project_id}


def _preference_instructions(prefs, en):
    prompt = prefs["preference_prompt"].strip()
    if not prompt:
        return ["No custom aesthetic preference is set yet." if en else "尚未设置自定义动画审美偏好。"]
    return ["Aesthetic preferences and production defaults" if en else "审美偏好与默认制作要求", prompt]


def create_motion_library_router(base_dir, workbenches, *, service=None):
    service = service or MotionLibraryService(base_dir, workbenches)

    @asynccontextmanager
    async def lifespan(_app):
        await run_in_threadpool(service.warm_catalogs)
        yield

    router = APIRouter(prefix=PREFIX, tags=["Motion Reference Library"], lifespan=lifespan)
    write = [Depends(_guard_local_write)]

    @router.get("/overview")
    def overview():
        return service.overview()

    @router.get("/items")
    def items(source: ItemSource = "personal-picks", category: str | None = None, q: str | None = None,
              page: int = Query(1, ge=1), page_size: int = Query(24, ge=1, le=100)):
        return JSONResponse(service.items(source, category, q, page, page_size))

    @router.get("/media/{scope}/{relpath:path}")
    def media(scope: str, relpath: str):
        path = service.media_path(scope, relpath)
        return FileResponse(path, media_type=MEDIA_TYPES[path.suffix.lower()],
                            headers={"X-Content-Type-Options": "nosniff"})

    @router.post("/personal-picks", status_code=201, dependencies=write)
    def create_pick(file: UploadFile = File(...), title: str = Form(""), tags: str = Form(""),
                    notes: str = Form(""), source_url: str = Form("")):
        return service.create_pick(file, _pick_metadata({
            "title": title, "tags": tags, "notes": notes, "source_url": source_url,
        }))

    @router.patch("/personal-picks/{pick_id}", dependencies=write)
    def patch_pick(pick_id: str, payload: PersonalPickPatch):
        return service.patch_pick(pick_id, _pick_metadata(payload.model_dump(exclude_unset=True)))

    @router.delete("/personal-picks/{pick_id}", dependencies=write)
    def delete_pick(pick_id: str):
        return service.delete_pick(pick_id)

    @router.get("/state")
    def state():
        return service.state()

    @router.put("/state", dependencies=write)
    def put_state(payload: LibraryState):
        return service.put_state(payload)

    @router.post("/favorites/toggle", dependencies=write)
    def toggle_favorite(payload: ReferenceID):
        return service.toggle_favorite(payload.id)

    @router.post("/basket", dependencies=write)
    def put_basket_item(payload: BasketItem):
        return service.put_basket_item(payload)

    @router.delete("/basket", dependencies=write)
    def clear_basket():
        return service.remove_basket_item()

    @router.delete("/basket/{item_id:path}", dependencies=write)
    def remove_basket_item(item_id: str):
        return service.remove_basket_item(item_id)

    @router.get("/preferences")
    def preferences():
        return service.preferences()

    @router.put("/preferences", dependencies=write)
    def put_preferences(payload: Preferences):
        return service.put_preferences(payload)

    @router.post("/agent-prompt", dependencies=write)
    def agent_prompt(payload: AgentPromptRequest, request: Request):
        return service.agent_prompt(payload, str(request.base_url).rstrip("/"))

    return router
