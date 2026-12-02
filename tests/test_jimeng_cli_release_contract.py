import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import main


ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = ROOT / "data" / "model_capabilities" / "providers" / "jimeng-cli.json"


class JimengCliReleaseProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.document = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        cls.profiles = {item["model_id"]: item for item in cls.document["models"]}

    def test_seedance_25_cli_resolution_includes_release_1080p(self):
        profile = self.profiles["seedance2.5"]

        self.assertEqual(
            profile["parameters"]["resolution"]["options"],
            ["480p", "720p", "1080p"],
        )
        self.assertEqual(
            profile["request_mapping"]["resolution"],
            "video_resolution",
        )

    def test_seedance_25_ratio_has_no_implicit_default(self):
        profile = self.profiles["seedance2.5"]
        ratio = profile["parameters"]["aspect_ratio"]

        self.assertNotIn("default", ratio)
        self.assertEqual(ratio["source_field"], "ratio")
        self.assertEqual(profile["request_mapping"]["aspect_ratio"], "ratio")
        self.assertEqual(
            profile["platform"]["commands"],
            ["text2video", "image2video", "frames2video", "multimodal2video"],
        )

    def test_seedream_50_pro_cli_resolution_matches_release_help(self):
        profile = self.profiles["5.0Pro"]

        self.assertEqual(
            profile["parameters"]["resolution"]["options"],
            ["1.5k", "2k", "4k"],
        )


class JimengCliReleaseRequestTests(unittest.IsolatedAsyncioTestCase):
    provider = {"id": "jimeng", "name": "即梦 CLI", "protocol": "jimeng"}

    async def execute(self, payload, parameters):
        prepare = AsyncMock(side_effect=lambda _url, _kind: ("/tmp/jimeng-reference.png", []))
        cli = AsyncMock(return_value={"submit_id": "mock-task"})
        with patch.object(main, "jimeng_prepare_local_media", new=prepare), \
             patch.object(main, "run_jimeng_cli", new=cli), \
             patch.object(main, "jimeng_store_outputs", new=AsyncMock(return_value=["/api/results/mock.mp4"])):
            result = await main.generate_jimeng_video(payload, self.provider, parameters)
        return result, prepare, cli

    async def test_seedance_25_1080p_reaches_text2video_cli(self):
        payload = main.CanvasVideoRequest(
            provider_id="jimeng", model="seedance2.5", prompt="test", duration=4, resolution="1080p"
        )

        _result, _prepare, cli = await self.execute(payload, {"duration": 4, "resolution": "1080p"})

        args = cli.await_args.args[0]
        self.assertEqual(args[0], "text2video")
        self.assertIn("--video_resolution=1080p", args)

    async def test_seedance_20_image2video_sends_explicit_ratio_to_its_command(self):
        image = main.AIReference(
            url="/api/results/reference.png", role="reference", width=1024, height=1024
        )
        payload = main.CanvasVideoRequest(
            provider_id="jimeng", model="seedance2.0", prompt="test", images=[image], duration=4
        )

        _result, _prepare, cli = await self.execute(
            payload, {"duration": 4, "resolution": "720p", "aspect_ratio": "3:4"}
        )

        args = cli.await_args.args[0]
        self.assertEqual(args[0], "image2video")
        self.assertIn("--ratio=3:4", args)

    async def test_seedance_20_frames2video_sends_explicit_ratio_to_its_command(self):
        images = [
            main.AIReference(url="/api/results/first.png", role="first_frame", width=1024, height=1024),
            main.AIReference(url="/api/results/last.png", role="last_frame", width=1024, height=1024),
        ]
        payload = main.CanvasVideoRequest(
            provider_id="jimeng", model="seedance2.0", prompt="test", images=images, duration=4
        )

        _result, _prepare, cli = await self.execute(
            payload, {"duration": 4, "resolution": "720p", "aspect_ratio": "9:16"}
        )

        args = cli.await_args.args[0]
        self.assertEqual(args[0], "frames2video")
        self.assertIn("--ratio=9:16", args)

    async def test_seedance_25_image2video_rejects_explicit_ratio_even_if_client_dimensions_match(self):
        image = main.AIReference(
            url="/api/results/reference.png", role="reference", width=1024, height=1024
        )
        payload = main.CanvasVideoRequest(
            provider_id="jimeng", model="seedance2.5", prompt="test", images=[image], duration=4
        )
        prepare = AsyncMock(return_value=("/tmp/jimeng-reference.png", []))
        cli = AsyncMock(return_value={"submit_id": "mock-task"})
        with patch.object(main, "jimeng_prepare_local_media", new=prepare), \
             patch.object(main, "run_jimeng_cli", new=cli), \
             patch.object(main, "jimeng_store_outputs", new=AsyncMock(return_value=["/api/results/mock.mp4"])):
            with self.assertRaises(main.HTTPException) as context:
                await main.generate_jimeng_video(
                    payload, self.provider,
                    {"duration": 4, "resolution": "720p", "aspect_ratio": "1:1"},
                )

        self.assertEqual(context.exception.status_code, 400)
        prepare.assert_not_awaited()
        cli.assert_not_awaited()

    async def test_seedance_25_image2video_ignores_legacy_default_ratio(self):
        image = main.AIReference(
            url="/api/results/reference.png", role="reference", width=1024, height=1024
        )
        payload = main.CanvasVideoRequest(
            provider_id="jimeng", model="seedance2.5", prompt="test", images=[image], duration=4
        )

        _result, _prepare, cli = await self.execute(payload, {"duration": 4, "resolution": "720p"})

        args = cli.await_args.args[0]
        self.assertEqual(args[0], "image2video")
        self.assertFalse(any(arg.startswith("--ratio=") for arg in args))

    async def test_seedance_25_api_explicit_ratio_rejected_for_image_and_frames_before_prepare(self):
        cases = (
            (
                "image2video",
                [main.AIReference(url="/api/results/reference.png", role="reference", width=1024, height=1024)],
            ),
            (
                "frames2video",
                [
                    main.AIReference(url="/api/results/first.png", role="first_frame", width=1024, height=1024),
                    main.AIReference(url="/api/results/last.png", role="last_frame", width=1024, height=1024),
                ],
            ),
        )
        for command, images in cases:
            with self.subTest(command=command):
                payload = main.CanvasVideoRequest(
                    provider_id="jimeng", model="seedance2.5", prompt="test",
                    images=images, duration=4, aspect_ratio="1:1",
                )
                prepare = AsyncMock(return_value=("/tmp/jimeng-reference.png", []))
                cli = AsyncMock(return_value={"submit_id": "mock-task"})
                with patch.object(main, "jimeng_prepare_local_media", new=prepare), \
                     patch.object(main, "run_jimeng_cli", new=cli), \
                     patch.object(main, "jimeng_store_outputs", new=AsyncMock(return_value=["/api/results/mock.mp4"])):
                    with self.assertRaises(main.HTTPException) as context:
                        await main.generate_jimeng_video(
                            payload, self.provider,
                            {"duration": 4, "resolution": "720p"},
                        )

                self.assertEqual(context.exception.status_code, 400)
                prepare.assert_not_awaited()
                cli.assert_not_awaited()

    async def test_seedance_25_rejects_mismatched_ratio_before_upload_or_cli(self):
        image = main.AIReference(
            url="/api/results/reference.png", role="reference", width=1024, height=1024
        )
        payload = main.CanvasVideoRequest(
            provider_id="jimeng", model="seedance2.5", prompt="test", images=[image], duration=4
        )
        prepare = AsyncMock(return_value=("/tmp/jimeng-reference.png", []))
        cli = AsyncMock(return_value={"submit_id": "mock-task"})
        with patch.object(main, "jimeng_prepare_local_media", new=prepare), \
             patch.object(main, "run_jimeng_cli", new=cli), \
             patch.object(main, "jimeng_store_outputs", new=AsyncMock(return_value=["/api/results/mock.mp4"])):
            with self.assertRaises(main.HTTPException) as context:
                await main.generate_jimeng_video(
                    payload, self.provider,
                    {"duration": 4, "resolution": "720p", "aspect_ratio": "16:9"},
                )

        self.assertEqual(context.exception.status_code, 400)
        prepare.assert_not_awaited()
        cli.assert_not_awaited()

    async def test_seedance_25_rejects_ratio_without_reference_dimensions_before_upload(self):
        image = main.AIReference(url="/api/results/reference.png", role="reference")
        payload = main.CanvasVideoRequest(
            provider_id="jimeng", model="seedance2.5", prompt="test", images=[image], duration=4
        )
        prepare = AsyncMock(return_value=("/tmp/jimeng-reference.png", []))
        cli = AsyncMock(return_value={"submit_id": "mock-task"})
        with patch.object(main, "jimeng_prepare_local_media", new=prepare), \
             patch.object(main, "run_jimeng_cli", new=cli), \
             patch.object(main, "jimeng_store_outputs", new=AsyncMock(return_value=["/api/results/mock.mp4"])):
            with self.assertRaises(main.HTTPException) as context:
                await main.generate_jimeng_video(
                    payload, self.provider,
                    {"duration": 4, "resolution": "720p", "aspect_ratio": "1:1"},
                )

        self.assertEqual(context.exception.status_code, 400)
        prepare.assert_not_awaited()
        cli.assert_not_awaited()

    async def test_seedance_25_frames2video_rejects_explicit_ratio_even_if_client_dimensions_match(self):
        images = [
            main.AIReference(url="/api/results/first.png", role="first_frame", width=1024, height=1024),
            main.AIReference(url="/api/results/last.png", role="last_frame", width=1024, height=1024),
        ]
        payload = main.CanvasVideoRequest(
            provider_id="jimeng", model="seedance2.5", prompt="test", images=images, duration=4
        )

        prepare = AsyncMock(return_value=("/tmp/jimeng-reference.png", []))
        cli = AsyncMock(return_value={"submit_id": "mock-task"})
        with patch.object(main, "jimeng_prepare_local_media", new=prepare), \
             patch.object(main, "run_jimeng_cli", new=cli), \
             patch.object(main, "jimeng_store_outputs", new=AsyncMock(return_value=["/api/results/mock.mp4"])):
            with self.assertRaises(main.HTTPException) as context:
                await main.generate_jimeng_video(
                    payload, self.provider,
                    {"duration": 4, "resolution": "720p", "aspect_ratio": "1:1"},
                )

        self.assertEqual(context.exception.status_code, 400)
        prepare.assert_not_awaited()
        cli.assert_not_awaited()

    async def test_seedance_25_frames2video_ignores_legacy_default_ratio(self):
        images = [
            main.AIReference(url="/api/results/first.png", role="first_frame", width=1024, height=1024),
            main.AIReference(url="/api/results/last.png", role="last_frame", width=1024, height=1024),
        ]
        payload = main.CanvasVideoRequest(
            provider_id="jimeng", model="seedance2.5", prompt="test", images=images, duration=4
        )

        _result, _prepare, cli = await self.execute(payload, {"duration": 4, "resolution": "720p"})

        args = cli.await_args.args[0]
        self.assertEqual(args[0], "frames2video")
        self.assertFalse(any(arg.startswith("--ratio=") for arg in args))

    async def test_seedance_25_frames2video_rejects_mismatched_ratio_before_upload(self):
        images = [
            main.AIReference(url="/api/results/first.png", role="first_frame", width=1024, height=1024),
            main.AIReference(url="/api/results/last.png", role="last_frame", width=1024, height=1024),
        ]
        payload = main.CanvasVideoRequest(
            provider_id="jimeng", model="seedance2.5", prompt="test", images=images, duration=4
        )
        prepare = AsyncMock(return_value=("/tmp/jimeng-reference.png", []))
        cli = AsyncMock(return_value={"submit_id": "mock-task"})
        with patch.object(main, "jimeng_prepare_local_media", new=prepare), \
             patch.object(main, "run_jimeng_cli", new=cli), \
             patch.object(main, "jimeng_store_outputs", new=AsyncMock(return_value=["/api/results/mock.mp4"])):
            with self.assertRaises(main.HTTPException) as context:
                await main.generate_jimeng_video(
                    payload, self.provider,
                    {"duration": 4, "resolution": "720p", "aspect_ratio": "9:16"},
                )

        self.assertEqual(context.exception.status_code, 400)
        prepare.assert_not_awaited()
        cli.assert_not_awaited()

    async def test_image_upscale_passes_supported_8k_resolution(self):
        prepare = AsyncMock(return_value=("/tmp/jimeng-upscale.png", []))
        cli = AsyncMock(return_value={"images": ["/tmp/upscaled.png"]})
        with patch.object(main, "jimeng_prepare_local_media", new=prepare), \
             patch.object(main, "run_jimeng_cli", new=cli), \
             patch.object(main, "jimeng_store_outputs", new=AsyncMock(return_value=["/api/results/upscaled.png"])):
            result, _raw = await main.generate_jimeng_upscale_image(
                [{"url": "/api/results/source.png"}], "8K"
            )

        args = cli.await_args.args[0]
        self.assertEqual(args[0], "image_upscale")
        self.assertIn("--resolution_type=8k", args)
        self.assertEqual(result["value"], "/api/results/upscaled.png")

    async def test_image_upscale_rejects_unsupported_resolution_before_prepare_or_cli(self):
        prepare = AsyncMock(return_value=("/tmp/jimeng-upscale.png", []))
        cli = AsyncMock(return_value={"images": ["/tmp/upscaled.png"]})
        with patch.object(main, "jimeng_prepare_local_media", new=prepare), \
             patch.object(main, "run_jimeng_cli", new=cli), \
             patch.object(main, "jimeng_store_outputs", new=AsyncMock(return_value=["/api/results/upscaled.png"])):
            with self.assertRaises(main.HTTPException) as context:
                await main.generate_jimeng_upscale_image(
                    [{"url": "/api/results/source.png"}], "2160p"
                )

        self.assertEqual(context.exception.status_code, 400)
        prepare.assert_not_awaited()
        cli.assert_not_awaited()

    async def test_image_upscale_requires_exactly_one_reference_before_prepare_or_cli(self):
        cases = (
            [],
            [{"url": "/api/results/first.png"}, {"url": "/api/results/second.png"}],
        )
        for refs in cases:
            with self.subTest(reference_count=len(refs)):
                prepare = AsyncMock(return_value=("/tmp/jimeng-upscale.png", []))
                cli = AsyncMock(return_value={"images": ["/tmp/upscaled.png"]})
                with patch.object(main, "jimeng_prepare_local_media", new=prepare), \
                     patch.object(main, "run_jimeng_cli", new=cli), \
                     patch.object(main, "jimeng_store_outputs", new=AsyncMock(return_value=["/api/results/upscaled.png"])):
                    with self.assertRaises(main.HTTPException) as context:
                        await main.generate_jimeng_upscale_image(refs, "4k")

                self.assertEqual(context.exception.status_code, 400)
                prepare.assert_not_awaited()
                cli.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
