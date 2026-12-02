"""November laohu model contracts; all HTTP traffic is intercepted locally."""
import sys
import unittest
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
from laohu_protocols import validate_parameters
from model_capabilities import ModelCapabilityError, ai_money_profile_from_model_id, generation_visibility_issue, _parameter_relation_issue


IMAGE_MODELS = (
    "seedream-v5.5-t2i",
    "seedream-v5.5-i2i",
    "seedream-v5.5-layer-decomposition",
    "dola-seedream-5.5-t2i",
    "dola-seedream-5.5-i2i",
    "dola-seedream-5.5-layer-decomposition",
    "minimax-h3-image",
    "qwen-image-2.1-turbo",
)
VIDEO_MODELS = (
    "minimax-h3-comfyui-max",
    "kling-v4-flash",
    "laohu-video-g-omni-1.2-flash-lowprice",
    "seedance-2.5-standard-draft-to-video",
    "seedance-2.5-global-standard-draft-to-video",
)


def platform_parameters(model, node_type, parameters):
    profile = ai_money_profile_from_model_id(model, node_type)
    profile["validation_mode"] = "strict"
    return main.MODEL_CAPABILITY_REGISTRY.platform_parameters(profile, parameters)


class FakeResponse:
    def __init__(self, body):
        self._body = body
        self.status_code = 200
        self.text = ""

    def json(self):
        return self._body

    def raise_for_status(self):
        return None


class FakeAsyncClient:
    def __init__(self, post_bodies, get_bodies):
        self.post_bodies = list(post_bodies)
        self.get_bodies = list(get_bodies)
        self.post_calls = []
        self.get_calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        return FakeResponse(self.post_bodies.pop(0))

    async def get(self, url, **kwargs):
        self.get_calls.append((url, kwargs))
        return FakeResponse(self.get_bodies.pop(0))


class LaohuNovemberProfileTests(unittest.TestCase):
    def test_thirteen_new_models_have_exact_runnable_protocol_profiles(self):
        for model in IMAGE_MODELS:
            with self.subTest(model=model):
                profile = ai_money_profile_from_model_id(model, "image_generation")
                self.assertGreaterEqual(profile["version"], 3)
                self.assertTrue(profile["runnable"])
                self.assertEqual(profile["platform"]["endpoint"], "/v1/image/generations")
        expected_video_endpoints = {
            "minimax-h3-comfyui-max": "/v1/video/generations",
            "kling-v4-flash": "/v1/videos",
            "laohu-video-g-omni-1.2-flash-lowprice": "/v1/videos",
            "seedance-2.5-standard-draft-to-video": "/v1/videos",
            "seedance-2.5-global-standard-draft-to-video": "/v1/videos",
        }
        for model, endpoint in expected_video_endpoints.items():
            with self.subTest(model=model):
                profile = ai_money_profile_from_model_id(model, "video_generation")
                self.assertGreaterEqual(profile["version"], 3)
                self.assertTrue(profile["runnable"])
                self.assertEqual(profile["platform"]["endpoint"], endpoint)

    def test_exact_profiles_classify_new_models_without_guessing_tripo_as_media(self):
        for model in IMAGE_MODELS:
            self.assertEqual(main.classify_upstream_model(model), "image")
        for model in VIDEO_MODELS:
            self.assertEqual(main.classify_upstream_model(model), "video")
        for model in (
            "tripo-h-v3.1-text-to-3d",
            "tripo-h-v3.1-image-to-3d",
            "tripo-image-to-splat",
            "tripo-mesh-segment-v2",
        ):
            self.assertEqual(main.classify_upstream_model(model), "other")
        grouped, ids = main.parse_upstream_models({"data": [{"id": model} for model in IMAGE_MODELS + VIDEO_MODELS + ("tripo-image-to-splat",)]})
        self.assertEqual(set(ids), set(IMAGE_MODELS + VIDEO_MODELS + ("tripo-image-to-splat",)))
        self.assertEqual(grouped["unclassified"], ["tripo-image-to-splat"])

    def test_exact_version_three_music_profile_uses_shared_audio_bucket(self):
        profile = {"models": [{
            "model_id": "future-exact-music-model", "version": 3,
            "node_type": "music_generation",
        }]}
        with patch("model_capabilities._laohu_documented_profiles", return_value=profile):
            self.assertEqual(main.classify_upstream_model("future-exact-music-model"), "audio")

    def test_draft_profile_is_visible_only_with_exact_empty_input_contract(self):
        draft = ai_money_profile_from_model_id("seedance-2.5-standard-draft-to-video", "video_generation")
        self.assertEqual(generation_visibility_issue(draft), "")
        unsupported = {**draft, "model_id": "another-empty-input-video"}
        self.assertEqual(generation_visibility_issue(unsupported), "生成输入契约尚未完整登记")

    def test_shared_relations_respect_seedream_resolution_precedence_and_seedance_constraints(self):
        seedream = ai_money_profile_from_model_id("seedream-v5.5-i2i", "image_generation")
        self.assertEqual(_parameter_relation_issue(seedream, {
            "width": 11520, "height": 11520, "resolution": "2k",
        }, {"image": 1}, {}), "")
        self.assertIn("像素", _parameter_relation_issue(seedream, {
            "width": 11520, "height": 11520,
        }, {"image": 1}, {}))
        t2v = ai_money_profile_from_model_id("seedance-2.5-standard-t2v", "video_generation")
        self.assertIn("480p", _parameter_relation_issue(t2v, {
            "draft": True, "resolution": "1080p",
        }, {"text": 1}, {}))
        multi = ai_money_profile_from_model_id("seedance-2.5-standard-multi", "video_generation")
        self.assertIn("adaptive", _parameter_relation_issue(multi, {
            "omni_reference_task_type": "edit", "duration": -1, "aspect_ratio": "16:9",
        }, {"video": 1, "text": 1}, {}))

    def test_shared_preflight_checks_utf8_limits_and_allows_only_draft_empty_prompt(self):
        provider = {
            "id": "ai-money", "enabled": True, "chat_models": [],
            "image_models": ["qwen-image-2.1-turbo"],
            "video_models": ["seedance-2.5-standard-draft-to-video", "seedance-2.5-standard-t2v"],
            "audio_models": [],
        }
        main.resolve_model_capability_request(
            "ai-money", "qwen-image-2.1-turbo", "", "image_generation",
            input_counts={"prompt": 1, "image": 0}, input_roles={"prompt": 1},
            parameters={"resolution": "1k"},
            input_metadata={"prompt": [{"characters": 2730, "bytes": 8190}]},
            providers=[provider],
        )
        with self.assertRaisesRegex(HTTPException, "8 KiB"):
            main.resolve_model_capability_request(
                "ai-money", "qwen-image-2.1-turbo", "", "image_generation",
                input_counts={"prompt": 1, "image": 0}, input_roles={"prompt": 1},
                parameters={"resolution": "1k"},
                input_metadata={"prompt": [{"characters": 2731, "bytes": 8193}]},
                providers=[provider],
            )
        profile = main.resolve_model_capability_request(
            "ai-money", "seedance-2.5-standard-draft-to-video", "", "video_generation",
            input_counts={"prompt": 0, "image": 0, "video": 0, "audio": 0},
            input_roles={"prompt": 0, "source_video": 0},
            parameters={"draft_task_id": "draft-task-123"},
            operation="draft_to_video", providers=[provider],
        )
        self.assertEqual(profile["operation"], "draft_to_video")
        with self.assertRaises(HTTPException):
            main.resolve_model_capability_request(
                "ai-money", "seedance-2.5-standard-draft-to-video", "", "video_generation",
                input_counts={"prompt": 0, "image": 0, "video": 0, "audio": 0},
                input_roles={"prompt": 0, "source_video": 0},
                parameters={"draft_task_id": "   "},
                operation="draft_to_video", providers=[provider],
            )
        with self.assertRaises(HTTPException):
            main.resolve_model_capability_request(
                "ai-money", "seedance-2.5-standard-t2v", "", "video_generation",
                input_counts={"prompt": 0, "image": 0, "video": 0, "audio": 0},
                input_roles={"prompt": 0}, parameters={}, providers=[provider],
            )


@unittest.skipUnless(shutil.which("node"), "node is required for the shared front-end contract check")
class LaohuNovemberFrontendContractTests(unittest.TestCase):
    def test_profile_parameter_and_input_rules_match_backend_constraints(self):
        source = r"""
const c=require('./static/js/smart-model-capabilities.js');
const draft={model_id:'seedance-2.5-standard-draft-to-video',node_type:'video_generation',operation:'draft_to_video',validation_mode:'strict',readiness:'ready',runnable:true,selectable:true,inputs:{},parameters:{draft_task_id:{type:'string',level:'required',min_chars:1,source_field:'metadata.draft_task_id'},output_format:{type:'enum',options:['mp4','mov']},return_last_frame:{type:'boolean'}}};
const seedream={model_id:'seedream-v5.5-i2i',node_type:'image_generation',validation_mode:'strict',readiness:'ready',runnable:true,inputs:{prompt:{media_type:'text',role:'prompt',min:1,max:1},reference:{media_type:'image',role:'reference',min:1,max:10}},parameters:{resolution:{type:'enum',options:['1k','2k']},width:{type:'integer',min:240,max:11520,requires_with:'height',paired_min_pixels:921600,paired_max_pixels:8294400,paired_max_aspect_ratio:16},height:{type:'integer',min:240,max:11520,requires_with:'width',paired_min_pixels:921600,paired_max_pixels:8294400,paired_max_aspect_ratio:16}}};
const qwen={model_id:'qwen-image-2.1-turbo',node_type:'image_generation',validation_mode:'strict',readiness:'ready',runnable:true,inputs:{prompt:{media_type:'text',role:'prompt',min:1,max:1,max_bytes:8192},reference:{media_type:'image',role:'reference',min:0,max:4}},parameters:{resolution:{type:'enum',options:['1k','2k','720p'],default:'1k',options_require_input:{'720p':'reference'}}}};
const seedance={model_id:'seedance-2.5-standard-t2v',node_type:'video_generation',validation_mode:'strict',readiness:'ready',runnable:true,inputs:{prompt:{media_type:'text',role:'prompt',min:1,max:1}},parameters:{draft:{type:'boolean'},resolution:{type:'enum',options:['480p','720p','1080p']}}};
console.log(JSON.stringify({
  draftSelectable:c.modelSupportsInputs(draft,{}, {}, {}),
  draftMissing:c.parameterIssues(draft,{}),
  blankDraft:c.parameterIssues(draft,{draft_task_id:'   '}),
  seedreamWithResolution:c.parameterIssues(seedream,{width:11520,height:11520,resolution:'2k'}),
  seedreamWithoutResolution:c.parameterIssues(seedream,{width:11520,height:11520}),
  qwenWithoutReference:c.modelSupportsInputs(qwen,{text:1,image:0},{prompt:1},{resolution:'720p'}),
  qwenOversizedPrompt:c.inputIssues(qwen,{prompt:'茶'.repeat(2731)}),
  seedanceWrongDraftResolution:c.parameterIssues(seedance,{draft:true,resolution:'1080p'})
}));
"""
        result = subprocess.run(
            ["node", "-e", source], cwd=Path(__file__).resolve().parents[1],
            check=True, capture_output=True, text=True,
        )
        payload = __import__("json").loads(result.stdout)
        self.assertTrue(payload["draftSelectable"])
        self.assertIn("draft_task_id", payload["draftMissing"])
        self.assertIn("draft_task_id", payload["blankDraft"])
        self.assertEqual(payload["seedreamWithResolution"], {})
        self.assertIn("width", payload["seedreamWithoutResolution"])
        self.assertFalse(payload["qwenWithoutReference"])
        self.assertIn("prompt", payload["qwenOversizedPrompt"])
        self.assertIn("resolution", payload["seedanceWrongDraftResolution"])


class LaohuNovemberImageProtocolTests(unittest.TestCase):
    def test_seedream_55_parameters_map_and_keep_transparent_png_contract(self):
        body = main.ai_money_image_request_body(
            "高端护肤品电商主图",
            "seedream-v5.5-t2i",
            capability_parameters={
                "metadata": {
                    "resolution": "2k",
                    "output_format": "png",
                    "background": "transparent",
                    "watermark": False,
                }
            },
        )
        self.assertEqual(body["model"], "seedream-v5.5-t2i")
        self.assertEqual(body["metadata"]["background"], "transparent")
        self.assertEqual(body["metadata"]["output_format"], "png")
        self.assertIs(body["metadata"]["watermark"], False)

    def test_seedream_55_custom_dimensions_require_pair_and_stay_within_pixel_and_ratio_limits(self):
        params = {"metadata": {"width": 2048, "height": 1152}}
        validate_parameters("seedream-v5.5-i2i", params, {"image": 1}, prompt="将背景换成浅灰")
        for params in (
            {"metadata": {"width": 2048}},
            {"metadata": {"width": 11520, "height": 11520}},
            {"metadata": {"width": 240, "height": 5000}},
        ):
            with self.subTest(params=params), self.assertRaises(ValueError):
                validate_parameters("seedream-v5.5-i2i", params, {"image": 1}, prompt="将背景换成浅灰")
        validate_parameters(
            "seedream-v5.5-i2i",
            {"metadata": {"width": 2048, "height": 1152, "resolution": "2k"}},
            {"image": 1}, prompt="将背景换成浅灰",
        )
        # Seedream honors resolution when it is present; inactive dimensions
        # must not reject a request, while each dimension still has its own range.
        validate_parameters(
            "seedream-v5.5-i2i",
            {"metadata": {"width": 11520, "height": 11520, "resolution": "2k"}},
            {"image": 1}, prompt="将背景换成浅灰",
        )

    def test_seedream_layer_decomposition_requires_exactly_one_image_and_collects_every_layer(self):
        with self.assertRaises(HTTPException):
            main.ai_money_image_request_body("", "seedream-v5.5-layer-decomposition", [])
        raw = {"data": {"data": {"content": {"image_urls": [
            "https://cdn.example.com/base.jpg",
            "https://cdn.example.com/layer-1.png",
            "https://cdn.example.com/layer-2.png",
        ]}}}}
        self.assertEqual(
            [item["value"] for item in main.extract_images(raw)],
            [
                "https://cdn.example.com/base.jpg",
                "https://cdn.example.com/layer-1.png",
                "https://cdn.example.com/layer-2.png",
            ],
        )

    def test_qwen_21_turbo_rejects_720p_without_reference_and_oversized_utf8_prompt(self):
        with self.assertRaisesRegex(ValueError, "参考图片"):
            validate_parameters(
                "qwen-image-2.1-turbo", {"metadata": {"resolution": "720p"}}, {"image": 0},
                prompt="A cup on a table",
            )
        with self.assertRaisesRegex(ValueError, "8192"):
            validate_parameters(
                "qwen-image-2.1-turbo", {"metadata": {"resolution": "1k"}}, {"image": 0},
                prompt="茶" * 2731,
            )
        validate_parameters(
            "qwen-image-2.1-turbo", {"metadata": {"resolution": "720p"}}, {"image": 1},
            prompt="编辑参考图",
        )

    def test_minimax_image_preserves_documented_metadata_and_ordered_references(self):
        refs = ["https://cdn.example.com/one.png", "https://cdn.example.com/two.png"]
        body = main.ai_money_image_request_body(
            "用第二张的颜色调整第一张",
            "minimax-h3-image",
            refs,
            capability_parameters={"metadata": {"resolution": "1k", "output_format": "png", "ratio": "3:2"}},
        )
        self.assertEqual(body["images"], refs)
        self.assertEqual(body["metadata"], {"resolution": "1k", "output_format": "png", "ratio": "3:2"})


class LaohuNovemberVideoProtocolTests(unittest.TestCase):
    def test_seedance_flash_routes_multimodal_inputs_and_rejects_standard_only_settings(self):
        model = "seedance-2.5-global-flash-multi"
        body = main.ai_money_video_request_body(
            model, "测试", 5, image_urls=["image"], video_urls=["video"], audio_urls=["audio"],
            capability_parameters={"metadata": {"resolution": "720p", "omni_reference_task_type": "reference"}},
        )
        self.assertEqual(body["model"], model)
        self.assertEqual([item["type"] for item in body["metadata"]["content"]],
                         ["image_url", "video_url", "audio_url"])
        for settings in ({"resolution": "1080p"}, {"draft": True, "resolution": "480p"}):
            with self.assertRaises(HTTPException):
                main.ai_money_video_request_body(model, "测试", 5, capability_parameters={"metadata": settings})

    def test_avatar_uses_voice_duration_and_workflow_keeps_reference_video_list(self):
        avatar = main.ai_money_video_request_body("heygen-avatar-6", "", 5,
                                                  video_urls=["presenter"], audio_urls=["voice"])
        self.assertEqual(avatar, {"model": "heygen-avatar-6",
                                  "metadata": {"video_url": "presenter", "audio_urls": ["voice"]}})
        workflow = main.ai_money_video_request_body("minimax-h3-comfyui-charswap", "替换角色", 5,
                                                    image_urls=["portrait"], video_urls=["scene"])
        self.assertEqual(workflow["images"], ["portrait"])
        self.assertEqual(workflow["metadata"]["video_url"], ["scene"])
        self.assertEqual(workflow["seconds"], "5")

    def test_minimax_comfyui_max_keeps_ordered_images_and_audio_on_specialist_fields(self):
        images = ["https://cdn.example.com/a.png", "https://cdn.example.com/b.png"]
        audios = ["https://cdn.example.com/voice-1.mp3", "https://cdn.example.com/voice-2.wav"]
        body = main.ai_money_video_request_body(
            "minimax-h3-comfyui-max",
            "<Picture 1> and <Picture 2> move to music",
            6,
            image_urls=images,
            audio_urls=audios,
            capability_parameters={"seconds": "6", "metadata": {"resolution": "608p", "ratio": "16:9"}},
        )
        self.assertEqual(body["seconds"], "6")
        self.assertEqual(body["images"], images)
        self.assertEqual(body["metadata"]["audio_urls"], audios)
        self.assertNotIn("content", body["metadata"])
        with self.assertRaises(HTTPException):
            main.ai_money_video_request_body("minimax-h3-comfyui-max", "Animate", 5, video_urls=["v.mp4"])

    def test_flash_video_models_preserve_video_references_and_root_parameters(self):
        for model, videos in (
            ("laohu-video-g-omni-1.2-flash-lowprice", ["https://cdn.example.com/ref.mp4"]),
            ("kling-v4-flash", [f"https://cdn.example.com/ref-{i}.mp4" for i in range(1, 4)]),
        ):
            with self.subTest(model=model):
                images = ["https://cdn.example.com/keyframe-1.png", "https://cdn.example.com/keyframe-2.png"]
                body = main.ai_money_video_request_body(
                    model,
                    "Keep subject identity and camera direction",
                    8,
                    image_urls=images,
                    video_urls=videos,
                    capability_parameters=platform_parameters(model, "video_generation", {
                        "duration": 8, "resolution": "720p", "aspect_ratio": "16:9",
                    }),
                )
                self.assertEqual(body["images"], images)
                self.assertEqual(body["metadata"]["video_url"], videos)
                self.assertEqual(body["resolution"], "720p")
                self.assertEqual(body["aspect_ratio"], "16:9")

    def test_seedance_draft_to_video_sends_only_required_draft_metadata_and_preserves_false(self):
        for model in ("seedance-2.5-standard-draft-to-video", "seedance-2.5-global-standard-draft-to-video"):
            with self.subTest(model=model):
                body = main.ai_money_video_request_body(
                    model,
                    "",
                    9,
                    image_urls=[], video_urls=[], audio_urls=[],
                    capability_parameters={"metadata": {
                        "draft_task_id": "draft-task-123",
                        "output_format": "mp4",
                        "return_last_frame": False,
                    }},
                )
                self.assertEqual(body, {"model": model, "metadata": {
                    "draft_task_id": "draft-task-123",
                    "output_format": "mp4",
                    "return_last_frame": False,
                }})
                with self.assertRaises(HTTPException):
                    main.ai_money_video_request_body(model, "", 9)
                with self.assertRaises(HTTPException):
                    main.ai_money_video_request_body(
                        model, "", 9, image_urls=["https://cdn.example.com/ref.png"],
                        capability_parameters={"metadata": {"draft_task_id": "draft-task-123"}},
                    )

    def test_seedance_sample_mode_requires_480p_and_multi_mode_constraints_are_checked(self):
        validate_parameters("seedance-2.5-standard-t2v", {"draft": True, "resolution": "480p"}, {"image": 0, "video": 0}, prompt="sample")
        with self.assertRaisesRegex(ValueError, "480p"):
            validate_parameters("seedance-2.5-standard-t2v", {"draft": True, "resolution": "1080p"}, {"image": 0, "video": 0}, prompt="sample")
        validate_parameters(
            "seedance-2.5-standard-multi",
            {"omni_reference_task_type": "edit", "ratio": "adaptive", "duration": -1},
            {"image": 0, "video": 1, "audio": 0}, prompt="edit source",
        )
        with self.assertRaisesRegex(ValueError, "adaptive"):
            validate_parameters(
                "seedance-2.5-standard-multi",
                {"omni_reference_task_type": "edit", "ratio": "16:9", "duration": -1},
                {"image": 0, "video": 1, "audio": 0}, prompt="edit source",
            )
        for task_type, params in (
            ("auto", {"omni_reference_task_type": "auto", "duration": -1}),
            ("edit", {"omni_reference_task_type": "edit", "duration": -1, "aspect_ratio": "adaptive"}),
            ("extend", {"omni_reference_task_type": "extend", "duration": -1, "aspect_ratio": "adaptive"}),
        ):
            with self.subTest(task_type=task_type):
                mapped = platform_parameters("seedance-2.5-standard-multi", "video_generation", params)
                body = main.ai_money_video_request_body(
                    "seedance-2.5-standard-multi", "Continue the scene", 5,
                    video_urls=["https://cdn.example.com/source.mp4"], capability_parameters=mapped,
                )
                self.assertEqual(body["metadata"]["duration"], -1)
                self.assertNotIn("seconds", body)
        regular_parameters = platform_parameters("seedance-2.5-standard-t2v", "video_generation", {
            "duration": 6, "resolution": "720p", "draft": False,
        })
        regular_body = main.ai_money_video_request_body(
            "seedance-2.5-standard-t2v", "A quiet train crossing a bridge", 5,
            capability_parameters=regular_parameters,
        )
        self.assertEqual(regular_body["seconds"], "6")
        self.assertNotIn("duration", regular_body["metadata"])


class LaohuUpscalerContractTests(unittest.IsolatedAsyncioTestCase):
    VIDEO_UPSCALERS = (
        "laohu-upscaler",
        "vosr2-video-upscale",
        "FlashVSR_video_upscale",
        "FashVSR_video_upscale",
        "Topaz-Upscale-LowPirce",
    )

    def test_laohu_upscaler_profile_maps_one_mp4_to_native_content_contract(self):
        profile = ai_money_profile_from_model_id("laohu-upscaler", "video_generation")
        self.assertGreaterEqual(profile["version"], 3)
        self.assertEqual(profile["operation"], "video_upscale")
        self.assertEqual(profile["platform"]["endpoint"], "/v1/videos")
        self.assertEqual(set(profile["inputs"]), {"source_video"})
        self.assertEqual(profile["inputs"]["source_video"]["min"], 1)
        self.assertEqual(profile["inputs"]["source_video"]["max"], 1)
        self.assertEqual(profile["parameters"]["resolution"]["options"], ["720p", "1080p", "2k", "4k"])
        self.assertEqual(profile["parameters"]["resolution"]["default"], "1080p")
        self.assertEqual(profile["request_mapping"]["source_video"], "metadata.content")
        self.assertEqual(
            platform_parameters("laohu-upscaler", "video_generation", {"resolution": "4k"}),
            {"metadata": {"resolution": "4k"}},
        )

    def test_upscaler_profiles_allow_only_required_media_and_reject_real_prompt_text(self):
        image_provider = {
            "id": "ai-money", "enabled": True,
            "image_models": ["vosr2-image-upscale"],
            "chat_models": [], "video_models": [], "audio_models": [],
        }
        image_profile = ai_money_profile_from_model_id("vosr2-image-upscale", "image_generation")
        self.assertNotIn("prompt", image_profile["inputs"])
        self.assertNotIn("prompt", image_profile["request_mapping"])
        self.assertEqual(image_profile["inputs"]["reference"]["min"], 1)
        self.assertEqual(image_profile["request_mapping"]["reference"], "images")
        main.MODEL_CAPABILITY_REGISTRY.validate_request(
            [image_provider], "ai-money", "vosr2-image-upscale", "image_generation",
            input_counts={"prompt": 0, "image": 1}, input_roles={"reference": 1},
        )
        with self.assertRaisesRegex(ModelCapabilityError, "不支持文本输入"):
            main.MODEL_CAPABILITY_REGISTRY.validate_request(
                [image_provider], "ai-money", "vosr2-image-upscale", "image_generation",
                input_counts={"prompt": 1, "image": 1}, input_roles={"prompt": 1, "reference": 1},
            )

        for model in self.VIDEO_UPSCALERS:
            with self.subTest(model=model):
                profile = ai_money_profile_from_model_id(model, "video_generation")
                provider = {
                    "id": "ai-money", "enabled": True,
                    "image_models": [], "chat_models": [], "video_models": [model], "audio_models": [],
                }
                self.assertNotIn("prompt", profile["inputs"])
                self.assertNotIn("prompt", profile["request_mapping"])
                self.assertEqual(profile["inputs"]["source_video"]["min"], 1)
                self.assertEqual(profile["inputs"]["source_video"]["max"], 1)
                if model == "FlashVSR_video_upscale":
                    self.assertEqual(profile["inputs"]["source_video"]["max_pixels"], 854 * 480)
                    self.assertEqual(profile["inputs"]["source_video"]["min_duration_seconds"], 3)
                    self.assertEqual(profile["inputs"]["source_video"]["max_duration_seconds"], 15)
                main.MODEL_CAPABILITY_REGISTRY.validate_request(
                    [provider], "ai-money", model, "video_generation",
                    input_counts={"prompt": 0, "video": 1}, input_roles={"source_video": 1},
                )
                with self.assertRaisesRegex(ModelCapabilityError, "不支持文本输入"):
                    main.MODEL_CAPABILITY_REGISTRY.validate_request(
                        [provider], "ai-money", model, "video_generation",
                        input_counts={"prompt": 1, "video": 1}, input_roles={"prompt": 1, "source_video": 1},
                    )

    def test_upscaler_request_bodies_keep_media_mapping_and_never_send_prompt(self):
        image_body = main.ai_money_image_request_body(
            "", "vosr2-image-upscale", ["https://upload.example/image.png"],
        )
        self.assertEqual(image_body, {
            "model": "vosr2-image-upscale",
            "images": ["https://upload.example/image.png"],
        })
        with self.assertRaisesRegex(HTTPException, "不接受提示词"):
            main.ai_money_image_request_body(
                "保留这段文字", "vosr2-image-upscale", ["https://upload.example/image.png"],
            )
        for references in ([], ["https://upload.example/one.png", "https://upload.example/two.png"]):
            with self.subTest(image_reference_count=len(references)), self.assertRaises(HTTPException):
                main.ai_money_image_request_body("", "vosr2-image-upscale", references)

        laohu_body = main.ai_money_video_request_body(
            "laohu-upscaler", "", 7,
            video_urls=["https://upload.example/source.mp4"],
            capability_parameters={"resolution": "2k"},
        )
        self.assertEqual(laohu_body, {
            "model": "laohu-upscaler",
            "metadata": {
                "resolution": "2k",
                "content": [{"type": "video_url", "video_url": {"url": "https://upload.example/source.mp4"}}],
            },
        })
        self.assertNotIn("prompt", laohu_body)
        self.assertNotIn("seconds", laohu_body)
        with self.assertRaisesRegex(HTTPException, "不接受提示词"):
            main.ai_money_video_request_body(
                "laohu-upscaler", "保留这段文字", 7,
                video_urls=["https://upload.example/source.mp4"],
            )
        for images, videos in (
            ([], []),
            (["https://upload.example/reference.png"], ["https://upload.example/source.mp4"]),
            ([], ["https://upload.example/one.mp4", "https://upload.example/two.mp4"]),
        ):
            with self.subTest(image_count=len(images), video_count=len(videos)), self.assertRaises(HTTPException):
                main.ai_money_video_request_body("laohu-upscaler", "", 7, image_urls=images, video_urls=videos)

        for model in self.VIDEO_UPSCALERS[1:]:
            with self.subTest(model=model):
                body = main.ai_money_video_request_body(
                    model, "", 7, video_urls=["https://upload.example/source.mp4"],
                )
                self.assertNotIn("prompt", body)
                self.assertNotIn("seconds", body)
                with self.assertRaisesRegex(HTTPException, "不接受提示词"):
                    main.ai_money_video_request_body(
                        model, "不要静默丢弃", 7, video_urls=["https://upload.example/source.mp4"],
                    )

    async def test_laohu_upscaler_http_flow_uploads_video_and_submits_content_without_prompt(self):
        payload = main.CanvasVideoRequest(
            provider_id="ai-money", model="laohu-upscaler", prompt="",
            videos=["/api/materials/source-video"], parameters={"resolution": "4k"},
        )
        provider = {"id": "ai-money", "base_url": "https://api.lao-hu.com"}
        client = FakeAsyncClient([{"id": "upscale-task"}], [])
        upload = AsyncMock(return_value="https://upload.example/source.mp4")
        save_result = AsyncMock(return_value="/api/results/upscaled.mp4")
        with patch.object(main, "provider_env_key_value", return_value="fixture-key"), \
             patch.object(main.httpx, "AsyncClient", return_value=client), \
             patch.object(main, "ai_money_upload_reference", new=upload), \
             patch.object(main, "video_output_urls", return_value=["https://cdn.example/upscaled.mp4"]), \
             patch.object(main, "save_remote_video_to_output", new=save_result):
            result = await main.generate_ai_money_video(
                payload, provider, {"resolution": "4k"},
            )

        upload.assert_awaited_once_with(client, provider, "/api/materials/source-video", "video")
        self.assertEqual(client.post_calls[0][0], "https://api.lao-hu.com/v1/videos")
        body = client.post_calls[0][1]["json"]
        self.assertEqual(body, {
            "model": "laohu-upscaler",
            "metadata": {
                "resolution": "4k",
                "content": [{"type": "video_url", "video_url": {"url": "https://upload.example/source.mp4"}}],
            },
        })
        self.assertEqual(result["videos"], ["/api/results/upscaled.mp4"])

    async def test_runninghub_public_upscaler_schemas_submit_media_without_fake_prompt(self):
        snapshot_path = Path(__file__).resolve().parents[1] / "data/model_capabilities/snapshots/runninghub-cn.json"
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        public_items = snapshot.get("items") or []
        image_definition = next(item for item in public_items if item.get("name_en") == "topazlabs-image-upscale-cgi")
        video_definition = next(item for item in public_items if item.get("name_en") == "rh-video-upscaler")
        profiles = main.MODEL_CAPABILITY_REGISTRY.runninghub_snapshot_profiles("cn")
        self.assertNotIn("prompt", profiles["topazlabs-image-upscale-cgi"]["inputs"])
        self.assertNotIn("prompt", profiles["rh-video-upscaler"]["inputs"])
        self.assertIsNone(main.runninghub_schema_prompt_field([{"fieldKey": "input", "type": "IMAGE"}]))
        self.assertEqual(
            main.runninghub_schema_prompt_field([{"fieldKey": "input", "type": "STRING"}])["fieldKey"],
            "input",
        )

        provider = {"id": "runninghub", "rh_region": "cn"}
        client = FakeAsyncClient([
            {"code": 0, "data": {"taskId": "image-task"}},
            {"code": 0, "data": {"taskId": "video-task"}},
        ], [])
        upload = AsyncMock(side_effect=["rh-upload-image", "rh-upload-video"])
        model_definitions = {
            "topazlabs-image-upscale-cgi": image_definition,
            "rh-video-upscaler": video_definition,
        }
        async def model_definition(_provider, model):
            return model_definitions[model]

        with patch.object(main.httpx, "AsyncClient", return_value=client), \
             patch.object(main, "runninghub_model_definition", new=AsyncMock(side_effect=model_definition)), \
             patch.object(main, "runninghub_task_endpoint", return_value="https://runninghub.example/openapi"), \
             patch.object(main, "runninghub_upload_reference", new=upload), \
             patch.object(main, "runninghub_json_headers", return_value={}), \
             patch.object(main, "runninghub_extract_image", return_value={"type": "url", "value": "/api/results/upscaled.png"}), \
             patch.object(main, "video_output_urls", return_value=["https://cdn.example/upscaled.mp4"]), \
             patch.object(main, "save_remote_video_to_output", new=AsyncMock(return_value="/api/results/upscaled.mp4")):
            image_result, _image_raw = await main.generate_runninghub_provider_image(
                "", "1024x1024", "topazlabs-image-upscale-cgi",
                [{"url": "/api/materials/source.png"}], provider, {"scale": "2x", "prompt": ""},
            )
            video_result = await main.generate_runninghub_video(
                main.CanvasVideoRequest(
                    provider_id="runninghub", model="rh-video-upscaler", prompt="",
                    videos=["/api/materials/source.mp4"],
                ),
                provider,
                {"targetResolution": "1080p", "prompt": ""},
            )

        self.assertNotIn("prompt", client.post_calls[0][1]["json"])
        self.assertEqual(client.post_calls[0][1]["json"]["imageUrl"], "rh-upload-image")
        self.assertEqual(client.post_calls[0][1]["json"]["scale"], "2x")
        self.assertNotIn("prompt", client.post_calls[1][1]["json"])
        self.assertEqual(client.post_calls[1][1]["json"]["videoUrl"], "rh-upload-video")
        self.assertEqual(client.post_calls[1][1]["json"]["targetResolution"], "1080p")
        self.assertEqual(image_result["value"], "/api/results/upscaled.png")
        self.assertEqual(video_result["videos"], ["/api/results/upscaled.mp4"])

    async def test_runninghub_media_only_upscalers_reject_real_text_before_upload(self):
        snapshot_path = Path(__file__).resolve().parents[1] / "data/model_capabilities/snapshots/runninghub-cn.json"
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        public_items = snapshot.get("items") or []
        image_definition = next(item for item in public_items if item.get("name_en") == "topazlabs-image-upscale-cgi")
        video_definition = next(item for item in public_items if item.get("name_en") == "rh-video-upscaler")
        provider = {"id": "runninghub", "rh_region": "cn"}
        upload = AsyncMock(return_value="must-not-upload")

        with patch.object(main, "runninghub_model_definition", new=AsyncMock(return_value=image_definition)), \
             patch.object(main, "runninghub_upload_reference", new=upload):
            with self.assertRaisesRegex(HTTPException, "不支持提示词"):
                await main.generate_runninghub_provider_image(
                    "这段真实文字不能被丢弃", "1024x1024", "topazlabs-image-upscale-cgi",
                    [{"url": "/api/materials/source.png"}], provider, {"scale": "2x"},
                )

        with patch.object(main, "runninghub_model_definition", new=AsyncMock(return_value=video_definition)), \
             patch.object(main, "runninghub_upload_reference", new=upload):
            with self.assertRaisesRegex(HTTPException, "不支持提示词"):
                await main.generate_runninghub_video(
                    main.CanvasVideoRequest(
                        provider_id="runninghub", model="rh-video-upscaler", prompt="这段真实文字不能被丢弃",
                        videos=["/api/materials/source.mp4"],
                    ),
                    provider,
                    {"targetResolution": "1080p"},
                )
        upload.assert_not_awaited()


class LaohuNovemberHttpFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_image_input_is_rejected_before_reference_upload(self):
        upload = AsyncMock()
        with patch.object(main, "ai_money_upload_reference", new=upload):
            with self.assertRaises(HTTPException):
                await main.generate_ai_money_image(
                    "茶" * 2731, "1024x1024", "auto", "qwen-image-2.1-turbo",
                    [{"url": "https://cdn.example.com/reference.png"}],
                    {"id": "ai-money", "base_url": "https://api.lao-hu.com"},
                    capability_parameters={"metadata": {"resolution": "720p"}},
                )
        upload.assert_not_awaited()
        with patch.object(main, "ai_money_upload_reference", new=upload):
            with self.assertRaisesRegex(HTTPException, "参考图片"):
                await main.generate_ai_money_image(
                    "A small blue chair in a bright room", "1024x1024", "auto", "qwen-image-2.1-turbo",
                    [], {"id": "ai-money", "base_url": "https://api.lao-hu.com"},
                    capability_parameters={"metadata": {"resolution": "720p"}},
                )
        upload.assert_not_awaited()

    async def test_minimax_comfyui_submit_poll_and_collect_use_same_specialist_endpoint(self):
        client = FakeAsyncClient(
            post_bodies=[{"data": {"id": "task-minimax-1", "status": "PENDING"}}],
            get_bodies=[{"data": {"status": "SUCCESS", "result_url": "https://cdn.example.com/result.mp4"}}],
        )
        payload = SimpleNamespace(
            model="minimax-h3-comfyui-max", prompt="A moving green teapot", duration=6,
            aspect_ratio="16:9", resolution="608p",
            images=[SimpleNamespace(url="https://cdn.example.com/one.png"), SimpleNamespace(url="https://cdn.example.com/two.png")],
            videos=[], audios=["https://cdn.example.com/voice-1.mp3", "https://cdn.example.com/voice-2.wav"],
            generate_audio=False, return_last_frame=False, seed=None,
        )
        with patch.object(main.httpx, "AsyncClient", return_value=client), \
             patch.object(main, "api_headers", return_value={}), \
             patch.object(main.asyncio, "sleep", new=AsyncMock()), \
             patch.object(main, "save_remote_video_to_output", new=AsyncMock(return_value="/api/results/minimax-video")):
            result = await main.generate_ai_money_video(
                payload,
                {"id": "ai-money", "base_url": "https://api.lao-hu.com"},
                platform_parameters("minimax-h3-comfyui-max", "video_generation", {
                    "duration": 6, "resolution": "608p", "aspect_ratio": "16:9",
                }),
            )
        self.assertEqual(len(client.post_calls), 1)
        self.assertEqual(client.post_calls[0][0], "https://api.lao-hu.com/v1/video/generations")
        self.assertEqual(client.get_calls[0][0], "https://api.lao-hu.com/v1/video/generations/task-minimax-1")
        sent = client.post_calls[0][1]["json"]
        self.assertEqual(sent["images"], ["https://cdn.example.com/one.png", "https://cdn.example.com/two.png"])
        self.assertEqual(sent["metadata"]["audio_urls"], ["https://cdn.example.com/voice-1.mp3", "https://cdn.example.com/voice-2.wav"])
        self.assertEqual(result["videos"], ["/api/results/minimax-video"])

    async def test_valid_draft_ignores_canvas_legacy_defaults_and_posts_only_model_and_metadata(self):
        client = FakeAsyncClient(
            post_bodies=[{"data": {"id": "task-draft-1", "status": "PENDING"}}],
            get_bodies=[{"data": {"status": "SUCCESS", "video_url": "https://cdn.example.com/draft.mp4"}}],
        )
        payload = main.CanvasVideoRequest(
            provider_id="ai-money",
            model="seedance-2.5-standard-draft-to-video",
            prompt="",
            parameters={"draft_task_id": "draft-task-123", "return_last_frame": False},
        )
        with patch.object(main.httpx, "AsyncClient", return_value=client), \
             patch.object(main, "api_headers", return_value={}), \
             patch.object(main.asyncio, "sleep", new=AsyncMock()), \
             patch.object(main, "save_remote_video_to_output", new=AsyncMock(return_value="/api/results/draft-video")):
            platform = main.MODEL_CAPABILITY_REGISTRY.platform_parameters(
                {**ai_money_profile_from_model_id("seedance-2.5-standard-draft-to-video", "video_generation"), "validation_mode": "strict"},
                {"draft_task_id": "draft-task-123", "return_last_frame": False},
            )
            result = await main.generate_ai_money_video(
                SimpleNamespace(
                    model=payload.model, prompt=payload.prompt, duration=payload.duration,
                    aspect_ratio=payload.aspect_ratio, resolution=payload.resolution,
                    images=payload.images, videos=payload.videos, audios=payload.audios,
                    generate_audio=payload.generate_audio, return_last_frame=payload.return_last_frame,
                    seed=payload.seed,
                ),
                {"id": "ai-money", "base_url": "https://api.lao-hu.com"},
                platform,
            )
        self.assertEqual(client.post_calls[0][0], "https://api.lao-hu.com/v1/videos")
        self.assertEqual(client.post_calls[0][1]["json"], {
            "model": "seedance-2.5-standard-draft-to-video",
            "metadata": {"draft_task_id": "draft-task-123", "return_last_frame": False},
        })
        self.assertEqual(len(client.post_calls), 1)
        self.assertEqual(result["videos"], ["/api/results/draft-video"])

    async def test_invalid_draft_request_is_rejected_before_any_provider_post(self):
        client = FakeAsyncClient(post_bodies=[], get_bodies=[])
        payload = SimpleNamespace(
            model="seedance-2.5-standard-draft-to-video", prompt="", duration=5,
            aspect_ratio="16:9", resolution="1080p", images=[], videos=[], audios=[],
            generate_audio=False, return_last_frame=False, seed=None,
        )
        with patch.object(main.httpx, "AsyncClient", return_value=client), \
             patch.object(main, "api_headers", return_value={}):
            with self.assertRaises(HTTPException):
                await main.generate_ai_money_video(
                    payload, {"id": "ai-money", "base_url": "https://api.lao-hu.com"},
                    {"metadata": {"draft_task_id": "   "}},
                )
        self.assertEqual(client.post_calls, [])
        self.assertEqual(client.get_calls, [])

    async def test_layer_decomposition_response_is_collected_in_documented_image_order(self):
        raw = {"data": {"id": "task-layers", "status": "SUCCESS", "data": {"content": {"image_urls": [
            "https://cdn.example.com/base.jpg",
            "https://cdn.example.com/layer-1.png",
            "https://cdn.example.com/layer-2.png",
        ]}}}}
        client = FakeAsyncClient(post_bodies=[raw], get_bodies=[])
        provider = {"id": "ai-money", "base_url": "https://api.lao-hu.com"}

        async def fake_generate_ai_image(*args, **kwargs):
            prompt, size, quality, model, refs, _provider_id, aspect_ratio, resolution, platform_parameters, _region = args
            return await main.generate_ai_money_image(
                prompt, size, quality, model, refs, provider, aspect_ratio,
                resolution, platform_parameters,
            )

        saved = []

        async def save_image(item, prefix=""):
            saved.append(item["value"])
            return f"/api/results/layer-{len(saved)}"

        profile = ai_money_profile_from_model_id("seedream-v5.5-layer-decomposition", "image_generation")
        profile["provider_id"] = "ai-money"
        profile["validation_mode"] = "strict"
        with patch.object(main, "provider_env_key_value", return_value="fixture-key"), \
             patch.object(main.httpx, "AsyncClient", return_value=client), \
             patch.object(main, "get_api_provider", return_value=provider), \
             patch.object(main, "resolve_model_capability_request", return_value=profile), \
             patch.object(main.MODEL_CAPABILITY_REGISTRY, "platform_parameters", return_value={}), \
             patch.object(main, "generate_ai_image", new=AsyncMock(side_effect=fake_generate_ai_image)), \
             patch.object(main, "save_ai_image_to_output", side_effect=save_image), \
             patch.object(main, "save_to_history"), \
             patch.object(main.PROJECT_STORAGE, "update_result_metadata"), \
             patch.object(main.manager, "broadcast_new_image", new=AsyncMock()):
            result = await main.build_online_image_result(main.OnlineImageRequest(
                prompt="Split product photo into layers",
                provider_id="ai-money",
                model="seedream-v5.5-layer-decomposition",
                reference_images=[main.AIReference(url="https://cdn.example.com/source.png")],
            ))
        self.assertEqual(len(client.post_calls), 1)
        self.assertEqual(client.post_calls[0][0], "https://api.lao-hu.com/v1/image/generations")
        self.assertEqual(saved, [
            "https://cdn.example.com/base.jpg",
            "https://cdn.example.com/layer-1.png",
            "https://cdn.example.com/layer-2.png",
        ])
        self.assertEqual(result["images"], [
            "/api/results/layer-1", "/api/results/layer-2", "/api/results/layer-3",
        ])
