"""Agent 命令信箱：接受结构化操作，并可由服务端执行器持久执行。"""
import asyncio
import hashlib
import ipaddress
import inspect
import json
import secrets
import socket
from functools import lru_cache
import time
from pathlib import Path
from threading import RLock
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from canvas_core.json_store import read_json, write_json

ACTIONS = {
    'create_node': '创建素材或当前新版执行节点',
    'duplicate_node': '复制共用节点；原节点抽卡同步副本，副本单独运行后分支',
    'group_nodes': '按 title 和 node_ids 组织资产组，group_id 可复用原组，bounds 可指定 [x,y,w,h]',
    'update_nodes': '一次提交多个已有节点的字段修改；使用 args.expected_canvas_revision 和 updates，全部成功后保存一次',
    'update_node': '填写文本、模型、参数、名称和位置',
    'connect': '连接节点，可指定 target_field_key，图像对比支持 left / right',
    'disconnect': '按 from、to 断线，可用 target_field_key 只断开一个输入字段，组织关系单独用 relation=story',
    'delete_node': '删除节点（保留素材文件）',
    'run_node': '运行融合节点，返回独立 task_ids，结果进入节点版本',
    'cancel_run': '按 task_id 停止融合节点中的指定任务',
    'arrange': '整理指定节点；positions 可按节点 ID 指定 [x,y]',
    'snapshot': '读取画布实时状态',
    'production_status': '读取各段的剧本、图片、音频、视频提示词及视频节点状态，promptNodeIds 列出提示词节点',
    'import_script_segments': '把剧本项目中已保存的分段以来源快照原子导入本画布并登记创作进度；只读写文本，不调用生成模型',
    'import_music_mv': '原子导入已保存的音乐 MV 音频引用、资产、分段和视频提示词，仅创建文本或引用素材及分组，不调用模型',
}

CONTENT_WRITE_ACTIONS = (
    'create_node', 'update_node', 'delete_node', 'connect', 'disconnect',
    'arrange', 'duplicate_node', 'group_nodes', 'update_nodes',
)


def _canvas_revision(canvas):
    revision = canvas.get('revision') if isinstance(canvas, dict) else None
    return revision if type(revision) is int and revision > 0 else 1

class CommandRequest(BaseModel):
    request_id: str = Field(min_length=1, max_length=160)
    action: str
    args: Dict[str, Any] = Field(default_factory=dict)

NODE_QUERY_FIELDS = frozenset({
    'id', 'displayNumber', 'type', 'title', 'creationRevision', 'x', 'y', 'w', 'h', 'items', 'group_ids',
    'creationDetails', 'promptDraftText', 'promptDraftHtml', 'runSettings', 'images', 'production', 'sourceRef',
})
LAYOUT_FIELDS = ['id', 'displayNumber', 'type', 'title', 'creationRevision', 'x', 'y', 'w', 'h', 'items', 'group_ids']


class NodeQuery(BaseModel):
    model_config = {'extra': 'forbid'}
    node_ids: list[str] = Field(min_length=1, max_length=128)
    fields: list[str] = Field(default_factory=lambda: list(LAYOUT_FIELDS), min_length=1, max_length=32)
    include_connections: bool = True


class ClaimRequest(BaseModel):
    client_id: str = Field(min_length=1, max_length=160)

class CompleteRequest(ClaimRequest):
    claim_token: str
    status: str
    result: Dict[str, Any] = Field(default_factory=dict)
    error: str = Field(default='', max_length=4000)

class AgentMailbox:
    def __init__(self, root):
        self.root = Path(root)
        self.lock = RLock()
        self.clients = {}

    def path(self, canvas_id):
        if not canvas_id or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in canvas_id):
            raise HTTPException(400, '无效画布 ID')
        return self.root / f'{canvas_id}.json'

    def read(self, canvas_id):
        path = self.path(canvas_id)
        return read_json(path, default=[])

    def write(self, canvas_id, commands):
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.path(canvas_id)
        write_json(path, commands)

    @staticmethod
    def public(command):
        return {k: v for k, v in command.items() if k not in {'claim_token', 'fingerprint'}}

    def submit(self, canvas_id, payload):
        if payload.action not in ACTIONS:
            raise HTTPException(400, '不支持的命令；请先读取 /api/agent/capabilities')
        fingerprint = hashlib.sha256(json.dumps([payload.action, payload.args], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with self.lock:
            commands = self.read(canvas_id)
            for command in commands:
                if command['request_id'] == payload.request_id:
                    if command['fingerprint'] != fingerprint:
                        raise HTTPException(409, '同一 request_id 不能提交不同操作')
                    return self.public(command)
            if len(commands) >= 10000:
                raise HTTPException(409, '命令记录已达上限，请归档该画布命令记录后继续')
            command = dict(id=secrets.token_hex(16), request_id=payload.request_id, action=payload.action,
                           args=payload.args, fingerprint=fingerprint, status='queued', created_at=time.time())
            commands.append(command)
            self.write(canvas_id, commands)
            return self.public(command)

    def claim(self, canvas_id, client_id):
        with self.lock:
            self.clients[canvas_id] = time.time()
            commands = self.read(canvas_id)
            # 已领取的操作永不自动重投，防止浏览器关闭后重复付费。
            command = next((x for x in commands if x['status'] == 'queued'), None)
            if command:
                command.update(status='running', client_id=client_id, claim_token=secrets.token_hex(24), started_at=time.time())
                self.write(canvas_id, commands)
                return {**self.public(command), 'claim_token': command['claim_token']}
            return None

    def complete(self, canvas_id, command_id, payload):
        if payload.status not in {'succeeded', 'failed'}:
            raise HTTPException(400, '结果状态必须为 succeeded 或 failed')
        with self.lock:
            commands = self.read(canvas_id)
            command = next((x for x in commands if x['id'] == command_id), None)
            if not command:
                raise HTTPException(404, '命令不存在')
            if command.get('client_id') != payload.client_id or not secrets.compare_digest(command.get('claim_token', ''), payload.claim_token):
                raise HTTPException(409, '命令属于其他画布客户端')
            if command['status'] in {'succeeded', 'failed'}:
                return self.public(command)
            command.update(status=payload.status, result=payload.result, error=payload.error, completed_at=time.time())
            self.write(canvas_id, commands)
            return self.public(command)

    def start_backend(self, canvas_id, command_id):
        """仅将排队命令交给服务端；running 命令永不自动重投。"""
        with self.lock:
            commands = self.read(canvas_id)
            command = next((x for x in commands if x['id'] == command_id), None)
            if not command:
                raise HTTPException(404, '命令不存在')
            if command['status'] != 'queued':
                return self.public(command)
            command.update(status='running', executor='server', started_at=time.time())
            self.write(canvas_id, commands)
            return self.public(command)

    def complete_backend(self, canvas_id, command_id, status, result=None, error='', error_status=None):
        if status not in {'succeeded', 'failed'}:
            raise HTTPException(400, '结果状态必须为 succeeded 或 failed')
        with self.lock:
            commands = self.read(canvas_id)
            command = next((x for x in commands if x['id'] == command_id), None)
            if not command:
                raise HTTPException(404, '命令不存在')
            if command['status'] in {'succeeded', 'failed'}:
                return self.public(command)
            command.update(status=status, result=result or {}, error=error or '', completed_at=time.time())
            if error_status is not None:
                command['error_status'] = int(error_status)
            self.write(canvas_id, commands)
            return self.public(command)


@lru_cache(maxsize=2)
def local_addresses(time_bucket):
    """识别服务器自身地址；UDP connect 只查询路由，不发送数据。"""
    addresses = {'127.0.0.1', '::1'}
    try:
        addresses.update(item[4][0].split('%')[0] for item in socket.getaddrinfo(socket.gethostname(), None))
    except OSError:
        pass
    for family, target in [(socket.AF_INET, ('192.0.2.1', 9)), (socket.AF_INET6, ('2001:db8::1', 9))]:
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as sock:
                sock.connect(target)
                addresses.add(sock.getsockname()[0].split('%')[0])
        except OSError:
            pass
    return addresses


def is_local_client(host):
    if host == 'testclient':
        return True
    try:
        address = ipaddress.ip_address(host.split('%')[0])
        address = getattr(address, 'ipv4_mapped', None) or address
        return address.is_loopback or str(address) in local_addresses(int(time.time() // 30))
    except ValueError:
        return False


def create_agent_router(root, load_canvas, executor=None):
    mailbox = AgentMailbox(Path(root) / 'data' / 'agent_commands')
    router = APIRouter(prefix='/api/agent', tags=['Canvas Agent'])
    backend_executor = getattr(executor, 'execute', executor) if executor is not None else None
    guard_owner = executor if getattr(executor, 'supports_canvas_revision_guard', False) else getattr(executor, '__self__', None)
    supports_canvas_revision_guard = bool(getattr(guard_owner, 'supports_canvas_revision_guard', False))
    backend_tasks = {}

    def schedule_backend(canvas_id, command):
        if backend_executor is None or command.get('status') != 'queued':
            return command
        started = mailbox.start_backend(canvas_id, command['id'])
        if started.get('status') != 'running':
            return started

        async def run_backend():
            try:
                result = backend_executor(canvas_id, command['action'], command.get('args') or {}, command['request_id'])
                if inspect.isawaitable(result):
                    result = await result
                return mailbox.complete_backend(canvas_id, command['id'], 'succeeded', result=result if isinstance(result, dict) else {'value': result})
            except BaseException as exc:
                detail = getattr(exc, 'detail', None) or str(exc) or exc.__class__.__name__
                error = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False, sort_keys=True)
                try:
                    return mailbox.complete_backend(canvas_id, command['id'], 'failed', error=error,
                                             error_status=getattr(exc, 'status_code', None))
                except Exception:
                    # 原命令已进入 running；不能因为写回异常而创建第二次执行。
                    pass

        task = asyncio.create_task(run_backend())
        backend_tasks[command['id']] = task

        def forget(done):
            backend_tasks.pop(command['id'], None)
            try:
                done.exception()
            except (asyncio.CancelledError, Exception):
                pass

        task.add_done_callback(forget)
        return started

    async def local_request(request: Request):
        host = request.client.host if request.client else ''
        # 允许启动器打开的本机局域网地址，但不把其他电脑等同于本机。
        if not await run_in_threadpool(is_local_client, host):
            raise HTTPException(403, '请在运行画布服务的电脑上连接 Agent；可使用当前本机地址或 127.0.0.1')
        origin = request.headers.get('origin')
        if origin and origin.rstrip('/') != str(request.base_url).rstrip('/'):
            raise HTTPException(403, '不允许跨站操作画布')

    from fastapi import Depends
    router.dependencies.append(Depends(local_request))

    @router.get('/capabilities')
    async def capabilities():
        result = {'protocol_version': 1, 'name': '老胡创意工作台', 'transport': 'http-json',
                'requires_open_canvas': backend_executor is None, 'defaults': '/api/agent/canvases/{canvas_id}/defaults', 'guide': '/api/agent/guide', 'openapi': '/openapi.json',
                'node_index': '/api/agent/canvases/{canvas_id}/nodes',
                'node_context': '/api/agent/canvases/{canvas_id}/nodes/{node_id}',
                'actions': ACTIONS, 'models': '/api/model-capabilities', 'canvases': '/api/canvases',
                'submit': '/api/agent/canvases/{canvas_id}/commands',
                'asset_library': '/api/asset-library', 'asset_group_create': '/api/asset-library/categories',
                'asset_move': '/api/asset-library/items/move',
                'idempotency': '同一画布中 request_id 永久去重；超时查询原命令，不能重新提交付费运行。'}
        result['node_query'] = '/api/agent/canvases/{canvas_id}/nodes/query'
        if 'update_nodes' not in getattr(guard_owner, 'CONTENT_WRITE_ACTIONS', ()):
            result['actions'] = {k: v for k, v in ACTIONS.items() if k != 'update_nodes'}
        if supports_canvas_revision_guard:
            result['content_write_guard'] = {
                    'field': 'args.expected_canvas_revision',
                    'actions': [name for name in CONTENT_WRITE_ACTIONS if name in result['actions']],
                    'required_for': [name for name in ('update_nodes', 'import_music_mv') if name in result['actions']],
                    'read_from': ['node_index.canvas_revision', 'node_context.canvas_revision'],
                    'distinct_from': 'update_node.args.expected_revision checks node.creationRevision',
                    'server_enforced': True,
                    'legacy_optional': True,
                    'command_status': 'failed',
                    'stale_error_status': 409,
                }
        return result

    @router.get('/guide', response_class=PlainTextResponse)
    async def guide():
        return (Path(root) / 'static' / 'agent-guide.md').read_text(encoding='utf-8')

    @router.get('/canvases/{canvas_id}/defaults')
    def defaults(canvas_id: str):
        from canvas_core.hypit_config import CANVAS_SETTINGS_CANVAS_ID, canvas_port_sources
        from studio_modules import RESERVED_SETTINGS_CANVAS_IDS
        load_canvas(canvas_id)
        if canvas_id in RESERVED_SETTINGS_CANVAS_IDS:
            return {"canvas_id": canvas_id, "defaults": {}, "source_canvas_id": None}
        graph = load_canvas(CANVAS_SETTINGS_CANVAS_ID)
        from studio_execution import canvas_model_defaults
        entries = {}
        for slot, (port, source) in canvas_port_sources(graph).items():
            entries[slot] = {"output_node_id": port["id"], "source_node_id": source["id"],
                             "source_type": source["type"]}
            entries[slot].update(canvas_model_defaults(source))
        return {"canvas_id": canvas_id, "source_canvas_id": CANVAS_SETTINGS_CANVAS_ID,
                "source_revision": graph.get("revision"), "defaults": entries}

    @router.get('/canvases/{canvas_id}/nodes')
    async def node_index(canvas_id: str):
        canvas = await run_in_threadpool(load_canvas, canvas_id)
        return {'canvas_id': canvas_id, 'canvas_revision': _canvas_revision(canvas), 'nodes': [
            {key: node[key] for key in ('id', 'displayNumber', 'title', 'type', 'creationRevision') if key in node}
            for node in canvas.get('nodes') or []]}

    @router.post('/canvases/{canvas_id}/nodes/query')
    def query_nodes(canvas_id: str, query: NodeQuery):
        from canvas_core.creation_records import creation_record
        fields = set(query.fields) | {'id'}
        if fields - NODE_QUERY_FIELDS:
            raise HTTPException(422, {'unknown_fields': sorted(fields - NODE_QUERY_FIELDS)})
        requested = set(query.node_ids)
        if len(requested) != len(query.node_ids):
            raise HTTPException(422, 'node_ids 中的节点不能重复')
        graph = load_canvas(canvas_id)
        selected = {}
        parents = {}
        for node in graph.get('nodes') or []:
            if node['id'] in requested:
                selected[node['id']] = node
            if 'group_ids' in fields and node.get('type') == 'smart-group':
                for member in node.get('items') or []:
                    if isinstance(member, str) and member in requested:
                        parents.setdefault(member, []).append(node['id'])
        missing = requested - selected.keys()
        if missing:
            raise HTTPException(404, {'missing_node_ids': sorted(missing)})
        nodes = []
        for node_id in query.node_ids:
            node = selected[node_id]
            row = creation_record(node, fields=fields)
            for key in ('id', 'displayNumber', 'creationRevision', 'x', 'y', 'w', 'h', 'images', 'production', 'sourceRef'):
                if key in fields and key in node:
                    row[key] = node[key]
            if 'items' in fields and node.get('type') == 'smart-group':
                row['items'] = node.get('items') or []
            if 'group_ids' in fields:
                row['group_ids'] = parents.get(node_id, [])
            nodes.append(row)
        result = {'canvas_id':canvas_id, 'canvas_revision':_canvas_revision(graph), 'nodes':nodes}
        if query.include_connections:
            result['connections'] = [c for c in graph.get('connections') or []
                                     if c.get('from') in requested or c.get('to') in requested]
        return result

    @router.get('/canvases/{canvas_id}/nodes/{node_id}')
    async def node_context(canvas_id: str, node_id: str):
        canvas = await run_in_threadpool(load_canvas, canvas_id)
        node = next((n for n in canvas.get('nodes') or [] if n.get('id') == node_id), None)
        if node is None:
            raise HTTPException(404, '节点不存在')
        # 完整返回当前内容；历史任务和其他段正文不会挤占 Agent 上下文。
        from canvas_core.creation_records import creation_record
        context = creation_record(node)
        context.update({key: node[key] for key in ('id', 'displayNumber', 'creationRevision', 'images', 'items', 'activeResultVersion', 'production', 'scriptPart', 'sourceRef', 'x', 'y', 'w', 'h', 'creationTemplateNodeId') if key in node})
        return {'canvas_id': canvas_id, 'canvas_revision': _canvas_revision(canvas), 'node': context,
                'connections': [c for c in canvas.get('connections') or [] if node_id in (c.get('from'), c.get('to'))],
                'source': 'saved_canvas'}

    @router.get('/canvases/{canvas_id}/commands')
    async def commands(canvas_id: str):
        load_canvas(canvas_id)
        with mailbox.lock:
            items = [mailbox.public(x) for x in mailbox.read(canvas_id)]
        return {'commands': items, 'connected': time.time() - mailbox.clients.get(canvas_id, 0) < 15}

    @router.post('/canvases/{canvas_id}/commands')
    async def submit(canvas_id: str, payload: CommandRequest):
        if payload.action == 'update_nodes' and 'update_nodes' not in getattr(guard_owner, 'CONTENT_WRITE_ACTIONS', ()):
            raise HTTPException(400, '此执行器不支持批量修改')
        await run_in_threadpool(load_canvas, canvas_id)
        command = mailbox.submit(canvas_id, payload)
        if (backend_executor is not None and command.get('status') == 'running'
            and command.get('action') in {'import_script_segments', 'import_music_mv'}):
            active = backend_tasks.get(command['id'])
            if active is not None and not active.done():
                return command
            # Import is a pure, durable graph transaction. Re-running the same
            # request after a lost mailbox response recovers the committed
            # import receipt or performs the transaction under the canvas lock.
            try:
                result = backend_executor(canvas_id, command.get('action'), command.get('args') or {}, command['request_id'])
                if inspect.isawaitable(result):
                    result = await result
                return mailbox.complete_backend(canvas_id, command['id'], 'succeeded',
                    result=result if isinstance(result, dict) else {'value': result})
            except BaseException as exc:
                detail = getattr(exc, 'detail', None) or str(exc) or exc.__class__.__name__
                error = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False, sort_keys=True)
                return mailbox.complete_backend(canvas_id, command['id'], 'failed', error=error,
                    error_status=getattr(exc, 'status_code', None))
        response = schedule_backend(canvas_id, command)
        if payload.action == 'update_nodes':
            task = backend_tasks.get(command['id'])
            if task is not None:
                completed = await asyncio.shield(task)
                if completed is not None:
                    response = completed
            return {key: value for key, value in response.items() if key != 'args'}
        return response

    @router.get('/canvases/{canvas_id}/commands/{command_id}')
    async def command(canvas_id: str, command_id: str):
        with mailbox.lock:
            item = next((x for x in mailbox.read(canvas_id) if x['id'] == command_id), None)
        if not item:
            raise HTTPException(404, '命令不存在')
        return mailbox.public(item)

    @router.post('/canvases/{canvas_id}/claim')
    async def claim(canvas_id: str, payload: ClaimRequest):
        if backend_executor is not None:
            raise HTTPException(410, '服务端已执行 Agent 命令，浏览器不得 claim')
        load_canvas(canvas_id)
        return {'command': mailbox.claim(canvas_id, payload.client_id)}

    @router.post('/canvases/{canvas_id}/commands/{command_id}/complete')
    async def complete(canvas_id: str, command_id: str, payload: CompleteRequest):
        if backend_executor is not None:
            raise HTTPException(410, '服务端已执行 Agent 命令，浏览器不得 complete')
        return mailbox.complete(canvas_id, command_id, payload)

    return router
