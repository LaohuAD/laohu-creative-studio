"""费用查询只报价，不生成、不上传、不保存；使用隔离凭据与假供应商。"""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
from provider_fixture import ConfiguredProvidersMixin


class CanvasPricingTests(ConfiguredProvidersMixin, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.assertTrue(hasattr(main, 'canvas_cost_estimate'), '缺少独立的免费费用查询接口')

    def payload(self, **changes):
        values = dict(provider_id='ai-money', model_id='qwen-image-2.1-turbo',
                      node_type='image_generation', inputs={'prompt': 'A blue ceramic teapot'},
                      parameters={'resolution': '1k'}, count=1)
        values.update(changes)
        return main.CanvasCostEstimateRequest(**values)

    async def quote(self, payload=None, response=None, status=200):
        raw = response if response is not None else dict(estimate_available=True, amount=.026774,
                 currency='¥', approximate=True, range={'low': .02, 'high': .03},
                 confidence='high', basis='quote')
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.post.return_value = httpx.Response(status, json=raw, request=httpx.Request('POST', 'https://api.lao-hu.com/estimate'))
        with patch.object(main.httpx, 'AsyncClient', return_value=client), \
             patch.object(main.LAOHU_ACCOUNT_STATE, 'resolve_model_key', return_value='selected-test-account'), \
             patch.object(main, 'api_headers', wraps=main.api_headers) as headers, \
             patch.object(main, 'ai_money_upload_reference', new=AsyncMock()) as upload, \
             patch.object(main, 'create_canvas_image_task', new=AsyncMock()) as generate, \
             patch.object(main.PROJECT_STORAGE, 'create_canvas_task') as create_task:
            result = await main.canvas_cost_estimate(payload or self.payload())
        upload.assert_not_called()
        generate.assert_not_called()
        create_task.assert_not_called()
        return json.loads(result.body), client, headers, result

    async def test_exact_request_uses_selected_auth_and_scales_outer_runs_once(self):
        data, client, headers, response = await self.quote(self.payload(count=4))
        self.assertAlmostEqual(data['amount'], .107096)
        self.assertEqual(data['currency'], 'CNY')
        self.assertEqual(data['range'], {'low': .08, 'high': .12})
        self.assertEqual(response.headers['cache-control'], 'no-store')
        args, kwargs = client.post.call_args
        self.assertEqual(args[0], 'https://api.lao-hu.com/v1/image/generations/estimate')
        self.assertEqual(kwargs['headers']['Authorization'], 'Bearer selected-test-account')
        self.assertEqual(kwargs['json']['metadata']['resolution'], '1k')
        self.assertEqual(kwargs['json']['prompt'], 'A blue ceramic teapot')
        headers.assert_called_once()

    async def test_native_n_is_already_in_provider_quote(self):
        data, client, _, _ = await self.quote(self.payload(model_id='laohu-image-g-v2.6-flare',
                    parameters={'count': 3, 'resolution': '1k'}))
        self.assertAlmostEqual(data['amount'], .026774)
        self.assertEqual(client.post.call_args.kwargs['json']['n'], 3)

    async def test_video_maps_openai_video_to_documented_quote_route(self):
        data, client, _, _ = await self.quote(self.payload(node_type='video_generation',
                   model_id='seedance-2.0-standard-t2v', parameters={'duration': 5, 'resolution': '720p'}))
        self.assertTrue(data['estimate_available'])
        self.assertEqual(client.post.call_args.args[0], 'https://api.lao-hu.com/v1/video/generations/estimate')
        self.assertEqual(client.post.call_args.kwargs['json']['seconds'], '5')

    async def test_text_asset_creation_uses_video_quote_with_original_media_fields(self):
        video_url = 'https://example.com/fixture.mp4'
        data, client, _, _ = await self.quote(self.payload(node_type='text_generation',
            model_id='kling-lip-sync-identify-face', parameters={}, inputs={'source_video': [video_url]}))
        self.assertTrue(data['estimate_available'], data)
        self.assertEqual(client.post.call_args.args[0], 'https://api.lao-hu.com/v1/video/generations/estimate')
        self.assertEqual(client.post.call_args.kwargs['json']['metadata']['video_url'], video_url)

    async def test_music_uses_shared_suno_generation_contract(self):
        data, client, _, _ = await self.quote(self.payload(node_type='music_generation',
                 model_id='suno-generation', parameters={}))
        self.assertTrue(data['estimate_available'])
        self.assertTrue(client.post.call_args.args[0].endswith('/v1/music/generations/estimate'))
        self.assertEqual(client.post.call_args.kwargs['json']['model'], 'suno')

    async def test_seed_audio_estimate_includes_video_and_ordered_voices(self):
        model = 'dola-seed-audio-1.5-video-voice-over'
        provider = {'id': 'ai-money', 'enabled': True, 'audio_models': [model]}
        video = 'https://media.example/talk.mov'
        voices = [f'https://media.example/voice-{i}.mp3' for i in range(6)]
        with patch.object(main, 'get_api_provider_exact', return_value=provider):
            data, client, _, _ = await self.quote(self.payload(node_type='audio_generation',
                model_id=model, parameters={}, inputs={'prompt': '欢迎回来。', 'source_video': [video], 'reference_audio': voices}))
        self.assertTrue(data['estimate_available'], data)
        self.assertTrue(client.post.call_args.args[0].endswith('/v1/audio/generations/estimate'))
        self.assertEqual(client.post.call_args.kwargs['json']['metadata'], {'video_url': video, 'audio_urls': voices})

    async def test_suno_only_sends_custom_inputs_in_custom_lyrics_mode(self):
        values = {'style': 'Chamber jazz', 'title': 'Quiet Night', 'negative_tags': 'metal'}
        for custom in (False, True):
            data, client, _, _ = await self.quote(self.payload(node_type='music_generation',
                model_id='suno-generation', parameters={**values, 'custom': custom}))
            self.assertTrue(data['estimate_available'], data)
            body = client.post.call_args.kwargs['json']
            self.assertEqual({key: body[key] for key in values if key in body}, values if custom else {})

    async def test_audio_reuses_generation_body(self):
        data, client, _, _ = await self.quote(self.payload(node_type='audio_generation',
                    model_id='doubao-seed-audio-1.0', parameters={'speaker': 'zh_female_vv_uranus_bigtts'}))
        self.assertTrue(data['estimate_available'])
        self.assertTrue(client.post.call_args.args[0].endswith('/v1/audio/generations/estimate'))
        self.assertEqual(client.post.call_args.kwargs['json']['prompt'], 'A blue ceramic teapot')

    async def test_seed_audio_10_quote_sends_image_or_all_three_recordings(self):
        model = 'doubao-seed-audio-1.0'
        image = 'https://media.example/shore.jpg'
        voices = [f'https://media.example/voice-{i}.wav' for i in range(3)]
        for inputs, expected in [({'reference': [image]}, {'images': [image]}),
                                 ({'reference_audio': voices}, {'audio_urls': voices})]:
            result, client, _, _ = await self.quote(self.payload(node_type='audio_generation', model_id=model,
                inputs={'prompt': 'Waves breaking at dusk', **inputs}, parameters={'format': 'pcm'}))
            self.assertTrue(result['estimate_available'], result)
            sent = client.post.call_args.kwargs['json']
            self.assertEqual(sent['metadata']['format'], 'pcm')
            self.assertNotIn('format', sent)
            for key, value in expected.items():
                self.assertEqual((sent if key == 'images' else sent['metadata'])[key], value)

    async def test_local_reference_is_not_uploaded_or_sent_to_supplier(self):
        with patch("canvas_pricing.laohu_price_cards", new=AsyncMock(return_value={})):
            data, client, _, _ = await self.quote(self.payload(
                inputs={'prompt': 'A teapot', 'reference': ['/api/results/local-image']}))
        self.assertFalse(data['estimate_available'])
        self.assertEqual(data['reason_code'], 'local_reference')
        client.post.assert_not_called()

    async def test_empty_prompt_and_unsupported_platform_never_make_remote_request(self):
        for payload in [self.payload(inputs={}), self.payload(provider_id='codex', node_type='text_generation', model_id='gpt-6')]:
            with self.subTest(payload=payload):
                data, client, _, _ = await self.quote(payload)
                self.assertFalse(data['estimate_available'])
                client.post.assert_not_called()

    async def test_zero_is_valid_but_missing_negative_and_nonfinite_amount_are_not(self):
        for amount in [0, None, -1, 'NaN', 'Infinity', True]:
            with self.subTest(amount=amount):
                raw = dict(estimate_available=True, amount=amount, currency='CNY', approximate=False)
                data, _, _, _ = await self.quote(response=raw)
                self.assertEqual(data['estimate_available'], amount == 0 and not isinstance(amount, bool))
                if data['estimate_available']:
                    self.assertEqual(data['amount'], 0)
                else:
                    self.assertNotIn('amount', data)

    async def test_unavailable_preserves_unknown_without_zero(self):
        with patch('canvas_pricing.laohu_price_cards', new=AsyncMock(return_value={})):
            data, _, _, _ = await self.quote(response={'estimate_available': False})
        self.assertFalse(data['estimate_available'])
        self.assertNotIn('amount', data)

    async def test_supplier_error_does_not_expose_secret_or_prompt(self):
        data, client, _, _ = await self.quote(response={'error': {'message': 'secret-key A blue ceramic teapot'}}, status=401)
        self.assertFalse(data['estimate_available'])
        self.assertEqual(data['reason_code'], 'authentication')
        self.assertNotIn('secret-key', json.dumps(data))
        self.assertNotIn('ceramic', json.dumps(data))
        self.assertEqual(client.post.await_count, 1)

    async def test_midjourney_imagine_uses_its_own_free_quote(self):
        data, client, _, _ = await self.quote(self.payload(model_id='midjourney-imagine', parameters={}))
        self.assertTrue(data['estimate_available'])
        self.assertTrue(client.post.call_args.args[0].endswith('/v1/midjourney/generations/estimate'))
        self.assertEqual(client.post.call_args.kwargs['json']['speed'], 'relax')

    async def test_draft_conversion_accepts_parameter_only_input(self):
        data, client, _, _ = await self.quote(self.payload(
            model_id='seedance-2.5-standard-draft-to-video', node_type='video_generation',
            inputs={}, parameters={'draft_task_id': 'task_fixture'}))
        self.assertTrue(data['estimate_available'])
        self.assertEqual(client.post.call_args.kwargs['json']['metadata']['draft_task_id'], 'task_fixture')
        self.assertNotIn('prompt', client.post.call_args.kwargs['json'])

    def test_text_estimate_uses_published_tiers_and_reports_output_assumption(self):
        from canvas_pricing import text_reference_quote
        card = {'rh_llm_prices': {'currency': 'CNY', 'rows': [
            {'dimension': 'input', 'price': 5, 'start': 0},
            {'dimension': 'output', 'price': 20, 'start': 0},
        ]}}
        quote = text_reference_quote(card, 'hello world!', '', {'max_tokens': 100}, 1)
        self.assertTrue(quote['approximate'])
        self.assertEqual(quote['output_token_budget'], 100)
        self.assertGreater(quote['range']['high'], quote['range']['low'])
        self.assertNotIn('amount', text_reference_quote({}, 'hello', '', {}, 1))

    async def test_exact_text_quote_ignores_stale_family_label(self):
        cards = {'laohu/gm-4-argon': {'rh_llm_prices': {'currency': 'CNY', 'rows': [
            {'dimension': 'input', 'price': 5}, {'dimension': 'output', 'price': 20},
        ]}}}
        with patch('canvas_pricing.laohu_price_cards', new=AsyncMock(return_value=cards)):
            data, client, _, _ = await self.quote(self.payload(node_type='text_generation',
                model_id='laohu/gm-4-argon', family_id='obsolete-gemini-family', operation='chat',
                inputs={'prompt': '11'}, parameters={}))
        self.assertEqual(data.get('basis'), 'text_budget', data)
        client.post.assert_not_called()

    async def test_bound_local_image_uses_matching_history_without_upload(self):
        model = 'laohu-image-g-v2.5-flare'
        card = {'billing_basis': {'unit': 'image', 'drivers': ['resolution', 'quality']},
                'price_table': {'per': 'request', 'rows': [
                    {'params': {'resolution': '1k', 'quality': 'auto', 'reference': 'image'},
                     'price_cny': .094723, 'high_cny': .305774, 'source': 'history'},
                    {'params': {'resolution': '1k', 'quality': 'auto', 'reference': 'none'},
                     'price_cny': .08, 'source': 'history'},
                ]}}
        with patch('canvas_pricing.laohu_price_cards', new=AsyncMock(return_value={model: card})):
            data, client, _, _ = await self.quote(self.payload(model_id=model,
                operation='image_to_image', inputs={'prompt': '1', 'reference': ['/api/results/test-image']},
                parameters={'resolution': '1k', 'quality': 'auto'}))
            preview, preview_client, _, _ = await self.quote(self.payload(model_id=model,
                inputs={}, preview_only=True, parameters={'resolution': '1k', 'quality': 'auto'}))
        self.assertEqual(data.get('range'), {'low': .094723, 'high': .305774}, data)
        self.assertTrue(preview.get('reference_only'), preview)
        self.assertEqual(preview.get('amount'), .08)
        client.post.assert_not_called()
        preview_client.post.assert_not_called()

    async def test_exact_saved_disabled_management_node_can_quote_without_enabling(self):
        model = 'dola-seedream-5.0-pro-t2i'
        catalog = main._build_model_management_catalog(main.load_api_providers())
        option = next(item for item in catalog['options']
                      if item.get('connection_id') == 'ai-money' and item.get('catalog_model_id') == model)
        option = {**option, 'enabled': False}
        canvas = {'id': 'canvas-settings', 'nodes': [{'id': 'fixture', 'type': 'smart-image-generator',
            'modelSelection': {'option_id': option['option_id'], 'connection_id': 'ai-money',
                               'operation': option['operation']},
            'runSettings': {'provider_id': 'ai-money', 'model': model}}]}
        with patch.object(main, 'load_canvas_any', return_value=canvas), \
             patch.object(main, '_build_model_management_catalog', return_value={'options': [option]}):
            data, client, _, _ = await self.quote(self.payload(
                model_id=model, parameters={}, canvas_id='canvas-settings', node_id='fixture',
                option_id=option['option_id'], operation=option['operation']))
        self.assertTrue(data['estimate_available'], data)
        client.post.assert_awaited_once()

    async def test_each_module_estimates_through_its_own_saved_flow_without_submission(self):
        from contextlib import ExitStack
        from hashlib import sha256

        source = "First line of the stored manuscript."
        digest = sha256(source.encode()).hexdigest()
        cases = [
            ("article", "articles", "image", "image", "cover"),
            ("music", "music", "music", "music", "song"),
            ("music", "music", "image", "image", "cover"),
            ("script", "scripts", "text", "text", "scene"),
            ("novel", "novels", "text", "text", "chapter"),
            ("hypit", "", "image", "image", ""),
        ]
        for module, collection, kind, slot, purpose in cases:
            with self.subTest(module=module, purpose=purpose):
                runner = getattr(main, module.upper() + "_FLOW_RUNNER")
                provider_key, model_key, model = {
                    "image": ("provider_id", "model", "qwen-image-2.1-turbo"),
                    "music": ("musicProvider", "musicModel", "suno-generation"),
                    "text": ("textProvider", "textModel", "laohu/gm-4-argon"),
                }[kind]
                canvas = {"id": runner.canvas_id, "revision": 7, "kind": "smart", "nodes": [
                    {"id": "source", "type": f"smart-{kind}-generator",
                     "runSettings": {provider_key: "ai-money", model_key: model}},
                    {"id": "out", "type": "smart-hypit-output", "hypitSlot": slot},
                ], "connections": [{"from": "source", "to": "out", "kind": "input"}]}
                payload = {"output_node_id": "out", "client_operation_id": "quote-fixture",
                           "base_revision": 1, "request": {"prompt": "Make it clear."}}
                if module in ("article", "music"):
                    payload.update(slot=slot, purpose=purpose)
                if module == "music":
                    payload["request"] = {}
                if module in ("script", "novel"):
                    payload.update(scope=purpose, source_id="source-text",
                                   expected_source_revision=1, expected_source_sha256=digest)
                if module == "hypit":
                    payload.pop("client_operation_id")
                    payload.update(slot=slot, base_revision=7)
                quote_node = AsyncMock(return_value={"estimate_available": True, "amount": .5,
                                                     "currency": "CNY", "approximate": False})
                with ExitStack() as stack:
                    stack.enter_context(patch.object(main, "load_canvas_any", return_value=canvas))
                    stack.enter_context(patch.object(main, "studio_quote_prepared_node", quote_node))
                    submit = stack.enter_context(patch.object(runner, "submit", new=AsyncMock()))
                    stack.enter_context(patch.object(main.STUDIO_ARTICLES, "get", return_value={
                        "revision": 1, "source_sha256": digest,
                    }))
                    stack.enter_context(patch.object(main.STUDIO_MUSIC, "get", return_value={
                        "revision": 1, "source_sha256": digest, "lyrics": "Short lyrics",
                        "style_prompt": "Gentle cello", "cover_prompt": "A blue cello",
                    }))
                    stack.enter_context(patch.object(main.STUDIO_MANUSCRIPTS, "generation_source", return_value={
                        "body_markdown": source, "source_sha256": digest, "source_object_sha256": digest,
                        "scope": purpose, "source_revision": 1, "project_revision": 1,
                    }))
                    path = f"/api/studio/{collection}/fixture/generations/estimate" if collection else "/api/hypit/settings-canvas/estimate"
                    transport = httpx.ASGITransport(app=main.app, client=("127.0.0.1", 12345))
                    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
                        response = await client.post(path, json=payload)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json().get("amount"), .5, response.text)
                    submit.assert_not_called()
                    quote_node.assert_awaited_once()
                    request = quote_node.call_args.args[0]
                    self.assertEqual(request["model"], model)
                    if module in ("script", "novel"):
                        self.assertIn(source, request["prompt"])

    def test_public_rate_projection_separates_chat_transcription_and_usage(self):
        from canvas_pricing import laohu_public_catalog, text_reference_quote
        base = dict(billing_basis={"unit": "token", "drivers": []}, tags="llm",
                    model_ratio=22.155, quota_type=0, completion_ratio=5, model_price=0)
        cards = laohu_public_catalog({"data": [
            dict(base, model_name="chat"),
            dict(base, model_name="unknown", billing_mode="rh_actual_cost"),
            dict(base, model_name="whisper-1", tags="audio", model_ratio=31.5,
                 description="1 minute = 1000 tokens"),
            dict(base, model_name="tier", billing_mode="tiered_expr", billing_expr=(
                'len <= 10 ? tier("standard", p * 2 + c * 5 + cr * 0.1) : tier("long_context", p * 4 + c * 8)')),
            dict(base, model_name="unsupported", billing_mode="tiered_expr", billing_expr='tier("standard", p * 4 / 2 + c * 8)'),
        ]})
        self.assertEqual([r["price"] for r in cards["chat"]["rh_llm_prices"]["rows"]], [44.31, 221.55])
        self.assertEqual(cards["whisper-1"]["minute_cny"], .063)
        for model in ("unknown", "unsupported", "whisper-1"):
            self.assertNotIn("rh_llm_prices", cards[model])
        for prompt, total in (("12345678", 25), ("123456789", 52)):
            price = text_reference_quote(cards["tier"], prompt, "", {"max_tokens": 1}, 1)
            self.assertAlmostEqual(price["amount"], total / 1_000_000)

    def test_samples_are_not_tariffs_and_never_publish_private_parameters(self):
        from canvas_pricing import laohu_public_catalog, tariff_reference_quote
        base = dict(billing_basis={"unit": "token", "drivers": []}, quota_type=0, model_ratio=1.08)
        cards = laohu_public_catalog({"data": [dict(base, model_name=m) for m in ("suno-generation", "midjourney-pan", "suno-crop")],
            "price_estimates": {"suno-generation": {"status": "ready", "entries": [
                {"params": {"max_mode": "false"}, "price_cny": .42}]}},
            "observed_prices": {"suno-generation": {"entries": [{"price_cny": .99}]},
                "midjourney-pan": {"entries": [{"price_cny": .32, "params": {"title": "PRIVATE", "task_id": "PRIVATE"}}]}}})
        self.assertEqual(cards["suno-generation"]["price_table"]["rows"][0]["price_cny"], .42)
        self.assertNotIn("PRIVATE", json.dumps(cards))
        self.assertNotIn("price_table", cards["suno-crop"])
        self.assertIsNone(tariff_reference_quote(cards["midjourney-pan"], {}, set(), 1))

    def test_exact_duration_tariff_overrides_aggregated_per_second_range(self):
        from canvas_pricing import laohu_public_catalog, tariff_reference_quote
        row = dict(model_name="video", billing_basis={"unit": "second", "drivers": ["duration", "resolution"]},
                   price_table={"per": "second", "rows": [{"source": "tariff", "price_cny": .0396,
                                "high_cny": .066, "params": {"resolution": "480p"}}]})
        payload = {"data": [row]}
        params = {"duration": 10, "resolution": "480p"}
        self.assertIsNone(tariff_reference_quote(laohu_public_catalog(payload)["video"], params, set(params), 1))
        payload["observed_prices"] = {"video": {"source": "fixed", "unit": "request", "entries": [
            {"price_cny": .495, "params": {"seconds": "10", "metadata.resolution": "480P"}}]}}
        card = laohu_public_catalog(payload)["video"]
        self.assertEqual(tariff_reference_quote(card, params, set(params), 2)["amount"], .99)
        self.assertIsNone(tariff_reference_quote(card, dict(params, duration=5), set(params), 2))

    async def test_missing_estimate_uses_only_a_matching_published_rate(self):
        model = "qwen-image-2.1-turbo"
        card = {"billing_basis": {"unit": "image", "drivers": ["resolution"]},
                "price_table": {"per": "request", "rows": [
                    {"source": "tariff", "params": {"resolution": "1k"}, "price_cny": .08}]}}
        with patch("canvas_pricing.laohu_price_cards", new=AsyncMock(return_value={model: card})):
            price, client, _, _ = await self.quote(self.payload(count=2), status=404)
            other, _, _, _ = await self.quote(self.payload(parameters={"resolution": "2k"}), status=404)
        self.assertEqual(price["amount"], .16)
        self.assertTrue(price["reference_only"])
        self.assertNotIn("amount", other)
        client.post.assert_awaited_once()

    async def test_price_feed_reuses_public_get_and_labels_stale_cache(self):
        import canvas_pricing as pricing
        request = httpx.Request("GET", "https://api.lao-hu.com/api/pricing")
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.get.side_effect = [httpx.ConnectTimeout("timeout"), httpx.Response(200, request=request, json={
            "data": [{"model_name": "m", "billing_basis": {"unit": "usage", "drivers": []}}]}),
            httpx.Response(503, request=request)]
        with patch.multiple(pricing, _price_cards={}, _prices_expire_at=0, _prices_loaded_at=0,
                            _prices_checked_at=None, _prices_stale=False), \
                patch.object(pricing.httpx, "AsyncClient", return_value=client), \
                patch.object(pricing.asyncio, "sleep", new=AsyncMock()) as sleep:
            first = json.loads((await main.laohu_model_prices()).body)
            self.assertEqual(first["status"], "ready")
            sleep.assert_awaited_once_with(2)
            self.assertEqual(json.loads((await main.laohu_model_prices()).body), first)
            self.assertEqual(client.get.await_count, 2)
            cached = json.loads((await main.laohu_model_prices(refresh=True)).body)
            self.assertEqual(cached["status"], "stale")
            self.assertEqual(cached["models"], first["models"])
            client.get.assert_called_with(str(request.url))
            client.post.assert_not_called()

    def test_settled_usage_uses_actual_amount_and_never_token_usage(self):
        from canvas_pricing import settled_usage
        self.assertEqual(settled_usage({'data': {'usage': {'amount': .05, 'currency': '¥'}}}), {'amount': .05, 'currency': 'CNY'})
        self.assertIsNone(settled_usage({'usage': {'total_tokens': 1000}, 'cost': 123}))
        self.assertEqual(settled_usage({'task': {'usage': {'amount': 0, 'currency': 'CNY'}}}), {'amount': 0, 'currency': 'CNY'})

    def test_static_reference_uses_units_and_never_dynamic_model_price_zero(self):
        from canvas_pricing import static_quote
        catalog={'entries': {'rh:m': {'status': 'confirmed', 'amount': .2, 'unit': 'video_second',
                        'source_url': 'https://example.com/pricing', 'currency': 'CNY'}},
                 'provider_defaults': {'cli': {'status': 'account'}}}
        quote=static_quote(catalog, 'rh', 'm', {'duration': 5}, count=3)
        self.assertEqual(quote['amount'], 3)
        self.assertTrue(quote['approximate'])
        self.assertFalse(static_quote(catalog,'rh','m',{'duration':-1})['estimate_available'])
        catalog['entries']['rh:m']['status']='dynamic'
        catalog['entries']['rh:m']['amount']=0
        self.assertFalse(static_quote(catalog,'rh','m',{'duration':5})['estimate_available'])
        self.assertEqual(static_quote(catalog,'cli','m',{})['reason_code'],'usage')


if __name__ == '__main__':
    unittest.main()
