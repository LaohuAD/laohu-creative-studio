import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
from provider_fixture import ConfiguredProvidersMixin, configured_providers


class AiMoneyAdapterTests(ConfiguredProvidersMixin, unittest.IsolatedAsyncioTestCase):
    def test_seed_audio_15_regional_contracts(self):
        audios = [f"https://media.example/speaker-{i}.wav" for i in range(6)]
        image = "https://media.example/frame.png"
        video = "https://media.example/source.mov"
        for region in ("doubao", "dola"):
            model = region + "-seed-audio-1.5"
            with self.subTest(region=region):
                body = main.ai_money_audio_request_body(model, "描述场景", image_urls=[image])
                self.assertEqual(body["images"], [image])
                with self.assertRaises(HTTPException):
                    main.ai_money_audio_request_body(model, "描述场景", image_urls=[image], audio_urls=audios)
                body = main.ai_money_audio_request_body(model + "-video-voice-over", "完整台词",
                                                       video_urls=[video], audio_urls=audios)
                self.assertEqual(body["metadata"], {"video_url": video, "audio_urls": audios})
                with self.assertRaises(HTTPException):
                    main.ai_money_audio_request_body(model + "-video-voice-over", "台词", audio_urls=audios)
                with self.assertRaises(HTTPException):
                    main.ai_money_audio_request_body(model + "-separation", "人声", audio_urls=audios)
                with self.assertRaises(HTTPException):
                    main.ai_money_audio_request_body(model, "音效", capability_parameters={"metadata": {"format": "ogg_opus"}})
                dub = main.ai_money_video_request_body(model + "-video-dubbing", "", 5, video_urls=[video],
                    capability_parameters={"metadata": {"dialogue_enhancement": "off", "target_language": "ja"}})
                self.assertEqual(dub, {"model": model + "-video-dubbing", "metadata": {
                    "video_url": video, "dialogue_enhancement": "off", "target_language": "ja"}})

    async def test_seed_audio_15_separation_polls_and_saves_ordered_labelled_stems(self):
        model = "dola-seed-audio-1.5-separation"
        voice, music = ("https://media.example/" + file for file in ("voice.wav", "music.wav"))
        queued = {"data": {"id": "job123", "status": "QUEUED", "metadata": {"audio_urls": ["https://media.example/input.wav"]}}}
        completed = {"data": {"status": "SUCCESS", "result_url": voice, "data": {"content": {
            "audio_urls": [voice, music], "stems": [{"audio_url": music, "role": "music", "label": "背景音乐"},
                                                  {"audio_url": voice, "role": "speaker", "label": "旁白"}]}}}}
        from httpx import Request, Response
        with patch.object(main, "provider_env_key_value", return_value="test-key"), \
             patch.object(main, "api_headers", return_value={}), \
             patch.object(main.asyncio, "sleep", new=AsyncMock()), \
             patch.object(main, "save_remote_audio_to_output", new=AsyncMock(side_effect=["/output/a.wav", "/output/b.wav"])) as save, \
             patch("main.httpx.AsyncClient") as client_class:
            client = client_class.return_value.__aenter__.return_value
            client.post.return_value = Response(200, json=queued, request=Request("POST", "https://api.example/"))
            client.get.return_value = Response(200, json=completed, request=Request("GET", "https://api.example/"))
            result = await main.generate_ai_money_audio({"id": "ai-money"}, model, "提取旁白和背景音乐",
                                                       reference_audio_urls=["https://media.example/input.wav"])
        self.assertTrue(client.post.await_args.args[0].endswith("/v1/audio/generations"))
        self.assertTrue(client.get.await_args.args[0].endswith("/v1/audio/generations/job123"))
        self.assertEqual([call.args[0] for call in save.await_args_list], [voice, music])
        self.assertEqual([item["name"] for item in result["audios"]], ["旁白", "背景音乐"])
        self.assertEqual([item["role"] for item in result["audios"]], ["speaker", "music"])

    async def test_seed_audio_15_dubbing_collects_video_and_audio_separately(self):
        model = "doubao-seed-audio-1.5-video-dubbing"
        video, audio = "https://media.example/dubbed.mp4", "https://media.example/dubbed.wav"
        completed = {"data": {"status": "SUCCESS", "result_url": video, "data": {"content": {"audio_urls": [audio]}}}}
        payload = main.CanvasVideoRequest(model=model, prompt="", videos=["https://media.example/source.mp4"])
        from httpx import Request, Response
        with patch.object(main, "api_headers", return_value={}), \
             patch.object(main, "save_remote_audio_to_output", new=AsyncMock(return_value="/output/dubbed.wav")), \
             patch.object(main, "save_remote_video_to_output", new=AsyncMock(return_value="/output/dubbed.mp4")), \
             patch("main.httpx.AsyncClient") as client_class:
            client = client_class.return_value.__aenter__.return_value
            client.post.return_value = Response(200, json=completed, request=Request("POST", "https://api.example/"))
            result = await main.generate_ai_money_video(payload, {"id": "ai-money"}, {"metadata": {"target_language": "en"}})
        self.assertTrue(client.post.await_args.args[0].endswith("/v1/video/generations"))
        self.assertEqual(result["videos"], ["/output/dubbed.mp4"])
        self.assertEqual(result["audios"], [{"url": "/output/dubbed.wav", "kind": "audio"}])

    async def test_seed_audio_15_studio_preflight_and_ordinary_execution_share_inputs(self):
        model = "doubao-seed-audio-1.5-video-voice-over"
        provider = {"id": "ai-money", "name": "laohu", "protocol": "openai", "base_url": "https://api.lao-hu.com",
                    "enabled": True, "audio_models": [model]}
        video = "https://media.example/speech.mov"
        voices = [f"https://media.example/voice-{i}.wav" for i in range(6)]
        request = {"kind": "audio", "provider_id": "ai-money", "model": model, "prompt": "欢迎回来。",
                   "parameters": {}, "inputs": {"prompt": "欢迎回来。", "reference_audio": voices, "source_video": [video]},
                   "input_counts": {"prompt": 1, "video": 1, "audio": 6},
                   "input_roles": {"prompt": 1, "source_video": 1, "reference_audio": 6}}
        with patch.object(main, "get_api_provider", return_value=provider), \
             patch.object(main, "generate_ai_money_audio", new_callable=AsyncMock) as submit:
            preview = await main.studio_hypit_validate(request)
            submit.assert_not_called()
            await main.studio_generate(request)
        self.assertEqual(preview["platform_request"]["metadata"], {"video_url": video, "audio_urls": voices})
        self.assertEqual(submit.await_args.kwargs["reference_audio_urls"], voices)
        self.assertEqual(submit.await_args.kwargs["video_urls"], [video])

    def test_seed_audio_mentions_use_order_of_voices_in_metadata(self):
        from studio_execution import prompt_request_for
        refs = [{"url": "https://media.example/v.mp4", "kind": "video"},
                {"url": "https://media.example/one.wav", "kind": "audio"},
                {"url": "https://media.example/two.wav", "kind": "audio"}]
        node = {"type": "smart-audio-generator", "runSettings": {"audioModel": "doubao-seed-audio-1.5-video-voice-over"},
                "promptDraftHtml": 'Nell, voiced by <span class="mention-image-token" data-kind="audio" '
                'data-url="https://media.example/two.wav">Nell</span>, says "Welcome."'}
        self.assertEqual(prompt_request_for(node, refs)["prompt"], 'Nell, voiced by reference audio 2, says "Welcome."')

    def test_remote_archive_download_rejects_private_network_addresses(self):
        with patch.object(main.socket, "getaddrinfo", return_value=[
            (main.socket.AF_INET, main.socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
        ]):
            with self.assertRaises(HTTPException) as context:
                main.validate_public_download_url("https://files.example.com/stems.zip")

        self.assertEqual(context.exception.status_code, 502)
        self.assertIn("本机或内网", context.exception.detail)

    def test_remote_archive_download_pins_the_validated_public_ip(self):
        with patch.object(main.socket, "getaddrinfo", return_value=[
            (main.socket.AF_INET, main.socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
        ]):
            target = main.public_download_target("https://files.example.com:8443/stems.zip?task=1")

        self.assertEqual(target["pinned_url"], "https://93.184.216.34:8443/stems.zip?task=1")
        self.assertEqual(target["host_header"], "files.example.com:8443")
        self.assertEqual(target["sni_hostname"], "files.example.com")

    def test_remote_archive_download_only_writes_bounded_zip_files(self):
        source = Path(main.__file__).resolve().read_text(encoding="utf-8")
        block = source.split("async def save_remote_zip_to_output", 1)[1].split("def parse_size_pair", 1)[0]

        self.assertIn('filename = f"{stem}.zip"', block)
        self.assertIn("follow_redirects=False", block)
        self.assertIn("max_keepalive_connections=0", block)
        self.assertIn('target["pinned_url"]', block)
        self.assertIn('extensions={"sni_hostname": target["sni_hostname"]}', block)
        self.assertIn("REMOTE_ARCHIVE_MAX_BYTES", block)
        self.assertIn('b"PK\\x03\\x04"', block)

    def test_image_request_body_merges_capability_parameter_mapping(self):
        body = main.ai_money_image_request_body(
            "画一只猫",
            "qwen-image-3.0-t2i",
            capability_parameters={
                "n": 3,
                "negative_prompt": "模糊",
                "metadata": {"resolution": "2k", "prompt_extend_mode": "agent"},
            },
        )

        self.assertEqual(body["n"], 3)
        self.assertEqual(body["negative_prompt"], "模糊")
        self.assertEqual(body["metadata"]["resolution"], "2k")
        self.assertEqual(body["metadata"]["prompt_extend_mode"], "agent")

    def test_image_request_body_uses_capability_mapping_instead_of_legacy_ratio(self):
        body = main.ai_money_image_request_body(
            "横版海报",
            "laohuaimoney-image-g-v2-lowprice",
            aspect_ratio="9:16",
            resolution="4k",
            capability_parameters={"size": "16:9", "metadata": {"resolution": "1k"}},
        )

        self.assertEqual(body["size"], "16:9")
        self.assertEqual(body["metadata"], {"resolution": "1k"})

    def test_grok_image_edit_request_body_uses_official_top_level_fields(self):
        body = main.ai_money_image_request_body(
            "把产品图改成水彩海报",
            "laohuaimoney-image-gk-v2-edit",
            reference_urls=["https://cdn.example.com/product.png", "https://cdn.example.com/style.png"],
            capability_parameters={"resolution": "1k", "aspect_ratio": "auto", "n": 1, "nsfw_check": False},
        )

        self.assertEqual(body["images"], ["https://cdn.example.com/product.png", "https://cdn.example.com/style.png"])
        self.assertEqual(body["resolution"], "1k")
        self.assertEqual(body["aspect_ratio"], "auto")
        self.assertFalse(body["nsfw_check"])

    def test_canvas_image_size_prefers_capability_ratio_over_stale_payload_size(self):
        self.assertEqual(
            main.canvas_image_request_size(
                "2160x3840",
                {"aspect_ratio": "16:9", "resolution": "1k"},
            ),
            "1280x720",
        )

    def test_video_request_body_merges_capability_parameter_mapping(self):
        body = main.ai_money_video_request_body(
            "seedance-2.5-standard-t2v",
            "海边日出",
            5,
            capability_parameters={
                "seconds": "12",
                "metadata": {"resolution": "1080p", "generate_audio": True},
            },
        )

        self.assertEqual(body["seconds"], "12")
        self.assertEqual(body["metadata"]["resolution"], "1080p")
        self.assertTrue(body["metadata"]["generate_audio"])

    def test_video_request_body_uses_capability_mapping_instead_of_legacy_ratio(self):
        body = main.ai_money_video_request_body(
            "seedance-2.5-standard-t2v",
            "横版镜头",
            15,
            aspect_ratio="9:16",
            resolution="480p",
            capability_parameters={
                "seconds": 6,
                "metadata": {"ratio": "16:9", "resolution": "1080p"},
            },
        )

        self.assertEqual(body["seconds"], "6")
        self.assertIsInstance(body["seconds"], str)
        self.assertEqual(body["metadata"], {"ratio": "16:9", "resolution": "1080p"})

    def test_fashvsr_request_body_uses_uploaded_video_metadata_field(self):
        body = main.ai_money_fashvsr_request_body(
            "FashVSR_video_upscale",
            "https://cdn.example.com/input.mp4",
        )

        self.assertEqual(body, {
            "model": "FashVSR_video_upscale",
            "metadata": {"video_url": "https://cdn.example.com/input.mp4"},
        })

    def test_minimax_h3_audio_drive_request_keeps_image_and_audio_in_documented_fields(self):
        body = main.ai_money_video_request_body(
            "minimax-h3-ow-fl2va-audio-drive-fast",
            "让人物随音频说话",
            5,
            image_urls=["https://cdn.example.com/frame.png"],
            audio_urls=["https://cdn.example.com/voice.mp3"],
            capability_parameters={
                "seconds": 5,
                "metadata": {"resolution": "720p", "ratio": "16:9"},
            },
        )

        self.assertEqual(body["images"], ["https://cdn.example.com/frame.png"])
        self.assertEqual(body["metadata"]["audio_urls"], ["https://cdn.example.com/voice.mp3"])
        self.assertEqual(body["seconds"], 5)

    def test_ai_money_video_task_polling_uses_specialist_endpoint(self):
        urls = main.video_task_url_candidates(
            {"id": "ai-money", "base_url": "https://api.laohuaimoney.com"},
            "https://api.laohuaimoney.com",
            "task-1",
            "https://api.laohuaimoney.com/v1/video/generations",
        )

        self.assertEqual(urls, ["https://api.lao-hu.com/v1/video/generations/task-1"])

    def test_audio_request_body_supports_mureka_capability_parameters(self):
        body = main.ai_money_audio_request_body(
            "mureka-v9-bgm",
            "轻柔钢琴背景音乐",
            capability_parameters={"n": 3},
        )

        self.assertEqual(body, {
            "model": "mureka-v9-bgm",
            "prompt": "轻柔钢琴背景音乐",
            "metadata": {"n": 3},
        })

    def test_audio_request_body_maps_mureka_song_lyrics_and_parameters(self):
        body = main.ai_money_audio_request_body(
            "mureka-o2-song",
            "[主歌] 这是一次不会发送的 dry-run 歌词",
            capability_parameters={"metadata": {"n": 2, "reference_id": "ref_1"}},
        )

        self.assertEqual(body, {
            "model": "mureka-o2-song",
            "metadata": {
                "lyrics": "[主歌] 这是一次不会发送的 dry-run 歌词",
                "n": 2,
                "reference_id": "ref_1",
            },
        })

    def test_audio_request_body_rejects_empty_mureka_song_lyrics(self):
        with self.assertRaises(HTTPException):
            main.ai_money_audio_request_body("mureka-v9-song", "")

    def test_canvas_standard_parameters_map_to_mureka_song_body_without_network(self):
        provider = next(item for item in main.load_api_providers() if item.get("id") == "ai-money")
        profile = main.MODEL_CAPABILITY_REGISTRY.find_model(
            [provider], "ai-money", "mureka-o2-song", "music_generation"
        )
        platform_parameters = main.MODEL_CAPABILITY_REGISTRY.platform_parameters(
            profile, {"count": 3, "reference_id": "reference-dry-run"}
        )
        body = main.ai_money_audio_request_body(
            "mureka-o2-song",
            "[副歌] 这段歌词只用于构建请求，不会发送",
            capability_parameters=platform_parameters,
        )

        self.assertFalse(body.get("prompt"))
        self.assertEqual(body["metadata"], {
            "lyrics": "[副歌] 这段歌词只用于构建请求，不会发送",
            "n": 3,
            "reference_id": "reference-dry-run",
        })

    def test_audio_request_body_supports_reference_qwen_and_minimax_contracts(self):
        qwen = main.ai_money_audio_request_body(
            "qwen3-tts-instruct-flash",
            "欢迎使用音频节点。",
            capability_parameters={"metadata": {
                "voice": "Cherry", "language_type": "Chinese",
                "instructions": "温柔、自然", "optimize_instructions": True,
            }},
        )
        music = main.ai_money_audio_request_body(
            "minimax-music-2.6",
            "温暖电影感的器乐配乐",
            capability_parameters={"metadata": {
                "is_instrumental": True, "lyrics_optimizer": False,
                "format": "mp3", "sample_rate": "44100", "bitrate": "256000",
            }},
        )
        speech = main.ai_money_audio_request_body(
            "minimax-speech-2.8-hd",
            "这是一段清晰自然的语音。",
            capability_parameters={"metadata": {
                "voice_id": "Wise_Woman", "speed": 1.1, "vol": 1.2, "pitch": 1,
                "language_boost": "Chinese", "format": "wav", "sample_rate": "32000",
                "bitrate": "128000", "channel": 2,
            }},
        )
        clone = main.ai_money_audio_request_body(
            "minimax-voice-clone",
            "创建可复用音色",
            reference_audio_url="https://cdn.example.com/reference.mp3",
            capability_parameters={"metadata": {
                "custom_voice_id": "CanvasVoice01", "model": "minimax-speech-2.8-hd",
                "need_noise_reduction": True, "need_volume_normalization": True,
            }},
        )

        self.assertEqual(qwen["metadata"]["voice"], "Cherry")
        self.assertTrue(qwen["metadata"]["optimize_instructions"])
        self.assertEqual(music["metadata"]["bitrate"], "256000")
        self.assertEqual(speech["metadata"]["voice_id"], "Wise_Woman")
        self.assertEqual(speech["metadata"]["channel"], 2)
        self.assertEqual(clone["metadata"]["audio_url"], "https://cdn.example.com/reference.mp3")
        self.assertEqual(clone["metadata"]["custom_voice_id"], "CanvasVoice01")

    def test_flowmusic_request_body_uses_lyria_version_and_action_fields(self):
        generation = main.ai_money_audio_request_body(
            "flowmusic-generation",
            "电影感的钢琴配乐",
            capability_parameters={"lyrics": "夜色里的灯", "length": 60, "bpm": 120},
        )
        extend = main.ai_money_audio_request_body(
            "flowmusic-extend",
            "继续加入弦乐",
            capability_parameters={"clip_id": "clip-1", "extend_from_s": 30, "extend_s": 60, "instruction": "继续加入弦乐"},
        )
        video = main.ai_money_audio_request_body(
            "flowmusic-video-clip",
            "unused",
            capability_parameters={"clip_id": "clip-1", "preset": "modern"},
        )

        self.assertEqual(generation["model"], "flowmusic")
        self.assertEqual(generation["version"], "lyria-3.5")
        self.assertEqual(generation["sound_prompt"], "电影感的钢琴配乐")
        self.assertEqual(extend["clip_id"], "clip-1")
        self.assertEqual(extend["version"], "lyria-3.5")
        self.assertEqual(video["preset"], "modern")

    def test_flowmusic_result_separates_text_video_file_and_audio_outputs(self):
        self.assertEqual(
            main.ai_money_flowmusic_result({"data": {"result": {"lyrics": [{"title": "Song", "lyrics": "[Verse] hello"}]}}}, "lyrics"),
            {"texts": [("[Verse] hello", "Song")]},
        )
        self.assertEqual(
            main.ai_money_flowmusic_result({"data": {"result": {"music": [{"video_url": "https://cdn.example.com/a.mp4"}]}}}, "video-clip"),
            {"videos": ["https://cdn.example.com/a.mp4"]},
        )
        self.assertEqual(
            main.ai_money_flowmusic_result({"data": {"result": {"music": [{"file_url": "https://cdn.example.com/a.zip"}]}}}, "stems"),
            {"files": ["https://cdn.example.com/a.zip"]},
        )
        self.assertEqual(
            main.ai_money_flowmusic_result({"data": {"result": {"music": [{"lyrics": "[Verse] hello", "audio_url": "https://cdn.example.com/a.m4a"}]}}}, "generation"),
            {"audios": ["https://cdn.example.com/a.m4a"]},
        )

    def test_ai_money_special_task_roots_use_provider_base_url(self):
        provider = {"id": "ai-money", "base_url": "https://api.laohuaimoney.com", "protocol": "openai"}

        self.assertEqual(
            main.midjourney_api_url(provider, "/v1/midjourney/generations/upscale"),
            "https://api.lao-hu.com/v1/midjourney/generations/upscale",
        )
        self.assertEqual(
            main.ai_money_music_api_url(provider, "extend"),
            "https://api.lao-hu.com/v1/music/generations/extend",
        )

    async def test_canvas_midjourney_image_uses_dedicated_task_adapter(self):
        provider = {
            "id": "ai-money",
            "name": "AI MONEY",
            "base_url": "https://api.laohuaimoney.com",
            "protocol": "openai",
            "enabled": True,
            "image_models": ["midjourney-imagine"],
            "chat_models": [],
            "video_models": [],
            "audio_models": [],
        }
        payload = main.OnlineImageRequest(
            provider_id="ai-money",
            model="midjourney-imagine",
            family_id="ai-money-midjourney",
            prompt="一座漂浮在云海上的城市",
            aspect_ratio="16:9",
            parameters={"speed": "fast", "version": "6.1", "aspect_ratio": "16:9"},
        )
        dedicated = AsyncMock(return_value=({"type": "url", "value": "https://cdn.example.com/mj.png"}, {"task_id": "mj_task_1"}))
        generic = AsyncMock(side_effect=AssertionError("Midjourney 不得进入通用图片接口"))

        with patch.object(main, "load_api_providers", return_value=[provider]), \
             patch.object(main, "get_api_provider", return_value=provider), \
             patch.object(main, "generate_ai_money_midjourney_image", dedicated, create=True), \
             patch.object(main, "generate_ai_image", generic), \
             patch.object(main, "save_ai_image_to_output", new=AsyncMock(return_value="/api/results/mj-result")), \
             patch.object(main, "save_to_history"):
            result = await main.build_online_image_result(payload)

        dedicated.assert_awaited_once()
        generic.assert_not_awaited()
        self.assertEqual(result["images"], ["/api/results/mj-result"])
        self.assertEqual(result["task_id"], "mj_task_1")

    async def test_midjourney_imagine_submits_and_polls_dedicated_endpoints(self):
        provider = {"id": "ai-money", "base_url": "https://api.laohuaimoney.com", "protocol": "openai"}
        submitted = {"data": {"task_id": "mj_task_2", "status": "queued"}}
        completed = {
            "status": "succeeded",
            "task_id": "mj_task_2",
            "images": ["/api/results/mj-final"],
            "raw": {"data": {"status": "SUCCESS"}},
        }

        with patch.object(main, "midjourney_reference_urls", new=AsyncMock(return_value=[])), \
             patch.object(main, "apimart_midjourney_request", new=AsyncMock(return_value=(submitted, "mj_task_2"))) as submit, \
             patch.object(main, "midjourney_result", new=AsyncMock(return_value=completed)) as poll:
            image, raw = await main.generate_ai_money_midjourney_image(
                "云海城市",
                "1920x1080",
                "midjourney-imagine",
                [],
                provider,
                {"speed": "fast", "size": "16:9", "version": "6.1"},
                "midjourney_imagine",
            )

        submit.assert_awaited_once_with(provider, "/v1/midjourney/generations", {
            "speed": "fast",
            "metadata": {"source": "infinite-canvas"},
            "prompt": "云海城市",
            "size": "16:9",
            "version": "6.1",
        })
        poll.assert_awaited_once_with(provider, "mj_task_2")
        self.assertEqual(image, {"type": "url", "value": "/api/results/mj-final"})
        self.assertEqual(raw["task_id"], "mj_task_2")

    async def test_midjourney_pan_uses_task_id_and_direction(self):
        provider = {"id": "ai-money", "base_url": "https://api.laohuaimoney.com", "protocol": "openai"}
        completed = {"status": "succeeded", "task_id": "mj_task_3", "images": ["/api/results/mj-pan"], "raw": {}}

        with patch.object(main, "midjourney_reference_urls", new=AsyncMock(return_value=[])), \
             patch.object(main, "apimart_midjourney_request", new=AsyncMock(return_value=({}, "mj_task_3"))) as submit, \
             patch.object(main, "midjourney_result", new=AsyncMock(return_value=completed)):
            await main.generate_ai_money_midjourney_image(
                "",
                "1024x1024",
                "midjourney-pan",
                [],
                provider,
                {"upstream_task_id": "mj_source", "direction": "left", "speed": "relax"},
                "midjourney_pan",
            )

        submit.assert_awaited_once_with(provider, "/v1/midjourney/generations/pan", {
            "speed": "relax",
            "metadata": {"source": "infinite-canvas"},
            "task_id": "mj_source",
            "direction": "left",
        })

    def test_suno_music_outputs_keep_legacy_urls_and_ignore_non_audio_fields(self):
        url = "https://cdn.example/a.mp3"
        for raw in ({"result_url": url}, {"data": {"result": {"audio_urls": [url]}}},
                    {"result": {"music": [{"audio_url": url}]}}):
            self.assertEqual(main.ai_money_suno_output_urls(raw), [url])
        self.assertEqual(main.ai_money_suno_output_urls({"result": {"music": [
            None, {"video_url": url, "url": url}, {"audio_url": {"url": url}},
        ]}}), [])

    async def test_suno_polls_for_all_tracks_and_saves_each_once(self):
        first, second = "https://cdn.example/a.mp3", "https://cdn.example/b.mp3"
        def receipt(status, tracks):
            return main.httpx.Response(200, request=main.httpx.Request("GET", "https://example.invalid"),
                                       json={"data": {"status": status, "task_id": "test-task",
                                                      "result": {"music": tracks}}})
        with patch.object(main.httpx, "AsyncClient") as factory, \
                patch.object(main, "provider_env_key_value", return_value="fake"), \
                patch.object(main, "api_headers", return_value={}), \
                patch.object(main.asyncio, "sleep", new_callable=AsyncMock), \
                patch.object(main, "save_remote_audio_to_output", new_callable=AsyncMock) as save:
            client = factory.return_value.__aenter__.return_value
            client.post = AsyncMock(return_value=receipt("pending", []))
            client.get = AsyncMock(side_effect=[
                receipt("processing", [{"audio_url": first}]),
                receipt("completed", [{"audio_url": first, "image_url": "https://cdn.example/art.jpg"},
                                      {"audio_url": second}, {"audio_url": first}]),
            ])
            save.side_effect = ["/output/a.mp3", "/output/b.mp3"]
            result = await main.generate_ai_money_audio({"id": "ai-money"}, "suno-generation", "test")
            client.post.assert_awaited_once()
            self.assertEqual(client.get.await_count, 2)
            self.assertEqual([item.args[0] for item in save.await_args_list], [first, second])
            self.assertEqual(result["audios"], ["/output/a.mp3", "/output/b.mp3"])
            self.assertEqual(result["task_id"], "test-task")

    def test_suno_request_body_uses_public_task_identity(self):
        body = main.ai_money_suno_request_body(
            "suno-extend",
            "继续保持钢琴主题",
            {"task_id": "task_source", "audio_index": 2, "continue_at": 30, "version": "v5"},
        )

        self.assertEqual(body["model"], "suno")
        self.assertEqual(body["task_id"], "task_source")
        self.assertEqual(body["audio_index"], 2)
        self.assertEqual(body["continue_at"], 30)

    def test_ai_money_text_specialists_choose_dedicated_endpoints(self):
        provider = {"id": "ai-money", "base_url": "https://api.laohuaimoney.com", "protocol": "openai"}

        self.assertEqual(
            main.ai_money_text_specialist_url(provider, "transcription"),
            "https://api.lao-hu.com/v1/audio/transcriptions",
        )
        self.assertEqual(
            main.ai_money_text_specialist_url(provider, "prompt_enhancement"),
            "https://api.lao-hu.com/v1/video/generations",
        )
        self.assertEqual(
            main.ai_money_text_specialist_url(provider, "image_description"),
            "https://api.lao-hu.com/v1/midjourney/generations/describe",
        )

    def test_default_providers_include_ai_money_without_preselecting_models(self):
        provider = next(item for item in main.default_api_providers() if item["id"] == "ai-money")

        self.assertEqual(provider["name"], "laohu")
        self.assertEqual(provider["base_url"], "https://api.lao-hu.com")
        self.assertEqual(provider["protocol"], "openai")
        self.assertEqual(provider["image_models"], [])
        self.assertEqual(provider["chat_models"], [])
        self.assertEqual(provider["video_models"], [])
        self.assertEqual(provider["audio_models"], [])

    def test_existing_provider_config_is_migrated_with_ai_money(self):
        merged = main.merge_default_api_providers([
            {
                "id": "custom",
                "name": "Custom",
                "base_url": "https://example.com",
                "protocol": "openai",
            }
        ], inject_missing=False)

        self.assertTrue(any(item.get("id") == "ai-money" for item in merged))

    def test_ai_money_provider_is_detected_by_id_or_host(self):
        self.assertTrue(main.is_ai_money_provider({"id": "ai-money", "base_url": ""}))
        self.assertTrue(main.is_ai_money_provider({"id": "custom", "base_url": "https://api.laohuaimoney.com/"}))
        self.assertFalse(main.is_ai_money_provider({"id": "custom", "base_url": "https://example.com"}))

    def test_ai_money_catalog_classifies_models_by_canvas_output(self):
        grouped, _ = main.parse_upstream_models({"data": [
            {"id": "laohuaimoney-upscaler", "owned_by": "doubaovideo"},
            {"id": "minmax-h3-context-ir-image", "owned_by": "doubaovideo"},
            {"id": "whisper-1", "owned_by": "openai"},
            {"id": "midjourney-describe", "owned_by": "apimart-midjourney"},
            {"id": "midjourney-video", "owned_by": "apimart-midjourney"},
            {"id": "suno-generation", "owned_by": "apimart music"},
        ]})

        self.assertIn("laohuaimoney-upscaler", grouped["video"])
        self.assertIn("minmax-h3-context-ir-image", grouped["chat"])
        self.assertIn("whisper-1", grouped["chat"])
        self.assertIn("midjourney-describe", grouped["chat"])
        self.assertIn("midjourney-video", grouped["video"])
        self.assertIn("suno-generation", grouped["audio"])

    def test_builds_ai_money_image_body_for_image_to_image(self):
        body = main.ai_money_image_request_body(
            prompt="一张山间湖泊的电影感照片",
            model="seedream-v5-pro-i2i",
            reference_urls=["https://cdn.example.com/reference.png"],
            aspect_ratio="16:9",
            resolution="2k",
        )

        self.assertEqual(body, {
            "model": "seedream-v5-pro-i2i",
            "prompt": "一张山间湖泊的电影感照片",
            "images": ["https://cdn.example.com/reference.png"],
            "metadata": {"ratio": "16:9", "resolution": "2k"},
        })

    def test_ai_money_image_task_url_uses_image_generations_route(self):
        provider = {"id": "ai-money", "base_url": "https://api.laohuaimoney.com"}

        self.assertEqual(
            main.ai_money_image_task_url(provider, "task_123"),
            "https://api.lao-hu.com/v1/image/generations/task_123",
        )

    def test_ai_money_accepts_signed_image_result_without_file_extension(self):
        image = main.ai_money_extract_image({
            "data": {"result_url": "https://cdn.example.com/generated?id=123&signature=abc"}
        })

        self.assertEqual(image, {
            "type": "url",
            "value": "https://cdn.example.com/generated?id=123&signature=abc",
        })

    def test_builds_ai_money_multimodal_video_body(self):
        body = main.ai_money_video_request_body(
            model="seedance-2.0-fast-multi",
            prompt="把视频中的人物替换成参考图人物",
            seconds=8,
            aspect_ratio="9:16",
            resolution="1080p",
            image_urls=["https://cdn.example.com/person.png"],
            video_urls=["https://cdn.example.com/source.mp4"],
            audio_urls=["https://cdn.example.com/voice.mp3"],
            generate_audio=True,
        )

        self.assertEqual(body["model"], "seedance-2.0-fast-multi")
        self.assertEqual(body["seconds"], "8")
        self.assertEqual(body["metadata"]["ratio"], "9:16")
        self.assertEqual(body["metadata"]["resolution"], "1080p")
        self.assertTrue(body["metadata"]["generate_audio"])
        self.assertEqual(body["metadata"]["content"], [
            {"type": "image_url", "image_url": {"url": "https://cdn.example.com/person.png"}},
            {"type": "video_url", "video_url": {"url": "https://cdn.example.com/source.mp4"}},
            {"type": "audio_url", "audio_url": {"url": "https://cdn.example.com/voice.mp3"}},
        ])

    def test_builds_wan_3_prime_reference_video_body_without_dropping_media(self):
        body = main.ai_money_video_request_body(
            model="wan-3.0-prime-r2v",
            prompt="保持角色一致，生成连续镜头",
            seconds=5,
            image_urls=["https://cdn.example.com/person.png"],
            video_urls=["https://cdn.example.com/motion.mp4"],
            audio_urls=["https://cdn.example.com/voice.mp3"],
            capability_parameters={
                "seconds": -1,
                "metadata": {
                    "ratio": "adaptive",
                    "resolution": "1080p",
                    "generate_audio": True,
                    "seed": 7,
                },
            },
        )

        self.assertEqual(body["seconds"], -1)
        self.assertEqual(body["metadata"]["content"], [
            {"type": "image_url", "image_url": {"url": "https://cdn.example.com/person.png"}},
            {"type": "video_url", "video_url": {"url": "https://cdn.example.com/motion.mp4"}},
            {"type": "audio_url", "audio_url": {"url": "https://cdn.example.com/voice.mp3"}},
        ])
        self.assertNotIn("images", body)

    def test_wan_3_prime_reference_video_requires_at_least_one_media_input(self):
        with self.assertRaises(HTTPException):
            main.ai_money_video_request_body(
                model="wan-3.0-global-prime-r2v",
                prompt="生成参考视频",
                seconds=5,
                image_urls=[],
                video_urls=[],
                audio_urls=[],
            )

    def test_wan_3_prime_image_video_keeps_first_and_optional_last_frame(self):
        body = main.ai_money_video_request_body(
            model="wan-3.0-global-prime-i2v",
            prompt="首尾帧之间自然过渡",
            seconds=6,
            image_urls=[
                "https://cdn.example.com/first.png",
                "https://cdn.example.com/last.png",
            ],
        )

        self.assertEqual(body["images"], [
            "https://cdn.example.com/first.png",
            "https://cdn.example.com/last.png",
        ])
        self.assertNotIn("content", body.get("metadata", {}))

    def test_ai_money_video_routes_follow_documented_paths(self):
        provider = {"id": "ai-money", "base_url": "https://api.laohuaimoney.com"}

        self.assertEqual(
            main.video_submit_url_candidates(provider, "https://api.laohuaimoney.com"),
            ["https://api.lao-hu.com/v1/videos"],
        )
        self.assertEqual(
            main.video_task_url_candidates(provider, "https://api.laohuaimoney.com", "task_123"),
            ["https://api.lao-hu.com/v1/videos/task_123"],
        )

    def test_ai_money_video_result_reads_metadata_url(self):
        self.assertEqual(
            main.video_output_urls({
                "data": {
                    "status": "completed",
                    "metadata": {"url": "https://cdn.example.com/video?id=123"},
                }
            }),
            ["https://cdn.example.com/video?id=123"],
        )

    def test_ai_money_rejects_image_to_video_without_an_image(self):
        with self.assertRaises(HTTPException):
            main.ai_money_video_request_body(
                model="seedance-2.0-fast-i2v",
                prompt="生成视频",
                seconds=5,
                aspect_ratio="16:9",
                resolution="720p",
                image_urls=[],
                video_urls=[],
                audio_urls=[],
            )

    def test_builds_seed_audio_body_with_documented_metadata(self):
        body = main.ai_money_audio_request_body(
            model="doubao-seed-audio-1.0",
            prompt="温柔、清晰的中文旁白",
            reference_audio_url="https://cdn.example.com/reference.wav",
            speaker="",
            audio_format="mp3",
            sample_rate=24000,
            speech_rate=12,
            loudness_rate=-5,
            pitch_rate=2,
        )

        self.assertEqual(body, {
            "model": "doubao-seed-audio-1.0",
            "prompt": "温柔、清晰的中文旁白",
            "metadata": {
                "audio_url": "https://cdn.example.com/reference.wav",
                "format": "mp3",
                "sample_rate": "24000",
                "speech_rate": 12,
                "loudness_rate": -5,
                "pitch_rate": 2,
            },
        })

    def test_seed_audio_body_rejects_speaker_and_reference_audio_together(self):
        with self.assertRaises(HTTPException) as context:
            main.ai_money_audio_request_body(
                model="doubao-seed-audio-1.0",
                prompt="测试中文旁白",
                reference_audio_url="https://cdn.example.com/reference.wav",
                speaker="speaker-id",
            )

        self.assertIn("互斥", str(context.exception.detail))

    async def test_seed_audio_10_catalog_identity_image_or_three_voices(self):
        model = "doubao-seed-audio-1.0"
        provider = {"id": "ai-money", "name": "laohu", "protocol": "openai", "enabled": True, "audio_models": [model]}
        catalog = main.build_model_capability_catalog([provider])
        option = next(item for item in catalog["options"] if item["catalog_model_id"] == model)
        self.assertEqual(option["option_id"], "opt_92d36156253ff85a")
        self.assertEqual(option["operation"], "speech_or_audio")
        image = "https://media.example/scene.jpg"
        voices = [f"https://media.example/voice-{i}.mp3" for i in range(3)]
        prompt = "The sound of waves at dusk."
        completed = {"data": {"status": "SUCCESS", "result_url": "https://media.example/result.wav"}}
        from httpx import Request, Response
        with patch.object(main, "get_api_provider", return_value=provider), \
             patch.object(main, "provider_env_key_value", return_value="fixture"), \
             patch.object(main, "api_headers", return_value={}), \
             patch.object(main, "save_remote_audio_to_output", new=AsyncMock(return_value="/output/result.wav")), \
             patch("main.httpx.AsyncClient") as client_class:
            client = client_class.return_value.__aenter__.return_value
            client.post.return_value = Response(200, json=completed, request=Request("POST", "https://api.example/"))
            for payload, fields in [
                ({"reference_images": [image]}, {"images": [image]}),
                ({"reference_audios": voices, "parameters": {"format": "mp3", "sample_rate": 32000, "pitch_rate": 4}},
                 {"metadata": {"audio_urls": voices, "format": "mp3", "sample_rate": "32000", "pitch_rate": 4}}),
            ]:
                await main.canvas_audio(main.CanvasAudioRequest(model=model, prompt=prompt, **payload))
                sent = client.post.await_args.kwargs["json"]
                self.assertEqual(set(sent), {"model", "prompt", "metadata"} | ({"images"} if "images" in fields else set()))
                if "images" in fields:
                    self.assertEqual(sent["images"], fields["images"])
                    self.assertEqual(sent["metadata"]["format"], "wav")
                else:
                    self.assertEqual({k: sent["metadata"][k] for k in fields["metadata"]}, fields["metadata"])
            for fields in ({"reference_images": [image], "reference_audios": voices},
                           {"reference_images": [image], "parameters": {"speaker": "preset"}},
                           {"reference_audios": voices + [voices[0]]}):
                with self.assertRaises(HTTPException):
                    await main.canvas_audio(main.CanvasAudioRequest(model=model, prompt=prompt, **fields))
            self.assertEqual(client.post.await_count, 2)

    def test_ai_money_audio_result_reads_all_documented_shapes(self):
        self.assertEqual(
            main.ai_money_audio_output_urls({"data": {"result_url": "https://cdn.example.com/a.mp3"}}),
            ["https://cdn.example.com/a.mp3"],
        )
        self.assertEqual(
            main.ai_money_audio_output_urls({"data": {"data": {"content": {"audio_url": "https://cdn.example.com/b.wav"}}}}),
            ["https://cdn.example.com/b.wav"],
        )
        self.assertEqual(
            main.ai_money_audio_output_urls({"data": {"content": {"audio_urls": ["https://cdn.example.com/c.ogg"]}}}),
            ["https://cdn.example.com/c.ogg"],
        )

    def test_ai_money_voice_clone_result_reads_text_output(self):
        self.assertEqual(
            main.ai_money_audio_result_text({"data": {"voice_id": "CanvasVoice01"}}),
            "CanvasVoice01",
        )
        self.assertEqual(
            main.ai_money_audio_result_text({"result": {"result_text": "CanvasVoice02"}}),
            "CanvasVoice02",
        )

    def test_normalized_provider_preserves_audio_models(self):
        provider = main.normalize_provider({
            "id": "ai-money",
            "name": "AI MONEY",
            "base_url": "https://api.laohuaimoney.com",
            "protocol": "openai",
            "audio_models": ["doubao-seed-audio-1.0"],
        })

        self.assertEqual(provider["audio_models"], ["doubao-seed-audio-1.0"])

    def test_laohu_provider_migrates_legacy_domain_brand_and_model_ids(self):
        provider = main.normalize_provider({
            "id": "ai-money",
            "name": "AI MONEY",
            "base_url": "https://api.laohuaimoney.com",
            "protocol": "openai",
            "image_models": ["laohuaimoney-image-g2-t2i", "zhenzhen-image-nb-pro"],
            "chat_models": ["laohuaimoney/gk-4.6", "zhenzhen/g5.6-sol"],
            "video_models": ["laohuaimoney-upscaler", "zhenzhen-video-v31-fast"],
            "model_names": {
                "laohuaimoney-image-g2-t2i": "AI MONEY Image G2",
                "zhenzhen-video-v31-fast": "Laohuaimoney Video V3.1 Fast",
            },
        })

        self.assertEqual(provider["name"], "laohu")
        self.assertEqual(provider["base_url"], "https://api.lao-hu.com")
        self.assertEqual(provider["image_models"], ["laohu-image-g2-t2i", "laohu-image-nb-pro"])
        self.assertEqual(provider["chat_models"], ["laohu/gk-4.6", "laohu/g5.6-sol"])
        self.assertEqual(provider["video_models"], ["laohu-upscaler", "laohu-video-v31-fast"])
        self.assertEqual(provider["model_names"], {
            "laohu-image-g2-t2i": "laohu Image G2",
            "laohu-video-v31-fast": "laohu Video V3.1 Fast",
        })
        self.assertTrue(main.is_ai_money_provider({"id": "custom", "base_url": "https://api.lao-hu.com"}))

    def test_audio_transport_errors_with_empty_messages_identify_stage_safely(self):
        cases = [
            ("POST", "/v1/files/upload", main.httpx.WriteTimeout, "上传参考素材", "尚未提交"),
            ("POST", "/v1/audio/generations", main.httpx.ReadTimeout, "提交生成请求", "未取得受理回执"),
            ("GET", "/v1/audio/generations/task_42", main.httpx.ReadError, "查询任务状态", "原任务 task_42"),
        ]
        for method, path, error_type, stage, advice in cases:
            with self.subTest(stage=stage):
                request = main.httpx.Request(method, "https://provider.example" + path + "?key=private")
                detail = main.generation_http_failure(error_type("", request=request), "音频", "ai-money").detail
                for expected in (stage, advice, error_type.__name__):
                    self.assertIn(expected, detail)
                self.assertNotIn("private", detail)
                self.assertNotIn("provider.example", detail)
        self.assertIn("ConnectError", main.generation_http_failure(main.httpx.ConnectError(""), "音频", "ai-money").detail)

    async def test_audio_endpoint_preserves_http_evidence_without_request_content(self):
        request = main.httpx.Request("POST", "https://private.example/v1/audio/generations?token=private",
                                     headers={"Authorization": "Bearer secret"})
        response = main.httpx.Response(422, request=request, headers={"x-request-id": "req_91"},
                                       json={"error": {"code": "invalid_voice", "param": "speaker", "message": "private prompt"}})
        provider = {"id": "ai-money", "audio_models": ["doubao-seed-audio-1.0"]}
        payload = main.CanvasAudioRequest(prompt="private prompt", provider_id="ai-money", model="doubao-seed-audio-1.0")
        with patch.object(main, "get_api_provider", return_value=provider), patch.object(
            main, "generate_ai_money_audio", side_effect=main.httpx.HTTPStatusError("private response", request=request, response=response)
        ) as generate, self.assertRaises(HTTPException) as caught:
            await main.canvas_audio(payload)
        generate.assert_awaited_once()
        self.assertEqual(caught.exception.status_code, 422)
        for value in ("提交生成请求", "受理状态：本次提交收到拒绝响应", "HTTP 422", "错误码：invalid_voice", "字段：speaker",
                      "平台请求编号：req_91", "POST /v1/audio/generations", "诊断编号：diag_", payload.model):
            self.assertIn(value, caught.exception.detail)
        for value in ("private", "secret", "Bearer", "Authorization"):
            self.assertNotIn(value, caught.exception.detail)

    def test_poll_and_missing_output_preserve_task_identity(self):
        request = main.httpx.Request("GET", "https://test.example/v1/video/generations/task_42?secret=yes")
        response = main.httpx.Response(429, request=request, headers={"Retry-After": "12"})
        failure = main.generation_http_failure(main.httpx.HTTPStatusError("", request=request, response=response),
                                               "视频", "ai-money", "model")
        for value in ("查询任务状态", "上游任务编号：task_42", "平台要求等待：12 秒"):
            self.assertIn(value, failure.detail)
        self.assertEqual(failure.upstream_task_id, "task_42")
        self.assertNotIn("secret", failure.detail)
        for error, stage in ((main.poll_deadline("音频", "ai-money", "task_42"), "尚未确认平台终态"),
                             (main.missing_output("音频", "ai-money", "model", "task_42", "音频地址"), "收集生成结果")):
            self.assertIn(stage, error.detail)
            self.assertEqual(error.upstream_task_id, "task_42")

    def test_audio_invalid_receipt_and_explicit_provider_terminal_status(self):
        responses = [(main.httpx.Response(200, text="<html>private</html>"), "INVALID_RECEIPT"),
                     (main.httpx.Response(200, json={"status": "cancelled", "task_id": "task_21"}), "CANCELLED"),
                     (main.httpx.Response(200, json={"data": {"status": "failed", "error": {"code": "invalid_voice_id",
                       "message": "private prompt"}}}), "平台不识别该音色编号")]
        for response, expected in responses:
            with self.subTest(expected=expected), self.assertRaises(HTTPException) as caught:
                main.audio_platform_receipt(response, "音频", "ai-money", "model")
            self.assertIn(expected, caught.exception.detail)
            self.assertNotIn("private", caught.exception.detail)
            if expected == "CANCELLED":
                self.assertIn("上游任务编号：task_21", caught.exception.detail)

    async def test_generate_seed_audio_downloads_and_returns_local_result(self):
        provider = {
            "id": "ai-money",
            "name": "AI MONEY",
            "base_url": "https://api.laohuaimoney.com",
            "protocol": "openai",
            "audio_models": ["doubao-seed-audio-1.0"],
        }
        completed = {"data": {"status": "SUCCESS", "result_url": "https://cdn.example.com/audio?id=123"}}

        with patch.object(main, "provider_env_key_value", return_value="test-key"), \
             patch.object(main, "wait_for_ai_money_audio_task", new=AsyncMock(return_value=completed)), \
             patch.object(main, "save_remote_audio_to_output", new=AsyncMock(return_value="/api/results/res_audio")), \
             patch("main.httpx.AsyncClient") as client_class:
            client = client_class.return_value.__aenter__.return_value
            submit_response = AsyncMock()
            submit_response.raise_for_status = lambda: None
            submit_response.json = lambda: {"task_id": "task_audio_1", "status": "queued"}
            client.post = AsyncMock(return_value=submit_response)

            result = await main.generate_ai_money_audio(
                provider=provider,
                model="doubao-seed-audio-1.0",
                prompt="测试一段中文音频",
                reference_audio_url="",
                speaker="speaker-id",
                audio_format="mp3",
                sample_rate=24000,
                speech_rate=0,
                loudness_rate=0,
                pitch_rate=0,
            )

        self.assertEqual(result["audios"], ["/api/results/res_audio"])
        self.assertEqual(result["task_id"], "task_audio_1")
        client.post.assert_awaited_once()

    async def test_generate_voice_clone_returns_text_material(self):
        provider = {
            "id": "ai-money",
            "name": "AI MONEY",
            "base_url": "https://api.laohuaimoney.com",
            "protocol": "openai",
            "audio_models": ["minimax-voice-clone"],
        }
        completed = {"data": {"status": "SUCCESS", "voice_id": "CanvasVoice01"}}

        with patch.object(main, "provider_env_key_value", return_value="test-key"), \
             patch.object(main, "ai_money_upload_reference", new=AsyncMock(return_value="https://cdn.example.com/reference.mp3")), \
             patch.object(main, "wait_for_ai_money_audio_task", new=AsyncMock(return_value=completed)), \
             patch.object(main, "save_remote_audio_to_output", new=AsyncMock(side_effect=AssertionError("音色 ID 不得按音频下载"))), \
             patch("main.httpx.AsyncClient") as client_class:
            client = client_class.return_value.__aenter__.return_value
            submit_response = AsyncMock()
            submit_response.raise_for_status = lambda: None
            submit_response.json = lambda: {"task_id": "task_voice_1", "status": "queued"}
            client.post = AsyncMock(return_value=submit_response)

            result = await main.generate_ai_money_audio(
                provider=provider,
                model="minimax-voice-clone",
                prompt="创建可复用音色",
                reference_audio_url="/api/results/reference",
                capability_parameters={"metadata": {"custom_voice_id": "CanvasVoice01"}},
            )

        self.assertEqual(result["texts"], [{"url": "CanvasVoice01", "kind": "text", "name": "CanvasVoice01"}])
        self.assertEqual(result["task_id"], "task_voice_1")


if __name__ == "__main__":
    unittest.main()
