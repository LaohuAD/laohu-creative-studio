"""2026-11 laohu contracts: no live or paid provider requests."""
import unittest
from unittest.mock import patch, AsyncMock
import main
from model_capabilities import ai_money_profile_from_model_id, ModelCapabilityError


class LaohuModelRefreshTests(unittest.TestCase):
    def test_image_profiles_have_model_specific_fields(self):
        for model,refs in [('flux-3-image-i2i',10),('krea-v3-i2i',8),('laohu-image-muse',9),('laohu-image-hy-v3.5-preview',5)]:
            with self.subTest(model=model):
                profile=ai_money_profile_from_model_id(model,'image_generation')
                self.assertEqual(profile['inputs']['reference']['max'],refs)
                self.assertEqual(profile['platform']['endpoint'],'/v1/image/generations')
        moss = ai_money_profile_from_model_id('moss-image', 'image_generation')
        self.assertEqual(set(moss['inputs']), {'prompt'})
        self.assertNotIn('reference', moss['request_mapping'])
        low=ai_money_profile_from_model_id('laohu-image-g-v2.6-lowprice','image_generation')
        self.assertEqual(low['parameters']['resolution']['options'],['1k','2k','4k'])
        self.assertEqual(low['parameters']['quality']['options'],['auto','low','medium','high','xhigh','max'])
        self.assertEqual(low['parameters']['output_format']['options'],['png','jpeg','webp'])
        self.assertEqual(low['inputs']['reference']['max'],16)
        self.assertEqual(low['parameters']['count']['min'],1)
        self.assertEqual(low['parameters']['count']['max'],1)

    def test_muse_and_motion_use_native_body_not_seconds(self):
        for model in ('laohu-video-muse','laohu/motion-video'):
            body=main.ai_money_video_request_body(model,'animate',10,capability_parameters={'duration':10,'resolution':'720p'})
            self.assertNotIn('seconds',body)
            self.assertEqual(body['duration'],10)

    def test_kling4_preserves_ordered_reference_fields(self):
        body=main.ai_money_video_request_body('kling-v4-omni','scene',6,image_urls=['a','b'],video_urls=['v'],capability_parameters={'metadata':{'elementIds':['e']}})
        self.assertEqual(body['image_urls'],['a','b'])
        self.assertEqual(body['video_urls'],['v'])
        self.assertNotIn('images',body)
        self.assertNotIn('generate_audio',body.get('metadata',{}))

    def test_doubao2_keeps_metadata_zero_false_and_public_model_id(self):
        body=main.ai_money_audio_request_body('doubao-seed-tts-2.0','hello',capability_parameters={'metadata':{'speaker':'voice','speech_rate':0,'disable_markdown_filter':False}})
        self.assertEqual(body['model'],'doubao-seed-tts-2.0')
        self.assertIs(body['metadata']['disable_markdown_filter'],False)
        self.assertEqual(body['metadata']['speech_rate'],0)

    def test_text_image_support_and_unconfirmed_aliases(self):
        for model in ('laohu-op-5.5','laohu/gm-4-argon','deepseek/deepseek-v4.1-flash'):
            profile=ai_money_profile_from_model_id(model,'text_generation')
            self.assertIn('reference',profile['inputs'])
        for model in ('laohu-hk-5.5','laohu-sn-5.5'):
            profile=ai_money_profile_from_model_id(model,'text_generation')
            self.assertFalse(profile.get('runnable',True))

class LaohuVideoTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_muse_submit_and_poll_share_documented_endpoint(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        client=MagicMock();client.post=AsyncMock()
        response=MagicMock();response.json.return_value={'data':{'id':'test-task','status':'PENDING'}};client.post.return_value=response
        context=MagicMock();context.__aenter__=AsyncMock(return_value=client);context.__aexit__=AsyncMock(return_value=False)
        poll=AsyncMock(return_value={'data':{'status':'SUCCESS','result_url':'https://example.com/result.mp4'}})
        payload=SimpleNamespace(model='laohu-video-muse',prompt='animate',duration=10,images=[],videos=[],audios=[],aspect_ratio='',resolution='',generate_audio=False,return_last_frame=False,seed=None)
        with patch.object(main.httpx,'AsyncClient',return_value=context),patch.object(main,'api_headers',return_value={}),patch.object(main,'wait_for_video_task',poll),patch.object(main,'save_remote_video_to_output',AsyncMock(return_value='/api/results/test')):
            result=await main.generate_ai_money_video(payload,{'id':'ai-money','base_url':'https://api.lao-hu.com'}, {'duration':10,'resolution':'720p'})
        self.assertEqual(client.post.call_args.args[0],'https://api.lao-hu.com/v1/video/generations')
        self.assertEqual(poll.call_args.args[-1],'https://api.lao-hu.com/v1/video/generations')
        self.assertEqual(result['videos'],['/api/results/test'])

class LaohuValidationRefreshTests(unittest.TestCase):
    def test_zero_false_and_cross_field_rejections(self):
        from laohu_protocols import validate_parameters
        validate_parameters('mai-image-2-6', {'width':1536,'height':1024,'web_grounding':False})
        for model,params,counts in [
            ('mai-image-2-6',{'width':1536},{}),
            ('laohu-image-hy-v3.5-preview',{'width':8192,'height':8192},{}),
            ('krea-v3-i2i',{'size':'40*50'},{}),
            ('kling-v4-custom-element',{'reference_type':'image_refer'},{'image':1}),
        ]:
            with self.subTest(model=model), self.assertRaises(ValueError):
                validate_parameters(model,params,counts)

    def test_muse_total_input_bytes_are_enforced(self):
        from model_capabilities import ModelCapabilityRegistry, ModelCapabilityError
        profile=ai_money_profile_from_model_id('laohu-image-muse','image_generation')
        with self.assertRaises(ModelCapabilityError):
            ModelCapabilityRegistry.validate_input_metadata(profile,{'reference':[{'bytes':6*1024*1024},{'bytes':6*1024*1024}]})

    def test_kling_special_operations_do_not_claim_video_results(self):
        for mid in ['kling-v4-custom-voice','kling-v4-custom-element','kling-lip-sync-identify-face','kling-elements-advanced']:
            profile=ai_money_profile_from_model_id(mid,'text_generation')
            self.assertEqual(profile['output']['media_type'],'text')
            self.assertEqual(main.classify_upstream_model(mid),'chat')
        self.assertEqual(main.classify_upstream_model('Topaz-Upscale-LowPirce'),'video')

    def test_new_model_catalog_is_complete_and_keeps_pending_items(self):
        import json
        from pathlib import Path
        source=json.loads((Path(main.BASE_DIR)/'data/model_capabilities/snapshots/ai-money-catalog.json').read_text())
        self.assertEqual(len({r['id'] for r in source['source_models']}),source['source_model_count'])
        self.assertGreaterEqual(source['source_model_count'],396)
        self.assertGreaterEqual(source['source_retrieved_at'][:10], '2026-11-24')
        self.assertRegex(source['source_document']['sha256'], r'^[0-9a-f]{64}$')
        self.assertIn('seedance-2.5-flash-multi',source['video_models'])
        self.assertIn('mai-image-2-7',source['image_models'])
        self.assertIn('qwen-audio-3.1-tts-next',source['audio_models'])
        self.assertEqual(source['source_document']['url'],'https://api.lao-hu.com/docs/llms.txt')
        self.assertTrue(all(set(r).issubset({'id','object','created','owned_by','supported_endpoint_types'}) for r in source['source_models']))
        new_images = {
            'seedream-v5.5-t2i','seedream-v5.5-i2i','seedream-v5.5-layer-decomposition',
            'dola-seedream-5.5-t2i','dola-seedream-5.5-i2i','dola-seedream-5.5-layer-decomposition',
            'minimax-h3-image','qwen-image-2.1-turbo',
        }
        new_videos = {
            'minimax-h3-comfyui-max','kling-v4-flash','laohu-video-g-omni-1.2-flash-lowprice',
            'seedance-2.5-standard-draft-to-video','seedance-2.5-global-standard-draft-to-video',
        }
        self.assertTrue(new_images.issubset(source['image_models']))
        self.assertTrue(new_videos.issubset(source['video_models']))
        self.assertIn('laohu-sn-5.5',source['unclassified_models'])
        self.assertNotIn('laohu-sn-5.5',source['image_models'])
        self.assertIn('laohu-image-g-v2.6-lowprice',source['image_models'])

    def test_model_refresh_adds_exact_documented_image_profiles(self):
        from model_capabilities import ai_money_profile_from_model_id
        expected = {
            'seedream-v5.5-t2i': ('text_to_image', 'prompt'),
            'seedream-v5.5-i2i': ('image_to_image', 'reference'),
            'seedream-v5.5-layer-decomposition': ('layer_decomposition', 'reference'),
            'dola-seedream-5.5-t2i': ('text_to_image', 'prompt'),
            'dola-seedream-5.5-i2i': ('image_to_image', 'reference'),
            'dola-seedream-5.5-layer-decomposition': ('layer_decomposition', 'reference'),
        }
        for model_id, (operation, required_input) in expected.items():
            with self.subTest(model=model_id):
                profile = ai_money_profile_from_model_id(model_id, 'image_generation')
                self.assertGreaterEqual(profile['version'], 3)
                self.assertTrue(any(source.get('sha256') == '51d64be80277fcfb028b42cf72d3aa1229c68c74582cc643b0b1bb84ea4f5f2e' for source in profile['sources']))
                self.assertEqual(profile['operation'], operation)
                self.assertEqual(profile['platform']['endpoint'], '/v1/image/generations')
                self.assertEqual(profile['output']['media_type'], 'image')
                self.assertIn(required_input, profile['inputs'])
                self.assertEqual(profile['request_mapping']['prompt'], 'prompt')
                self.assertEqual(profile['parameters']['output_format']['options'], ['jpeg', 'png'])
                self.assertEqual(profile['request_mapping']['output_format'], 'metadata.output_format')
                if operation in ('text_to_image', 'image_to_image'):
                    self.assertEqual(profile['inputs']['prompt']['min_chars'], 5)
                    self.assertEqual(profile['inputs']['prompt']['max_chars'], 5000)
                    self.assertEqual(profile['parameters']['resolution']['options'], ['1k', '1.5k', '2k'])
                    self.assertEqual(profile['request_mapping']['resolution'], 'metadata.resolution')
                else:
                    self.assertEqual(profile['inputs']['reference']['min'], 1)
                    self.assertEqual(profile['inputs']['reference']['max'], 1)
                    self.assertEqual(profile['inputs']['reference']['max_bytes'], 30 * 1024 * 1024)
                    self.assertEqual(profile['request_mapping']['reference'], 'images')
                    self.assertEqual(profile['inputs']['prompt']['min'], 0)
                    self.assertEqual(profile['inputs']['prompt']['max_chars'], 2000)
                    self.assertEqual(profile['parameters']['max_images']['min'], 2)
                    self.assertEqual(profile['parameters']['max_images']['max'], 100)
                    self.assertEqual(profile['parameters']['max_images']['default'], 30)
                    self.assertEqual(profile['request_mapping']['max_images'], 'metadata.max_images')
                    self.assertEqual(profile['parameters']['text_recognition']['type'], 'boolean')
                    self.assertEqual(profile['request_mapping']['text_recognition'], 'metadata.text_recognition')
                for key in ('watermark', 'safety_identifier'):
                    self.assertIn(key, profile['parameters'])
                self.assertEqual(profile['parameters']['safety_identifier']['max_chars'], 64)
                self.assertEqual(profile['request_mapping']['watermark'], 'metadata.watermark')
                self.assertEqual(profile['request_mapping']['safety_identifier'], 'metadata.safety_identifier')
                if operation in ('text_to_image', 'image_to_image'):
                    for key in ('width', 'height'):
                        self.assertEqual(profile['parameters'][key]['min'], 240)
                        self.assertEqual(profile['parameters'][key]['max'], 11520)
                        self.assertEqual(profile['parameters'][key]['paired_min_pixels'], 921600)
                        self.assertEqual(profile['parameters'][key]['paired_max_pixels'], 8294400)
                        self.assertEqual(profile['parameters'][key]['paired_max_aspect_ratio'], 16)
                    self.assertEqual(profile['request_mapping']['width'], 'metadata.width')
                    self.assertEqual(profile['request_mapping']['height'], 'metadata.height')
                    self.assertEqual(profile['parameters']['width']['requires_with'], 'height')
                    self.assertEqual(profile['parameters']['height']['requires_with'], 'width')
                    self.assertIn('background', profile['parameters'])
                    self.assertEqual(profile['parameters']['background']['options'], ['auto', 'transparent', 'opaque'])
                    self.assertEqual(profile['request_mapping']['background'], 'metadata.background')
                else:
                    self.assertNotIn('width', profile['parameters'])
                    self.assertNotIn('height', profile['parameters'])
                    self.assertNotIn('background', profile['parameters'])
                    self.assertEqual(profile['parameters']['resolution']['options'], ['auto', '1k', '1.5k', '2k'])
                    self.assertEqual(profile['request_mapping']['resolution'], 'metadata.resolution')
                    self.assertEqual(profile['request_mapping']['max_images'], 'metadata.max_images')

    def test_model_refresh_adds_exact_documented_h3_and_qwen_image_profiles(self):
        from model_capabilities import ai_money_profile_from_model_id
        h3 = ai_money_profile_from_model_id('minimax-h3-image', 'image_generation')
        self.assertGreaterEqual(h3['version'], 3)
        self.assertTrue(any(source.get('sha256') == '51d64be80277fcfb028b42cf72d3aa1229c68c74582cc643b0b1bb84ea4f5f2e' for source in h3['sources']))
        self.assertEqual(h3['operation'], 'text_or_reference_to_image')
        self.assertEqual(h3['platform']['endpoint'], '/v1/image/generations')
        self.assertEqual((h3['inputs']['reference']['min'], h3['inputs']['reference']['max']), (0, 16))
        self.assertEqual(h3['parameters']['resolution']['options'], ['1k', '2k', '4k'])
        self.assertEqual(h3['parameters']['resolution']['default'], '2k')
        self.assertEqual(h3['parameters']['output_format']['options'], ['jpeg', 'png', 'webp'])
        self.assertEqual(h3['parameters']['aspect_ratio']['options'], ['1:1', '2:3', '3:2', '3:4', '4:3', '9:16', '16:9', '21:9', '1:3', '3:1'])
        self.assertEqual(h3['request_mapping']['aspect_ratio'], 'metadata.ratio')
        self.assertEqual(h3['request_mapping']['reference'], 'images')
        self.assertEqual(h3['request_mapping']['resolution'], 'metadata.resolution')
        self.assertEqual(h3['request_mapping']['output_format'], 'metadata.output_format')
        self.assertEqual(h3['request_mapping']['seed'], 'metadata.seed')
        self.assertEqual(h3['parameters']['seed']['min'], 0)
        self.assertEqual(h3['parameters']['seed']['max'], 2147483647)

        qwen = ai_money_profile_from_model_id('qwen-image-2.1-turbo', 'image_generation')
        self.assertGreaterEqual(qwen['version'], 3)
        self.assertTrue(any(source.get('sha256') == '51d64be80277fcfb028b42cf72d3aa1229c68c74582cc643b0b1bb84ea4f5f2e' for source in qwen['sources']))
        self.assertEqual(qwen['operation'], 'text_or_reference_to_image')
        self.assertEqual(qwen['platform']['endpoint'], '/v1/image/generations')
        self.assertEqual(qwen['inputs']['prompt']['max_bytes'], 8192)
        self.assertEqual((qwen['inputs']['reference']['min'], qwen['inputs']['reference']['max']), (0, 4))
        self.assertEqual(qwen['parameters']['resolution']['options'], ['1k', '2k', '720p'])
        self.assertEqual(qwen['parameters']['resolution']['default'], '1k')
        self.assertEqual(qwen['parameters']['resolution']['options_require_input'], {'720p': 'reference'})
        self.assertEqual(qwen['parameters']['aspect_ratio']['options'], ['1:1', '2:3', '3:2', '3:4', '4:3', '9:16', '16:9', '21:9'])
        self.assertEqual(qwen['parameters']['seed']['min'], 0)
        self.assertEqual(qwen['parameters']['seed']['max'], 2147483647)
        self.assertEqual(qwen['request_mapping']['prompt'], 'prompt')
        self.assertEqual(qwen['request_mapping']['reference'], 'images')
        self.assertEqual(qwen['request_mapping']['resolution'], 'metadata.resolution')
        self.assertEqual(qwen['request_mapping']['aspect_ratio'], 'metadata.ratio')
        self.assertEqual(qwen['request_mapping']['seed'], 'metadata.seed')
        self.assertNotIn('output_format', qwen['parameters'])

    def test_model_refresh_adds_exact_documented_video_profiles(self):
        from model_capabilities import ai_money_profile_from_model_id
        h3 = ai_money_profile_from_model_id('minimax-h3-comfyui-max', 'video_generation')
        self.assertGreaterEqual(h3['version'], 3)
        self.assertTrue(any(source.get('sha256') == '51d64be80277fcfb028b42cf72d3aa1229c68c74582cc643b0b1bb84ea4f5f2e' for source in h3['sources']))
        self.assertEqual(h3['operation'], 'text_or_reference_to_video')
        self.assertEqual(h3['platform']['endpoint'], '/v1/video/generations')
        self.assertEqual(h3['inputs']['prompt']['min'], 1)
        self.assertEqual((h3['inputs']['reference']['min'], h3['inputs']['reference']['max']), (0, 9))
        self.assertEqual(h3['inputs']['reference']['max_bytes'], 10 * 1024 * 1024)
        self.assertEqual(h3['inputs']['reference']['max_total_bytes'], 50 * 1024 * 1024)
        self.assertEqual((h3['inputs']['reference_audio']['min'], h3['inputs']['reference_audio']['max']), (0, 3))
        self.assertEqual(h3['inputs']['reference_audio']['max_total_bytes'], 10 * 1024 * 1024)
        self.assertEqual((h3['parameters']['duration']['min'], h3['parameters']['duration']['max'], h3['parameters']['duration']['default']), (3, 15, 5))
        self.assertEqual(h3['parameters']['resolution']['options'], ['480p', '608p', '768p', '896p', '1088p', '1280p', '1440p'])
        self.assertEqual(h3['parameters']['resolution']['default'], '480p')
        self.assertEqual(h3['parameters']['aspect_ratio']['options'], ['16:9', '9:16'])
        self.assertEqual(h3['request_mapping']['reference_audio'], 'metadata.audio_urls')
        self.assertEqual(h3['request_mapping']['reference'], 'images')
        self.assertEqual(h3['request_mapping']['duration'], 'seconds')
        self.assertEqual(h3['request_mapping']['resolution'], 'metadata.resolution')
        self.assertEqual(h3['request_mapping']['aspect_ratio'], 'metadata.ratio')

        kling = ai_money_profile_from_model_id('kling-v4-flash', 'video_generation')
        self.assertGreaterEqual(kling['version'], 3)
        self.assertEqual(kling['operation'], 'text_or_reference_to_video')
        self.assertEqual(kling['platform']['endpoint'], '/v1/videos')
        self.assertEqual((kling['inputs']['reference']['min'], kling['inputs']['reference']['max']), (0, 10))
        self.assertEqual((kling['inputs']['source_video']['min'], kling['inputs']['source_video']['max']), (0, 5))
        self.assertEqual((kling['parameters']['duration']['min'], kling['parameters']['duration']['max']), (3, 20))
        self.assertEqual(kling['parameters']['resolution']['options'], ['720p'])
        self.assertEqual(kling['parameters']['aspect_ratio']['options'], ['16:9', '9:16', '1:1', '21:9'])
        self.assertEqual(kling['request_mapping']['duration'], 'seconds')
        self.assertEqual(kling['request_mapping']['resolution'], 'resolution')
        self.assertEqual(kling['request_mapping']['aspect_ratio'], 'aspect_ratio')

        omni = ai_money_profile_from_model_id('laohu-video-g-omni-1.2-flash-lowprice', 'video_generation')
        self.assertGreaterEqual(omni['version'], 3)
        self.assertEqual(omni['operation'], 'text_or_reference_to_video')
        self.assertEqual(omni['platform']['endpoint'], '/v1/videos')
        self.assertEqual((omni['inputs']['reference']['min'], omni['inputs']['reference']['max']), (0, 10))
        self.assertEqual((omni['inputs']['source_video']['min'], omni['inputs']['source_video']['max']), (0, 1))
        self.assertEqual((omni['parameters']['duration']['min'], omni['parameters']['duration']['max']), (3, 15))
        self.assertEqual(omni['parameters']['resolution']['options'], ['360p', '720p', '1080p', '4k'])
        self.assertEqual(omni['parameters']['aspect_ratio']['options'], ['16:9', '9:16'])
        self.assertEqual(omni['request_mapping']['source_video'], 'metadata.video_url')
        self.assertEqual(omni['request_mapping']['reference'], 'images')
        self.assertEqual(omni['request_mapping']['duration'], 'seconds')
        self.assertEqual(omni['request_mapping']['resolution'], 'resolution')
        self.assertEqual(omni['request_mapping']['aspect_ratio'], 'aspect_ratio')

        for model_id in ('seedance-2.5-standard-draft-to-video', 'seedance-2.5-global-standard-draft-to-video'):
            with self.subTest(model=model_id):
                draft = ai_money_profile_from_model_id(model_id, 'video_generation')
                self.assertGreaterEqual(draft['version'], 3)
                self.assertEqual(draft['operation'], 'draft_to_video')
                self.assertEqual(draft['inputs'], {})
                self.assertEqual(draft['platform']['endpoint'], '/v1/videos')
                self.assertEqual(draft['parameters']['draft_task_id']['level'], 'required')
                self.assertEqual(draft['parameters']['output_format']['options'], ['mp4', 'mov'])
                self.assertEqual(draft['parameters']['return_last_frame']['type'], 'boolean')
                self.assertEqual(draft['request_mapping']['draft_task_id'], 'metadata.draft_task_id')
                self.assertEqual(draft['request_mapping']['output_format'], 'metadata.output_format')
                self.assertEqual(draft['request_mapping']['return_last_frame'], 'metadata.return_last_frame')
                for forbidden in ('prompt', 'reference', 'source_video', 'duration', 'aspect_ratio'):
                    self.assertNotIn(forbidden, draft['inputs'])
                    self.assertNotIn(forbidden, draft['parameters'])

    def test_model_refresh_keeps_tripo_out_of_four_media_lists(self):
        import json
        from pathlib import Path
        from model_capabilities import ai_money_profile_from_model_id
        source=json.loads((Path(main.BASE_DIR)/'data/model_capabilities/snapshots/ai-money-catalog.json').read_text())
        tripo = {
            'tripo-h-v2.5-image-to-3d', 'tripo-h-v2.5-multiview-to-3d', 'tripo-h-v2.5-text-to-3d',
            'tripo-h-v3.0-image-to-3d', 'tripo-h-v3.0-multiview-to-3d', 'tripo-h-v3.0-text-to-3d',
            'tripo-h-v3.1-image-to-3d', 'tripo-h-v3.1-multiview-to-3d', 'tripo-h-v3.1-text-to-3d',
            'tripo-p-p1-image-to-3d', 'tripo-p-p1-multiview-to-3d', 'tripo-p-p1-text-to-3d',
            'tripo-p-p2-image-to-3d', 'tripo-p-p2-multiview-to-3d', 'tripo-p-p2-text-to-3d',
            'tripo-image-to-splat', 'tripo-convert', 'tripo-mesh-segment-v1', 'tripo-mesh-segment-v2',
            'tripo-mesh-smartsegment', 'tripo-mesh-complete', 'tripo-retopology-v1', 'tripo-retopology-v2',
            'tripo-texture-v2.5', 'tripo-texture-v3.0',
        }
        classified = set(source['chat_models']) | set(source['image_models']) | set(source['video_models']) | set(source['audio_models'])
        self.assertEqual(len(tripo), 25)
        self.assertTrue(tripo.issubset(source['unclassified_models']))
        self.assertTrue(tripo.isdisjoint(classified))
        for model_id in tripo:
            profile = ai_money_profile_from_model_id(model_id, '3d_generation')
            with self.subTest(model=model_id):
                self.assertTrue(any(source.get('sha256') == '51d64be80277fcfb028b42cf72d3aa1229c68c74582cc643b0b1bb84ea4f5f2e' for source in profile['sources']))
                self.assertEqual(profile['node_type'], '3d_generation')
                self.assertEqual(profile['readiness'], 'adapter_missing')
                self.assertFalse(profile['runnable'])
                self.assertEqual(profile['output']['media_type'], 'file')
                self.assertEqual(profile['platform']['endpoint'], '/v1/3d/generations')

    def test_existing_gpt_image_lowprice_matches_supported_still_contract(self):
        from model_capabilities import ai_money_profile_from_model_id
        profile = ai_money_profile_from_model_id('laohu-image-g-v2.6-lowprice', 'image_generation')
        self.assertGreaterEqual(profile['version'], 3)
        self.assertEqual(profile['platform']['endpoint'], '/v1/image/generations')
        self.assertEqual(profile['parameters']['resolution']['options'], ['1k', '2k', '4k'])
        self.assertEqual(profile['parameters']['quality']['options'], ['auto', 'low', 'medium', 'high', 'xhigh', 'max'])
        self.assertEqual(profile['parameters']['output_format']['options'], ['png', 'jpeg', 'webp'])
        self.assertEqual(profile['parameters']['quality']['default'], 'auto')
        self.assertEqual(profile['parameters']['output_format']['default'], 'png')
        self.assertEqual(profile['parameters']['resolution']['default'], '1k')
        self.assertEqual(profile['parameters']['count']['source_field'], 'n')
        self.assertEqual((profile['parameters']['count']['min'], profile['parameters']['count']['max']), (1, 1))
        self.assertEqual(profile['inputs']['reference']['max'], 16)
        self.assertNotIn('svg', profile['parameters']['output_format']['options'])
        self.assertNotIn('gif', profile['parameters']['output_format']['options'])

    def test_seedance_v25_draft_and_omni_reference_contracts(self):
        from model_capabilities import ai_money_profile_from_model_id
        variants = (
            'seedance-2.5-standard-t2v', 'seedance-2.5-standard-i2v', 'seedance-2.5-standard-multi',
            'seedance-2.5-global-standard-t2v', 'seedance-2.5-global-standard-i2v', 'seedance-2.5-global-standard-multi',
        )
        for model_id in variants:
            with self.subTest(model=model_id):
                profile = ai_money_profile_from_model_id(model_id, 'video_generation')
                self.assertGreaterEqual(profile['version'], 3)
                self.assertEqual(profile['platform']['endpoint'], '/v1/videos')
                self.assertEqual(profile['parameters']['draft']['type'], 'boolean')
                self.assertFalse(profile['parameters']['draft']['default'])
                self.assertEqual(profile['request_mapping']['draft'], 'metadata.draft')
                self.assertEqual(profile['parameters']['draft']['source_field'], 'metadata.draft')
                if model_id.endswith('-multi'):
                    self.assertEqual(profile['parameters']['omni_reference_task_type']['options'], ['reference', 'edit', 'extend', 'auto'])
                    self.assertEqual(profile['request_mapping']['omni_reference_task_type'], 'metadata.omni_reference_task_type')
                    self.assertEqual(profile['parameters']['omni_reference_task_type']['source_field'], 'metadata.omni_reference_task_type')
                else:
                    self.assertNotIn('omni_reference_task_type', profile['parameters'])

class LaohuCatalogPersistenceTests(unittest.TestCase):
    def test_refresh_retains_raw_identities_without_secret_fields(self):
        import tempfile,json
        from pathlib import Path
        from model_capabilities import save_provider_catalog_snapshot
        root=Path(main.BASE_DIR)/'.cache/tmp/laohu-model-update';root.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as folder:
            path=save_provider_catalog_snapshot(Path(folder),'ai-money',{'chat_models':['one'],'source_models':[{'id':'one','supported_endpoint_types':['openai'],'api_key':'must-not-save'}]})
            first=json.loads(path.read_text());self.assertNotIn('api_key',first['source_models'][0])
            save_provider_catalog_snapshot(Path(folder),'ai-money',{'chat_models':['one']})
            second=json.loads(path.read_text());self.assertEqual(first['source_models'],second['source_models'])

class LaohuTextToolEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_face_identification_accepts_media_only_and_returns_text(self):
        provider={'id':'ai-money','name':'laohu','base_url':'https://api.lao-hu.com','enabled':True,'chat_models':['kling-lip-sync-identify-face'],'image_models':[],'video_models':[],'audio_models':[]}
        payload=main.CanvasLLMRequest(provider='ai-money',model='kling-lip-sync-identify-face',message='',videos=['https://example.com/video.mp4'])
        with patch.object(main,'get_api_provider',return_value=provider),patch.object(main,'load_api_providers',return_value=[provider]),patch.object(main,'provider_env_key_value',return_value='fixture-laohu-key'),patch.object(main,'generate_ai_money_special_text',AsyncMock(return_value={'text':'{"faces": []}'})) as submit:
            result=await main.canvas_llm(payload)
        self.assertIn('faces',result['text'])
        self.assertEqual(submit.call_args.args[2]['operation'],'asset_creation')
