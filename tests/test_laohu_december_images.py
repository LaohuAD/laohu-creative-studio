"""Exact December image contracts. Vendor calls in these tests are simulated."""
import json
import unittest
from unittest.mock import patch

import httpx
from fastapi import HTTPException

import main
from model_capabilities import ai_money_profile_from_model_id
from provider_fixture import ConfiguredProvidersMixin


IMAGE = "https://example.org/original.png"
REF = "https://example.org/reference.png"
MASK = "https://example.org/mask.png"
IMAGE_NODE = "image_generation"


def mapped(model, parameters):
    profile = ai_money_profile_from_model_id(model, IMAGE_NODE)
    return main.MODEL_CAPABILITY_REGISTRY.platform_parameters(
        {**profile, "validation_mode": "strict"}, parameters,
    )


class DecemberImages(ConfiguredProvidersMixin, unittest.IsolatedAsyncioTestCase):
    async def test_upscaler_preflight_validates_known_dimensions_against_selected_resolution(self):
        def dry(resolution, width):
            return main.model_capability_dry_run(main.ModelCapabilityDryRunRequest(
                provider_id="ai-money", model_id="comfyui-kandinsky-imagesr-2",
                node_type=IMAGE_NODE, inputs={"reference": [IMAGE]}, input_counts={"image": 1},
                input_roles={"reference": 1}, parameters={"resolution": resolution},
                input_metadata={"reference": [{"width": width, "height": 768}]},
            ))

        with patch.object(main.httpx, "AsyncClient") as client:
            self.assertFalse((await dry("4k", 2048))["network_requested"])
            with self.assertRaises(HTTPException):
                await dry("2k", 2048)
            client.assert_not_called()

    def test_exact_request_envelopes(self):
        cases = [
            ("Anima-base-t2i", "海边", [], {"aspect_ratio": "2:3"}, {"metadata": {"ratio": "2:3"}}),
            ("Anima-v1-t2i", "海边", [], {"aspect_ratio": "3:4"}, {"metadata": {"ratio": "3:4"}}),
            ("moss-image-jc", "海边", [], {"aspect_ratio": "3:4", "resolution": "4k"},
             {"metadata": {"ratio": "3:4", "resolution": "4k"}}),
            ("comfyui-moss-portrait", "人像", [], {"aspect_ratio": "3:4"}, {"metadata": {"ratio": "3:4"}}),
            ("comfyui-wonder-3.5", "", [IMAGE], {"resolution": "4k"}, {"metadata": {"resolution": "4k"}}),
            ("laohu-image-muse2", "灯塔", [IMAGE], {"resolution": "2K", "aspect_ratio": "auto"}, {"resolution": "2K"}),
            ("laohu-ideogram-4.6", "海报", [IMAGE], {"resolution": "4k"}, {"metadata": {"resolution": "4k"}}),
            ("moss-image", "海边", [], {"aspect_ratio": "9:16"}, {"metadata": {"ratio": "9:16"}}),
            ("qwen-image-global-2.1", "统一背景", [IMAGE, REF],
             {"aspect_ratio": "1:1", "resolution": "4k", "seed": 0},
             {"metadata": {"ratio": "1:1", "resolution": "4k", "seed": 0}}),
            ("comfyui-ben3-background-removal", "", [IMAGE], {}, {}),
            ("comfyui-rmbg3-background-removal", "", [IMAGE], {}, {}),
            ("comfyui-rmbg3-background-removal", "薄纱", [IMAGE], {}, {}),
            ("comfyui-kandinsky-imagesr-2", "", [IMAGE], {"resolution": "4k"}, {"metadata": {"resolution": "4k"}}),
            ("flux-3.1-image", "放到桌上", [IMAGE, REF], {"resolution": "2.5K", "seed": 0, "quality": "high"},
             {"resolution": "2.5K", "seed": 0, "quality": "high"}),
            ("ideogram-v4.6", "海报", [], {"enable_prompt_expansion": False, "background": "transparent"},
             {"enable_prompt_expansion": False, "background": "transparent"}),
            ("ideogram-v4.6-edit", "修改招牌", [IMAGE, REF], {"mask_url": MASK, "edit_precision": "high"},
             {"mask_url": MASK, "edit_precision": "high"}),
            ("recraft-v2", "灯塔", [], {"aspect_ratio": "1:2"}, {"aspect_ratio": "1:2"}),
        ]
        for model, prompt, images, parameters, expected in cases:
            with self.subTest(model=model, prompt=prompt):
                body = main.ai_money_image_request_body(
                    prompt, model, images, capability_parameters=mapped(model, parameters),
                )
                self.assertEqual(body, {"model": model, **({"prompt": prompt} if prompt else {}),
                                        **({"images": images} if images else {}), **expected})

    async def test_rejects_invalid_requests_before_upload_or_submit(self):
        cases = [
            ("Anima-v1-t2i", "图", [{"url": IMAGE}], {}),
            ("Anima-base-t2i", "图", [], {"metadata": {"seed": 42}}),
            ("moss-image", "图", [{"url": IMAGE}], {}),
            ("qwen-image-global-2.1", "图", [{"url": IMAGE}] * 11, {}),
            ("qwen-image-global-2.1", "图", [], {"metadata": {"megapixels": 4}}),
            ("qwen-image-global-2.1", "图", [], {"metadata": {"seed": -1}}),
            ("comfyui-ben3-background-removal", "图", [{"url": IMAGE}], {}),
            ("comfyui-rmbg3-background-removal", "图" * 301, [{"url": IMAGE}], {}),
            ("comfyui-rmbg3-background-removal", "", [{"url": IMAGE, "width": 500, "height": 200}], {}),
            ("comfyui-ben3-background-removal", "", [{"url": IMAGE, "mime": "image/gif"}], {}),
            ("comfyui-kandinsky-imagesr-2", "", [{"url": IMAGE, "width": 2048, "height": 768}],
             {"metadata": {"resolution": "2k"}}),
            ("flux-3.1-image", "图", [{"url": IMAGE}] * 11, {}),
            ("flux-3.1-image", "图", [{"url": "http://example.org/photo.jpg"}], {}),
            ("ideogram-v4.6", "图", [], {"quality": "very_low", "resolution": "4k"}),
            ("ideogram-v4.6-edit", "图", [{"url": IMAGE}] * 5, {"mask_url": MASK}),
            ("ideogram-v4.6-edit", "图", [], {"mask_url": MASK}),
            ("recraft-v2", "图", [], {"seed": 42}),
        ]
        with patch.object(main.httpx, "AsyncClient") as client:
            for model, prompt, refs, params in cases:
                with self.subTest(model=model, params=params):
                    with self.assertRaises(HTTPException) as caught:
                        await main.generate_ai_money_image(
                            prompt, "", "", model, refs, {"id": "ai-money"}, capability_parameters=params,
                        )
                    self.assertEqual(caught.exception.status_code, 400)
            client.assert_not_called()

    async def test_promptless_quote_and_submission_use_the_same_body(self):
        model = "comfyui-kandinsky-imagesr-2"
        body = {"model": model, "images": [IMAGE], "metadata": {"resolution": "4k"}}
        result_url = "https://example.org/result.png"
        seen = []

        def responder(request):
            seen.append((request.method, request.url.path, json.loads(request.content) if request.content else None))
            if request.url.path.endswith("/estimate"):
                return httpx.Response(200, json={"estimate_available": True, "currency": "CNY", "amount": 0.1})
            if request.method == "POST":
                return httpx.Response(200, json={"data": {"id": "image-job", "status": "QUEUED"}})
            return httpx.Response(200, json={"data": {"id": "image-job", "status": "SUCCESS", "result_url": result_url}})

        real_client = httpx.AsyncClient
        def fake_client(**kwargs):
            return real_client(transport=httpx.MockTransport(responder), **kwargs)

        with patch.object(main.LAOHU_ACCOUNT_STATE, "resolve_model_key", return_value="test-key"), \
                patch.object(main.httpx, "AsyncClient", side_effect=fake_client):
            quote = await main.canvas_cost_estimate(main.CanvasCostEstimateRequest(
                provider_id="ai-money", model_id=model, node_type=IMAGE_NODE, inputs={"reference": [IMAGE]},
                parameters={"resolution": "4k"},
            ))
            self.assertTrue(json.loads(quote.body)["estimate_available"], quote.body)
            self.assertEqual(seen, [("POST", "/v1/image/generations/estimate", body)])
            result, _ = await main.generate_ai_money_image(
                "", "", "", model, [{"url": IMAGE, "width": 1024, "height": 768}],
                main.get_api_provider("ai-money"), capability_parameters=mapped(model, {"resolution": "4k"}),
            )
        self.assertEqual(result["value"], result_url)
        self.assertEqual(seen[1:], [("POST", "/v1/image/generations", body),
                                    ("GET", "/v1/image/generations/image-job", None)])
