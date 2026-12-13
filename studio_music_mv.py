"""音乐 MV 的时间轴、制作方案、命令回执与画布交接快照。"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from collections import defaultdict, deque
from typing import TYPE_CHECKING, Annotated, Any, Literal, Mapping
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from canvas_core.json_store import DataFileError
from studio_projects import StudioProjectError, _guard_local_write, _raise_store_error, now_ms

if TYPE_CHECKING:
    from studio_music import StudioMusicStore


ASSET_CATEGORIES = ("character", "prop", "scene", "costume", "state", "reference", "video", "voice")
ContentKind = Literal["vocal", "instrumental", "mixed"]
AudioMode = Literal["bound_audio", "audio_without_srt", "draft_untimed"]
BeatKind = Literal["empty_scenery", "character", "lip_sync", "detail", "montage", "transition", "other"]
MediaType = Literal["image", "audio", "video"]
StableId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,160}$")]
Seconds = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
PositiveSeconds = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]

TIMED_LYRIC_MAX_ROWS = 5000
RECEIPT_LIMIT = 500
MAX_VERSION_HISTORY = 100
PART_VERSION_FIELDS = ("id", "part_code", "part_title", "section_label", "content_kind", "target_cap_sec",
                       "start_sec", "end_sec", "lyric_line_ids", "source_text", "beat_refs")
ASSET_CONTENT_FIELDS = ("name", "category", "layout_badge", "scope_note", "design_note", "body_markdown")
ANCHOR_FIELDS = ("style_lineage", "shared_motif", "color_value_plan", "silhouette_contrast")
ANCHOR_LABELS = ("风格谱系", "共享母题", "色彩与明度", "剪影对比")
TIMESTAMP = r"(?:[0-9]{2,}:)?[0-5][0-9]:[0-5][0-9][,.][0-9]{3}"
CUE_TIMING = re.compile(rf"({TIMESTAMP})\s*-->\s*({TIMESTAMP})")


def _text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _json_sha256(value: Any) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return _text_sha256(canonical)


def _capture_version(history, snapshot, created_at):
    """Return an updated history without mutating the source, including on legacy reads."""
    if snapshot is None or _find(history, snapshot["id"]) is not None:
        return history
    number = max((entry["number"] for entry in history), default=0) + 1
    return [*history, {**copy.deepcopy(snapshot), "number": number, "created_at": created_at}][-MAX_VERSION_HISTORY:]


def _project_versions(history, snapshot, created_at, key, fields, preview=None):
    history = _capture_version(history, snapshot, created_at)
    current_id = snapshot["id"] if snapshot else None
    current = _find(history, current_id)
    return {
        f"current_{key}_id": current_id,
        f"current_{key}_number": current["number"] if current else None,
        f"{key}s": [
            {**{field: entry[field] for field in ("id", "number", "created_at", *fields)},
             **({"preview": preview(entry)} if preview else {}), "current": entry["id"] == current_id}
            for entry in history
        ],
    }


def _version_to_restore(history, snapshot, created_at, version_id):
    history = _capture_version(history, snapshot, created_at)
    return history, _get_item(history, version_id, "MV 版本")


def _seconds(value: str) -> float:
    clock, millis = re.split(r"[,.]", value)
    total = 0
    for term in clock.split(":"):
        total = total * 60 + int(term)
    return total + int(millis) / 1000


def _timecode(seconds: float) -> str:
    hours, rest = divmod(_milliseconds(seconds), 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{millis:03}"


def _milliseconds(value: float) -> int:
    whole = int(value)
    return whole * 1000 + round((value - whole) * 1000)


def parse_srt(text: str) -> list[dict[str, Any]]:
    text = text.removeprefix("\ufeff").replace("\r\n", "\n").strip()
    if not text:
        raise HTTPException(400, "SRT 内容为空")
    rows = []
    for cue in re.split(r"\n[^\S\n]*\n(?:[^\S\n]*\n)*", text):
        timing, *body = cue.strip().split("\n")
        if re.fullmatch(r"[0-9]+", timing.strip()) and body:
            timing = body.pop(0)
        match = CUE_TIMING.fullmatch(timing.strip())
        if match is None:
            raise HTTPException(400, f"SRT 第 {len(rows) + 1} 条的时间戳格式无效")
        try:
            start, end = map(_seconds, match.groups())
            if not math.isfinite(start) or not math.isfinite(end):
                raise ValueError
        except (OverflowError, ValueError) as exc:
            raise HTTPException(400, f"SRT 第 {len(rows) + 1} 条的时间戳超出范围") from exc
        rows.append({"start": start, "end": end, "text": "\n".join(body).strip()})
        if len(rows) > TIMED_LYRIC_MAX_ROWS:
            raise HTTPException(400, "歌词时间轴最多支持 5000 条")
    _validate_timed_rows(rows)
    return _identify_lines(rows)


def format_srt(lines: list[dict[str, Any]]) -> str:
    """SRT requires both timestamps. Start-only rows remain available as JSON."""
    cues = []
    for line in lines:
        start, end = line["start"], line.get("end")
        if end is not None and _milliseconds(end) > _milliseconds(start):
            text = "\n".join(row for row in line["text"].splitlines() if row.strip())
            if text:
                cues.append(f"{len(cues) + 1}\n{_timecode(start)} --> {_timecode(end)}\n{text}")
    return "\n\n".join(cues) + "\n" if cues else ""


def _validate_timed_rows(rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise HTTPException(400, "歌词时间轴为空")
    prior_start = -1.0
    for index, row in enumerate(rows, 1):
        start, end = row["start"], row.get("end")
        if start < prior_start or (end is not None and end <= start):
            raise HTTPException(400, f"第 {index} 条歌词时间戳无效，开始时间须依序排列且早于结束时间")
        if not row["text"].strip() or "\x00" in row["text"]:
            raise HTTPException(400, f"第 {index} 条歌词为空或包含无效字符")
        row["text"] = row["text"].strip()
        prior_start = start


def _line_key(row):
    return row["start"], row.get("end"), row["text"]


def _identify_lines(rows, previous=()):
    """Keep supplied IDs and reserve exact matches before matching shifted lines."""
    result = [dict(row, end=row.get("end")) for row in rows]
    used = {row["id"] for row in result if row.get("id")}
    if len(used) != sum(bool(row.get("id")) for row in result):
        raise HTTPException(400, "歌词时间轴的行 ID 必须唯一")
    for key in (_line_key, lambda row: row["text"]):
        candidates = defaultdict(deque)
        for row in previous:
            if row["id"] not in used:
                candidates[key(row)].append(row["id"])
        for row in result:
            if not row.get("id") and candidates[key(row)]:
                row["id"] = candidates[key(row)].popleft()
                used.add(row["id"])
    occurrences = defaultdict(int)
    reserved = {row["id"] for row in previous}
    for row in result:
        if row.get("id"):
            continue
        key = _line_key(row)
        while True:
            occurrences[key] += 1
            line_id = "tl_" + _json_sha256([*key, occurrences[key]])[:24]
            if line_id not in used and line_id not in reserved:
                break
        row["id"] = line_id
        used.add(line_id)
    return result


def _legacy_lines(rows):
    # Older versions permit equal endpoints. Preserve their known start for JSON.
    normalized = []
    for row in rows or []:
        start = float(row["start"])
        end = row.get("end")
        value = {"start": start, "end": float(end) if end is not None and end > start else None,
                 "text": row["text"]}
        if row.get("id"):
            value["id"] = row["id"]
        normalized.append(value)
    return _identify_lines(normalized)


def _mv(music: Mapping[str, Any]) -> dict:
    data = music.get("mv", {})
    if not isinstance(data, dict):
        raise DataFileError("音乐 MV 记录损坏，原文件已保留。")
    return data


def mv_summary(music: Mapping[str, Any]) -> dict[str, Any]:
    mv = _mv(music)
    return {
        "plan_count": len(mv.get("plans", {})),
        "active_plan_id": mv.get("active_plan_id"),
        "has_timed_lyrics": bool(
            mv.get("standalone_timed_lyrics", {}).get("lines")
            or any(item.get("timed_lyrics") for item in music.get("audio_variants", []))
            or any(item.get("lines") for item in mv.get("reference_timed_lyrics", {}).values())
        ),
    }


def _find(items, item_id):
    return next((item for item in items if item["id"] == item_id), None)


def _track(music, kind, track_id):
    field = "audio_variants" if kind == "audio_variant" else "reference_audio_refs"
    return _find(music.get(field, []), track_id)


def _binding_target(binding):
    if binding.get("audio_variant_id"):
        return "audio_variant", binding["audio_variant_id"]
    if binding.get("reference_audio_id"):
        return "reference_audio", binding["reference_audio_id"]
    return "standalone", None


def _target(audio_variant_id, reference_audio_id):
    if audio_variant_id is not None and reference_audio_id is not None:
        raise HTTPException(400, "请选择一种音频来源")
    return _binding_target({"audio_variant_id": audio_variant_id, "reference_audio_id": reference_audio_id})


def _duration(track):
    if track:
        for key in ("duration_sec", "duration"):
            value = track.get(key)
            if type(value) in (int, float) and math.isfinite(value) and value >= 0:
                return float(value)
    return None


def _timeline(music, kind, track_id):
    mv = _mv(music)
    if kind == "audio_variant":
        track = _track(music, kind, track_id)
        return _legacy_lines(track.get("timed_lyrics")) if track else [], _duration(track)
    if kind == "reference_audio":
        track = _track(music, kind, track_id)
        if track is None:
            return [], None
        timeline = mv.get("reference_timed_lyrics", {}).get(track_id, {})
        duration = _duration(timeline)
        return timeline.get("lines", []), duration if duration is not None else _duration(track)
    timeline = mv.get("standalone_timed_lyrics", {})
    return timeline.get("lines", []), _duration(timeline)


def _timeline_sha256(lines):
    return _json_sha256(lines) if lines else ""


def _timed_snapshot(lines, duration, digest=None):
    if lines:
        if digest is None:
            digest = _timeline_sha256(lines)
        return {"id": digest, "sha256": digest, "line_count": len(lines), "duration_sec": duration, "lines": lines}
    return None


def _timed_version_source(mv, track, kind, track_id):
    key = f"{kind}:{track_id}"
    if kind == "audio_variant":
        source = track
    else:
        source = mv.get("reference_timed_lyrics", {}).get(track_id, {})
    created_at = source.get("updated_at") or source.get("created_at", 0)
    return key, created_at, mv.get("timed_lyrics_versions", {}).get(key, [])


def _gaps(intervals, duration, threshold):
    result = []
    cursor = 0.0
    for start, end in intervals:
        if round(start - cursor, 9) >= threshold:
            result.append({"start_sec": cursor, "end_sec": start, "duration_sec": round(start - cursor, 3)})
        cursor = max(end, cursor)
    if duration is not None and round(duration - cursor, 9) >= threshold:
        result.append({"start_sec": cursor, "end_sec": duration, "duration_sec": round(duration - cursor, 3)})
    return result


def _lyric_gaps(lines, duration):
    if not lines:
        return []
    intervals = []
    for index, line in enumerate(lines):
        end = line.get("end")
        if end is None:
            # With no end timestamp, the following gap cannot be measured.
            end = lines[index + 1]["start"] if index + 1 < len(lines) else max(line["start"], duration or 0)
        intervals.append((line["start"], end))
    gaps = _gaps(intervals, duration, 1.5)
    for gap in gaps:
        if gap["start_sec"] == 0:
            gap["label"] = "前奏/开头留白"
        elif gap["start_sec"] >= intervals[-1][1] and gap["end_sec"] == duration:
            gap["label"] = "尾奏/结尾留白"
        else:
            gap["label"] = "间奏/气口留白"
    return gaps


def _retime_parts(plan, lines, now, *, clear=False):
    by_id = {line["id"]: line for line in lines}
    for part in plan.get("parts", []):
        needs_retime = False
        if not clear:
            if part.get("needs_retime"):
                continue
            previous = {line["id"]: line for line in part.get("lyric_line_snapshots", [])}
            for line_id in part.get("lyric_line_ids", []):
                old, new = previous.get(line_id), by_id.get(line_id)
                if old is None or new is None or old["text"] != new["text"]:
                    needs_retime = True
                    break
                for field in ("start", "end"):
                    before, after = old.get(field), new.get(field)
                    if before != after and (None in (before, after) or round(abs(before - after), 9) > 0.3):
                        needs_retime = True
                        break
                if needs_retime:
                    break
        if part.get("needs_retime", False) != needs_retime:
            part.update(needs_retime=needs_retime, updated_at=now)


def _update_bound_plans(music, kind, track_id, lines, duration, now):
    digest = _timeline_sha256(lines)
    for plan in _mv(music).get("plans", {}).values():
        binding = plan["audio_binding"]
        if _binding_target(binding) != (kind, track_id):
            continue
        binding["timed_lyrics_sha256"] = digest
        if duration is not None:
            binding["duration_sec"] = duration
        if kind != "standalone":
            binding["mode"] = "bound_audio" if lines else "audio_without_srt"
        _retime_parts(plan, lines, now)
        plan["updated_at"] = now
    return digest


def update_variant_timed_lyrics(music, variant, rows):
    """Keep the legacy PUT format for projects that have never used MV."""
    mv = _mv(music)
    track_id = variant["id"]
    previous = _legacy_lines(variant.get("timed_lyrics"))
    normalized = [{**row, "end": row["end"] if row["end"] != row["start"] else None} for row in rows]
    has_mv = "mv" in music
    lines = _identify_lines(normalized, previous if has_mv else ())
    now = now_ms()
    duration = _duration(variant)
    key, created_at, history = _timed_version_source(mv, variant, "audio_variant", track_id)
    history = _capture_version(history, _timed_snapshot(previous, duration), created_at)
    history = _capture_version(history, _timed_snapshot(lines, duration), now)
    if history:
        mv = music.setdefault("mv", {"schema_version": 1, "active_plan_id": None})
        mv.setdefault("timed_lyrics_versions", {})[key] = history
    variant["timed_lyrics"] = [{**row, "id": line["id"]} for row, line in zip(rows, lines)] if has_mv else rows
    if lines != previous:
        _update_bound_plans(music, "audio_variant", track_id, lines, None, now)


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _TimedLine(_Input):
    id: StableId | None = None
    start: Seconds
    end: Seconds | None = None
    text: str


class _TimedLyricsInput(_Input):
    audio_variant_id: StableId | None = None
    reference_audio_id: StableId | None = None
    format: Literal["srt", "lines"]
    srt_text: str | None = None
    lines: list[_TimedLine] | None = Field(default=None, max_length=TIMED_LYRIC_MAX_ROWS)
    duration_sec: Seconds | None = None


class _AudioBindingInput(_Input):
    mode: AudioMode | None = None
    audio_variant_id: StableId | None = None
    reference_audio_id: StableId | None = None
    duration_sec: Seconds | None = None


class _RebindInput(_AudioBindingInput):
    plan_id: StableId
    mode: AudioMode
    clear_retime: bool = False


class _PlanInput(_Input):
    title: str = Field(default="默认 MV 方案", min_length=1)
    target_aspect_ratio: str = Field(default="16:9", min_length=1)
    default_cap_sec: PositiveSeconds = 15.0
    set_active: bool = True


class _CreatePlanInput(_PlanInput):
    client_ref: StableId | None = None
    audio_binding: _AudioBindingInput = Field(default_factory=_AudioBindingInput)


class _UpdatePlanInput(_PlanInput):
    plan_id: StableId


class _RenameReplacement(_Input):
    from_term: str
    to_term: str


class _VisualAnchorInput(_Input):
    plan_id: StableId
    style_lineage: str = ""
    shared_motif: str = ""
    color_value_plan: str = ""
    silhouette_contrast: str = ""
    rename_replacements: list[_RenameReplacement] = Field(default_factory=list)


class _AssetInput(_Input):
    plan_id: StableId
    asset_id: StableId | None = None
    client_ref: StableId | None = None
    name: str = Field(min_length=1)
    category: Literal["character", "prop", "scene", "costume", "state", "reference", "video", "voice"] | None = None
    layout_badge: str = ""
    scope_note: str = ""
    design_note: str = ""
    body_markdown: str


class _ArchiveAssetInput(_Input):
    plan_id: StableId
    asset_id: StableId
    archived: bool = True


class _BeatInput(_Input):
    id: StableId | None = None
    start_sec: Seconds
    end_sec: Seconds
    kind: BeatKind
    summary: str = ""
    asset_ids: list[StableId] = Field(default_factory=list)


class _PartInput(_Input):
    id: StableId | None = None
    part_code: str = Field(pattern=r"^P[0-9]{1,4}$")
    part_title: str = Field(min_length=1)
    section_label: str = ""
    content_kind: ContentKind = "mixed"
    target_cap_sec: PositiveSeconds | None = None
    start_sec: Seconds
    end_sec: Seconds
    duration_sec: Seconds | None = None
    lyric_line_ids: list[StableId] = Field(default_factory=list)
    source_text: str = ""
    beat_refs: list[_BeatInput] = Field(default_factory=list)
    needs_retime: bool | None = None


class _PartsInput(_Input):
    plan_id: StableId
    parts: list[_PartInput]


class _AssetRefInput(_Input):
    media_type: MediaType
    slot: int = Field(ge=1)
    asset_id: StableId
    role: str = ""


class _VideoPromptInput(_Input):
    plan_id: StableId
    part_id: StableId
    video_prompt: str
    prompt_note: str = ""
    asset_refs: list[_AssetRefInput] = Field(default_factory=list)
    clear_review: bool = True


class _RestoreMVVersionInput(_Input):
    target_type: Literal["timed_lyrics", "parts", "asset", "video_prompt"]
    version_id: str = Field(min_length=1)
    audio_variant_id: StableId | None = None
    reference_audio_id: StableId | None = None
    plan_id: StableId | None = None
    asset_id: StableId | None = None
    part_id: StableId | None = None
    restore_asset_refs: bool = False


class _Operation(_Input):
    action: str
    args: dict[str, Any]


class _BatchInput(_Input):
    operations: list[_Operation] = Field(min_length=1)


class MVCommandBody(_Operation):
    request_id: StableId
    expected_revision: int = Field(ge=1)


class _PlanScope(_Input):
    type: Literal["plan"]


class _PartScope(_Input):
    type: Literal["parts"]
    ids: list[StableId]


class _SnapshotInput(_Input):
    music_project_id: StableId
    plan_id: StableId | None = None
    source_revision: int = Field(ge=1)
    scope: Annotated[_PlanScope | _PartScope, Field(discriminator="type")]
    mode: Literal["append", "new_snapshot"] = "append"
    expected_canvas_revision: int | None = Field(default=None, ge=1)


def _validate(model, args):
    try:
        return model.model_validate(args)
    except ValidationError as exc:
        error = exc.errors()[0]
        field = ".".join(map(str, error["loc"]))
        raise HTTPException(400, f"MV 参数 {field} 缺失或不符合格式（{error['type']}）") from exc


def _get_plan(mv, plan_id):
    plan = mv.get("plans", {}).get(plan_id)
    if plan is None:
        raise HTTPException(404, "MV 方案不存在")
    return plan


def _get_item(items, item_id, label):
    item = _find(items, item_id)
    if item is None:
        raise HTTPException(404, f"{label}不存在")
    return item


def _get_track(music, kind, track_id):
    track = _track(music, kind, track_id)
    if track is None:
        raise HTTPException(404, "歌曲版本或参考音频不存在")
    return track


def _write_timed_lyrics(music, mv, kind, track_id, track, lines, duration_override, previous, now, *, check_drift=False):
    previous_lines, previous_duration = previous
    duration = duration_override if duration_override is not None else previous_duration
    digest = _timeline_sha256(lines)
    timeline = {"lines": lines, "sha256": digest, "updated_at": now}
    if duration is not None:
        timeline["duration_sec"] = duration
    if kind == "audio_variant":
        track["timed_lyrics"] = lines
        if duration_override is not None:
            duration_key = "duration_sec" if "duration_sec" in track else "duration"
            track[duration_key] = duration_override
    elif kind == "reference_audio":
        mv.setdefault("reference_timed_lyrics", {})[track_id] = timeline
    else:
        mv["standalone_timed_lyrics"] = timeline
    if check_drift or lines != previous_lines or duration != previous_duration:
        _update_bound_plans(music, kind, track_id, lines, duration_override, now)
    return {"target_kind": kind, "target_id": track_id, "line_count": len(lines), "sha256": digest,
            "duration_sec": duration}


def _import_timed_lyrics(music, mv, args, now):
    kind, track_id = _target(args.audio_variant_id, args.reference_audio_id)
    track = _get_track(music, kind, track_id) if track_id else None
    previous = _timeline(music, kind, track_id)
    if args.format == "srt":
        rows = parse_srt(args.srt_text or "")
        for row in rows:
            row.pop("id")
    else:
        rows = [row.model_dump(exclude_none=True) for row in args.lines or []]
        _validate_timed_rows(rows)
    lines = _identify_lines(rows, previous[0])
    if track_id:
        key, created_at, history = _timed_version_source(mv, track, kind, track_id)
        history = _capture_version(history, _timed_snapshot(*previous), created_at)
    result = _write_timed_lyrics(music, mv, kind, track_id, track, lines, args.duration_sec, previous, now)
    if track_id:
        snapshot = _timed_snapshot(lines, result["duration_sec"], result["sha256"])
        mv.setdefault("timed_lyrics_versions", {})[key] = _capture_version(history, snapshot, now)
    return result


def _restore_timed_lyrics(music, mv, args, now):
    kind, track_id = _target(args.audio_variant_id, args.reference_audio_id)
    if track_id is None:
        raise HTTPException(400, "恢复歌词时间轴须指定一种音频来源")
    track = _get_track(music, kind, track_id)
    previous = _timeline(music, kind, track_id)
    key, created_at, history = _timed_version_source(mv, track, kind, track_id)
    history, version = _version_to_restore(history, _timed_snapshot(*previous), created_at, args.version_id)
    mv.setdefault("timed_lyrics_versions", {})[key] = history
    return _write_timed_lyrics(music, mv, kind, track_id, track, copy.deepcopy(version["lines"]),
                               version["duration_sec"], previous, now, check_drift=True)


def _make_binding(music, args):
    kind, track_id = _target(args.audio_variant_id, args.reference_audio_id)
    if args.mode == "draft_untimed" and track_id:
        raise HTTPException(400, "未绑定草案不能指定音频版本或参考音频")
    if args.mode in ("bound_audio", "audio_without_srt") and not track_id:
        raise HTTPException(400, "绑定 MV 方案时须指定已保存的音频版本或参考音频")
    if track_id:
        _get_track(music, kind, track_id)
    lines, duration = _timeline(music, kind, track_id)
    mode = args.mode
    if mode is None:
        mode = ("bound_audio" if lines else "audio_without_srt") if track_id else "draft_untimed"
    if mode == "bound_audio" and not lines:
        mode = "audio_without_srt"
    if mode == "audio_without_srt" and lines:
        mode = "bound_audio"
    return {"mode": mode, "audio_variant_id": args.audio_variant_id, "reference_audio_id": args.reference_audio_id,
            "duration_sec": args.duration_sec if args.duration_sec is not None else duration,
            "timed_lyrics_sha256": _timeline_sha256(lines)}


def _remember_id(created_ids, client_ref, item_id):
    if client_ref:
        if client_ref in created_ids:
            raise HTTPException(400, f"重复的 MV client_ref：{client_ref}")
        created_ids[client_ref] = item_id


def _asset_snapshot(asset):
    body = str(asset.get("body_markdown") or "")
    if body.strip():
        return {"id": _text_sha256(body), "body_markdown": body, "name": asset["name"],
                "category": _category(asset), "layout_badge": asset.get("layout_badge", "")}
    return None


def _prompt_snapshot(part):
    text = {key: str(part.get(key) or "") for key in ("video_prompt", "prompt_note")}
    if any(value.strip() for value in text.values()):
        return {"id": _json_sha256(text), **text, "asset_refs": part.get("asset_refs", [])}
    return None


def _parts_version_snapshot(plan):
    parts = _ordered_parts(plan)
    if not parts:
        return None
    content = [{key: part[key] for key in PART_VERSION_FIELDS} for part in parts]
    snapshot = [
        {**fields, **{key: part[key] for key in ("order", "duration_sec", "lyric_line_snapshots",
                                               "needs_retime", "created_at")}}
        for fields, part in zip(content, parts)
    ]
    codes = parts[0]["part_code"] if len(parts) == 1 else f'{parts[0]["part_code"]}–{parts[-1]["part_code"]}'
    seconds = _covered_seconds(parts)
    return {"id": _json_sha256(content), "part_count": len(parts), "total_covered_sec": seconds,
            "summary": f"{codes} · {len(parts)} 段 · {seconds:.1f}s", "snapshot": snapshot}


def _save_asset(plan, args, now, created_ids):
    if args.asset_id:
        asset = _get_item(plan["assets"], args.asset_id, "MV 资产")
    else:
        asset = {"id": "mvasset_" + uuid4().hex, "archived": False, "created_at": now}
        plan["assets"].append(asset)
    history = _capture_version(asset.get("versions", []), _asset_snapshot(asset),
                               asset.get("updated_at", asset["created_at"]))
    fields = args.model_dump(exclude={"plan_id", "asset_id", "client_ref"}, exclude_unset=True)
    for key in ASSET_CONTENT_FIELDS:
        fields.setdefault(key, asset.get(key, getattr(args, key)))
    asset.update(fields, updated_at=now, content_sha256=_json_sha256(fields))
    asset["versions"] = _capture_version(history, _asset_snapshot(asset), now)
    _remember_id(created_ids, args.client_ref, asset["id"])
    return {"asset_id": asset["id"]}


def _merge_part_prompt(body, old):
    prompt = old.get("video_prompt", "")
    changed = any(body[key] != old.get(key) for key in ("source_text", "start_sec", "end_sec"))
    return {
        "video_prompt": prompt, "prompt_note": old.get("prompt_note", ""),
        "asset_refs": old.get("asset_refs", []),
        "video_prompt_versions": _capture_version(old.get("video_prompt_versions", []), _prompt_snapshot(old),
                                                  old.get("updated_at", old.get("created_at", 0))),
        "video_prompt_needs_review": bool(old.get("video_prompt_needs_review") or (prompt.strip() and changed)),
    }


def _set_parts(music, plan, parts, now):
    by_id = {part["id"]: part for part in plan["parts"]}
    lines, _ = _timeline(music, *_binding_target(plan["audio_binding"]))
    lines_by_id = {line["id"]: line for line in lines}
    replacement, seen_codes, seen_ids = [], set(), set()
    previous_end = 0.0
    for order, spec in enumerate(sorted(parts, key=lambda part: part.start_sec), 1):
        if spec.part_code in seen_codes:
            raise HTTPException(400, f"MV 分段编号重复：{spec.part_code}")
        if spec.id and (spec.id not in by_id or spec.id in seen_ids):
            raise HTTPException(400, f"MV 分段 ID 不存在或重复：{spec.id}")
        if spec.end_sec <= spec.start_sec or spec.start_sec < previous_end - 1e-6:
            raise HTTPException(400, f"MV 分段 {spec.part_code} 时间范围无效或与前段重叠")
        seen_codes.add(spec.part_code)
        seen_ids.add(spec.id)
        previous_end = spec.end_sec
        old = by_id.get(spec.id, {})
        previous_lines = {line["id"]: line for line in old.get("lyric_line_snapshots", [])}
        lyric_snapshots = []
        for line_id in dict.fromkeys(spec.lyric_line_ids):
            line = lines_by_id.get(line_id) or previous_lines.get(line_id)
            if line is None:
                raise HTTPException(400, f"MV 分段 {spec.part_code} 引用了不存在的歌词行：{line_id}")
            lyric_snapshots.append(dict(line))
        part_id = spec.id or "mvpart_" + uuid4().hex
        beats, beat_ids = [], set()
        for position, beat in enumerate(spec.beat_refs, 1):
            if beat.end_sec <= beat.start_sec:
                raise HTTPException(400, f"MV 分段 {spec.part_code} 的节拍起止时间无效")
            beat_id = beat.id or "beat_" + _json_sha256([part_id, position])[:24]
            if beat_id in beat_ids:
                raise HTTPException(400, f"MV 分段 {spec.part_code} 的节拍 ID 重复")
            beat_ids.add(beat_id)
            beats.append({**beat.model_dump(), "id": beat_id})
        body = spec.model_dump(exclude={"id", "needs_retime", "beat_refs", "target_cap_sec", "duration_sec"})
        body.update(order=order, duration_sec=round(spec.end_sec - spec.start_sec, 3), beat_refs=beats,
                    target_cap_sec=spec.target_cap_sec or plan["default_cap_sec"], lyric_line_snapshots=lyric_snapshots)
        needs_retime = old.get("needs_retime", False) if spec.needs_retime is None else spec.needs_retime
        replacement.append({
            **body, "id": part_id, "content_sha256": _json_sha256(body),
            **_merge_part_prompt(body, old), "needs_retime": needs_retime,
            "created_at": old.get("created_at", now), "updated_at": now,
        })
    history = _capture_version(plan.get("parts_versions", []), _parts_version_snapshot(plan), plan["updated_at"])
    plan["parts"] = replacement
    plan["parts_versions"] = _capture_version(history, _parts_version_snapshot(plan), now)
    return {"part_ids": [part["id"] for part in replacement]}


def _set_video_prompt(plan, args, now):
    part = _get_item(plan["parts"], args.part_id, "MV 分段")
    history = _capture_version(part.get("video_prompt_versions", []), _prompt_snapshot(part), part["updated_at"])
    fields = args.model_fields_set
    if "asset_refs" in fields:
        slots = set()
        available = {asset["id"] for asset in plan["assets"] if not asset.get("archived")}
        for ref in args.asset_refs:
            slot = (ref.media_type, ref.slot)
            if slot in slots or ref.asset_id not in available:
                raise HTTPException(400, "视频提示词的素材槽位重复，或引用的 MV 资产不存在/已归档")
            slots.add(slot)
        part["asset_refs"] = [ref.model_dump() for ref in args.asset_refs]
    if "prompt_note" in fields:
        part["prompt_note"] = args.prompt_note
    if args.clear_review:
        part["video_prompt_needs_review"] = False
    part.update(video_prompt=args.video_prompt, updated_at=now)
    part["video_prompt_versions"] = _capture_version(history, _prompt_snapshot(part), now)
    return {"part_id": part["id"]}


def _restore_plan_version(music, plan, args, now):
    if args.target_type == "parts":
        history, version = _version_to_restore(plan.get("parts_versions", []), _parts_version_snapshot(plan),
                                               plan["updated_at"], args.version_id)
        by_id = {part["id"]: part for part in plan["parts"]}
        replacement = []
        for part in copy.deepcopy(version["snapshot"]):
            body = {key: value for key, value in part.items() if key not in ("id", "needs_retime", "created_at")}
            replacement.append({**part, **_merge_part_prompt(body, by_id.get(part["id"], {})),
                                "content_sha256": _json_sha256(body), "updated_at": now})
        plan.update(parts=replacement, parts_versions=history)
        lines, _ = _timeline(music, *_binding_target(plan["audio_binding"]))
        _retime_parts(plan, lines, now)
        return {"part_ids": [part["id"] for part in replacement]}

    if args.target_type == "asset":
        if args.asset_id is None:
            raise HTTPException(400, "恢复 MV 资产版本须指定 asset_id")
        asset = _get_item(plan["assets"], args.asset_id, "MV 资产")
        history, version = _version_to_restore(asset.get("versions", []), _asset_snapshot(asset),
                                               asset["updated_at"], args.version_id)
        asset.update(body_markdown=version["body_markdown"], versions=history, updated_at=now)
        asset["content_sha256"] = _json_sha256({key: asset[key] for key in ASSET_CONTENT_FIELDS})
        return {"asset_id": asset["id"]}

    if args.part_id is None:
        raise HTTPException(400, "恢复视频提示词版本须指定 part_id")
    part = _get_item(plan["parts"], args.part_id, "MV 分段")
    history, version = _version_to_restore(part.get("video_prompt_versions", []), _prompt_snapshot(part),
                                           part["updated_at"], args.version_id)
    part.update(video_prompt=version["video_prompt"], prompt_note=version["prompt_note"], video_prompt_versions=history,
                video_prompt_needs_review=False, updated_at=now)
    if args.restore_asset_refs:
        available = {asset["id"] for asset in plan["assets"]}
        part["asset_refs"] = [dict(ref) for ref in version["asset_refs"] if ref["asset_id"] in available]
    return {"part_id": part["id"]}


ACTION_INPUTS = {
    "import_timed_lyrics": _TimedLyricsInput,
    "create_mv_plan": _CreatePlanInput,
    "update_mv_plan": _UpdatePlanInput,
    "rebind_mv_audio": _RebindInput,
    "set_mv_visual_anchor": _VisualAnchorInput,
    "save_mv_asset": _AssetInput,
    "archive_mv_asset": _ArchiveAssetInput,
    "set_mv_parts": _PartsInput,
    "set_part_video_prompt": _VideoPromptInput,
    "restore_mv_version": _RestoreMVVersionInput,
}


def _resolve_refs(value, created_ids):
    """In a batch, use $ref:<client_ref> in plan_id, asset_id or asset_ids."""
    def resolve(item):
        if isinstance(item, str) and item.startswith("$ref:"):
            client_ref = item.removeprefix("$ref:")
            if client_ref not in created_ids:
                raise HTTPException(400, f"MV 批处理引用尚未创建：{client_ref}")
            return created_ids[client_ref]
        return item

    if isinstance(value, list):
        return [_resolve_refs(item, created_ids) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key in ("plan_id", "asset_id"):
            result[key] = resolve(item)
        elif key == "asset_ids" and isinstance(item, list):
            result[key] = [resolve(asset_id) for asset_id in item]
        else:
            result[key] = _resolve_refs(item, created_ids)
    return result


def _apply_action(music, mv, action, raw_args, now, created_ids):
    model = ACTION_INPUTS.get(action)
    if model is None:
        raise HTTPException(400, "未知 MV 操作，批处理内不能嵌套 batch")
    args = _validate(model, raw_args)
    if action == "import_timed_lyrics":
        return {"plan_id": None, **_import_timed_lyrics(music, mv, args, now)}
    if action == "restore_mv_version" and args.target_type == "timed_lyrics":
        return {"plan_id": None, "version_id": args.version_id, **_restore_timed_lyrics(music, mv, args, now)}
    if action == "create_mv_plan":
        plan_id = "mvplan_" + uuid4().hex
        mv["plans"][plan_id] = {
            "id": plan_id, "title": args.title, "target_aspect_ratio": args.target_aspect_ratio,
            "default_cap_sec": args.default_cap_sec, "audio_binding": _make_binding(music, args.audio_binding),
            "visual_anchor": dict.fromkeys(ANCHOR_FIELDS, "") | {"rename_replacements": []},
            "assets": [], "parts": [], "canvas_links": [], "created_at": now, "updated_at": now,
        }
        if args.set_active:
            mv["active_plan_id"] = plan_id
        _remember_id(created_ids, args.client_ref, plan_id)
        return {"plan_id": plan_id}

    if args.plan_id is None:
        raise HTTPException(400, "MV 操作须指定 plan_id")
    plan = _get_plan(mv, args.plan_id)
    result = {"plan_id": plan["id"]}
    if action == "update_mv_plan":
        plan.update(args.model_dump(exclude={"plan_id", "set_active"}, exclude_unset=True))
        if "set_active" in args.model_fields_set and args.set_active:
            mv["active_plan_id"] = plan["id"]
    elif action == "rebind_mv_audio":
        binding = _make_binding(music, args)
        lines, _ = _timeline(music, *_binding_target(binding))
        _retime_parts(plan, lines, now, clear=args.clear_retime)
        plan["audio_binding"] = binding
        result["audio_binding"] = binding
    elif action == "set_mv_visual_anchor":
        plan["visual_anchor"].update(args.model_dump(exclude={"plan_id"}, exclude_unset=True))
    elif action == "save_mv_asset":
        result.update(_save_asset(plan, args, now, created_ids))
    elif action == "archive_mv_asset":
        asset = _get_item(plan["assets"], args.asset_id, "MV 资产")
        asset.update(archived=args.archived, updated_at=now)
        result.update(asset_id=asset["id"], archived=asset["archived"])
    elif action == "set_mv_parts":
        result.update(_set_parts(music, plan, args.parts, now))
    elif action == "set_part_video_prompt":
        result.update(_set_video_prompt(plan, args, now))
    elif action == "restore_mv_version":
        result.update(version_id=args.version_id, **_restore_plan_version(music, plan, args, now))
    plan["updated_at"] = now
    return result


def _read_record(store, project_id):
    try:
        return store.project_store.read_music_record(project_id)
    except (StudioProjectError, DataFileError) as exc:
        _raise_store_error(exc)


def _run_command(store, project_id, command):
    try:
        fingerprint = _json_sha256(command.model_dump())
    except (UnicodeError, ValueError) as exc:
        raise HTTPException(400, "MV 命令包含无效字符或数值") from exc
    with store.project_store.lock:
        record = _read_record(store, project_id)
        music = store._music(record)
        revision = record.get("revision", 1)
        existing = _mv(music).get("command_receipts", {}).get(command.request_id)
        if existing is not None:
            if existing["fingerprint"] != fingerprint:
                raise HTTPException(409, {"code": "REQUEST_ID_CONFLICT", "message": "MV 请求编号已用于不同的命令内容"})
            return existing["response"]
        if command.expected_revision != revision:
            raise HTTPException(409, {"code": "REVISION_CONFLICT", "message": "音乐项目已更新，请重新读取后提交",
                                      "revision": revision})
        mv = music.setdefault("mv", {"schema_version": 1, "active_plan_id": None})
        mv.setdefault("plans", {})
        receipts = mv.setdefault("command_receipts", {})
        now = now_ms()
        created_ids = {}
        if command.action == "batch":
            operations = _validate(_BatchInput, command.args).operations
            results = []
            for operation in operations:
                args = _resolve_refs(operation.args, created_ids)
                results.append(_apply_action(music, mv, operation.action, args, now, created_ids))
            ids = {result["plan_id"] for result in results if result["plan_id"] is not None}
            plan_id = next(iter(ids)) if len(ids) == 1 else None
            result = {"operations": results}
        else:
            result = _apply_action(music, mv, command.action, command.args, now, created_ids)
            plan_id = result["plan_id"]
        response = {"ok": True, "request_id": command.request_id, "action": command.action, "project_id": project_id,
                    "revision": revision + 1, "plan_id": plan_id, "created_ids": created_ids, "warnings": [],
                    "result": result}
        receipts[command.request_id] = {"request_id": command.request_id, "fingerprint": fingerprint,
                                        "created_at": now, "response": response}
        if len(receipts) > RECEIPT_LIMIT:
            newest = sorted(receipts.values(), key=lambda receipt: receipt["created_at"])[-RECEIPT_LIMIT:]
            mv["command_receipts"] = {receipt["request_id"]: receipt for receipt in newest}
        record.update(revision=revision + 1, updated_at=now)
        try:
            store.project_store.write_music_record(record)
        except (StudioProjectError, DataFileError) as exc:
            _raise_store_error(exc)
        return response


def _audio_drift(music, binding):
    kind, track_id = _binding_target(binding)
    if not track_id:
        return False
    selected = music.get("selected_audio_variant_id")
    return _track(music, kind, track_id) is None or (
        kind == "audio_variant" and selected is not None and selected != track_id
    )


def _ordered_parts(plan):
    return sorted(plan.get("parts", []), key=lambda part: (part["order"], part["start_sec"]))


def _covered_seconds(parts):
    return round(sum(part["end_sec"] - part["start_sec"] for part in parts), 3)


def _plan_summary(music, plan):
    fields = ("id", "title", "audio_binding", "target_aspect_ratio", "default_cap_sec", "updated_at")
    parts = plan.get("parts", [])
    return {
        **{key: plan[key] for key in fields},
        "asset_count": sum(not asset.get("archived") for asset in plan.get("assets", [])),
        "part_count": len(parts),
        "prompted_part_count": sum(bool(part.get("video_prompt", "").strip()) for part in parts),
        "needs_retime_count": sum(bool(part.get("needs_retime")) for part in parts),
        "needs_review_count": sum(bool(part.get("video_prompt_needs_review")) for part in parts),
        "total_covered_sec": _covered_seconds(parts),
        "audio_drift": _audio_drift(music, plan["audio_binding"]),
    }


def _category(asset):
    value = asset.get("category")
    return value if value in ASSET_CATEGORIES else None


def _project_asset_refs(part, by_id):
    refs = []
    for ref in part.get("asset_refs", []):
        asset = by_id.get(ref["asset_id"])
        status = "missing" if asset is None else "archived" if asset.get("archived") else "current"
        refs.append({**ref, "name": asset["name"] if asset else None,
                     "category": _category(asset) if asset else None, "status": status})
    return refs


def _preview(text):
    return " ".join(text.split())[:80]


def _project_assets(plan, include_archived):
    used_in = defaultdict(list)
    for part in _ordered_parts(plan):
        refs = {ref["asset_id"] for ref in part.get("asset_refs", [])}
        refs.update(asset_id for beat in part.get("beat_refs", []) for asset_id in beat.get("asset_ids", []))
        for asset_id in refs:
            used_in[asset_id].append({"part_id": part["id"], "part_code": part["part_code"], "part_title": part["part_title"]})
    return [
        {**asset, "category": _category(asset), "used_in_parts": used_in[asset["id"]],
         **_project_versions(asset.get("versions", []), _asset_snapshot(asset), asset["updated_at"],
                             "version", (), lambda entry: _preview(entry["body_markdown"]))}
        for asset in plan.get("assets", []) if include_archived or not asset.get("archived")
    ]


def _project_parts(music, plan):
    parts = _ordered_parts(plan)
    assets = {asset["id"]: asset for asset in plan.get("assets", [])}
    duration = plan["audio_binding"].get("duration_sec")
    if duration is None:
        _, duration = _timeline(music, *_binding_target(plan["audio_binding"]))
    ordered_intervals = sorted((part["start_sec"], part["end_sec"]) for part in parts)
    gaps = _gaps(ordered_intervals, duration, 0.25)
    return {
        **{key: plan[key] for key in ("title", "audio_binding", "target_aspect_ratio", "default_cap_sec")},
        "audio_drift": _audio_drift(music, plan["audio_binding"]),
        "total_covered_sec": _covered_seconds(parts),
        "coverage_gaps": gaps,
        "reference_assets": [
            {"id": asset["id"], "name": asset["name"], "category": _category(asset),
             "media_type": {"voice": "audio", "video": "video"}.get(_category(asset), "image")}
            for asset in assets.values() if not asset.get("archived")
        ],
        **_project_versions(plan.get("parts_versions", []), _parts_version_snapshot(plan), plan["updated_at"],
                            "parts_version", ("part_count", "total_covered_sec", "summary")),
        "parts": [
            {**part, "asset_refs": _project_asset_refs(part, assets),
             **_project_versions(part.get("video_prompt_versions", []), _prompt_snapshot(part), part["updated_at"],
                                 "video_prompt_version", (),
                                 lambda entry: _preview(entry["video_prompt"].strip() or entry["prompt_note"]))}
            for part in parts
        ],
    }


def _project_source_status(music, plan):
    binding = plan["audio_binding"]
    lines, _ = _timeline(music, *_binding_target(binding))
    digest = _timeline_sha256(lines)
    return {
        "audio_binding": binding, "current_selected_audio_variant_id": music.get("selected_audio_variant_id"),
        "audio_drift": _audio_drift(music, binding), "current_timed_lyrics_sha256": digest,
        "timed_lyrics_changed": digest != binding.get("timed_lyrics_sha256", ""),
        "parts": {part["id"]: {key: part[key] for key in ("part_code", "content_sha256", "needs_retime",
                                                          "video_prompt_needs_review")} for part in plan.get("parts", [])},
        "assets": {asset["id"]: {"name": asset["name"], "content_sha256": asset["content_sha256"],
                                 "archived": bool(asset.get("archived"))} for asset in plan.get("assets", [])},
    }


def attach_music_mv_routes(router: APIRouter, store: StudioMusicStore) -> None:
    def read(project_id, plan_id=None):
        record = _read_record(store, project_id)
        context = {"project_id": project_id, "revision": record.get("revision", 1)}
        music = store._music(record)
        if plan_id is not None:
            return {**context, "plan_id": plan_id}, music, _get_plan(_mv(music), plan_id)
        return context, music

    @router.get("/{project_id}/timed-lyrics", response_model=None,
                responses={200: {"content": {"text/plain": {"schema": {"type": "string"}}}}})
    def timed_lyrics(project_id: str, audio_variant_id: StableId | None = None,
                     reference_audio_id: StableId | None = None, format: Literal["json", "srt"] = "json"):
        context, music = read(project_id)
        if audio_variant_id is None and reference_audio_id is None:
            audio_variant_id = music.get("selected_audio_variant_id")
        kind, track_id = _target(audio_variant_id, reference_audio_id)
        if track_id:
            track = _get_track(music, kind, track_id)
            lines, duration = _timeline(music, kind, track_id)
            _, created_at, history = _timed_version_source(_mv(music), track, kind, track_id)
        else:
            kind, lines, duration = "none", [], None
            created_at, history = 0, []
        if format == "srt":
            return PlainTextResponse(format_srt(lines))
        digest = _timeline_sha256(lines)
        return {**context, "target_kind": kind, "target_id": track_id, "lines": lines,
                "gaps": _lyric_gaps(lines, duration), "sha256": digest, "duration_sec": duration,
                **_project_versions(history, _timed_snapshot(lines, duration, digest), created_at, "version",
                                    ("line_count", "duration_sec", "sha256"),
                                    lambda entry: entry["lines"][0]["text"][:48])}

    @router.get("/{project_id}/mv-plans")
    def mv_plans(project_id: str):
        context, music = read(project_id)
        mv = _mv(music)
        return {**context, "selected_audio_variant_id": music.get("selected_audio_variant_id"),
                "active_plan_id": mv.get("active_plan_id"),
                "plans": [_plan_summary(music, plan) for plan in mv.get("plans", {}).values()]}

    @router.get("/{project_id}/mv-plans/{plan_id}/assets")
    def mv_assets(project_id: str, plan_id: StableId, include_archived: bool = False):
        context, _, plan = read(project_id, plan_id)
        return {**context, "visual_anchor": plan["visual_anchor"], "categories_order": ASSET_CATEGORIES,
                "assets": _project_assets(plan, include_archived)}

    @router.get("/{project_id}/mv-plans/{plan_id}/parts")
    def mv_parts(project_id: str, plan_id: StableId):
        context, music, plan = read(project_id, plan_id)
        return {**context, **_project_parts(music, plan)}

    @router.get("/{project_id}/mv-plans/{plan_id}/source-status")
    def mv_source_status(project_id: str, plan_id: StableId):
        context, music, plan = read(project_id, plan_id)
        return {**context, **_project_source_status(music, plan)}

    @router.post("/{project_id}/mv-commands", dependencies=[Depends(_guard_local_write)])
    def mv_command(project_id: str, command: MVCommandBody):
        """批处理按顺序执行。前序操作提供 client_ref 后，后续操作可用
        $ref:<client_ref> 填写 plan_id、asset_id 或 asset_ids 中的元素。
        """
        return _run_command(store, project_id, command)

    @router.get("/{project_id}/mv-commands/{request_id}")
    def mv_receipt(project_id: str, request_id: StableId):
        _, music = read(project_id)
        receipt = _mv(music).get("command_receipts", {}).get(request_id)
        if receipt is None:
            raise HTTPException(404, "MV 命令回执不存在")
        return receipt


def _visual_anchor_text(anchor):
    replacements = [entry for entry in anchor.get("rename_replacements", [])
                    if entry["from_term"] or entry["to_term"]]
    if not any(anchor.get(field) for field in ANCHOR_FIELDS) and not replacements:
        return ""
    lines = [f"{label}：{anchor.get(field, '')}" for field, label in zip(ANCHOR_FIELDS, ANCHOR_LABELS)]
    if replacements:
        lines.extend(("", "| 原名 | 替换为 |", "| --- | --- |"))
        for entry in replacements:
            old, new = (entry[field].replace("|", r"\|").replace("\n", "<br>") for field in ("from_term", "to_term"))
            lines.append(f"| {old} | {new} |")
    return "\n".join(lines)


def _part_snapshot(part):
    keys = ("id", "order", "part_code", "part_title", "section_label", "content_kind", "start_sec", "end_sec",
            "duration_sec", "source_text", "beat_refs", "asset_refs", "video_prompt", "prompt_note", "content_sha256")
    value = {key: part[key] for key in keys}
    title = f"## {part['part_code']} · {part['part_title']}"
    timing = f"{_timecode(part['start_sec'])} → {_timecode(part['end_sec'])}（{part['duration_sec']} 秒）"
    info = [title, timing, part["section_label"], part["source_text"]]
    if part["beat_refs"]:
        info.append("### 节拍")
        for beat in part["beat_refs"]:
            info.append(f"- {_timecode(beat['start_sec'])} → {_timecode(beat['end_sec'])} {beat['summary']}")
    value["info_markdown"] = "\n\n".join(line for line in info if line)
    value["video_prompt_sha256"] = _json_sha256({key: part[key] for key in ("video_prompt", "prompt_note", "asset_refs")})
    return value


def _snapshot_audio(store, music, binding, duration):
    kind, track_id = _binding_target(binding)
    track = _track(music, kind, track_id) if track_id else None
    if not track:
        return None
    try:
        resolved = store._resolve_ref(track, expected_kind="audio")
    except HTTPException:
        return None
    resolved["id"] = track_id
    if duration is None:
        duration = binding.get("duration_sec")
    if duration is not None:
        resolved["duration"] = duration
    return resolved


def build_mv_import_snapshot(store: StudioMusicStore, project_id: str, args: Mapping[str, Any]) -> dict[str, Any]:
    requested = _validate(_SnapshotInput, dict(args))
    if requested.music_project_id != project_id:
        raise HTTPException(400, "MV 快照的音乐项目 ID 不一致")
    with store.project_store.lock:
        record = _read_record(store, project_id)
        music = store._music(record)
        revision = record.get("revision", 1)
        if requested.source_revision != revision:
            raise HTTPException(409, {"code": "SOURCE_REVISION_CONFLICT", "message": "音乐项目来源已更新",
                                      "revision": revision})
        mv = _mv(music)
        plan_id = requested.plan_id or mv.get("active_plan_id")
        if not plan_id:
            raise HTTPException(400, "请选择要导入的 MV 方案")
        plan = _get_plan(mv, plan_id)
        parts = _ordered_parts(plan)
        if isinstance(requested.scope, _PartScope):
            selected = set(requested.scope.ids)
            if selected - {part["id"] for part in parts}:
                raise HTTPException(404, "要导入的 MV 分段在方案中不存在")
            parts = [part for part in parts if part["id"] in selected]
        if not parts:
            raise HTTPException(409, {"code": "EMPTY_MV_PART", "message": "所选 MV 方案或范围没有分段"})
        asset_ids = {ref["asset_id"] for part in parts for ref in part["asset_refs"]}
        asset_ids.update(asset_id for part in parts for beat in part["beat_refs"] for asset_id in beat["asset_ids"])
        assets = []
        for asset in plan["assets"]:
            if asset.get("archived") or (isinstance(requested.scope, _PartScope) and asset["id"] not in asset_ids):
                continue
            assets.append({**{key: asset[key] for key in ("id", "name", "layout_badge", "body_markdown", "content_sha256")},
                           "category": _category(asset)})
        binding = plan["audio_binding"]
        lines, duration = _timeline(music, *_binding_target(binding))
        lyrics = format_srt(lines)
        if not lyrics:
            lyrics = "\n\n".join(filter(None, (music.get("lyrics"), "（暂无可导出的 SRT 歌词时间轴）")))
        anchor = _visual_anchor_text(plan["visual_anchor"])
        return copy.deepcopy({
            "music_project_id": project_id, "project_name": record["name"], "song_title": music.get("title") or "",
            "project_revision": revision, "plan_id": plan_id, "plan_title": plan["title"],
            "audio_binding": binding, "audio_media": _snapshot_audio(store, music, binding, duration),
            "full_lyrics_text": lyrics, "full_lyrics_sha256": _text_sha256(lyrics),
            "visual_anchor_text": anchor, "visual_anchor_sha256": _text_sha256(anchor),
            "assets": assets, "parts": [_part_snapshot(part) for part in parts],
        })
