"""Local, transient desktop-pet activity. No task payloads, network calls or project writes."""
from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass
from typing import Annotated, Literal, get_args

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from canvas_agent import is_local_client
from studio_projects import _guard_local_write


Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")]
State = Literal["working", "waiting", "completed", "failed", "cancelled", "idle"]
Action = Literal["idle", "wave", "jump", "dance", "sleep", "think", "work", "draw", "write",
                 "film", "music", "celebrate", "sad", "attention", "pat", "stretch", "move_to",
                 "cheek", "tea", "piano", "phone", "heart", "highfive", "peace", "thumb", "guard",
                 "sit", "crouch", "turn", "raise", "look", "walk", "run", "blink", "talk", "search", "tail", "bubble"]
Expression = Literal["neutral", "happy", "sad", "angry", "surprised", "wink", "shy_puff", "sleepy", "smirk"]
Position = Annotated[float, Field(ge=0, le=1)]
ACTIVITIES = {
    "thinking": "think", "coding": "work", "writing": "write", "searching": "think",
    "image_generation": "draw", "layer_decomposition": "draw", "video_generation": "film",
    "music_generation": "music", "voice_generation": "music", "audio_generation": "music",
    "animation": "film", "approval_required": "attention", "processing": "work",
}
TASK_TYPES = {
    "image": "image_generation", "online-image": "image_generation", "video": "video_generation",
    "text": "writing", "chat": "writing", "voice": "voice_generation", "audio": "audio_generation",
    "music": "music_generation", "layer_decomposition": "layer_decomposition",
}
TASK_STATES = {
    "queued": "working", "running": "working", "submitted": "working", "processing": "working",
    "recoverable": "waiting", "succeeded": "completed", "failed": "failed", "cancelled": "cancelled",
}
FEEDBACK = {
    "completed": ("celebrate", "happy"), "failed": ("sad", "sad"),
    "cancelled": ("idle", "neutral"), "waiting": ("attention", "surprised"),
}
HEARTBEAT_TIMEOUT = 120
FEEDBACK_SECONDS = 3


class PetCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    session_id: Identifier | None = None
    task_id: Identifier | None = None
    state: State | None = None
    activity: str | None = Field(None, max_length=32)
    action: Action | None = None
    expression: Expression | None = None
    duration: float = Field(3, ge=0.1, le=60)
    intensity: Position = 1
    x: Position | None = None
    y: Position | None = None
    movement: Literal["walk", "run"] | None = None

    @model_validator(mode="after")
    def validate_command(self):
        if self.state:
            if not self.session_id or (self.state != "idle" and not self.task_id):
                raise ValueError("工作事件需要 session_id 和 task_id，结束整个会话可只传 session_id 与 idle")
            if self.activity is not None and self.activity not in ACTIVITIES:
                raise ValueError("未知的工作类型")
            if self.model_fields_set - {"session_id", "task_id", "state", "activity"}:
                raise ValueError("请将工作事件与临时动作分开发送")
        else:
            if self.model_fields_set & {"session_id", "task_id", "activity"} or not (self.action or self.expression):
                raise ValueError("请传工作状态，或单独发送动作或表情")
            if self.action == "move_to":
                if self.x is None or self.y is None:
                    raise ValueError("move_to 需要 x 和 y，取值范围均为 0 到 1")
            elif self.model_fields_set & {"x", "y", "movement"}:
                raise ValueError("只有 move_to 可以指定位置与移动方式")
        return self


@dataclass
class _Event:
    order: int
    expires: float
    view: dict


_IDLE = dict(state="idle", activity="idle", action="idle", expression="neutral", source="idle",
             x=None, y=None, movement="none", duration=0, intensity=1)


class PetActivity:
    """Aggregate studio tasks globally and local Agent sessions per avatar, across all windows."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._counter = itertools.count(time.time_ns() // 1_000_000)
        self._active = {}  # (project or "", session, task) -> _Event
        self._closed = {}  # Short deduplication window for late heartbeats and terminal retries.
        self._manual = {}
        self._feedback = {}
        self._visible = {}  # project -> (event order, public sequence)

    def _expire(self, now):
        for bucket in (self._active, self._manual, self._feedback):
            for key in [k for k, event in bucket.items() if event.expires <= now]:
                del bucket[key]
        for key in [k for k, deadline in self._closed.items() if deadline <= now]:
            del self._closed[key]

    def _record(self, key, state, activity, now):
        project, session, task = key
        if state == "idle":
            for item in list(self._active):
                if item[:2] == (project, session) and (not task or item[2] == task):
                    del self._active[item]
                    self._closed[item] = now + HEARTBEAT_TIMEOUT
            return
        if key in self._closed and project:
            return
        old = self._active.get(key)
        if activity == "approval_required" and state == "working":
            state = "waiting"
        activity = activity or (old.view["activity"] if old else "processing")
        if state == "working" and activity == "approval_required":
            activity = "processing"
        action, expression = FEEDBACK.get(state, (ACTIVITIES[activity], "neutral"))
        view = dict(_IDLE, state=state, activity=activity, action=action, expression=expression,
                    source="agent" if project else "studio")
        if state in ("working", "waiting"):
            # Native model tasks can run for hours without a status write.
            expires = now + (HEARTBEAT_TIMEOUT if project or state == "waiting" else 6 * 3600)
            if old and old.view == view:
                old.expires = expires
                return
            if project and not old and len(self._active) >= 1024:
                raise HTTPException(429, "当前工作事件过多，请先结束不再使用的任务")
            self._active[key] = _Event(next(self._counter), expires, view)
            self._feedback.pop(project, None)
            return
        self._active.pop(key, None)
        if project:
            self._closed[key] = now + HEARTBEAT_TIMEOUT
            if len(self._closed) > 4096:
                del self._closed[next(iter(self._closed))]
        # Never celebrate completion of one job over another job still in progress.
        if not any(scope in ("", project) for scope, _, _ in self._active):
            view["duration"] = FEEDBACK_SECONDS
            self._feedback[project] = _Event(next(self._counter), now + FEEDBACK_SECONDS, view)

    def task_status(self, task_id, status, kind, slot, purpose):
        """ProjectStorage listener, accepting only the small metadata whitelist."""
        state = TASK_STATES.get(status)
        if not state:
            return
        activity = TASK_TYPES.get(slot) or TASK_TYPES.get(kind)
        if purpose in ("decompose", "part", "layer_decomposition"):
            activity = "layer_decomposition"
        with self._lock:
            now = self._clock()
            self._expire(now)
            self._record(("", "", task_id), state, activity, now)

    def snapshot(self, project, command: PetCommand | None = None):
        with self._lock:
            now = self._clock()
            self._expire(now)
            if command and command.state:
                self._record((project, command.session_id, command.task_id), command.state, command.activity, now)
            elif command:
                view = dict(_IDLE, source="manual", state="working", activity="manual",
                            action=command.action or "idle", expression=command.expression or "neutral",
                            duration=command.duration, intensity=command.intensity, x=command.x, y=command.y,
                            movement=(command.movement or "walk") if command.action == "move_to" else "none")
                old = self._manual.get(project)
                if not old or old.view != view:
                    self._manual[project] = _Event(next(self._counter), now + command.duration, view)

            active = [event for (scope, _, _), event in self._active.items() if scope in ("", project)]
            current = self._manual.get(project)
            if not current and active:
                current = max(active, key=lambda e: (e.view["state"] == "waiting", e.order))
            if not current:
                current = max((self._feedback[p] for p in ("", project) if p in self._feedback),
                              key=lambda e: e.order, default=None)
            order = current.order if current else 0
            # A resumed task needs a fresh sequence even if its original event is older.
            if self._visible.get(project, (None,))[0] != order:
                self._visible[project] = (order, next(self._counter))
            return dict(current.view if current else _IDLE, active_count=len(active),
                        sequence=self._visible[project][1])


async def _local_activity(request: Request):
    await _guard_local_write(request)
    # Compare the Host too: a rebound DNS name may have a matching browser Origin.
    host = request.url.hostname or ""
    test_host = host == "testserver" and request.client.host == "testclient"
    if not test_host and host != "localhost" and (host == "testclient" or not await run_in_threadpool(is_local_client, host)):
        raise HTTPException(403, "请使用本机地址访问桌宠")
    if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
        raise HTTPException(403, "桌宠联动仅允许本机同源访问")


def create_pet_activity_router(store, activity):
    router = APIRouter(prefix="/api/studio/live2d", dependencies=[Depends(_local_activity)])

    @router.get("/{project_id}/activity")
    def read(project_id: str, response: Response):
        project = store.get(project_id)
        response.headers["Cache-Control"] = "no-store"
        return activity.snapshot(project["id"])

    @router.post("/{project_id}/activity")
    def send(project_id: str, command: PetCommand, response: Response):
        project = store.get(project_id)
        response.headers["Cache-Control"] = "no-store"
        return activity.snapshot(project["id"], command)

    return router


def activity_guide(api, english):
    start = '{"session_id":"agent-001","task_id":"task-008","state":"working","activity":"image_generation"}'
    wave = '{"action":"wave","expression":"happy","duration":3,"intensity":0.8}'
    move = '{"action":"move_to","x":0.85,"y":0.75,"movement":"run"}'
    actions = ", ".join(get_args(Action))
    expressions = ", ".join(get_args(Expression))
    activities = ", ".join(ACTIVITIES)
    if english:
        return (f"\n\n## Desktop pet\n\nGET {api}/activity reads the current state. POST JSON to the same local URL "
                "for a temporary reaction. Studio task updates are automatic. Do not mirror those jobs or send "
                "chat text, prompts, files or keys. No model call, avatar edit or extra client is needed. "
                f"To follow external work, start with {start}. Use unique session and task IDs. Repeat every 30 seconds "
                "while working or waiting. After 120 seconds of silence the task expires. With the same IDs send state "
                "waiting for approval, then working to resume, and completed, failed or cancelled on exit. "
                "Send idle with session_id to clear that session. Other sessions continue. "
                f"Activities include {activities}.\n\nFor “wave” send {wave}. For “run over there” send {move}. "
                "Use walk or run and coordinates from 0 to 1. Duration is 0.1–60 seconds, intensity is 0–1. "
                "Only a layered 2.5D companion, a bound 3D companion or a motion mannequin reacts with Link activity enabled. Artwork alone stays still. "
                "Check pet.rig.landmarks.handRig for hand contacts. For that rig use cheek, tea, work, piano, draw, "
                "write, phone, film or heart. Use 3.5 seconds for bubble and 5 seconds for tea. "
                f"Actions include {actions}. Expressions include {expressions}. Play each sequence only once.\n")
    return (f"\n\n## 桌宠工作联动\n\nGET {api}/activity 读取当前状态，在本机向同一地址 POST JSON 可临时控制桌宠。"
            "工作台任务已自动联动，无需重复上报。只发送状态和动作，不传聊天正文、提示词、文件或密钥。"
            "联动不调用模型、不改写角色，无需安装其他客户端。"
            f"外部 Agent 开工时发送 {start}，每个会话和任务使用独立编号。工作或等待期间每 30 秒重发一次，"
            "120 秒无更新自动释放。沿用同一组编号，等待确认时发送 waiting，继续时发送 working，"
            "结束时发送 completed、failed 或 cancelled。仅传 session_id 与 state=idle 可清理本会话，其他会话继续。"
            f"工作类型可选 {activities}。\n\n用户说“挥挥手”时单独发送 {wave}，说“跑到右下角”时发送 {move}。"
            "移动方式用 walk 或 run，坐标范围为 0 到 1。duration 为 0.1 到 60 秒，intensity 为 0 到 1。"
            "需要切换到 2.5D 分层桌宠、3D 桌宠或动作素体并开启工作联动。静态展示图不会执行动作。"
            "先从项目核实 pet.rig.landmarks.handRig。已绑定手部的 2.5D 桌宠可用 think 思考、cheek 托腮、search 放大镜查找、work 敲键盘、"
            "piano 弹琴、tea 喝茶、phone 看手机、heart 比心、highfive 击掌、guard 握拳、peace 比耶。"
            '例如喝一杯茶发送 {"action":"tea","duration":5}，双手捧起鲸鱼泡泡发送 {"action":"bubble","duration":3.5}。'
            '已绑定 costume 尾鳍且有 whale_tail 的手部角色可发 {"action":"tail","duration":1.9} 回头摆尾。'
            '搜索中用 activity 为 searching，普通等待用 tea，等待批准用 approval_required，音乐制作用 piano。'
            "在桌宠页点动作检查可查看肩肘腕、落脚点与表情驱动。其他模型按其实际绑定支持动作。"
            f"动作可选 {actions}。表情可选 {expressions}。同一个 sequence 只播放一次。\n")
