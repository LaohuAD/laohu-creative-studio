import asyncio
import copy
import json
from urllib.parse import quote
import unittest
from threading import RLock

from studio_execution import StudioExecution, input_media, request_for


class Store:
    def __init__(self):
        self.tasks = {}
    def get_canvas_task(self, key):
        return copy.deepcopy(self.tasks.get(key))
    def create_canvas_task(self, task):
        self.tasks[task['id']] = copy.deepcopy(task)
    def update_canvas_task(self, key, **changes):
        self.tasks[key].update(copy.deepcopy(changes))


class ExecutionTests(unittest.IsolatedAsyncioTestCase):
    def test_legacy_result_wire_and_mention_keep_the_verified_image(self):
        source = {'id': 'src', 'type': 'smart-image-generator', 'images': [{'kind': 'image', 'url': '/latest'}],
                  'resultVersions': [{'id': 'legacy:old', 'images': [{'kind': 'image', 'url': '/pinned'}]}]}
        node = {'id': 'dest', 'type': 'smart-image-generator', 'runSettings': {'provider_id': 'p', 'model': 'm'},
                'promptDraftHtml': 'Use <span class="mention-image-token" data-kind="image" data-source-node-id="src" '
                                   'data-image-index="1" data-url="/pinned"></span>'}
        edge = {'from': 'src', 'to': 'dest', 'kind': 'input', 'sourceVersionId': 'legacy:old',
                'sourceMediaKey': 'node:old:0'}
        canvas = {'nodes': [source, node], 'connections': [edge]}
        self.assertEqual([ref['url'] for ref in request_for(canvas, node)['references']], ['/pinned'])
        edge['sourceMediaKey'] = 'node:different:0'
        self.assertEqual(input_media(canvas, node), [])
        with self.assertRaisesRegex(ValueError, '没有当前可用的媒体'):
            request_for(canvas, node)
        edge['sourceVersionId'] = 'legacy:missing'
        with self.assertRaisesRegex(ValueError, '历史版本不存在'):
            input_media(canvas, node)

    def test_named_music_input_stays_out_of_prompt_and_overrides_local_value(self):
        node = {'id': 'song', 'type': 'smart-music-generator',
                'runSettings': {'musicProvider': 'ai-money', 'musicModel': 'flowmusic-generation',
                                'capabilityParameters': {'flowmusic-generation': {'lyrics': 'older local text', 'title': 'Night'}}}}
        source = {'id': 'source', 'type': 'smart-material',
                  'images': [{'kind': 'text', 'text': 'Quiet stars above.'}]}
        canvas = {'nodes': [source, node], 'connections': [
            {'kind': 'input', 'from': 'source', 'to': 'song',
             'targetFieldKey': 'model-text::ai-money::flowmusic-generation::lyrics'},
        ]}
        profile = {'parameters': {'lyrics': {'type': 'text'}, 'title': {'type': 'text'}}}
        request = request_for(canvas, node, model_profile=profile)
        self.assertEqual(request['prompt'], '')
        self.assertEqual(request['parameters'], {'lyrics': 'Quiet stars above.', 'title': 'Night'})
        self.assertEqual(request['input_counts']['prompt'], 0)
        self.assertEqual(node['runSettings']['capabilityParameters']['flowmusic-generation']['lyrics'], 'older local text')
        source['images'] = []
        with self.assertRaisesRegex(ValueError, '连接的节点还没有文本'):
            request_for(canvas, node, model_profile=profile)

    def test_inline_model_text_mentions_resolve_only_in_their_fields(self):
        node = {'id': 'video', 'type': 'smart-video-generator', 'promptDraftText': 'Sunset',
                'runSettings': {'videoProvider': 'rh', 'videoModel': 'wan', 'capabilityParameters': {
                    'wan': {'negative_prompt': 'Avoid @{text:src}', 'description': '@{text:src} twice @{text:src}'}}}}
        source = {'id': 'src', 'type': 'smart-material', 'images': [{'kind': 'text', 'text': 'blur'}]}
        canvas = {'nodes': [node, source], 'connections': [{'kind': 'input', 'from': 'src', 'to': 'video'}]}
        profile = {'parameters': {key: {'type': 'text'} for key in ('negative_prompt', 'description')}}
        def request():
            return request_for(canvas, node, model_profile=profile)
        self.assertEqual(request()['prompt'], 'Sunset')
        self.assertEqual(request()['parameters'], {'negative_prompt': 'Avoid blur', 'description': 'blur twice blur'})
        node['promptDraftHtml'] = '<span class="mention-image-token" data-kind="text" data-source-node-id="src" data-node-id="src" data-text="old">ref</span>'
        source['images'][0]['text'] = 'watermark'
        self.assertEqual(request()['prompt'], 'watermark')
        self.assertEqual(request()['parameters']['negative_prompt'], 'Avoid watermark')
        source['images'].append({'kind': 'text', 'text': 'second item', 'resultId': 'r:2'})
        params = node['runSettings']['capabilityParameters']['wan']
        params['negative_prompt'] = '@{text[i=1]:src} / @{text[i=0]:src}'
        self.assertEqual(request()['parameters']['negative_prompt'], 'second item / watermark')
        canvas['connections'][0]['sourceResultId'] = 'r:2'
        params['negative_prompt'] = '@{text[r=r%3A2]:src}'
        self.assertEqual(request()['parameters']['negative_prompt'], 'second item')
        for missing in ('result', 'edge'):
            if missing == 'result':
                source['images'].clear()
            else:
                source['images'].append({'kind': 'text', 'text': 'watermark'})
                canvas['connections'].clear()
            with self.assertRaisesRegex(ValueError, '未连接或为空'):
                request()

    def test_model_field_media_bindings_use_live_inputs_and_attachments(self):
        def marker(ref):
            return '@{ref:' + quote(json.dumps(ref), safe='') + '}'
        params = {'style': ' '.join([marker({'nodeId': 'src', 'index': 0, 'kind': 'image'}),
                                    marker({'asset': {'kind': 'video', 'url': '/clip.mp4'}}),
                                    marker({'asset': {'kind': 'audio', 'url': '/audio.wav'}})]),
                  'lyrics': marker({'asset': {'kind': 'text', 'text': 'verse'}})}
        node = {'id': 'n', 'type': 'smart-music-generator', 'promptDraftText': 'compose',
                'runSettings': {'musicProvider': 'test', 'musicModel': 'music',
                                'capabilityParameters': {'music': params}}}
        source = {'id': 'src', 'images': [{'kind': 'image', 'url': '/live.jpg'}]}
        canvas = {'nodes': [source, node], 'connections': [{'from': 'src', 'to': 'n', 'kind': 'input'}]}
        profile = {'parameters': {k: {'type': 'text'} for k in params}}
        req = request_for(canvas, node, model_profile=profile)
        self.assertEqual(req['parameters'], {'style': '@图片1 @视频1 @音频1', 'lyrics': 'verse'})
        self.assertEqual(req['inputs'], {'prompt': 'compose', 'reference': ['/live.jpg'],
                                        'source_video': ['/clip.mp4'], 'reference_audio': ['/audio.wav']})
        params['style'] += ' ' + marker({'asset': {'kind': 'image', 'url': '/extra.jpg'}})
        node['inputRefOrder'] = ['url|/extra.jpg', 'src|0']
        req = request_for(canvas, node, model_profile=profile)
        self.assertEqual(req['inputs']['reference'], ['/extra.jpg', '/live.jpg'])
        self.assertEqual(req['parameters']['style'], '@图片2 @视频1 @音频1 @图片1')
        params['style'] = marker({'nodeId': 'src', 'index': 0, 'kind': 'image'})
        source['images'][0]['url'] = '/updated.jpg'
        self.assertEqual(request_for(canvas, node, model_profile=profile)['inputs']['reference'], ['/updated.jpg'])
        canvas['connections'].clear()
        with self.assertRaisesRegex(ValueError, '引用不可用'):
            request_for(canvas, node, model_profile=profile)

    async def asyncSetUp(self):
        self.canvas = {'id': 'project', 'nodes': [{'id': 'a', 'type': 'smart-image-generator',
                       'title': '人物', 'promptDraftText': 'portrait', 'creationId': 'shared',
                       'creationOwnerNodeId': 'a', 'runSettings': {'provider_id': 'fake', 'model': 'm'}}], 'connections': []}
        self.store = Store()
        self.calls = 0
        self.gate = asyncio.Event()
        async def preflight(*args):
            return {'run_id': 'run'}
        async def generate(request):
            self.calls += 1
            await self.gate.wait()
            return {'images': ['/api/results/result']}
        async def collect(*args):
            return [{'kind': 'image', 'url': '/api/results/result'}]
        async def notify(*args):
            pass
        self.service = StudioExecution(load_canvas=lambda _: copy.deepcopy(self.canvas), save_canvas=self.save,
            lock=RLock(), storage=self.store, preflight=preflight, generate=generate, collect=collect, notify=notify)

    def save(self, canvas):
        self.canvas = copy.deepcopy(canvas)

    async def finish(self):
        self.gate.set()
        await asyncio.gather(*list(self.service.handles.values()))

    async def test_result_collection_failure_has_local_ids_without_repeating_generation(self):
        async def no_space(*args):
            raise OSError(28, "private path")

        self.service.collect = no_space
        receipt = await self.service.submit(self.canvas, self.canvas['nodes'][0], 'save-failure')
        await self.finish()
        task_id = receipt['task_ids'][0]
        error = self.store.get_canvas_task(task_id)['error']
        self.assertIn('收集生成结果：磁盘空间不足', error)
        self.assertIn('本地任务编号：' + task_id, error)
        self.assertIn('运行编号：run', error)
        self.assertNotIn('private path', error)
        self.assertEqual(self.calls, 1)

    async def test_shared_results_publish_and_replay_never_resubmits(self):
        self.canvas['nodes'].append({**copy.deepcopy(self.canvas['nodes'][0]), 'id': 'b'})
        result = await self.service.submit(self.canvas, self.canvas['nodes'][0], 'one')
        repeat = await self.service.submit(self.canvas, self.canvas['nodes'][0], 'one')
        self.assertEqual(result['task_ids'], repeat['task_ids'])
        await self.finish()
        self.assertEqual(self.calls, 1)
        for node in self.canvas['nodes']:
            self.assertEqual(node['images'][0]['url'], '/api/results/result')
            self.assertEqual(len(node['resultVersions']), 1)

    async def test_task_metadata_callback_is_persisted_server_side(self):
        self.service.task_metadata = lambda canvas, node, request: {
            'hypit_source_node_id': node['id'],
            'hypit_source_recipe_fingerprint': 'a' * 64,
            'hypit_supported_output_slots': ['image'],
        }
        result = await self.service.submit(self.canvas, self.canvas['nodes'][0], 'metadata')
        task = self.store.get_canvas_task(result['task_ids'][0])
        self.assertEqual(task['hypit_source_node_id'], 'a')
        self.assertEqual(task['hypit_source_recipe_fingerprint'], 'a' * 64)
        self.assertEqual(task['hypit_supported_output_slots'], ['image'])
        await self.finish()

    async def test_copy_run_forks_and_edit_during_run_keeps_new_recipe(self):
        self.canvas['nodes'].append({**copy.deepcopy(self.canvas['nodes'][0]), 'id': 'b'})
        await self.service.submit(self.canvas, self.canvas['nodes'][1], 'two')
        self.assertNotEqual(self.canvas['nodes'][1]['creationId'], 'shared')
        self.canvas['nodes'][1]['promptDraftText'] = 'new prompt'
        await self.finish()
        self.assertNotIn('images', self.canvas['nodes'][0])
        self.assertNotIn('images', self.canvas['nodes'][1])
        self.assertEqual(self.canvas['nodes'][1]['creationTasks'][0]['runStatus'], 'succeeded')

    async def test_cancel_is_scoped_and_not_replayed(self):
        result = await self.service.submit(self.canvas, self.canvas['nodes'][0], 'three')
        await asyncio.sleep(0)
        with self.assertRaises(ValueError):
            await self.service.cancel({'id': 'other'}, self.canvas['nodes'][0], result['task_ids'][0])
        await self.service.cancel(self.canvas, self.canvas['nodes'][0], result['task_ids'][0])
        self.assertEqual(self.store.tasks[result['task_ids'][0]]['status'], 'cancelled')
        self.assertFalse(self.service.handles)

    def test_story_is_not_input_and_manual_references_are_supported(self):
        self.canvas['nodes'].append({'id': 'script', 'images': [{'kind': 'text', 'text': 'excluded'}]})
        self.canvas['connections'] = [{'from': 'script', 'to': 'a', 'kind': 'story'}]
        node = self.canvas['nodes'][0]
        node['manualInputRefs'] = [{'kind': 'image', 'url': '/api/results/reference'}]
        self.assertEqual(len(input_media(self.canvas, node)), 1)
        request = request_for(self.canvas, node)
        self.assertEqual(request['prompt'], 'portrait')
        self.assertEqual(request['inputs']['reference'], ['/api/results/reference'])

    def test_source_media_key_selects_stable_result_reference(self):
        self.canvas['nodes'].append({
            'id': 'source',
            'images': [
                {'kind': 'image', 'url': '/api/results/one', 'resultId': 'result-one'},
                {'kind': 'image', 'url': '/api/results/two', 'resultId': 'result-two'},
            ],
        })
        self.canvas['connections'] = [{
            'from': 'source',
            'to': 'a',
            'kind': 'input',
            'sourceMediaKey': 'result:result-two',
        }]

        refs = input_media(self.canvas, self.canvas['nodes'][0])

        self.assertEqual([item['url'] for item in refs], ['/api/results/two'])


if __name__ == '__main__':
    unittest.main()
