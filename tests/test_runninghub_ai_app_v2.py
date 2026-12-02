"""AI 应用资料与执行协议的双站点回归；全部使用隔离响应，不提交收费任务。"""
import copy
import asyncio
import json
import unittest
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import main
from studio_app_execution import StudioAppExecution
from canvas_core.headless_canvas import HeadlessCanvas
from threading import RLock
from studio_execution import recipe, stable
from project_storage import ProjectStorage
from fastapi import FastAPI
from fastapi.testclient import TestClient
from studio_connection import create_connection_router, capability_usage_guide


APP = '2118720065746071553'
FIELD = {'nodeId': '7', 'fieldName': 'value', 'fieldType': 'STRING', 'fieldValue': '原文'}


def response(payload, status=200):
    r = MagicMock(status_code=status)
    r.json.return_value = payload
    return r


class RunningHubAIAppV2Tests(unittest.IsolatedAsyncioTestCase):
    def context(self, region, client):
        provider = {'id': 'runninghub', 'rh_region': region,
                    'base_url': 'https://www.runninghub.' + ('ai' if region == 'global' else 'cn')}
        ctx = MagicMock(__aenter__=AsyncMock(return_value=client), __aexit__=AsyncMock(return_value=False))
        stack = __import__('contextlib').ExitStack()
        stack.enter_context(patch.object(main, 'runninghub_provider', return_value=provider))
        stack.enter_context(patch.object(main, 'runninghub_api_key', return_value=region + '-selected-key'))
        stack.enter_context(patch.object(main, 'runninghub_app_info_key_candidates', return_value=[region + '-selected-key']))
        stack.enter_context(patch.object(main.httpx, 'AsyncClient', return_value=ctx))
        return stack

    async def test_missing_demo_title_is_enriched_from_same_site_without_replacing_inputs(self):
        for region, host in [('global', 'www.runninghub.ai'), ('cn', 'www.runninghub.cn')]:
            with self.subTest(region=region):
                demo_field = {**FIELD, 'description': '待配音文本'}
                detail_field = {**FIELD, 'fieldValue': '另一份默认值'}
                client = MagicMock(get=AsyncMock(return_value=response({'code': 0, 'data': {
                    'webappName': '', 'nodeInfoList': [demo_field], 'curl': 'SECRET'}})),
                    post=AsyncMock(return_value=response({'code': 0, 'data': {
                        'id': APP, 'name': '克隆配音', 'inputNodes': [detail_field],
                        'publishAccess': {'granted': True}, 'owner': {'private': 'SECRET'}}})))
                with self.context(region, client):
                    result = await main.runninghub_app_info(APP, region)
                self.assertEqual(result['data']['webappName'], '克隆配音')
                self.assertEqual(result['data']['nodeInfoList'], [demo_field])
                self.assertEqual(client.post.await_args.args[0], f'https://{host}/api/webapp/detail')
                self.assertNotIn('SECRET', json.dumps(result))

    async def test_title_fallback_rejects_other_app_or_changed_field_contract(self):
        for detail, expected in [
            ({'id': 'other', 'name': '别的应用', 'inputNodes': [FIELD]}, 502),
            ({'id': APP, 'name': '克隆', 'inputNodes': [{**FIELD, 'fieldType': 'AUDIO'}]}, 409),
            ({'id': APP, 'name': '克隆', 'inputNodes': [FIELD], 'publishAccess': {'granted': False}}, 403),
        ]:
            with self.subTest(detail=detail):
                client = MagicMock(get=AsyncMock(return_value=response({'code': 0, 'data': {
                    'webappName': '', 'nodeInfoList': [FIELD]}})),
                    post=AsyncMock(return_value=response({'code': 0, 'data': detail})))
                with self.context('global', client), self.assertRaises(main.HTTPException) as caught:
                    await main.runninghub_app_info(APP, 'global')
                self.assertEqual(caught.exception.status_code, expected)

    async def test_complete_demo_wrong_identity_is_rejected(self):
        client = MagicMock(get=AsyncMock(return_value=response({'code': 0, 'data': {
            'webappId': 'other', 'webappName': '名称', 'nodeInfoList': [FIELD]}})), post=AsyncMock())
        with self.context('global', client), self.assertRaises(main.HTTPException):
            await main.runninghub_app_info(APP, 'global')
        client.post.assert_not_awaited()

    async def test_v2_submit_is_one_request_with_same_site_key_and_exact_values(self):
        for region, host in [('global', 'www.runninghub.ai'), ('cn', 'www.runninghub.cn')]:
            with self.subTest(region=region):
                client = MagicMock(post=AsyncMock(return_value=response({
                    'taskId': '12345', 'status': 'RUNNING', 'errorCode': '', 'results': None})))
                values = [{'nodeId': '7', 'fieldName': 'value', 'fieldValue': '台词'}]
                with self.context(region, client), patch.object(main, 'runninghub_entry_config_from_model',
                        return_value={'fields': [FIELD]}):
                    result = await main.runninghub_submit(main.RunningHubSubmitRequest(
                        webappId=APP, nodeInfoList=values, region=region, apiVersion='v2'))
                self.assertEqual(result['data']['taskId'], '12345')
                self.assertEqual(result['data']['apiVersion'], 'v2')
                client.post.assert_awaited_once()
                call = client.post.await_args
                self.assertEqual(call.args[0], f'https://{host}/openapi/v2/run/ai-app/{APP}')
                self.assertEqual(call.kwargs['headers']['Authorization'], 'Bearer ' + region + '-selected-key')
                self.assertEqual(call.kwargs['json']['nodeInfoList'], values)
                self.assertNotIn('apiKey', call.kwargs['json'])
                self.assertNotIn('webappId', call.kwargs['json'])
                self.assertNotIn('retainSeconds', call.kwargs['json'])

    async def test_v2_submission_error_does_not_replay_legacy_or_change_credentials(self):
        for r in [response({'errorCode': 'AUTH_FAILED', 'errorMessage': '拒绝访问', 'taskId': ''}),
                  response({}, 503)]:
            client = MagicMock(post=AsyncMock(return_value=r))
            with self.context('global', client), patch.object(main, 'runninghub_entry_config_from_model',
                    return_value={'fields': [FIELD]}), self.assertRaises(main.HTTPException):
                await main.runninghub_submit(main.RunningHubSubmitRequest(webappId=APP, apiVersion='v2'))
            client.post.assert_awaited_once()

    async def test_v2_query_normalizes_states_and_does_not_submit(self):
        for region in ['global', 'cn']:
            for state in ['QUEUED', 'RUNNING', 'SUCCESS', 'FAILED', 'CANCELLED']:
                with self.subTest(region=region, state=state):
                    client = MagicMock(post=AsyncMock(return_value=response({
                        'taskId': '12345', 'status': state, 'errorCode': 'MODEL_ERROR' if state == 'FAILED' else '',
                        'errorMessage': '执行出错' if state == 'FAILED' else '', 'results': []})))
                    with self.context(region, client):
                        result = await main.runninghub_query('12345', region=region, apiVersion='v2')
                    self.assertEqual(result['data']['status'], state)
                    self.assertTrue(client.post.await_args.args[0].endswith('/openapi/v2/query'))
                    self.assertEqual(client.post.await_args.kwargs['json'], {'taskId': '12345'})
                    client.post.assert_awaited_once()

    async def test_v2_query_error_is_not_reported_as_running_or_empty_success(self):
        client = MagicMock(post=AsyncMock(return_value=response({
            'status': '', 'taskId': '', 'errorCode': '1007', 'errorMessage': '任务不存在'})))
        with self.context('global', client), self.assertRaises(main.HTTPException):
            await main.runninghub_query('12345', region='global', apiVersion='v2')
        client.post.assert_awaited_once()

    async def test_query_uses_the_key_captured_at_request_start(self):
        client = MagicMock(post=AsyncMock(return_value=response({
            'taskId': '12345', 'status': 'RUNNING', 'errorCode': '', 'results': []})))
        with self.context('global', client), patch.object(main, 'runninghub_api_key',
                side_effect=['original-selected-key', 'changed-key']) as key:
            await main.runninghub_query('12345', region='global', apiVersion='v2')
        self.assertEqual(client.post.await_args.kwargs['headers']['Authorization'], 'Bearer original-selected-key')
        key.assert_called_once()

    async def test_v2_text_result_survives_normalization(self):
        client = MagicMock(post=AsyncMock(return_value=response({'taskId': '12345', 'status': 'SUCCESS',
            'errorCode': '', 'results': [{'outputType': 'txt', 'text': '真实文本结果', 'nodeId': '4'}]})))
        with self.context('global', client):
            result = await main._runninghub_query('12345', region='global', apiVersion='v2', strict=True)
        self.assertEqual(result['data']['text'], '真实文本结果')
        self.assertEqual(result['data']['urls'], [])

    async def test_v2_structured_failure_reason_is_kept(self):
        client = MagicMock(post=AsyncMock(return_value=response({'taskId': '12345', 'status': 'FAILED',
            'errorCode': 'MODEL_FAILED', 'errorMessage': '',
            'failedReason': {'exception_message': '参考音频解码失败'}, 'results': []})))
        with self.context('global', client):
            result = await main.runninghub_query('12345', region='global', apiVersion='v2')
        self.assertIn('参考音频解码失败', result['data']['failReason'])

    def test_browser_poll_pins_submit_site_key_choice_and_protocol(self):
        source = (Path(__file__).resolve().parents[1] / 'static/js/smart-canvas.js').read_text()
        function = source[source.index('async function submitAndPollRunningHub('):
                          source.index('async function runLegacyRunningHubWorkflowGeneration(')]
        script = r'''
const assert = require('node:assert/strict');
const settings = {rhRegion:'global', rhPayment:'free'};
const calls = [];
const sleep = async()=>{};
const executionResultAbortSignal=()=>undefined;
const throwIfCanvasRunCancelled=()=>{};
const runningHubRegion=s=>s.rhRegion;
const submitCanvasRun=async()=>{settings.rhRegion='cn';settings.rhPayment='wallet';};
const processCanvasRun=async()=>{};
const finishCanvasRun=async()=>{};
const resultMediaUrls=x=>x;
const tr=x=>x;
const runningHubPayloadError=()=>new Error('Unexpected error');
const fetch=async(url,options)=>{
  calls.push({url,options});
  const data=calls.length===1 ? {success:true,data:{taskId:'12345',apiVersion:'v2'}}
    : {success:true,data:{status:'SUCCESS',urls:['/api/results/audio']}};
  return {ok:true,clone(){return this},json:async()=>data};
};
''' + function + r'''
(async()=>{
 await submitAndPollRunningHub('/api/runninghub/submit',
  {region:'global',useWallet:false,apiVersion:'v2'},settings,null);
 assert.equal(calls.length,2);
 assert.match(calls[1].url,/region=global/);
 assert.match(calls[1].url,/useWallet=0/);
 assert.match(calls[1].url,/apiVersion=v2/);
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
        completed = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    async def test_v2_upload_uses_bearer_and_returns_vendor_filename(self):
        client = MagicMock(post=AsyncMock(return_value=response({'code': 0, 'message': 'success',
            'data': {'fileName': 'openapi/reference.wav', 'download_url': 'https://example.com/ref.wav'}})))
        with self.context('cn', client), patch.object(main, 'runninghub_local_asset_path', return_value=__file__):
            result = await main.runninghub_upload_asset(main.RunningHubUploadAssetRequest(
                url='/api/materials/test', region='cn', apiVersion='v2'))
        call = client.post.await_args
        self.assertEqual(call.args[0], 'https://www.runninghub.cn/openapi/v2/media/upload/binary')
        self.assertNotIn('data', call.kwargs)
        self.assertEqual(result['data']['fileName'], 'openapi/reference.wav')

    async def test_studio_query_defaults_old_requests_to_legacy_and_pins_new_version(self):
        with patch.object(main, '_runninghub_query', new=AsyncMock(return_value={})) as query:
            await main.studio_runninghub_query('old', {'region': 'cn'})
            await main.studio_runninghub_query('new', {'region': 'global', 'api_version': 'v2'})
        self.assertEqual(query.await_args_list[0].kwargs.get('apiVersion'), 'legacy')
        self.assertEqual(query.await_args_list[1].kwargs.get('apiVersion'), 'v2')

    def service(self, **kwargs):
        return StudioAppExecution(load_canvas=lambda _: None, save_canvas=lambda _: None,
            lock=MagicMock(), storage=MagicMock(), preflight=lambda *_: {}, collect=lambda *_: [],
            notify=lambda *_: None, poll_interval=0, **kwargs)

    async def test_new_app_request_pins_v2_before_preflight_and_storage(self):
        node = {'id': 'app', 'type': 'smart-ai-app', 'images': [],
                'runSettings': {'rhAppId': APP, 'rhFields': [FIELD], 'rhRegion': 'cn'}}
        canvas = {'id': 'fixture', 'nodes': [node], 'connections': []}
        request = await self.service()._prepare_request(canvas, node, 'operation')
        self.assertEqual(request['api_version'], 'v2')
        self.assertEqual(request['platform_request']['apiVersion'], 'v2')

    async def test_upstream_cancel_is_not_a_retryable_generation_failure(self):
        service = self.service(runninghub_submit=AsyncMock(return_value={'taskId': '12345'}),
                               runninghub_query=AsyncMock(return_value={'status': 'CANCELLED'}))
        with self.assertRaises(asyncio.CancelledError):
            await service._run_runninghub({'kind': 'ai_application', 'fields': [], 'platform_request': {}})

    def test_browser_and_agent_preserve_backend_generation_identity(self):
        node = {'id': 'app', 'type': 'smart-ai-app', 'creationId': 'accepted',
                'creationOwnerNodeId': 'app', 'creationRevision': 1, 'creationInputBinding': [],
                'runSettings': {'rhAppId': APP}, 'promptDraftText': ''}
        node['creationSignature'] = stable(recipe(node))
        agent_node = copy.deepcopy(node)
        executor = HeadlessCanvas(lambda _: None, lambda _: None, RLock(), lambda *_: None,
                                  lambda *_: None, lambda *_: {})
        executor._reconcile({'nodes': [agent_node], 'connections': []})
        self.assertEqual(agent_node['creationId'], 'accepted')
        node['runSettings']['videoTempShLinks'] = []
        script = "const C=require('./static/js/canvas-creation.js');let n=" + json.dumps(node) + ";C.reconcile([n],()=> 'changed',[]);console.log(JSON.stringify(n));"
        result = subprocess.run(['node', '-e', script], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['creationId'], 'accepted')

    def test_empty_new_fields_keep_legacy_browser_recipe_compatible(self):
        node = {'id': 'app', 'type': 'smart-ai-app', 'runSettings': {'rhAppId': APP, 'videoTempShLinks': []}}
        # 固定的旧客户端配方契约；新加入但为空的字段不能令已打开的页面重建作品身份。
        legacy = {key: copy.deepcopy(node.get(key, default)) for key, default in (
            ('type', ''), ('runSettings', {}), ('promptDraftText', ''), ('manualInputRefs', []),
            ('blockedInputRefs', []), ('inputRefOrder', []), ('creationInputBinding', []))}
        self.assertEqual(stable(recipe(node)), stable(legacy))

    async def test_browser_empty_cache_does_not_orphan_successful_background_audio(self):
        node = {'id': 'app', 'type': 'smart-ai-app', 'creationId': 'accepted',
                'creationInputBinding': [], 'runSettings': {'rhAppId': APP}, 'images': []}
        task = {'id': 'job', 'creationType': 'smart-ai-app', 'creationId': 'accepted',
                'creationSignature': stable(recipe(node))}
        # 浏览器保存会补这个空缓存字段；它不是音频应用的输入变化。
        node['runSettings']['videoTempShLinks'] = []
        canvas = {'id': 'fixture', 'nodes': [node], 'connections': []}
        service = self.service()
        service.lock = RLock()
        service.load = lambda _: canvas
        await service._transition('fixture', task, 'succeeded',
                                  media=[{'kind': 'audio', 'url': '/api/results/audio'}])
        self.assertEqual(len(node['images']), 1)
        self.assertEqual(node['resultVersions'][0]['id'], 'job')

    async def test_result_only_text_is_registered_without_a_project_or_canvas(self):
        temp_root = Path(__file__).resolve().parents[1] / '.cache/tmp'
        temp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temp_root) as directory:
            storage = ProjectStorage(directory)
            with patch.object(main, 'PROJECT_STORAGE', storage), patch.object(main, 'new_canvas',
                    side_effect=AssertionError('只取结果不能新建画布')) as create_canvas:
                result = await main.create_canvas_text_result(main.CanvasTextResultRequest(text='模型独立输出', name='调用结果.md'))
            self.assertTrue(storage.result_path(result['id']).is_file())
            self.assertEqual(len(storage.list_results()), 1)
            self.assertNotIn('source_canvas', storage.get_result(result['id']))
            self.assertFalse((Path(directory) / 'data/studio_projects').exists())
            create_canvas.assert_not_called()



class ModuleCallingBoundaryTests(unittest.TestCase):
    def test_module_calling_document_requires_no_project_lookup_or_creation(self):
        project_lookup = MagicMock(side_effect=AssertionError('模型调用不应读取或创建作品项目'))
        app = FastAPI()
        app.include_router(create_connection_router(project_lookup))
        client = TestClient(app)
        for module in ['canvas', 'article', 'music', 'script', 'novel', 'hypit']:
            for lang in ['zh', 'en']:
                with self.subTest(module=module, lang=lang):
                    result = client.get(f'/api/studio/modules/{module}/calling.md?lang={lang}')
                    self.assertEqual(result.status_code, 200)
                    self.assertIn(f'{module}-settings', result.text)
                    self.assertIn('openapi.json', result.text)
        project_lookup.assert_not_called()

    def test_connected_project_does_not_make_audio_a_project_write(self):
        for lang, phrase in [('zh', '接入项目不扩大写入授权'), ('en', 'Connecting a project does not expand write authorization')]:
            text = capability_usage_guide('article', 'existing-article', 'http://localhost', lang)
            self.assertIn(phrase, text)
            self.assertIn('/api/studio/modules/article/calling.md', text)


if __name__ == '__main__':
    unittest.main()
