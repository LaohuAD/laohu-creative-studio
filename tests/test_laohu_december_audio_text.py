"""Check audio/text wire contracts using local fixtures, without submitting generation tasks."""
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi import HTTPException

import main
from laohu_protocols import decision_questions
from model_capabilities import ai_money_profile_from_model_id
from studio_execution import request_for


class DecemberAudioTextTests(unittest.IsolatedAsyncioTestCase):
    def test_december_22_audio_contracts(self):
        for model, voice in (("stepfun/stepaudio-3-tts", "lively-girl"), ("voxtral-mini-tts-3.1", "voice_3142")):
            profile = ai_money_profile_from_model_id(model, "audio_generation")
            mapped = main.MODEL_CAPABILITY_REGISTRY.platform_parameters(
                dict(profile, validation_mode="strict"), {"voice": voice})
            self.assertEqual(main.ai_money_audio_request_body(model, "旁白", capability_parameters=mapped),
                             {"model": model, "prompt": "旁白", "metadata": {"voice": voice}})
        ref = "https://media.invalid/music.mp3"
        self.assertEqual(main.ai_money_audio_request_body("laohu/lyria-4", "jazz", ref),
                         {"model": "laohu/lyria-4", "prompt": "jazz", "metadata": {"audio_urls": [ref]}})
        self.assertEqual(main.ai_money_suno_request_body("suno-download", "", {"task_id": "a", "format": "wav"}),
                         {"model": "suno", "task_id": "a", "formats": ["wav"]})
        self.assertEqual(main.ai_money_suno_output_urls({"data": {"result": {"files": [{"url": ref}]}}}), [ref])

    async def test_whisper_json_flows_into_one_managed_text_result(self):
        provider = {"id": "ai-money", "base_url": "https://api.lao-hu.com", "enabled": True,
                    "chat_models": ["whisper-1"]}
        transcript = {"text": "第一行\n第二行", "usage": {"type": "duration", "seconds": 2}}
        client = MagicMock()
        request = httpx.Request("POST", provider["base_url"] + "/v1/audio/transcriptions")
        client.post = AsyncMock(side_effect=[httpx.Response(200, json=transcript, request=request),
                                             httpx.Response(200, text="<html>upstream</html>", request=request)])
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value=client)
        stored = {"id": "transcript", "url": "/api/results/transcript", "display_name": "Whisper.md"}
        source = {"id": "whisper", "type": "smart-text-generator", "runSettings": {
            "engine": "api", "textProvider": "ai-money", "textModel": "whisper-1",
        }}
        canvas = {"id": "hypit-settings", "nodes": [
            {"id": "recording", "type": "smart-material", "images": [
                {"kind": "audio", "url": "data:audio/wav;base64,UklGRg=="},
            ]},
            source,
            {"id": "output", "type": "smart-hypit-output", "hypitSlot": "text"},
        ], "connections": [
            {"from": "recording", "to": "whisper", "kind": "input"},
            {"from": "whisper", "to": "output", "kind": "input"},
        ]}
        profile = ai_money_profile_from_model_id("whisper-1", "text_generation")
        execution_request = request_for(canvas, source, model_profile=profile)
        with patch.object(main, "get_api_provider", return_value=provider), patch.object(
            main, "resolve_chat_provider", return_value=(provider["base_url"] + "/v1", {}, "whisper-1")
        ), patch.object(main.httpx, "AsyncClient", return_value=context), patch.object(
            main, "api_headers", return_value={}
        ), patch.object(
            main, "canvas_api_providers", return_value=[provider]
        ), patch.object(main, "create_canvas_text_result", AsyncMock(return_value=stored)) as save:
            metadata = main.studio_hypit_task_metadata(canvas, source, execution_request)
            self.assertEqual(metadata["hypit_supported_output_slots"], ["text"])
            result = await main.studio_generate(execution_request)
            self.assertEqual(result["raw"], transcript)
            self.assertEqual(result["text"], transcript["text"])
            media = await main.studio_collect(result, {"kind": "text"}, {
                "id": "studio_whisper", "creationId": "creation_whisper", "title": "Whisper",
            })
            self.assertEqual([(item["kind"], item["text"], item["resultId"]) for item in media],
                             [("text", transcript["text"], "transcript")])
            save.assert_awaited_once()
            self.assertEqual(client.post.call_args.kwargs["data"], {"model": "whisper-1", "response_format": "json"})
            self.assertEqual(client.post.call_args.kwargs["files"]["file"], ("input_reference.wav", b"RIFF", "audio/wav"))
            with self.assertRaises(HTTPException) as error:
                await main.studio_generate(execution_request)
            self.assertEqual(error.exception.status_code, 502)
            self.assertIn("JSON", error.exception.detail)

    async def test_chat_audio_reaches_the_standard_message_for_each_supported_model(self):
        recording = "data:audio/wav;base64,UklGRg=="
        provider = {"id": "ai-money", "base_url": "https://api.lao-hu.com"}
        client = MagicMock()
        client.post = AsyncMock()
        client.post.return_value.json = MagicMock(return_value={"choices": [{"message": {"content": "回答"}}]})
        client.post.return_value.raise_for_status = MagicMock()
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value=client)
        models = ("qwen/qwen3.8-omni-flash", "laohu/gm-4-carbon", "laohu/gm-4-hydrogen", "laohu/gm-4-neon", "laohu/gm-helium")
        provider.update(enabled=True, chat_models=list(models))
        for mid in models:
            with patch.object(main, "get_api_provider", return_value=provider), patch.object(
                main, "resolve_chat_provider", return_value=(provider["base_url"] + "/v1", {}, mid)
            ), patch.object(
                main.httpx, "AsyncClient", return_value=context
            ):
                result = await main.canvas_llm(main.CanvasLLMRequest(provider="ai-money", model=mid, message="听到了什么？", audios=[recording]))
            self.assertEqual(result["text"], "回答")
            parts = client.post.call_args.kwargs["json"]["messages"][-1]["content"]
            self.assertEqual(parts[-1], {"type": "input_audio", "input_audio": {"format": "wav", "data": "UklGRg=="}})
        spec = ai_money_profile_from_model_id(models[0], "text_generation")["inputs"]["reference_audio"]
        for value in ("data:audio/ogg;base64,AA==", "data:audio/wav;base64,invalid!", "data:audio/wav;base64,"):
            with self.assertRaises(HTTPException):
                await main.chat_audio_content_part(value, spec)
        with self.assertRaises(HTTPException):
            await main.chat_audio_content_part(recording, {**spec, "max_bytes": 1})

    def test_speech_inputs_and_mureka_media_roles(self):
        synth = main.ai_money_audio_request_body
        self.assertEqual(synth("bytedance-seed/seed-tts-3-0", "朗读",
                               capability_parameters={"metadata": {"speed": 0.5, "voice": "sarah"}}),
                         {"model": "bytedance-seed/seed-tts-3-0", "prompt": "朗读",
                          "metadata": {"speed": 0.5, "voice": "sarah"}})
        recording = "https://media.invalid/voice.wav"
        self.assertEqual(synth("qwen/qwen3-tts-1.7b", "朗读", recording)["metadata"]["audio_urls"], [recording])
        with self.assertRaises(HTTPException):
            synth("qwen/qwen3-tts-1.7b", "朗读", recording, capability_parameters={"metadata": {"voice": "vivian"}})
        song = synth("mureka-v9.5-song", "warm folk", capability_parameters={"metadata": {"styles": "folk"}})
        self.assertEqual(song["metadata"]["styles"], ["folk"])
        video = "https://media.invalid/scene.mp4"
        soundtrack = synth("mureka-v9.5-soundtrack", "", video_urls=[video],
                           capability_parameters={"metadata": {"audio_start": 0, "audio_end": 3000}})
        self.assertEqual(soundtrack["metadata"], {"audio_start": 0, "audio_end": 3000, "video_url": [video]})
        with self.assertRaises(HTTPException):
            synth("mureka-v9.5-soundtrack", "", image_urls=["image"], video_urls=[video])
        with self.assertRaises(HTTPException):
            synth("mureka-v9.5-instrumental", "ambient", recording)
        with self.assertRaises(HTTPException):
            synth("mureka-v9.5-song", "a"*1025, capability_parameters={"metadata": {"lyrics": "verse"}})

    async def test_mai_multipart_and_typesafe_synchronous_response(self):
        provider = {"id": "ai-money", "base_url": "https://api.lao-hu.com"}
        infile = ("clip.wav", b"audio-fixture", "audio/wav")
        for mid in ("mai-transcribe-2.5", "typesafe/jev-1.13", "laohu/gm-decision-latest",
                    "stepfun/stepaudio-3-asr-max", "voxtral-small-transcribe-3.1", "voxtral-mini-transcribe-3.1"):
            profile = ai_money_profile_from_model_id(mid, "text_generation")
            transcript = {"text": "你好", "segments": [{"speaker": "A"}]}
            answers = {"team": {"choice": "billing"}}
            is_asr = profile["operation"] == "transcription"
            questions = {"team": {"type": "choice", "criteria": {"billing": "refunds"}}}
            parameters = ({"response_format": "verbose_json", "diarize": True} if is_asr
                          else {"questions": json.dumps(questions)})
            plain_json = is_asr and mid != "mai-transcribe-2.5"
            if plain_json:
                parameters = {}
            payload = main.CanvasLLMRequest(model=mid, message="" if is_asr else "refund",
                                            audios=["source.wav"] if is_asr else [])
            client = MagicMock()
            client.post = AsyncMock()
            response = MagicMock()
            response.json.return_value = transcript if is_asr else {"answers": answers}
            client.post.return_value = response
            context = MagicMock()
            context.__aenter__ = AsyncMock(return_value=client)
            with patch.object(main.httpx, "AsyncClient", return_value=context), patch.object(main, "api_headers", return_value={}), patch.object(main, "yuli_fetch_reference_bytes", AsyncMock(return_value=infile)):
                result = await main.generate_ai_money_special_text(payload, provider, profile, parameters)
            call = client.post.call_args
            self.assertEqual(call.args[0], provider["base_url"] + profile["platform"]["endpoint"])
            if plain_json:
                self.assertEqual(result["text"], transcript["text"])
                self.assertEqual(call.kwargs["data"], {"model": mid, "response_format": "json"})
            else:
                self.assertEqual(json.loads(result["text"]), transcript if is_asr else answers)
            if is_asr:
                self.assertEqual(call.kwargs["files"]["file"], infile)
            else:
                self.assertEqual(call.kwargs["json"], {"model": mid, "state": "refund", "questions": questions})
        with self.assertRaises(ValueError):
            decision_questions("[]")
