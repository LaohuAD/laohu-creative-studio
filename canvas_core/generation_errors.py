"""Public, shareable diagnostics for generation requests. Never serialize request or response payloads."""
import re
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from uuid import uuid4

import httpx
from fastapi import HTTPException


def task_failure_message(exc):
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("message_en") or detail.get("code")
    if isinstance(detail, str) and detail.strip():
        return detail.strip()
    message = str(exc).strip() if getattr(exc, "detail", None) is None else ""
    return message or f"任务执行异常（{type(exc).__name__}），未取得详细原因。"


def diagnostic_id_value(value):
    value = str(value or "")
    return value if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}", value) else ""


_POLL = re.compile(r"(/(?:v[12]/(?:audio/generations|image/generations|images/tasks|video/generations|music/tasks|videos(?:/generations)?|tasks)|api/v3/contents/generations/tasks))/([^/]+)$")
_ROUTES = {
    "upload": ("/v1/files/upload", "/task/openapi/upload"),
    "query": ("/task/openapi/status", "/task/openapi/outputs", "/openapi/v2/query", "/v1/video/query"),
    "submit": ("/v1/audio/generations", "/v1/images/generations", "/v1/image/generations", "/v1/video/generations", "/v1/images/edits", "/v1/videos",
               "/v1/videos/generations", "/v2/videos/generations", "/v1/video/create", "/chat/completions",
               "/v1/music/generations", "/task/openapi/create", "/task/openapi/ai-app/run", "/api/v3/contents/generations/tasks"),
}
_STAGES = {"upload": "上传参考素材", "query": "查询任务状态", "submit": "提交生成请求",
           "result": "收集生成结果", "config": "检查平台配置", "request": "请求平台接口", "terminal": "平台执行任务"}
_NETWORK = ((httpx.ConnectTimeout, "连接超时"), (httpx.ReadTimeout, "等待响应超时"),
            (httpx.WriteTimeout, "发送数据超时"), (httpx.PoolTimeout, "等待可用连接超时"),
            (httpx.ConnectError, "连接未建立"), (httpx.ProxyError, "代理连接失败"),
            (httpx.ReadError, "读取响应失败"), (httpx.WriteError, "发送数据失败"),
            (httpx.RemoteProtocolError, "上游连接中断或响应不完整"))
_STATUS = {400: "平台拒绝请求参数", 401: "平台身份验证失败", 402: "平台要求付款", 403: "平台拒绝访问",
           404: "平台未找到所请求的资源", 422: "输入未通过平台校验", 429: "平台限制了请求频率"}


def generation_failure(kind, provider, model, stage, reason, action, *, code, http_status=502,
                       task_id="", request_id="", endpoint="", upstream_code="", retry_after="", cause="", parameter=""):
    provider_id = provider.get("id") if isinstance(provider, dict) else provider
    receipt_state = {
        "config": "本次仅检查配置", "upload": "本步尚未提交生成", "submit": "受理未知",
        "query": "本次查询未确认终态", "terminal": "平台已返回终态",
        "result": "正在处理已有结果", "request": "受理未知",
    }[stage]
    if stage == "submit" and code.startswith("HTTP ") and http_status in _STATUS:
        receipt_state = "本次提交收到拒绝响应"
    fields = {
        "诊断编号": "diag_" + uuid4().hex, "时间": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "平台": diagnostic_id_value(provider_id), "模型": diagnostic_id_value(model),
        "受理状态": receipt_state, "错误码": code, "请求接口": endpoint, "平台错误码": diagnostic_id_value(upstream_code),
        "上游任务编号": diagnostic_id_value(task_id), "平台请求编号": diagnostic_id_value(request_id),
        "出错字段": diagnostic_id_value(parameter), "底层异常": diagnostic_id_value(cause), "平台要求等待": retry_after,
    }
    facts = "\n".join(f"{label}：{value}" for label, value in fields.items() if value)
    detail = f"{kind} · {_STAGES[stage]}：{reason}\n{action}\n{facts}"
    print(f"[GENERATION-ERROR] {facts.replace(chr(10), ' | ')} | {_STAGES[stage]}", flush=True)
    exc = HTTPException(status_code=http_status, detail=detail)
    exc.upstream_task_id = diagnostic_id_value(task_id)
    return exc


def generation_http_failure(exc, kind, provider, model="", *, stage="", task_id="", hint=""):
    try:
        request = exc.request
    except RuntimeError:
        request = None
    route = ""
    if request is not None:
        path = request.url.path.rstrip("/")
        if request.method == "GET":
            content = re.search(r"/v1/videos/([^/]+)/content$", path)
            if content:
                route = "/v1/videos/{task_id}/content"
                stage = stage or "result"
                task_id = task_id or content[1]
        match = _POLL.search(path) if request.method == "GET" and stage != "config" else None
        if match:
            route = match[1] + "/{task_id}"
            stage = stage or "query"
            task_id = task_id or match[2]
        else:
            if request.method == "POST" and re.search(r"/v1/music/generations/[a-z0-9-]+$", path):
                route = "/v1/music/generations/{action}"
                stage = stage or "submit"
            for candidate, suffixes in _ROUTES.items():
                suffix = next((s for s in suffixes if path.endswith(s)), "")
                if suffix and (candidate == "query" or request.method == "POST"):
                    route = suffix
                    stage = stage or candidate
                    break
    stage = stage or "request"
    response = exc.response if isinstance(exc, httpx.HTTPStatusError) else None
    status = response.status_code if response is not None else None
    headers = response.headers if response is not None else {}
    if status:
        reason = _STATUS.get(status, "平台服务异常" if status >= 500 else "平台返回异常状态")
        code = f"HTTP {status}"
    else:
        reason = next((label for cls, label in _NETWORK if isinstance(exc, cls)), "网络请求失败")
        code = type(exc).__name__
    task_id = diagnostic_id_value(task_id)
    actions = {
        "upload": "尚未提交本次生成。请检查素材上传和平台连接。",
        "query": f"请核对原任务 {task_id} 的状态。" if task_id else "请查询原任务的状态。",
        "submit": "未取得受理回执，请先核对平台使用记录，再决定是否重新生成。",
        "result": "请核对原任务输出和本地存储。",
        "config": "本次检查仅核对配置。请检查 API 设置和平台连接。",
        "request": "受理状态未知，请按时间核对平台请求记录。",
    }
    action = actions[stage]
    if stage == "submit" and status in _STATUS:
        action = "平台返回了拒绝响应。"
    advice = {400: "请核对模型和输入参数。", 401: "请在 API 设置中核对该平台的凭据。",
              402: "请核对平台账单和余额。", 403: "请核对账号对该资源的访问权限。",
              404: "请核对接口和资源编号。", 422: "请核对输入字段及模型限制。",
              429: "请按平台限流要求等待。"}
    if hint or status in advice:
        action += hint or advice[status]
    error_code = ""
    parameter = ""
    body_request_id = ""
    if response is not None:
        try:
            data = response.json()
            if isinstance(data, dict):
                body_request_id = data.get("request_id")
                error = data.get("error")
                parameter = error.get("param") if isinstance(error, dict) else ""
                error_code = (error.get("code") if isinstance(error, dict) else None) or data.get("code")
        except (ValueError, httpx.ResponseNotRead):
            pass
    wait = headers.get("retry-after", "")
    delay = ""
    if re.fullmatch(r"[0-9]{1,8}", wait):
        delay = wait + " 秒"
    elif wait:
        try:
            wait_until = parsedate_to_datetime(wait)
            if wait_until.tzinfo:
                delay = wait_until.astimezone(timezone.utc).isoformat(timespec="seconds")
        except (ValueError, OverflowError, TypeError):
            pass
    cause = exc.__cause__
    for _ in range(4):
        if cause is None or cause.__cause__ is None:
            break
        cause = cause.__cause__
    return generation_failure(kind, provider, model, stage, reason, action, code=code,
                              http_status=status or 502, endpoint=f"{request.method} {route}" if route else "",
                              task_id=task_id, request_id=headers.get("x-request-id") or headers.get("request-id") or body_request_id,
                              upstream_code=error_code, retry_after=delay, parameter=parameter, cause=type(cause).__name__ if cause else "")


def poll_deadline(kind, provider, task_id, model=""):
    return generation_failure(kind, provider, model, "query", "本地等待时限已到",
                              "尚未确认平台终态，请继续查询原任务。", code="POLL_DEADLINE", http_status=504, task_id=task_id)


def missing_output(kind, provider, model, task_id, output):
    return generation_failure(kind, provider, model, "result", f"平台回执缺少{output}",
                              "请核对原任务输出和平台记录。", code="MISSING_OUTPUT", task_id=task_id)
