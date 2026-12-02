"""Episode production tracks. Offsets always count Unicode code points in the saved scene."""
from __future__ import annotations

import hashlib
import uuid
from itertools import groupby

from pydantic import BaseModel, ConfigDict, Field, model_validator

from canvas_core.json_store import DataFileError
from studio_projects import StudioProjectConflict, StudioProjectError


class VideoMeta(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    part_code: str = Field(pattern=r"^P[0-9]+$", max_length=24)
    part_title: str = Field(min_length=1, max_length=160)
    merge_group: str | None = Field(default=None, max_length=80)
    target_cap_sec: float = Field(default=30, gt=0, strict=True)
    estimate_min_sec: float = Field(ge=0, strict=True)
    estimate_max_sec: float = Field(ge=0, strict=True)
    upper_bound_sec: float = Field(ge=0, strict=True)
    design_note: str = Field(default="", max_length=12000)

    @model_validator(mode="after")
    def ordered_estimates(self):
        if not self.estimate_min_sec <= self.estimate_max_sec <= self.upper_bound_sec:
            raise ValueError("自然估时下限、上限和保守上界必须依次递增")
        return self


class SourceSpan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scene_id: str
    scene_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    start: int = Field(ge=0, strict=True)
    end: int = Field(gt=0, strict=True)


class ProductionPart(VideoMeta):
    id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    source_spans: list[SourceSpan] = Field(min_length=1, max_length=10000)


def set_episode_parts(episode, specs, other_ids):
    """Replace a complete track only after verifying every source and boundary."""
    scenes = [scene for scene in episode["scenes"] if scene["char_count"]]
    position = offset = 0
    previous = {row["part_code"]: row["id"] for row in episode_track(episode)}
    ids, codes, parts = set(other_ids), set(), []
    for spec in specs:
        part = ProductionPart.model_validate(spec).model_dump(exclude_none=True)
        code = part["part_code"]
        part_id = part.get("id") or previous.get(code) or "part_" + uuid.uuid4().hex
        if code in codes or part_id in ids:
            raise StudioProjectError("分段编号或 ID 重复")
        ids.add(part_id)
        codes.add(code)
        for span in part["source_spans"]:
            if position >= len(scenes) or span["scene_id"] != scenes[position]["id"]:
                raise StudioProjectError("分段必须按本集场次顺序覆盖正文")
            scene = scenes[position]
            if span["scene_sha256"] != scene["content_sha256"]:
                raise StudioProjectConflict("来源场次已更新，请重新核对分段")
            if span["start"] != offset or not offset < span["end"] <= scene["char_count"]:
                raise StudioProjectError("分段范围必须连续、完整且不重叠")
            offset = span["end"]
            if offset == scene["char_count"]:
                position += 1
                offset = 0
        parts.append({**part, "id": part_id})
    if specs and position != len(scenes):
        raise StudioProjectError("分段方案尚未覆盖本集全部正文")
    episode["production_parts"] = parts


def episode_track(episode, include_defaults=False):
    if "production_parts" in episode:
        return episode["production_parts"]
    entries = [(scene, seg) for scene in episode["scenes"] for seg in scene.get("segments", [])]

    def group_key(entry):
        meta = entry[1].get("video_meta") or {}
        return ("group", meta["merge_group"]) if meta.get("merge_group") else ("segment", entry[1]["id"])
    parts = []
    reserved = {seg["video_meta"]["part_code"] for _, seg in entries if seg.get("video_meta")}
    used = set()
    next_number = 1
    for _, group in groupby(entries, key=group_key):
        entries_in_part = list(group)
        scene, first = entries_in_part[0]
        meta = first.get("video_meta")
        if not include_defaults and not meta and len(scene["segments"]) == 1 and first["title"] == "第 1 段" and first["start"] == 0 and first["end"] == scene["char_count"]:
            continue
        code = meta["part_code"] if meta else f"P{len(parts)+1:02}"
        if code in used or (not meta and code in reserved):
            while f"P{next_number:02}" in used or f"P{next_number:02}" in reserved:
                next_number += 1
            code = f"P{next_number:02}"
        used.add(code)
        parts.append({**(meta or {"part_title": first["title"]}), "part_code": code,
                      "id": first["id"], "legacy_segment_ids": [seg["id"] for _, seg in entries_in_part], "source_spans": [
                          {"scene_id": s["id"], "scene_sha256": seg["source_sha256"],
                           "start": seg["start"], "end": seg["end"]} for s, seg in entries_in_part]})
    return parts


def project_episode(episode, read_blob, include_defaults=False):
    """Build the same header-aware source and verbatim ranges for review and import."""
    track = episode_track(episode, include_defaults)
    if not track:
        return "", []
    scenes = {s["id"]: s for s in episode["scenes"]}
    sequence = {sid: i for i, sid in enumerate(scenes)}
    pieces, offsets, cursor = [], {}, 0
    for scene in scenes.values():
        header = "## " + scene["title"] + "\n"
        if pieces:
            pieces.append("\n\n")
            cursor += 2
        body = read_blob(scene["content_sha256"])
        if len(body) != scene["char_count"]:
            raise DataFileError("场次字数与保存的正文不一致，请检查来源记录。")
        offsets[scene["id"]] = (cursor, cursor + len(header))
        pieces.extend((header, body))
        cursor += len(header) + len(body)
    source = "".join(pieces)
    parts = []
    for index, spec in enumerate(track, 1):
        spans = spec["source_spans"]
        stale = any(s["scene_id"] not in scenes or scenes[s["scene_id"]]["content_sha256"] != s["scene_sha256"] for s in spans)
        scene_ids = list(dict.fromkeys(s["scene_id"] for s in spans))
        indices = [sequence[sid] for sid in scene_ids if sid in sequence]
        stale |= indices != sorted(indices) or any(b != a+1 for a,b in zip(indices, indices[1:]))
        if not stale:
            for span in spans:
                if not 0 <= span["start"] <= span["end"] <= scenes[span["scene_id"]]["char_count"]:
                    raise DataFileError("分段范围超出来源正文，请核对已保存的分段。")
            # Legacy merge_group entries may leave meaningful text between ranges.
            # Reject that handoff rather than silently absorbing the missing dialogue.
            for left, right in zip(spans, spans[1:]):
                a, b = left["scene_id"], right["scene_id"]
                if a == b:
                    gap = source[offsets[a][1] + left["end"]:offsets[b][1] + right["start"]]
                    stale |= right["start"] < left["end"] or bool(gap.strip() and gap.strip() != "---")
                else:
                    stale |= left["end"] != scenes[a]["char_count"] or right["start"] != 0
        first, last = spans[0], spans[-1]
        start = end = 0
        if not stale:
            head, content = offsets[first["scene_id"]]
            start = content + first["start"] if first["start"] else head
            end = offsets[last["scene_id"]][1] + last["end"]
        empty = all(s["start"] == s["end"] for s in spans)
        if not stale:
            empty = not any(source[offsets[s["scene_id"]][1] + s["start"]:
                                   offsets[s["scene_id"]][1] + s["end"]].strip() for s in spans)
        body = "" if empty else source[start:end]
        if stale and not empty:
            # The authorized original spans point at immutable content blobs.
            old_pieces = []
            for sid, group in groupby(spans, key=lambda span: span["scene_id"]):
                slices = list(group)
                old = read_blob(slices[0]["scene_sha256"])
                title = scenes.get(sid, {}).get("title", sid)
                if slices[0]["start"] == 0:
                    old_pieces.append("## " + title + "\n")
                old_pieces.extend(old[s["start"]:s["end"]] for s in slices)
                old_pieces.append("\n\n")
            body = "".join(old_pieces[:-1])
        parts.append({**spec, "order": index, "body_markdown": body,
                      "title": spec["part_code"] + " · " + spec["part_title"],
                      "scene_id": first["scene_id"], "scene_titles": [scenes.get(i, {}).get("title", i) for i in scene_ids],
                      "status": "needs_recheck" if stale else "empty" if empty else "current",
                      "source_start": start, "source_end": end,
                      "content_sha256": hashlib.sha256(body.encode()).hexdigest()})
    return source, parts
