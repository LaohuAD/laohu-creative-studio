"""Check audio/text wire contracts using local fixtures, without submitting generation tasks."""
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException

import main
from laohu_protocols import decision_questions
from model_capabilities import ai_money_profile_from_model_id


class DecemberAudioTextTests(unittest.IsolatedAsyncioTestCase):
    async def test_chat_audio_reaches_the_standard_message_for_each_supported_model(self):
        recording = "data:audio/wav;base64,UklGRg=="
        provider = {"id": "ai-money", "base_url": "https://api.lao-hu.com"}
        client = MagicMock()
        client.post = AsyncMock()
        client.post.return_value.json = MagicMock(return_value={"choices": [{"message": {"content": "回答"}}]})
        client.post.return_value.raise_for_status = MagicMock()
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value=client)
        models = ("qwen/qwen3.8-omni-flash", "laohu/gm-4-carbon", "laohu/gm-4-hydrogen", "laohu/gm-4-neon")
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
        for mid in ("mai-transcribe-2.5", "typesafe/jev-1.13"):
            profile = ai_money_profile_from_model_id(mid, "text_generation")
            transcript = {"text": "你好", "segments": [{"speaker": "A"}]}
            answers = {"team": {"choice": "billing"}}
            is_asr = mid == "mai-transcribe-2.5"
            questions = {"team": {"type": "choice", "criteria": {"billing": "refunds"}}}
            parameters = ({"response_format": "verbose_json", "diarize": True} if is_asr
                          else {"questions": json.dumps(questions)})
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
            self.assertEqual(json.loads(result["text"]), transcript if is_asr else answers)
            if is_asr:
                self.assertEqual(call.kwargs["files"]["file"], infile)
            else:
                self.assertEqual(call.kwargs["json"], {"model": mid, "state": "refund", "questions": questions})
        with self.assertRaises(ValueError):
            decision_questions("[]")
