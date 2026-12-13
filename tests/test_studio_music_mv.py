"""Music MV storage, timeline and snapshot contract."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from studio_music import MusicPutRequest, StudioMusicStore, music_source_sha256
from studio_music_mv import format_srt, parse_srt
from studio_projects import StudioProjectStore
from tests.test_studio_projects import FakeCanvasAdapter, TEST_TMP_ROOT


class StudioMusicMVTests(unittest.TestCase):
    def setUp(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT)
        self.addCleanup(temporary.cleanup)
        self.projects = StudioProjectStore(temporary.name, FakeCanvasAdapter())
        self.project_id = self.projects.create("music", "歌曲工程")["id"]
        self.path = f"/api/studio/music/{self.project_id}"
        self.store = StudioMusicStore(self.projects, resolve_media_reference=self.resolve)
        app = FastAPI()
        app.include_router(self.store.router())
        self.client = TestClient(app, client=("127.0.0.1", 12345))
        self.addCleanup(self.client.close)
        self.command_count = 0

    @staticmethod
    def resolve(asset_id, result_id):
        identity = asset_id or result_id
        base = "materials" if asset_id else "results"
        return {"url": f"/api/{base}/{identity}", "name": "歌曲.wav",
                "mime": "audio/wav", "kind": "audio", "path": "/private/work/song.wav"}

    def put(self, **args):
        return self.store.put(self.project_id, MusicPutRequest(expected_revision=self.revision(), **args))

    def revision(self):
        return self.projects.read_music_record(self.project_id)["revision"]

    def command(self, action, args=None):
        self.command_count += 1
        response = self.client.post(self.path + "/mv-commands", json={
            "request_id": f"request_{self.command_count}", "expected_revision": self.revision(),
            "action": action, "args": args or {},
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def create_track(self):
        fields = self.put(audio_refs=[{"asset_id": "track"}], reference_audio_refs=[{"result_id": "reference"}])
        return fields["audio_variants"][0]["id"], fields["reference_audio_refs"][0]["id"]

    def plan(self, **args):
        return self.command("create_mv_plan", args)["plan_id"]

    def parts_path(self, plan_id):
        return self.path + f"/mv-plans/{plan_id}/parts"

    def test_legacy_reads_and_digest(self):
        raw = self.projects.read_music_record(self.project_id)
        original = raw["music"]
        old_sources = {key: original[key] for key in ("title", "lyrics", "style_prompt", "notes", "cover_prompt",
                                                       "score_refs", "reference_audio_refs")}
        encoded = json.dumps(old_sources, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(music_source_sha256(original), hashlib.sha256(encoded).hexdigest())
        self.assertEqual(music_source_sha256({**original, "controlled_lyrics": "", "exclude_prompt": ""}),
                         music_source_sha256(original))

        result = self.client.get(self.path).json()
        self.assertEqual(result["controlled_lyrics"], "")
        self.assertEqual(result["exclude_prompt"], "")
        self.assertEqual(result["mv_summary"], {"plan_count": 0, "active_plan_id": None, "has_timed_lyrics": False})
        self.assertNotIn("mv", result)
        self.assertEqual(self.client.get(self.path + "/mv-plans").json()["plans"], [])
        timed = self.client.get(self.path + "/timed-lyrics").json()
        self.assertEqual((timed["target_kind"], timed["lines"], timed["gaps"]), ("none", [], []))
        self.assertEqual(self.client.get(self.path + "/timed-lyrics?format=srt").text, "")
        for path in ("assets", "parts", "source-status"):
            self.assertEqual(self.client.get(f"{self.path}/mv-plans/mvplan_missing/{path}").status_code, 404)
        self.assertEqual(self.projects.read_music_record(self.project_id), raw)

    def test_fields_archive_restore_and_validate(self):
        original = self.store.get(self.project_id)["source_sha256"]
        first = self.put(controlled_lyrics="[Chorus] 唱", exclude_prompt="whispers", cover_prompt="远景",
                         archive_fields=["controlled_lyrics", "exclude_prompt", "cover_prompt"])
        self.assertNotEqual(first["source_sha256"], original)
        self.assertEqual(first["source_versions"][-1]["controlled_lyrics"], "[Chorus] 唱")
        self.assertEqual(first["source_versions"][-1]["exclude_prompt"], "whispers")
        self.assertEqual(music_source_sha256(first["source_versions"][-1]), first["source_sha256"])
        self.put(controlled_lyrics="近唱", exclude_prompt="", cover_prompt="近景")
        for field, text in (("controlled_lyrics", "[Chorus] 唱"), ("exclude_prompt", "whispers"), ("cover_prompt", "远景")):
            version = first["field_versions"][field][0]["id"]
            restored = self.store.restore(self.project_id, field, version, self.revision())
            self.assertEqual(restored[field], text)
        self.assertEqual(set(restored["field_versions"]), {"title", "lyrics", "style_prompt", "notes",
                                                            "controlled_lyrics", "exclude_prompt", "cover_prompt"})
        for params in ({"controlled_lyrics": "a\x00b"}, {"exclude_prompt": "字" * (1024 * 1024)}):
            with self.assertRaises(HTTPException) as error:
                self.put(**params)
            self.assertEqual(error.exception.status_code, 413)

    def test_srt_parse_and_invalid_inputs(self):
        content = "\ufeff1\r\n00:00:01,500 --> 00:00:03.000\r\n 山 \r\n水\r\n\r\n2\r\n00:04.500 --> 00:05,000\r\n云"
        lines = parse_srt(content)
        self.assertEqual(lines, parse_srt(content))
        self.assertEqual(lines[0]["text"], "山 \n水")
        self.assertEqual((lines[1]["start"], lines[1]["end"]), (4.5, 5.0))
        self.assertEqual(parse_srt(format_srt(lines)), lines)
        for invalid in ("", "词", "00:02,000 --> 00:02,000\n字", "00:02,000 --> 00:03,000\n字\n\n00:01,000 --> 00:04,000\n词",
                        "\n\n".join(["00:00,000 --> 00:01,000\n字"] * 5001)):
            with self.subTest(sample=invalid[:50]), self.assertRaises(HTTPException) as error:
                parse_srt(invalid)
            self.assertEqual(error.exception.status_code, 400)

    def test_timed_lyrics_targets_formats_and_measurable_gaps(self):
        audio, reference = self.create_track()
        self.put(selected_audio_variant_id=audio, lyrics="无时间的原词")
        for key, ident in (("audio_variant_id", audio), ("reference_audio_id", reference)):
            self.command("import_timed_lyrics", {key: ident, "format": "lines", "duration_sec": 10,
                         "lines": [{"id": "tl_keep", "start": 1.5, "end": 3, "text": "归"},
                                   {"start": 4.5, "end": 7, "text": "山"}]})
            response = self.client.get(self.path + "/timed-lyrics", params={key: ident}).json()
            self.assertEqual(response["target_kind"], key.removesuffix("_id"))
            self.assertEqual(response["lines"][0]["id"], "tl_keep")
            self.assertEqual([(gap["duration_sec"], gap["label"]) for gap in response["gaps"]],
                             [(1.5, "前奏/开头留白"), (1.5, "间奏/气口留白"), (3.0, "尾奏/结尾留白")])
            rendered = self.client.get(self.path + "/timed-lyrics", params={key: ident, "format": "srt"})
            self.assertIn("text/plain; charset=utf-8", rendered.headers["content-type"])
            self.assertEqual(len(parse_srt(rendered.text)), 2)
        self.assertEqual(self.client.get(self.path + "/timed-lyrics").json()["target_id"], audio)
        self.command("import_timed_lyrics", {"format": "lines",
                     "lines": [{"start": 1, "end": 2, "text": "独立时间轴"}]})
        raw = self.projects.read_music_record(self.project_id)["music"]
        self.assertEqual(len(raw["audio_variants"][0]["timed_lyrics"]), 2)
        self.assertEqual(raw["mv"]["standalone_timed_lyrics"]["lines"][0]["text"], "独立时间轴")
        self.command("import_timed_lyrics", {"audio_variant_id": audio, "format": "lines",
                     "lines": [{"start": 2, "text": "只有开始时间"}]})
        self.assertEqual(self.client.get(self.path + "/timed-lyrics?format=srt").text, "")
        self.assertEqual([g["label"] for g in self.client.get(self.path + "/timed-lyrics").json()["gaps"]],
                         ["前奏/开头留白"])

    def test_command_receipts_cas_guard_batch_refs_and_rollback(self):
        endpoint = self.path + "/mv-commands"
        revision = self.revision()
        body = {"request_id": "make_plan", "expected_revision": revision, "action": "batch",
                "args": {"operations": [
                    {"action": "create_mv_plan", "args": {"client_ref": "plan"}},
                    {"action": "save_mv_asset", "args": {"plan_id": "$ref:plan", "client_ref": "scene",
                                                         "name": "桥", "category": "scene", "body_markdown": "静景"}},
                    {"action": "set_mv_parts", "args": {"plan_id": "$ref:plan", "parts": [
                        {"part_code": "P01", "part_title": "桥", "start_sec": 0, "end_sec": 4, "beat_refs": [
                            {"start_sec": 0, "end_sec": 4, "kind": "empty_scenery", "asset_ids": ["$ref:scene"]}]}]}},
                ]}}
        rejected = self.client.post(endpoint, json=body, headers={"origin": "https://other.invalid"})
        self.assertEqual(rejected.status_code, 403)
        first = self.client.post(endpoint, json=body)
        self.assertEqual(first.status_code, 200, first.text)
        result = first.json()
        self.assertEqual(self.revision(), revision + 1)
        self.assertEqual(result["created_ids"]["plan"], result["plan_id"])
        part = self.client.get(self.parts_path(result["plan_id"])).json()["parts"][0]
        self.assertEqual(part["beat_refs"][0]["asset_ids"], [result["created_ids"]["scene"]])
        self.assertEqual(self.client.post(endpoint, json=dict(reversed(list(body.items())))).json(), result)
        receipt = self.client.get(endpoint + "/make_plan").json()
        self.assertEqual(receipt["response"], result)
        self.assertRegex(receipt["fingerprint"], r"^[0-9a-f]{64}$")
        wrong_body = self.client.post(endpoint, json={**body, "args": {"operations": []}})
        self.assertEqual(wrong_body.status_code, 409)
        stale = self.client.post(endpoint, json={**body, "request_id": "stale"})
        self.assertEqual(stale.json()["detail"]["code"], "REVISION_CONFLICT")
        self.assertEqual(stale.json()["detail"]["revision"], revision + 1)
        self.assertEqual(self.client.get(endpoint + "/stale").status_code, 404)

        snapshot = self.projects.read_music_record(self.project_id)
        rollback = self.client.post(endpoint, json={**body, "request_id": "rollback", "expected_revision": self.revision(),
                                    "args": {"operations": [body["args"]["operations"][0],
                                                            {"action": "batch", "args": {"operations": []}}]}})
        self.assertEqual(rollback.status_code, 400)
        self.assertEqual(self.projects.read_music_record(self.project_id), snapshot)

    def test_concurrent_revision_and_receipt_limit(self):
        commands = [{"request_id": request_id, "expected_revision": self.revision(),
                     "action": "create_mv_plan", "args": {}} for request_id in ("first", "second")]
        endpoint = self.path + "/mv-commands"
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda command: self.client.post(endpoint, json=command), commands))
        self.assertEqual(sorted(response.status_code for response in results), [200, 409])
        winner = next(response.json() for response in results if response.status_code == 200)
        with patch("studio_music_mv.RECEIPT_LIMIT", 2):
            self.command("create_mv_plan")
            recent = self.command("create_mv_plan")
        self.assertEqual(self.client.get(f"{endpoint}/{winner['request_id']}").status_code, 404)
        self.assertEqual(self.client.get(f"{endpoint}/{recent['request_id']}").json()["response"], recent)

    def test_parts_assets_review_and_gaps(self):
        plan = self.plan(set_active=False, audio_binding={"duration_sec": 12})
        self.command("update_mv_plan", {"plan_id": plan, "title": "新方案", "set_active": True})
        asset = self.command("save_mv_asset", {"plan_id": plan, "client_ref": "bridge", "category": "scene",
                                              "name": "桥", "body_markdown": "石桥"})["created_ids"]["bridge"]
        specs = [{"part_code": "P02", "part_title": "还乡", "start_sec": 5, "end_sec": 8},
                 {"part_code": "P01", "part_title": "远景", "start_sec": 0.25, "end_sec": 4.75,
                  "duration_sec": 99, "source_text": "桥"}]
        for invalid in ([{**specs[0], "part_code": "Q02"}],
                        [specs[0], {**specs[1], "part_code": "P02"}],
                        [specs[0], {**specs[1], "end_sec": 6}]):
            response = self.client.post(self.path + "/mv-commands", json={
                "request_id": "invalid", "expected_revision": self.revision(), "action": "set_mv_parts",
                "args": {"plan_id": plan, "parts": invalid}})
            self.assertEqual(response.status_code, 400, response.text)
        parts = self.command("set_mv_parts", {"plan_id": plan, "parts": specs})["result"]["part_ids"]
        self.assertEqual(self.client.get(self.parts_path(plan)).json()["parts"][0]["part_code"], "P01")
        self.command("set_part_video_prompt", {"plan_id": plan, "part_id": parts[0], "video_prompt": "推近",
                                              "prompt_note": "夜景", "asset_refs": [
                                                  {"media_type": "image", "slot": 2, "asset_id": asset}]})
        self.command("set_mv_parts", {"plan_id": plan, "parts": [
            {**specs[0], "id": parts[1]}, {**specs[1], "id": parts[0], "source_text": "山间桥"}]})
        self.command("save_mv_asset", {"plan_id": plan, "asset_id": asset, "name": "石桥", "body_markdown": "薄雾"})
        self.command("archive_mv_asset", {"plan_id": plan, "asset_id": asset})
        body = self.client.get(self.parts_path(plan)).json()
        part = body["parts"][0]
        self.assertEqual((part["id"], part["duration_sec"], part["video_prompt"], part["prompt_note"]),
                         (parts[0], 4.5, "推近", "夜景"))
        self.assertTrue(part["video_prompt_needs_review"])
        self.assertEqual(part["asset_refs"][0], {"slot": 2, "media_type": "image", "role": "",
                                                "asset_id": asset, "name": "石桥", "category": "scene",
                                                "status": "archived"})
        self.assertEqual([gap["duration_sec"] for gap in body["coverage_gaps"]], [0.25, 0.25, 4.0])
        assets_path = f"{self.path}/mv-plans/{plan}/assets"
        self.assertEqual(self.client.get(assets_path).json()["assets"], [])
        assets = self.client.get(assets_path, params={"include_archived": True}).json()
        self.assertEqual(assets["categories_order"], ["character", "prop", "scene", "costume", "state", "reference",
                                                      "video", "voice"])
        self.assertEqual(assets["assets"][0]["used_in_parts"][0]["part_id"], parts[0])
        archived = self.client.post(self.path + "/mv-commands", json={
            "request_id": "archived_ref", "expected_revision": self.revision(),
            "action": "set_part_video_prompt", "args": {
                "plan_id": plan, "part_id": parts[0], "video_prompt": "拒绝归档引用",
                "asset_refs": [{"media_type": "image", "slot": 1, "asset_id": asset}],
            },
        })
        self.assertEqual(archived.status_code, 400, archived.text)
        self.command("set_part_video_prompt", {"plan_id": plan, "part_id": parts[0], "video_prompt": "仰拍"})
        part = self.client.get(self.parts_path(plan)).json()["parts"][0]
        self.assertEqual((part["prompt_note"], len(part["asset_refs"])), ("夜景", 1))
        self.assertFalse(part["video_prompt_needs_review"])
        self.command("set_part_video_prompt", {"plan_id": plan, "part_id": parts[0], "video_prompt": "仰拍",
                                              "prompt_note": "", "asset_refs": []})
        part = self.client.get(self.parts_path(plan)).json()["parts"][0]
        self.assertEqual((part["prompt_note"], part["asset_refs"]), ("", []))
        overview = self.client.get(self.path + "/mv-plans").json()
        self.assertEqual((overview["active_plan_id"], overview["plans"][0]["prompted_part_count"]), (plan, 1))
        self.assertEqual(self.client.get(self.path).json()["mv_summary"]["plan_count"], 1)

    def test_retime_on_lyrics_import_rebind_and_legacy_put(self):
        audio, reference = self.create_track()
        self.put(selected_audio_variant_id=audio)
        plan = self.plan(audio_binding={"mode": "audio_without_srt", "audio_variant_id": audio})
        srt = "00:00,000 --> 00:01,000\n桥\n\n00:02,000 --> 00:03,000\n归"
        self.command("import_timed_lyrics", {"audio_variant_id": audio, "format": "srt", "srt_text": srt})
        timing = self.client.get(self.path + "/timed-lyrics").json()["lines"]
        specs = [{"part_code": "P01", "part_title": "桥", "start_sec": 0, "end_sec": 2,
                  "lyric_line_ids": [timing[0]["id"]]},
                 {"part_code": "P02", "part_title": "归", "start_sec": 2, "end_sec": 4,
                  "lyric_line_ids": [timing[1]["id"]]}]
        first, second = self.command("set_mv_parts", {"plan_id": plan, "parts": specs})["result"]["part_ids"]
        self.command("set_part_video_prompt", {"plan_id": plan, "part_id": first, "video_prompt": "桥的远景", "prompt_note": "保留"})
        self.command("import_timed_lyrics", {"audio_variant_id": audio, "format": "srt",
                     "srt_text": srt.replace("00:00,000", "00:00,300")})
        status_path = f"{self.path}/mv-plans/{plan}/source-status"
        status = self.client.get(status_path).json()
        self.assertFalse(status["parts"][first]["needs_retime"])
        self.assertEqual(status["audio_binding"]["mode"], "bound_audio")
        self.assertFalse(status["timed_lyrics_changed"])
        self.put(timed_lyrics={audio: [{"start": 0.301, "end": 1, "text": "桥"},
                                       {"start": 2, "end": 3, "text": "新词"}]})
        status = self.client.get(status_path).json()
        self.assertTrue(status["parts"][first]["needs_retime"])
        self.assertTrue(status["parts"][second]["needs_retime"])
        other = self.put(audio_refs=[{"asset_id": "another_mix"}])["audio_variants"][-1]["id"]
        self.put(selected_audio_variant_id=other)
        self.assertTrue(self.client.get(status_path).json()["audio_drift"])
        self.command("rebind_mv_audio", {"plan_id": plan, "mode": "audio_without_srt",
                                        "reference_audio_id": reference, "clear_retime": True})
        status = self.client.get(status_path).json()
        self.assertFalse(status["parts"][first]["needs_retime"])
        self.command("import_timed_lyrics", {"reference_audio_id": reference, "format": "lines",
                     "lines": [{"id": timing[0]["id"], "start": 1.5, "end": 3, "text": "桥"}]})
        status = self.client.get(status_path).json()
        self.assertTrue(status["parts"][first]["needs_retime"])
        self.assertTrue(status["parts"][second]["needs_retime"])
        self.assertEqual(status["audio_binding"]["mode"], "bound_audio")
        saved = self.client.get(self.parts_path(plan)).json()["parts"][0]
        self.assertEqual((saved["id"], saved["video_prompt"], saved["prompt_note"]), (first, "桥的远景", "保留"))

    def test_timed_lyrics_history_projects_legacy_and_restores_with_drift(self):
        audio, reference = self.create_track()
        record = self.projects.read_music_record(self.project_id)
        record["music"]["audio_variants"][0]["timed_lyrics"] = [{"start": 1, "end": 2, "text": "归"}]
        self.projects.write_music_record(record)
        path = self.path + "/timed-lyrics"
        target = {"audio_variant_id": audio}
        legacy = self.client.get(path, params=target).json()
        self.assertEqual(legacy.get("current_version_number"), 1)
        v1 = legacy["current_version_id"]
        self.assertEqual(v1, legacy["sha256"])
        self.assertEqual(legacy["versions"][0]["preview"], "归")
        self.assertEqual(self.projects.read_music_record(self.project_id), record)

        shifted = {**target, "format": "lines", "lines": [{"start": 2, "end": 3, "text": "归"}]}
        self.command("import_timed_lyrics", shifted)
        self.command("import_timed_lyrics", shifted)
        latest = self.client.get(path, params=target).json()
        self.assertEqual([v["number"] for v in latest["versions"]], [1, 2])
        self.assertEqual(latest["lines"][0]["id"], legacy["lines"][0]["id"])
        self.assertNotIn("lines", latest["versions"][0])
        plan = self.plan(audio_binding=target)
        part = self.command("set_mv_parts", {"plan_id": plan, "parts": [
            {"part_code": "P01", "part_title": "归", "start_sec": 0, "end_sec": 4,
             "lyric_line_ids": [latest["lines"][0]["id"]]},
        ]})["result"]["part_ids"][0]
        self.command("set_part_video_prompt", {"plan_id": plan, "part_id": part, "video_prompt": "桥"})
        self.command("restore_mv_version", {"target_type": "timed_lyrics", "version_id": v1, **target})
        restored = self.client.get(path, params=target).json()
        self.assertEqual(restored["lines"], legacy["lines"])
        self.assertEqual([v["current"] for v in restored["versions"]], [True, False])
        restored_part = self.client.get(self.parts_path(plan)).json()["parts"][0]
        self.assertTrue(restored_part["needs_retime"])
        self.assertEqual(restored_part["video_prompt"], "桥")
        ref = {"reference_audio_id": reference}
        for start in (0, 1):
            self.command("import_timed_lyrics", {**ref, "format": "lines", "duration_sec": 8,
                         "lines": [{"start": start, "text": "参考"}]})
        versions = self.client.get(path, params=ref).json()["versions"]
        self.command("restore_mv_version", {"target_type": "timed_lyrics", "version_id": versions[0]["id"], **ref})
        self.assertEqual(self.client.get(path, params=ref).json()["lines"][0]["start"], 0)
        self.put(timed_lyrics={audio: []})
        cleared = self.client.get(path, params=target).json()
        self.assertIsNone(cleared["current_version_id"])
        self.assertEqual([v["number"] for v in cleared["versions"]], [1, 2])

    def test_mv_versions_restore_in_batch_preserves_identity_and_wiring(self):
        plan = self.plan()
        assets_path = f"{self.path}/mv-plans/{plan}/assets?include_archived=true"
        first, second = [self.command("save_mv_asset", {
            "plan_id": plan, "name": name, "category": "scene", "body_markdown": body,
        })["result"]["asset_id"] for name, body in (("桥", "石桥\n 远景"), ("山", "树林"))]
        spec = {"part_code": "P01", "part_title": "归", "start_sec": 0, "end_sec": 4, "source_text": "旧段"}
        part = self.command("set_mv_parts", {"plan_id": plan, "parts": [spec]})["result"]["part_ids"][0]
        prompt_args = {"plan_id": plan, "part_id": part}
        self.command("set_part_video_prompt", {**prompt_args, "video_prompt": "远景", "prompt_note": "旧注",
                     "asset_refs": [{"media_type": "image", "slot": 1, "asset_id": first}]})

        legacy = self.projects.read_music_record(self.project_id)
        stored_plan = legacy["music"]["mv"]["plans"][plan]
        stored_plan.pop("parts_versions", None)
        stored_plan["parts"][0].pop("video_prompt_versions", None)
        stored_plan["assets"][0].pop("versions", None)
        self.projects.write_music_record(legacy)
        parts = self.client.get(self.parts_path(plan)).json()
        asset = self.client.get(assets_path).json()["assets"][0]
        self.assertEqual(parts.get("current_parts_version_number"), 1)
        self.assertEqual(parts["parts"][0]["current_video_prompt_version_number"], 1)
        self.assertEqual(asset["current_version_number"], 1)
        self.assertEqual(asset["versions"][0]["preview"], "石桥 远景")
        self.assertNotIn("body_markdown", asset["versions"][0])
        self.assertNotIn("snapshot", parts["parts_versions"][0])
        self.assertEqual(self.projects.read_music_record(self.project_id), legacy)

        self.command("set_mv_parts", {"plan_id": plan, "parts": [{**spec, "id": part, "source_text": "新段"}]})
        self.command("set_part_video_prompt", {**prompt_args, "video_prompt": "远景", "prompt_note": "新注",
                     "asset_refs": [{"media_type": "image", "slot": 2, "asset_id": second}]})
        self.command("set_part_video_prompt", {**prompt_args, "video_prompt": "远景"})
        self.command("save_mv_asset", {"plan_id": plan, "asset_id": first, "name": "新桥", "category": "prop",
                                       "body_markdown": "木桥"})
        self.command("archive_mv_asset", {"plan_id": plan, "asset_id": first})
        restores = [
            {"target_type": "parts", "version_id": parts["current_parts_version_id"]},
            {"target_type": "asset", "asset_id": first, "version_id": asset["current_version_id"]},
        ]
        request = {"request_id": "restore_batch", "expected_revision": self.revision(), "action": "batch", "args": {
            "operations": [{"action": "restore_mv_version", "args": {"plan_id": plan, **args}} for args in restores],
        }}
        endpoint = self.path + "/mv-commands"
        result = self.client.post(endpoint, json=request)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), self.client.post(endpoint, json=request).json())
        self.assertEqual(self.revision(), request["expected_revision"] + 1)
        self.assertEqual(self.client.post(endpoint, json={**request, "request_id": "stale"}).status_code, 409)
        self.assertEqual(self.client.post(endpoint, json={**request, "expected_revision": self.revision()}).status_code, 409)
        invalid = {"action": "restore_mv_version", "args": {"plan_id": plan, "target_type": "parts", "version_id": "absent"}}
        before = self.projects.read_music_record(self.project_id)
        self.assertEqual(self.client.post(endpoint, json={**request, "request_id": "invalid", "expected_revision": self.revision(),
                         "args": {"operations": [*request["args"]["operations"], invalid]}}).status_code, 404)
        self.assertEqual(self.projects.read_music_record(self.project_id), before)

        restored = self.client.get(self.parts_path(plan)).json()
        self.assertEqual([v["current"] for v in restored["parts_versions"]], [True, False])
        saved_part = restored["parts"][0]
        self.assertEqual((saved_part["id"], saved_part["source_text"], saved_part["prompt_note"]), (part, "旧段", "新注"))
        self.assertTrue(saved_part["video_prompt_needs_review"])
        self.assertEqual([v["number"] for v in saved_part["video_prompt_versions"]], [1, 2])
        saved_asset = self.client.get(assets_path).json()["assets"][0]
        self.assertEqual((saved_asset["id"], saved_asset["body_markdown"], saved_asset["category"], saved_asset["archived"]),
                         (first, "石桥\n 远景", "prop", True))
        self.assertEqual([v["current"] for v in saved_asset["versions"]], [True, False])

        prompt_restore = {**prompt_args, "target_type": "video_prompt", "version_id": saved_part["video_prompt_versions"][0]["id"]}
        self.command("restore_mv_version", prompt_restore)
        saved_part = self.client.get(self.parts_path(plan)).json()["parts"][0]
        self.assertEqual((saved_part["prompt_note"], saved_part["asset_refs"][0]["asset_id"]), ("旧注", second))
        self.assertFalse(saved_part["video_prompt_needs_review"])
        self.command("restore_mv_version", {**prompt_restore, "restore_asset_refs": True})
        saved_part = self.client.get(self.parts_path(plan)).json()["parts"][0]
        self.assertEqual(saved_part["asset_refs"][0]["asset_id"], first)
        self.assertEqual([v["current"] for v in saved_part["video_prompt_versions"]], [True, False])

        record = self.projects.read_music_record(self.project_id)
        record["music"]["mv"]["plans"][plan]["assets"].pop(0)
        self.projects.write_music_record(record)
        self.command("restore_mv_version", {**prompt_restore, "restore_asset_refs": True})
        self.assertEqual(self.client.get(self.parts_path(plan)).json()["parts"][0]["asset_refs"], [])

    def test_mv_history_cap_keeps_monotonic_numbers_after_restore(self):
        plan = self.plan()
        asset_id = self.command("save_mv_asset", {"plan_id": plan, "name": "桥", "body_markdown": "1"})["result"]["asset_id"]
        asset = {"plan_id": plan, "asset_id": asset_id}
        self.command("batch", {"operations": [
            {"action": "save_mv_asset", "args": {**asset, "name": "桥", "body_markdown": str(i)}}
            for i in range(2, 103)
        ]})
        path = f"{self.path}/mv-plans/{plan}/assets"
        versions = self.client.get(path).json()["assets"][0].get("versions", [])
        self.assertEqual([v["number"] for v in versions], list(range(3, 103)))
        self.command("restore_mv_version", {**asset, "target_type": "asset", "version_id": versions[0]["id"]})
        self.command("save_mv_asset", {**asset, "name": "桥", "body_markdown": "103"})
        versions = self.client.get(path).json()["assets"][0]["versions"]
        self.assertEqual([v["number"] for v in versions], list(range(4, 104)))

    def test_snapshot_scope_revision_detached_refs_and_lyrics(self):
        self.put(title="回乡", lyrics="原歌词")
        audio, _ = self.create_track()
        plan = self.plan(audio_binding={"mode": "audio_without_srt", "audio_variant_id": audio})
        request = {"music_project_id": self.project_id, "source_revision": self.revision(),
                   "expected_canvas_revision": 1, "scope": {"type": "plan"}}
        with self.assertRaises(HTTPException) as error:
            self.store.build_mv_import_snapshot(self.project_id, request)
        self.assertEqual(error.exception.detail["code"], "EMPTY_MV_PART")
        part = self.command("set_mv_parts", {"plan_id": plan, "parts": [
            {"part_code": "P001", "part_title": "还乡", "start_sec": 0, "end_sec": 5, "source_text": "原歌词"}
        ]})["result"]["part_ids"][0]
        request["source_revision"] = self.revision()
        untimed = self.store.build_mv_import_snapshot(self.project_id, request)
        self.assertIn("原歌词", untimed["full_lyrics_text"])
        self.assertNotIn("-->", untimed["full_lyrics_text"])
        self.command("import_timed_lyrics", {"audio_variant_id": audio, "format": "srt",
                     "srt_text": "00:00,000 --> 00:02,000\n原歌词"})
        self.command("set_mv_visual_anchor", {"plan_id": plan, "shared_motif": "石桥",
                     "rename_replacements": [{"from_term": "桥", "to_term": "石桥"}]})
        assets = []
        for name in ("桥", "河", "山"):
            assets.append(self.command("save_mv_asset", {"plan_id": plan, "name": name, "category": "scene",
                                                         "body_markdown": name})["result"]["asset_id"])
        self.command("set_part_video_prompt", {"plan_id": plan, "part_id": part, "video_prompt": "@图片1",
                                              "asset_refs": [{"media_type": "image", "slot": 1, "asset_id": assets[0]},
                                                             {"media_type": "image", "slot": 2, "asset_id": assets[1]}]})
        self.command("archive_mv_asset", {"plan_id": plan, "asset_id": assets[1]})
        with self.assertRaises(HTTPException) as error:
            self.store.build_mv_import_snapshot(self.project_id, request)
        self.assertEqual(error.exception.detail["code"], "SOURCE_REVISION_CONFLICT")
        request["source_revision"] = self.revision()
        full = self.store.build_mv_import_snapshot(self.project_id, request)
        self.assertEqual([asset["id"] for asset in full["assets"]], [assets[0], assets[2]])
        self.assertEqual(full["song_title"], "回乡")
        self.assertEqual(full["audio_media"]["asset_id"], "track")
        self.assertNotIn("/private/work", json.dumps(full))
        self.assertEqual(parse_srt(full["full_lyrics_text"])[0]["text"], "原歌词")
        self.assertIn("| 桥 | 石桥 |", full["visual_anchor_text"])
        request["scope"] = {"type": "parts", "ids": [part]}
        subset = self.store.build_mv_import_snapshot(self.project_id, request)
        self.assertEqual([asset["id"] for asset in subset["assets"]], [assets[0]])
        self.assertEqual(subset["parts"][0]["video_prompt"], "@图片1")
        self.assertEqual(subset["parts"][0]["asset_refs"][1]["slot"], 2)
        subset["parts"][0]["asset_refs"].clear()
        fresh = self.store.build_mv_import_snapshot(self.project_id, request)
        self.assertEqual(len(fresh["parts"][0]["asset_refs"]), 2)
