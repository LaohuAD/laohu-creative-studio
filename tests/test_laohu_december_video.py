"""December native video contracts. Test media, HTTP and account configuration are isolated."""
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
from laohu_protocols import DECEMBER_VIDEO_MODELS, HAPPYWAN_MODELS, MUSIC_AVATAR_V4
from model_capabilities import ModelCapabilityError, ai_money_profile_from_model_id
from provider_fixture import ConfiguredProvidersMixin


def profile_for(model):
    return {**ai_money_profile_from_model_id(model, "video_generation"), "validation_mode": "strict"}


class DecemberVideoContracts(unittest.TestCase):
    def test_new_task_and_media_constraints(self):
        build = main.ai_money_video_request_body
        self.assertEqual(build("kling-v4.5-preview-draft-to-video", "", 5,
                               capability_parameters={"metadata": {"draft_task_id": "sample"}}),
                         {"model": "kling-v4.5-preview-draft-to-video", "metadata": {"draft_task_id": "sample"}})
        self.assertEqual(build("volc-subtitle-erase", "", 5, video_urls=["clip"],
                               capability_parameters={"metadata": {"mode": "standard"}})["metadata"],
                         {"video_url": "clip", "mode": "standard"})
        with self.assertRaises(HTTPException):
            build("volc-subtitle-erase", "", 5, video_urls=["clip"],
                  capability_parameters={"metadata": {"mode": "standard", "erase_type": "text"}})
        with self.assertRaises(HTTPException):
            build("seedance-2.6-flash-multi", "clouds", 5, image_urls=["frame"] * 11)
        with self.assertRaises(HTTPException):
            build("pixverse-v7", "clouds", 5, audio_urls=["audio"])
        self.assertNotIn("prompt", build("pixverse-v7", "", 5, image_urls=["frame"]))

    def test_music_avatar_v4_defaults_and_input_checks(self):
        self.assertEqual(MUSIC_AVATAR_V4, "rh-ai-2119720152632049665")
        self.assertEqual(main.classify_upstream_model(MUSIC_AVATAR_V4), "video")
        build = main.ai_money_video_request_body
        body = build(MUSIC_AVATAR_V4, "", 5, image_urls=["portrait"], audio_urls=["song"])
        self.assertEqual(body, {"model": MUSIC_AVATAR_V4, "node_values": {
            "51": {"image": "portrait"}, "410": {"audio": "song"},
            "407": {"text": "0"}, "408": {"text": "14"},
            "252": {"aspect_ratio": "16:9 (Widescreen)"}, "412": {"select": "4"},
        }})
        for changes in ({"image_urls": []}, {"image_urls": ["a", "b", "c"]},
                        {"audio_urls": []}, {"audio_urls": ["a", "b"]}, {"video_urls": ["v"]},
                        {"resolution": "1080p"}, {"capability_parameters": {"audio_start": 14}},
                        {"capability_parameters": {"node_values": {"51": {"image": "override"}}}}):
            with self.subTest(changes=changes), self.assertRaises(HTTPException):
                build(MUSIC_AVATAR_V4, "", 5, **{"image_urls": ["portrait"], "audio_urls": ["song"], **changes})

    def test_profiles_and_native_query_route_for_every_sku(self):
        self.assertEqual(len(DECEMBER_VIDEO_MODELS), 45)
        for model in DECEMBER_VIDEO_MODELS:
            with self.subTest(model=model):
                profile = profile_for(model)
                self.assertGreaterEqual(profile["version"], 3)
                self.assertEqual(main.classify_upstream_model(model), "video")
                self.assertEqual(profile["platform"]["endpoint"], "/v1/video/generations")
                self.assertEqual(profile["output"], {"media_type": "video", "min": 1, "max": 1, "async": True})
                self.assertTrue(profile["runnable"])

    def test_happywan_frames_edit_and_automatic_duration(self):
        registry = main.MODEL_CAPABILITY_REGISTRY
        build = main.ai_money_video_request_body
        model = 'happywan-prime-i2v'
        dry = registry.build_dry_run(profile_for(model), {'last_frame':['end'], 'first_frame':['start']},
                                     {'duration': -1, 'generate_audio': False})
        self.assertEqual(dry['platform_request'], {'images':['start','end'], 'metadata':{'duration':-1,'generate_audio':False}})
        model = 'happywan-global-standard-r2v'
        edit = dict(duration=-1, reference_task_type='edit', aspect_ratio='adaptive', generate_audio=False)
        params = registry.platform_parameters(profile_for(model), edit)
        body = build(model, 'waves', 5, video_urls=['video'], audio_urls=['music'], capability_parameters=params)
        self.assertEqual(body, {'model':model, 'prompt':'waves', 'metadata':{
            'reference_task_type':'edit','duration':-1,'ratio':'adaptive','generate_audio':False,
            'video_url':['video'],'audio_urls':['music']}})
        for patch_values in ({'duration':5}, {'aspect_ratio':'16:9'}, {'reference_task_type':'reference'},
                             {'reference_task_type':'extend'}):
            with self.subTest(patch_values=patch_values), self.assertRaises(HTTPException):
                build(model, 'waves', 5, video_urls=['video'],
                      capability_parameters=registry.platform_parameters(profile_for(model), {**edit, **patch_values}))
        with self.assertRaises(HTTPException):
            build(model, 'waves', 5, image_urls=['image'], capability_parameters=params)
        for duration in [3, 46, -1]:
            with self.assertRaises(HTTPException):
                build('happywan-standard-t2v', 'waves', duration)
        for kwargs in [{}, {'image_urls':['i']*51}, {'video_urls':['v']*11}, {'audio_urls':['a']*11},
                       {'image_urls':['i'], 'capability_parameters':{'metadata':{'watermark':True}}}]:
            with self.assertRaises(HTTPException):
                build(model, 'waves', 5, **kwargs)
        video = dict(duration_seconds=23, fps=24, mime='video/mp4', bytes=1000)
        with self.assertRaises(ModelCapabilityError):
            registry.validate_input_metadata(profile_for(model), {'source_video':[video,video]})

    def test_magi_native_modes_preserve_input_order_limits_and_false_zero(self):
        videos = [f"https://media.invalid/{i}.mp4" for i in range(5)]
        audios = [f"https://media.invalid/{i}.wav" for i in range(5)]
        params = main.MODEL_CAPABILITY_REGISTRY.platform_parameters(profile_for("magi-2"), {
            "duration": 30, "aspect_ratio": "auto", "generation_type": "auto", "seed": 0, "generate_audio": False,
        })
        self.assertEqual(params, {"seconds": 30, "metadata": {"seed": 0, "generate_audio": False}})
        body = main.ai_money_video_request_body("magi-2", "waves", 5, video_urls=videos, audio_urls=audios, capability_parameters=params)
        self.assertEqual(body, {"model": "magi-2", "prompt": "waves", "seconds": "30",
                               "metadata": {"video_url": videos, "audio_urls": audios, "seed": 0, "generate_audio": False}})
        for mode, images, v, a in (("frame", ["i"], ["v"], []), ("text", ["i"], [], []), ("reference", [], [], [])):
            with self.subTest(mode=mode), self.assertRaises(HTTPException):
                main.ai_money_video_request_body("magi-2-global", "waves", 5, image_urls=images,
                    video_urls=v, audio_urls=a, capability_parameters={"metadata": {"generation_type": mode}})
        frames = main.ai_money_video_request_body("magi-2", "sky", 5, image_urls=["first", "last"])
        self.assertEqual(frames["images"], ["first", "last"])
        self.assertNotIn("ratio", frames["metadata"])

    def test_pixverse_vivix_and_h3_protocol_differences(self):
        pix = main.ai_money_video_request_body("pixverse-v6-max-global-i2v", "run", 1,
            image_urls=["first"], resolution="360p", generate_audio=False)
        self.assertEqual(pix["metadata"], {"generate_audio": False, "resolution": "360p"})
        with self.assertRaises(HTTPException):
            main.ai_money_video_request_body("pixverse-v6-max-i2v", "run", 1, image_urls=["first"], aspect_ratio="1:1")
        with self.assertRaises(HTTPException):
            main.ai_money_video_request_body("pixverse-v6-max-t2v", "run", 16)
        p = main.MODEL_CAPABILITY_REGISTRY.platform_parameters(profile_for("vivix-w1.2-global-fast"), {
            "pe_mode": "enhanced", "generation_type": "reference", "seed": 0,
        })
        vivix = main.ai_money_video_request_body("vivix-w1.2-global-fast", "walk", 5, image_urls=["i"], capability_parameters=p)
        self.assertEqual(vivix["metadata"], {"peMode": "enhanced", "generation_type": "reference", "seed": 0})
        with self.assertRaises(HTTPException):
            main.ai_money_video_request_body("minimax-h3-comfyui-wuxia-1440p", "jump", 5)
        with self.assertRaises(HTTPException):
            main.ai_money_video_request_body("minimax-h3-comfyui-turbo-1mp", "<Audio 2>", 5, audio_urls=["a"])
        h3 = main.ai_money_video_request_body("minimax-h3-comfyui-wuxia-1440p", "<Picture 1> jumps", 3,
            image_urls=["image"], capability_parameters={"metadata": {"wuxia": True}})
        self.assertEqual(h3, {"model": "minimax-h3-comfyui-wuxia-1440p", "prompt": "<Picture 1> jumps",
                              "seconds": "3", "images": ["image"], "metadata": {"wuxia": True}})

    def test_comfy_upscaling_uses_array_and_enforces_known_media_requirements(self):
        for model in ("comfyui-flashvsr-plus-2k", "comfyui-relayvsr-x2"):
            with self.subTest(model=model):
                body = main.ai_money_video_request_body(model, "", 5, video_urls=["video"])
                self.assertEqual(body, {"model": model, "metadata": {"video_url": ["video"]}})
                with self.assertRaises(HTTPException):
                    main.ai_money_video_request_body(model, "unexpected", 5, video_urls=["video"])
        profile = profile_for("comfyui-relayvsr-x2")
        validate = main.MODEL_CAPABILITY_REGISTRY.validate_input_metadata
        source = dict(width=1080, height=1920, duration_seconds=21, fps=30, mime="video/mp4")
        validate(profile, {"source_video": [source]})
        for wrong in (dict(fps=31), dict(duration_seconds=21.1), dict(height=1921), dict(mime="video/webm")):
            with self.subTest(wrong=wrong), self.assertRaises(ModelCapabilityError):
                validate(profile, {"source_video": [{**source, **wrong}]})
        with self.assertRaises(ModelCapabilityError):
            validate(profile_for("magi-2"), {"reference_audio": [{"duration_seconds": 16}, {"duration_seconds": 15}]})

    @unittest.skipUnless(shutil.which("node"), "requires Node.js")
    def test_canvas_picker_accepts_text_only_and_frame_or_reference_modes(self):
        script = """
        const fs = require('fs'), assert = require('assert');
        const c = require('./static/js/smart-model-capabilities.js');
        const canvas = fs.readFileSync('./static/js/smart-canvas.js', 'utf8');
        const fn = canvas.slice(canvas.indexOf('function capabilityProfileMatchesCurrentInput('),
                                canvas.indexOf('function capabilityProfileVisibleInPicker('));
        const visible = Function(fn + 'return capabilityProfileMatchesCurrentInput')();
        const catalog = require('./data/model_capabilities/providers/ai-money.json');
        const profile = id => ({...catalog.models.find(x => x.model_id === id), validation_mode:'strict'});
        for(const query of ['HappyWan', 'Happy Wan']) assert(c.matchesSearch('HappyWan', query));
        assert(visible(profile('happywan-standard-t2v'), 'video_generation', {text:1}));
        assert(c.modelSupportsInputs(profile('happywan-prime-i2v'), {text:1,image:2}, {prompt:1,first_frame:1,last_frame:1}));
        const happy = profile('happywan-standard-r2v');
        assert(!visible(happy, 'video_generation', {text:1}));
        assert(visible(happy, 'video_generation', {text:1,video:1}));
        assert(visible(happy, 'video_generation', {text:1,audio:1}));
        for(const mode of ['multimodal2video','frames2video']){
            assert(c.modelSupportsInputs(profile('happywan-prime-i2v'), {text:1,image:2},
                {prompt:1,first_frame:1,last_frame:1}, {__execution_mode:mode}));
        }
        assert(c.modelSupportsInputs(happy, {text:1,audio:1}, {prompt:1,reference_audio:1}));
        assert(c.parameterIssues(happy, {reference_task_type:'edit',duration:-1},{image:1}).source_video);
        assert(c.parameterIssues(happy, {reference_task_type:'reference',duration:-1},{video:1}).duration);
        const avatar = profile('rh-ai-2119720152632049665');
        assert(c.modelSupportsInputs(avatar, {image:1, audio:1}, {reference:1, reference_audio:1}));
        assert(c.modelSupportsInputs(avatar, {image:2, audio:1, text:1}));
        for(const counts of [{image:1}, {audio:1}, {image:3, audio:1}, {image:1, audio:2}]){
            assert(!c.modelSupportsInputs(avatar, counts));
        }
        for(const id of ['magi-2', 'vivix-w1.2-global', 'minimax-h3-comfyui-ref-768p']){
            const p = profile(id);
            assert(visible(p, 'video_generation', {text:1}));
            assert(c.modelSupportsInputs(p, {text:1}, {prompt:1}, {__execution_mode:'text2video'}));
        }
        const p = profile('magi-2');
        assert(c.modelSupportsInputs(p, {text:1,image:2}, {prompt:1,reference:2}, {generation_type:'frame'}));
        assert(!c.modelSupportsInputs(p, {text:1,audio:1}, {prompt:1,reference_audio:1}, {generation_type:'frame'}));
        assert(c.modelSupportsInputs(profile('minimax-h3-comfyui-wuxia-1440p'), {text:1,image:1},
               {prompt:1,reference:1}, {__execution_mode:'image2video'}));
        """
        subprocess.run(["node", "-e", script], cwd=Path(__file__).resolve().parents[1], check=True)


class DecemberVideoHttpTests(ConfiguredProvidersMixin, unittest.IsolatedAsyncioTestCase):
    def test_happywan_is_its_own_family_and_respects_enablement(self):
        provider = next(p for p in main.load_api_providers() if p['id'] == 'ai-money')
        opts = main.build_model_capability_catalog([provider])['options']
        happy = [o for o in opts if o['canonical_family_id'] == 'series-video-happywan']
        self.assertEqual({o['catalog_model_id'] for o in happy}, HAPPYWAN_MODELS)
        self.assertEqual(len({o['display_mode'] for o in happy}), 12)
        provider['video_models'] = ['happywan-prime-t2v']
        opts = main.build_model_capability_catalog([provider])['options']
        self.assertEqual([o['catalog_model_id'] for o in opts if o['canonical_family_id'] == 'series-video-happywan'],
                         ['happywan-prime-t2v'])

    async def test_music_avatar_v4_exact_option_quote_and_submission(self):
        import canvas_pricing

        model = MUSIC_AVATAR_V4
        provider = next(p for p in main.load_api_providers() if p["id"] == "ai-money")
        opts = main.build_model_capability_catalog([provider])["options"]
        option, = [o for o in opts if o["catalog_model_id"] == model]
        self.assertEqual((option["canonical_family_id"], option["display_mode"]),
                         ("series-video-minimax", "老胡音乐数字人 V4"))
        inputs = {"prompt": "演唱", "reference": ["face", "scene"], "reference_audio": ["song"]}
        params = {"audio_start": 1.5, "audio_end": 12, "aspect_ratio": "9:16", "resolution": "1024p"}
        expected = {"node_values": {
            "51": {"image": "face"}, "49": {"image": "scene"}, "410": {"audio": "song"},
            "263": {"text": "演唱"}, "407": {"text": "1.5"}, "408": {"text": "12"},
            "252": {"aspect_ratio": "9:16 (Portrait Widescreen)"}, "412": {"select": "5"},
        }}
        dry = main.MODEL_CAPABILITY_REGISTRY.build_dry_run(profile_for(model), inputs, params)
        self.assertEqual(dry["platform_request"], expected)
        client = AsyncMock()
        client.__aenter__.return_value = client
        url = "https://api.lao-hu.com/v1/video/generations"
        client.post.return_value = httpx.Response(200, request=httpx.Request("POST", url), json={"data": {"id": "v4"}})
        client.get.side_effect = [
            httpx.Response(200, request=httpx.Request("GET", url), json={"data": [{
                "model_name": model, "billing_mode": "tenant_fixed_cny", "quota_type": 1, "model_price": 1,
                "billing_basis": {"unit": "generation", "drivers": []},
            }]}),
            httpx.Response(200, request=httpx.Request("GET", url), json={
                "data": {"status": "SUCCESS", "result_url": "https://media.invalid/video.mp4"}}),
        ]
        upload = AsyncMock(side_effect=lambda client, provider, ref, kind: ref)
        with patch.object(main.httpx, "AsyncClient", return_value=client), \
             patch.object(main, "api_headers", return_value={}), \
             patch.object(canvas_pricing, "_price_cards", {}), patch.object(canvas_pricing, "_prices_expire_at", 0), \
             patch.object(canvas_pricing, "_prices_loaded_at", 0), \
             patch.object(main, "ai_money_upload_reference", new=upload), \
             patch.object(main.asyncio, "sleep", new=AsyncMock()), \
             patch.object(main, "save_remote_video_to_output", new=AsyncMock(return_value="local.mp4")):
            quote = await main.canvas_cost_estimate(main.CanvasCostEstimateRequest(
                node_type="video_generation", provider_id="ai-money", model_id=model,
                parameters=params, inputs=inputs, count=2))
            self.assertEqual(json.loads(quote.body)["amount"], 2)
            upload.assert_not_awaited()
            client.post.assert_not_awaited()
            result = await main.canvas_video(main.CanvasVideoRequest(provider_id="ai-money", model=model,
                prompt=inputs["prompt"], images=[main.AIReference(url=i, role="reference") for i in inputs["reference"]],
                audios=inputs["reference_audio"], parameters=params))
        self.assertEqual(result["videos"], ["local.mp4"])
        client.post.assert_awaited_once()
        self.assertEqual(client.post.call_args.args[0], url)
        self.assertEqual(client.post.call_args.kwargs["json"], {"model": model, **expected})
        self.assertEqual(client.get.call_args.args[0], url + "/v4")

    async def test_readonly_estimate_and_generation_share_body_and_poll_original_task(self):
        source_video = ["https://media.invalid/source.mp4"]
        image = ["https://media.invalid/first.png"]
        cases = {
            "volc-subtitle-erase": ("", {"source_video": source_video}, {"mode": "high_precision", "erase_type": "subtitle"}),
            "kling-v4.5-preview-draft-to-video": ("", {}, {"draft_task_id": "task_example"}),
            "comfyui-relayvsr-x2": ("", {"source_video": source_video}, {"detail": 0.85}),
            "comfyui-flashvsr-plus-2k": ("", {"source_video": source_video}, {}),
            "magi-2": ("waves", {"reference_audio": ["https://media.invalid/sea.wav"]},
                       {"generation_type": "reference", "duration": 5, "generate_audio": False}),
            "minimax-h3-comfyui-wuxia-1440p": ("<Picture 1> walks", {"reference": image}, {"wuxia": True}),
            "pixverse-v6-max-i2v": ("waves", {"first_frame": image}, {"resolution": "1080p"}),
            "pixverse-v6-max-global-i2v": ("waves", {"first_frame": image}, {"generate_audio": False}),
        }
        for model in sorted(DECEMBER_VIDEO_MODELS):
            prompt, inputs, params = cases.get(model, ("clouds", {}, {"duration": 5}))
            if model.endswith("-i2v"):
                inputs = {"first_frame": image}
            if model in HAPPYWAN_MODELS:
                if model.endswith('-i2v'):
                    inputs = {'first_frame':image}
                if model.endswith('-r2v'):
                    inputs = {'source_video':source_video}
                    params = {'reference_task_type':'extend','duration':45} if '-prime-' in model else {
                        'reference_task_type':'edit','duration':-1}
                elif '-prime-' in model:
                    params = {'duration':-1}
            with self.subTest(model=model):
                client = AsyncMock()
                client.__aenter__.return_value = client
                post = httpx.Request("POST", "https://api.lao-hu.com/v1/video/generations")
                client.post.side_effect = [
                    httpx.Response(200, request=post, json={"estimate_available": True, "amount": 0.5, "currency": "CNY"}),
                    httpx.Response(200, request=post, json={"data": {"id": "video/task"}}),
                ]
                client.get.return_value = httpx.Response(200, request=httpx.Request("GET", "https://api.lao-hu.com"),
                    json={"data": {"status": "SUCCESS", "result_url": "https://media.invalid/result.mp4"}})
                upload = AsyncMock(side_effect=lambda client, provider, url, kind: url)
                with patch.object(main.httpx, "AsyncClient", return_value=client), \
                     patch.object(main, "api_headers", return_value={}), \
                     patch.object(main, "ai_money_upload_reference", new=upload), \
                     patch.object(main.asyncio, "sleep", new=AsyncMock()), \
                     patch.object(main, "save_remote_video_to_output", new=AsyncMock(return_value="local.mp4")):
                    quote = await main.canvas_cost_estimate(main.CanvasCostEstimateRequest(
                        node_type="video_generation", provider_id="ai-money", model_id=model,
                        parameters=params, inputs={"prompt": prompt, **inputs}))
                    self.assertTrue(json.loads(quote.body)["estimate_available"], quote.body)
                    upload.assert_not_awaited()
                    self.assertEqual(client.post.call_args.args[0], "https://api.lao-hu.com/v1/video/generations/estimate")
                    body = client.post.call_args.kwargs["json"]
                    images = [main.AIReference(url=url, role=role) for role in ("first_frame", "reference")
                              for url in inputs.get(role, [])]
                    result = await main.canvas_video(main.CanvasVideoRequest(provider_id="ai-money", model=model,
                        prompt=prompt, images=images, videos=inputs.get("source_video", []),
                        audios=inputs.get("reference_audio", []), parameters=params))
                self.assertEqual(result["videos"], ["local.mp4"])
                self.assertEqual(client.post.call_args.args[0], "https://api.lao-hu.com/v1/video/generations")
                self.assertEqual(client.post.call_args.kwargs["json"], body)
                self.assertEqual(client.get.call_args.args[0], "https://api.lao-hu.com/v1/video/generations/video%2Ftask")
