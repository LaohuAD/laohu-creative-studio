import base64
import importlib
import importlib.util
import hashlib
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from project_storage import ProjectStorage
from studio_projects import StudioProjectStore, create_studio_projects_router


class FakeCanvasAdapter:
    def list(self):
        return []

    def get(self, project_id):
        return None

    def create(self, name):
        raise AssertionError("文章服务不得创建画布")

    def rename(self, project_id, name, expected_revision=None):
        raise AssertionError("文章服务不得改写画布")

    def delete(self, project_id, expected_revision=None):
        raise AssertionError("文章服务不得删除画布")


REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_TMP_ROOT = Path(os.environ.get("LAOHU_ARTICLE_TEST_TMP_ROOT", str(REPO_ROOT / "cache" / "studio-tests" / "tmp")))
REAL_CATALOG = REPO_ROOT / "static" / "article-templates" / "catalog.json"


def catalog_fixture(path: Path):
    ids = (
        "moyu-green", "red-white", "graphite-minimal",
        "zen-whitespace", "moyu-ticket", "olive-journal",
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "source_fingerprints": {
            "theme_index": "fixture-index",
            "common_components": "fixture-common",
            "themes": {theme_id: f"fixture-{theme_id}" for theme_id in ids},
        },
        "templates": [{
            "id": theme_id,
            "name": theme_id,
            "name_en": theme_id,
            "color": "#059669",
            "description": "fixture description",
            "description_en": "fixture description",
            "preview_url": f"/static/article-templates/{theme_id}.html",
        } for theme_id in ids],
    }), encoding="utf-8")
    return path


def fake_media_reference(asset_id: str, result_id: str):
    ref_id = asset_id or result_id
    refs = {
        "mat_cover": ("image", "image/png", "cover.png"),
        "res_cover": ("image", "image/png", "cover-result.png"),
        "mat_video": ("video", "video/mp4", "clip.mp4"),
        "res_audio": ("audio", "audio/wav", "voice.wav"),
        "mat_text": ("text", "text/plain", "notes.txt"),
        "res_text": ("text", "text/markdown", "draft.md"),
    }
    if ref_id not in refs:
        return None
    prefix = "materials" if asset_id else "results"
    kind, mime, name = refs[ref_id]
    return {
        "id": ref_id,
        "kind": kind,
        "url": f"/api/{prefix}/{ref_id}",
        "name": name,
        "mime": mime,
    }


def find_shared_media_by_hash(storage: ProjectStorage, digest: str, kind: str):
    """模拟生产共享索引查询，同时核对索引文件确实存在且哈希一致。"""
    collections = []
    if kind == "image":
        collections.append((storage.list_materials(kind=kind), "asset"))
    collections.append((storage.list_results(kind=kind), "result"))
    for records, ref_kind in collections:
        for item in records:
            if item.get("sha256") != digest:
                continue
            item_id = str(item.get("id") or "")
            path = storage.material_path(item_id) if ref_kind == "asset" else storage.result_path(item_id)
            if path is None or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                continue
            return {
                "asset_id": item_id if ref_kind == "asset" else "",
                "result_id": item_id if ref_kind == "result" else "",
                "sha256": digest,
                "kind": item.get("kind") or "",
                "url": item.get("url") or "",
                "name": item.get("display_name") or item.get("original_name") or "",
                "mime": item.get("mime") or "",
                "path": str(path),
            }
    return None


def client_for(root: Path, *, catalog_path: Path | None = None, include_connection: bool = False,
               resolve_media_reference=fake_media_reference, submit_generation=None, get_generation=None,
               project_storage: ProjectStorage | None = None):
    module = importlib.import_module("studio_articles")
    project_store = StudioProjectStore(root, FakeCanvasAdapter())
    project_storage = project_storage or ProjectStorage(root)
    project_storage.ensure_layout()

    def resolve_media(asset_id: str, result_id: str):
        resolved = resolve_media_reference(asset_id, result_id) if resolve_media_reference else None
        if resolved is not None:
            return resolved
        if asset_id:
            record = project_storage.get_material(asset_id)
            path = project_storage.material_path(asset_id) if record else None
            if not record or path is None or not path.is_file() or path.stat().st_size <= 0:
                return None
            return {
                "url": project_storage.material_url(asset_id),
                "name": record.get("display_name") or record.get("original_name") or "",
                "mime": record.get("mime") or "",
                "kind": record.get("kind") or "",
            }
        if not result_id:
            return None
        record = project_storage.get_result(result_id)
        path = project_storage.result_path(result_id) if record else None
        if not record or path is None or not path.is_file() or path.stat().st_size <= 0:
            return None
        return {
            "url": project_storage.result_url(result_id),
            "name": record.get("display_name") or record.get("original_name") or "",
            "mime": record.get("mime") or "",
            "kind": record.get("kind") or "",
        }

    app = FastAPI()
    app.include_router(create_studio_projects_router(root, FakeCanvasAdapter(), store=project_store))
    if include_connection:
        from studio_connection import create_connection_router
        app.include_router(create_connection_router(project_store.get))
    app.include_router(module.create_studio_articles_router(
        root,
        project_store,
        catalog_path=catalog_path or catalog_fixture(root / "static" / "article-templates" / "catalog.json"),
        resolve_media_reference=resolve_media,
        register_managed_result=project_storage.register_managed_result,
        find_shared_media_by_hash=lambda digest, kind: find_shared_media_by_hash(project_storage, digest, kind),
        submit_generation=submit_generation,
        get_generation=get_generation,
    ))
    return TestClient(app)


GOOD_HTML = (
    '<section><p><span leaf="">一段保留原文的正文。</span></p>'
    '<img alt="示意图" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/6j8AAAAASUVORK5CYII=" '
    'style="max-width:100%;height:auto;display:block;margin:0 auto"></section>'
)
SECOND_GOOD_HTML = '<section><h2><span leaf="">另一个真实主题结构</span></h2><p><span leaf="">同一来源的第二种排版。</span></p></section>'


class StudioArticleTests(unittest.TestCase):
    def test_spoken_manuscript_and_wechat_share_version_selection_and_keep_rich_layout(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary, client_for(Path(temporary)) as client:
            project = client.post("/api/studio/projects", json={"module":"article","name":"文章创作"}).json()["project"]
            path = f"/api/studio/articles/{project['id']}"
            first = client.get(path).json()["article"]
            self.assertEqual(first["spoken_text"], "")
            published = client.put(path, json={"expected_revision":first["revision"], "title":"发布标题",
                                                "source_markdown":"发布原文","variants":{"moyu-green":{"body_html":GOOD_HTML}}}).json()["article"]
            raw = "从【能源】 / 开始。↘\n\n看 [GPU] \\ 设备。↑\nhttps://example.test/a/b 1/2 C:\\work\\demo"
            response = client.put(path, json={"expected_revision":published["revision"],"spoken_title":"口播标题","spoken_text":raw})
            self.assertEqual(response.status_code, 200, response.text)
            saved = client.get(path).json()["article"]
            self.assertEqual(saved["spoken_title"], "口播标题")
            self.assertEqual(saved["spoken_text"], raw)
            self.assertEqual(saved["spoken_voice_text"], "从能源开始。\n\n看 GPU设备。\nhttps://example.test/a/b 1/2 C:\\work\\demo")
            self.assertEqual(published["spoken_text"], "一段保留原文的正文。")
            updated_html = saved["variants"]["moyu-green"]["body_html"]
            self.assertIn("从能源开始。", updated_html)
            self.assertIn(GOOD_HTML[GOOD_HTML.index("<img"):], updated_html)
            self.assertNotEqual(saved["body_version_id"], published["body_version_id"])
            for field in ("source_markdown","title","source_sha256","selected_title_variant_id"):
                self.assertEqual(saved[field], published[field], field)
            self.assertEqual(client.put(path, json={"expected_revision":published["revision"], "spoken_text":"旧改写"}).status_code,409)
            updated = client.put(path, json={"expected_revision":saved["revision"],"title":"新标题"}).json()["article"]
            self.assertEqual(updated["spoken_text"],raw)
            self.assertEqual(updated["spoken_title"],"口播标题")
            self.assertEqual(updated["title"],"新标题")
            for version, expected in ((published,"一段保留原文的正文。"), (saved,raw)):
                url = path+"/versions/body/"+version["body_version_id"]
                detail = client.get(url).json()["snapshot"]["layouts"][0]
                self.assertEqual(detail["spoken_text"], expected)
                updated = client.post(url+"/restore", json={"expected_revision":updated["revision"],"body_view":"preview"}).json()["article"]
                self.assertEqual(updated["body_version_id"], version["body_version_id"])
                self.assertEqual(updated["spoken_text"], expected)
                self.assertEqual(updated["variants"]["moyu-green"]["body_html"], detail["body_html"])
                self.assertEqual(updated["spoken_title"], "口播标题")

    def test_edit_voice_text_writes_only_marked_source_at_current_revision(self):
        from studio_articles import _NarrationLayout
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary, client_for(Path(temporary)) as client:
            project = client.post("/api/studio/projects", json={"module":"article","name":"同稿编辑"}).json()["project"]
            path = f"/api/studio/articles/{project['id']}"
            first = client.get(path).json()["article"]
            raw = "看【五层蛋糕】 / 怎么拆。↘\n\n【能源】很重要。↗"
            self.assertEqual(client.put(path, json={"expected_revision":first["revision"],"spoken_text":raw,
                               "variants":{"moyu-green":{"body_html":GOOD_HTML}}}).status_code,400)
            saved = client.put(path, json={"expected_revision":first["revision"],"spoken_text":raw,
                               "title":"公众号标题"}).json()["article"]
            html = saved["variants"]["moyu-green"]["body_html"]
            self.assertEqual(html.count("<p "), 2)
            self.assertIn('<strong><span leaf="">五层蛋糕</span></strong>', html)
            self.assertEqual(_NarrationLayout(html).text, saved["spoken_voice_text"])
            marked = client.put(path,json={"expected_revision":saved["revision"],"spoken_text":raw.replace("↘","↓")}).json()["article"]
            self.assertEqual(saved["body_version_id"], marked["body_version_id"])
            saved = marked
            edit = {"expected_revision":saved["revision"], "spoken_voice_text":"看千层蛋糕怎么拆。"}
            changed = client.put(path, json=edit).json()["article"]
            self.assertEqual(changed["spoken_text"], "看【千层蛋糕】 / 怎么拆。↓")
            self.assertEqual(changed["spoken_voice_text"], edit["spoken_voice_text"])
            self.assertEqual(_NarrationLayout(changed["variants"]["moyu-green"]["body_html"]).text, edit["spoken_voice_text"])
            for field in ("title","source_sha256","source_markdown"):
                self.assertEqual(changed[field], saved[field])
            self.assertEqual(client.put(path, json=edit).status_code, 409)
            edit["expected_revision"] = changed["revision"]
            self.assertEqual(client.put(path, json=edit).json()["article"]["revision"], changed["revision"])
            for invalid in ({"spoken_text":"重复字段"}, {"spoken_voice_text":"这是【新标注】。"},
                            {"spoken_voice_text":"新词", "spoken_edit_span":[90,91]}):
                self.assertEqual(client.put(path, json={**edit, **invalid}).status_code, 400)
            self.assertEqual(client.get(path).json()["article"]["spoken_text"], changed["spoken_text"])

    def test_independent_publication_covers_and_spoken_title_history(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary, client_for(Path(temporary)) as client:
            project = client.post("/api/studio/projects", json={"module":"article","name":"发布封面"}).json()["project"]
            path = f"/api/studio/articles/{project['id']}"
            start = client.get(path).json()["article"]
            self.assertEqual(start["cover_default_ratios"], {"wechat":["21:9"],"spoken":["3:4","4:3","16:9"]})
            choices = {"3:4":"portrait","4:3":"wide","16:9":"video"}
            saved = client.put(path,json={"expected_revision":start["revision"],"spoken_title":"口播一","title":"公众号",
                "cover_variants":[{"id":"wechat","asset_id":"mat_cover"}],"selected_cover_variant_id":"wechat",
                "spoken_cover_variants":[{"ratio":ratio,"id":key,"result_id":"res_cover"} for ratio,key in choices.items()],
                "selected_spoken_covers":choices}).json()["article"]
            self.assertEqual(saved["selected_spoken_covers"], choices)
            self.assertEqual([c["id"] for c in saved["cover_variants"]], ["wechat"])
            self.assertTrue(all(c["valid"] and c["url"] for c in saved["spoken_cover_variants"]))
            self.assertEqual(client.put(path,json={"expected_revision":saved["revision"],"selected_spoken_covers":{"3:4":"video"}}).status_code,400)
            edited = client.put(path,json={"expected_revision":saved["revision"],"selected_spoken_covers":{"3:4":None},
                                           "spoken_title":"口播二"}).json()["article"]
            self.assertEqual(edited["selected_spoken_covers"], {**choices,"3:4":None})
            self.assertEqual(edited["selected_cover_variant_id"],"wechat")
            self.assertEqual([entry["title"] for entry in edited["spoken_title_history"]],["口播一","口播二"])
            self.assertEqual(edited["title"],"公众号")

    def test_platform_titles_patch_one_channel_without_changing_other_publications(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary, client_for(Path(temporary)) as client:
            project = client.post("/api/studio/projects", json={"module":"article","name":"口播标题"}).json()["project"]
            path = f"/api/studio/articles/{project['id']}"
            revision = client.get(path).json()["article"]["revision"]
            original = client.put(path, json={"expected_revision":revision,"title":"公众号","spoken_title":"通用",
                                              "spoken_text":"原口播稿"}).json()["article"]
            self.assertEqual(original["spoken_platform_titles"], {})
            self.assertEqual(original["spoken_summary"], "")
            titles = {p:p+"标题" for p in ("douyin","bilibili","wechat_channels","xiaohongshu","youtube")}
            saved = client.put(path, json={"expected_revision":original["revision"],"spoken_platform_titles":titles}).json()["article"]
            edited = client.put(path, json={"expected_revision":saved["revision"],"spoken_summary":"第一行\n第二行","spoken_platform_titles":{"youtube":"新标题","bilibili":""}}).json()["article"]
            self.assertEqual(edited["spoken_summary"], "第一行\n第二行")
            self.assertEqual(edited["spoken_platform_titles"], {**titles,"youtube":"新标题","bilibili":""})
            self.assertEqual([e["title"] for e in edited["spoken_platform_title_history"]["youtube"]], [titles["youtube"],"新标题"])
            self.assertEqual([e["title"] for e in edited["spoken_platform_title_history"]["bilibili"]], [titles["bilibili"]])
            for key in ("title","spoken_title","spoken_title_history","spoken_text","source_sha256","body_version_id"):
                self.assertEqual(edited[key],original[key],key)
            self.assertEqual(client.put(path,json={"expected_revision":saved["revision"],"spoken_platform_titles":{"douyin":"过期"}}).status_code,409)
            for change in ({"unknown":"x"},{"youtube":"x"*241}):
                self.assertEqual(client.put(path,json={"expected_revision":edited["revision"],"spoken_platform_titles":change}).status_code,422)
            self.assertEqual(client.get(path).json()["article"],edited)
            candidates = {"youtube":["新标题"," 第二个选择 ","第二个选择","第三个选择"],
                          "bilibili":["候选甲","候选乙","候选丙"]}
            response = client.put(path, json={"expected_revision":edited["revision"],
                                              "spoken_platform_title_candidates":candidates})
            self.assertEqual(response.status_code, 200, response.text)
            with_candidates = response.json()["article"]
            for key in ("spoken_platform_titles", "spoken_summary", "title_variants", "body_version_id"):
                self.assertEqual(with_candidates[key], edited[key], key)
            history = with_candidates["spoken_platform_title_history"]
            self.assertEqual([entry["title"] for entry in history["youtube"]],
                             [titles["youtube"], "新标题", " 第二个选择 ", "第三个选择"])
            self.assertEqual([entry["title"] for entry in history["bilibili"]],
                             [titles["bilibili"], "候选甲", "候选乙", "候选丙"])
            self.assertEqual(client.get(path).json()["article"], with_candidates)

    def test_manual_html_edit_refreshes_narration_for_that_version_only(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary, client_for(Path(temporary)) as client:
            project = client.post("/api/studio/projects", json={"module":"article","name":"同稿双向编辑"}).json()["project"]
            path = f"/api/studio/articles/{project['id']}"
            a = client.get(path).json()["article"]
            html = '<section><p><span leaf>从<strong>春天</strong>开始。</span></p></section>'
            a = client.put(path,json={"expected_revision":a["revision"],"spoken_text":"从【春天】 / 开始。↗",
                                      "variants":{"moyu-green":{"body_html":html}}}).json()["article"]
            version = a["body_version_id"]
            digest = a["variants"]["moyu-green"]["html_sha256"]
            b = client.put(path,json={"expected_revision":a["revision"],"spoken_voice_text":"从冬天开始。"}).json()["article"]
            self.assertIn("<strong>冬天</strong>", b["variants"]["moyu-green"]["body_html"])
            edited = client.put(path+"/versions/body/"+version,json={
                "expected_revision":b["revision"],"theme_id":"moyu-green","expected_html_sha256":digest,
                "client_operation_id":"historical-shared-edit","body_html":html.replace("春天","夏季")})
            self.assertEqual(edited.status_code,200,edited.text)
            self.assertEqual(edited.json()["article"]["spoken_text"], "从【冬天】 / 开始。↗")
            detail = client.get(path+"/versions/body/"+version).json()["snapshot"]["layouts"][0]
            self.assertEqual(detail["spoken_text"], "从【夏季】 / 开始。↗")
            self.assertEqual(detail["spoken_voice_text"], "从夏季开始。")

    def test_sync_from_narration_cleans_legacy_layout_and_preserves_inline_formatting(self):
        from studio_articles import _NarrationLayout
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary, client_for(Path(temporary)) as client:
            project = client.post("/api/studio/projects", json={"module":"article","name":"排版同步"}).json()["project"]
            path = f"/api/studio/articles/{project['id']}"
            first = client.get(path).json()["article"]
            raw = "读【春天】。// 再读 1/2。↗"
            html = '<section><h2 style="color:#047857"><span leaf>读【春天】。</span></h2><p><span leaf>// 再读 1/2。↗</span></p></section>'
            published = client.put(path, json={"expected_revision":first["revision"], "spoken_text":raw,
                                   "variants":{"moyu-green":{"body_html":html}}}).json()["article"]
            saved = client.put(path, json={"expected_revision":published["revision"],
                               "spoken_text":raw.replace("春天","冬天")}).json()["article"]
            updated_html = saved["variants"]["moyu-green"]["body_html"]
            self.assertIn('<h2 style="color:#047857">', updated_html)
            self.assertEqual(_NarrationLayout(updated_html).text.replace("\n",""), "读冬天。再读 1/2。")
            self.assertEqual(saved["spoken_text"], raw.replace("春天","冬天"))

    def test_legacy_narration_only_upgrade_is_idempotent(self):
        from studio_articles import StudioArticleStore, _NarrationLayout
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            projects = StudioProjectStore(root, FakeCanvasAdapter())
            project = projects.create("article","旧口播稿")
            record = projects.read_article_record(project["id"])
            record["article"]["spoken_text"] = "【今天】 / 开始。↗"
            projects.write_article_record(record)
            storage = ProjectStorage(root)
            storage.ensure_layout()
            store = StudioArticleStore(root, projects, catalog_fixture(root/"catalog.json"),
                                       register_managed_result=storage.register_managed_result)
            store.migrate_standalone_spoken_projects()
            saved = store.get(project["id"])
            self.assertEqual(saved["body_version_id"], "body_v1")
            self.assertEqual(saved["spoken_text"], "【今天】 / 开始。↗")
            self.assertEqual(_NarrationLayout(saved["variants"]["moyu-green"]["body_html"]).text, "今天开始。")
            store.migrate_standalone_spoken_projects()
            self.assertEqual(store.get(project["id"])["revision"], saved["revision"])

    def test_voice_edit_keeps_only_cues_attached_to_surviving_text(self):
        from studio_articles import edit_spoken_voice_text, spoken_voice_text
        cases = [
            ("🎙【好】好", "🎙好", (1,2), "🎙好"),
            ("🎙【好】好", "🎙好", (2,3), "🎙【好】"),
            ("从【春天】 / 出发。↑", "从秋日出发。", None, "从【秋日】 / 出发。↑"),
            ("从【春天】出发。↑", "从出发。", None, "从出发。↑"),
            ("Go / now.↑", "Go today.", None, "Go / today.↑"),
            ("先看。// 再看【芯片】。↘", "先看。再看模型。", None, "先看。// 再看【模型】。↘"),
            ("网址 https://example.test/a/b 看 [CPU]。↓", "网址 https://example.test/a/b 看 GPU。", None,
             "网址 https://example.test/a/b 看 [GPU]。↓"),
            ("【甲】。↑\n【乙】。↓", "", None, ""),
        ]
        for raw, clean, span, expected in cases:
            with self.subTest(raw=raw, clean=clean, span=span):
                result = edit_spoken_voice_text(raw, clean, span)
                self.assertEqual(result, expected)
                self.assertEqual(spoken_voice_text(result), clean)

    def test_article_service_module_exists(self):
        self.assertIsNotNone(importlib.util.find_spec("studio_articles"), "公众号文章 API 尚未实现")

    def test_new_article_projects_default_to_moyu_green_without_rewriting_existing_selection(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            with client_for(Path(temporary)) as client:
                created = client.post("/api/studio/projects", json={"module": "article", "name": "新文章"})
                self.assertEqual(created.status_code, 200, created.text)
                first_project = created.json()["project"]
                first_path = f"/api/studio/articles/{first_project['id']}"
                first = client.get(first_path).json()["article"]
                self.assertEqual(first["selected_theme_id"], "moyu-green")

                selected = client.put(first_path, json={
                    "expected_revision": first["revision"],
                    "selected_theme_id": "red-white",
                })
                self.assertEqual(selected.status_code, 200, selected.text)
                self.assertEqual(selected.json()["article"]["selected_theme_id"], "red-white")

                second = client.post("/api/studio/projects", json={"module": "article", "name": "另一篇文章"})
                self.assertEqual(second.status_code, 200, second.text)
                second_path = f"/api/studio/articles/{second.json()['project']['id']}"
                self.assertEqual(client.get(second_path).json()["article"]["selected_theme_id"], "moyu-green")
                self.assertEqual(client.get(first_path).json()["article"]["selected_theme_id"], "red-white")

    def test_template_catalog_and_project_article_round_trip(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            with client_for(root, catalog_path=REAL_CATALOG) as client:
                created = client.post("/api/studio/projects", json={"module": "article", "name": "草稿项目"})
                self.assertEqual(created.status_code, 200, created.text)
                project = created.json()["project"]
                catalog = client.get("/api/studio/articles/templates")
                self.assertEqual(catalog.status_code, 200, catalog.text)
                self.assertEqual(
                    catalog.json()["catalog_fingerprint"],
                    hashlib.sha256(REAL_CATALOG.read_bytes()).hexdigest(),
                )
                self.assertEqual({item["id"] for item in catalog.json()["templates"]}, {
                    "moyu-green", "red-white", "graphite-minimal", "zen-whitespace", "moyu-ticket", "olive-journal",
                    "wedraft-plain-paper", "wedraft-ink-journal", "wedraft-jade-notes", "wedraft-blueprint", "wedraft-cinnabar",
                })

                current = client.get(f"/api/studio/articles/{project['id']}")
                self.assertEqual(current.status_code, 200, current.text)
                article = current.json()["article"]
                self.assertEqual(article["project_id"], project["id"])
                self.assertEqual(article["revision"], project["revision"])
                self.assertEqual(article["source_markdown"], "")

                saved = client.put(f"/api/studio/articles/{project['id']}", json={
                    "expected_revision": article["revision"],
                    "title": "文章标题",
                    "source_markdown": "# 文章标题\n\n一段保留原文的正文。",
                    "selected_theme_id": "moyu-green",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                rendered = saved.json()["article"]
                self.assertTrue(rendered["variants"]["moyu-green"]["valid"])
                self.assertEqual(rendered["variants"]["moyu-green"]["body_html"], GOOD_HTML)
                self.assertTrue(rendered["selected_title_variant_id"])
                self.assertEqual(rendered["title_variants"][rendered["selected_title_variant_id"]]["title"], "文章标题")

    def test_html_variants_are_shared_text_results_without_duplicate_files_or_index_entries(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            storage = ProjectStorage(root)
            with client_for(root, project_storage=storage) as client:
                project = client.post("/api/studio/projects", json={"module": "article", "name": "共享排版"}).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                article = client.get(path).json()["article"]
                saved = client.put(path, json={
                    "expected_revision": article["revision"],
                    "title": "共享结果标题",
                    "source_markdown": "一段文章正文。",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                variant = saved.json()["article"]["variants"]["moyu-green"]
                self.assertEqual(variant["result_kind"], "text")
                self.assertTrue(variant["result_mime"].startswith("text/html"))
                self.assertEqual(variant["result_url"], storage.result_url(variant["result_id"]))

                managed = storage.get_result(variant["result_id"])
                result_path = storage.result_path(variant["result_id"])
                expected_html = root / "assets" / "output" / "text" / "articles" / f"{variant['html_sha256']}.html"
                self.assertEqual(managed["kind"], "text")
                self.assertEqual(managed["sha256"], variant["html_sha256"])
                self.assertEqual(result_path, expected_html)
                self.assertEqual(result_path.read_text(encoding="utf-8"), GOOD_HTML)
                self.assertIn(variant["result_id"], {item["id"] for item in storage.list_results("text")})
                self.assertEqual(len(variant["embedded_media_ids"]), 1)
                embedded_id = variant["embedded_media_ids"][0]
                embedded = storage.get_result(embedded_id)
                self.assertEqual(embedded["kind"], "image")
                self.assertIn(embedded_id, {item["id"] for item in storage.list_results("image")})
                article_media = saved.json()["article"]["media_refs"]
                self.assertTrue(any(item["result_id"] == embedded_id and item["valid"] for item in article_media))
                result_count = len(storage.list_results())
                html_files = list((root / "assets" / "output" / "text" / "articles").glob("*.html"))
                image_files = list((root / "assets" / "output" / "image" / "articles").glob("*.png"))
                self.assertEqual(len(html_files), 1)
                self.assertEqual(len(image_files), 1)

                # 同一版本重复保存和读取都复用同一哈希文件及登记项。
                repeated = client.put(path, json={
                    "expected_revision": saved.json()["article"]["revision"],
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(repeated.status_code, 200, repeated.text)
                repeated_variant = repeated.json()["article"]["variants"]["moyu-green"]
                self.assertEqual(repeated_variant["result_id"], variant["result_id"])
                self.assertEqual(repeated_variant["embedded_media_ids"], variant["embedded_media_ids"])
                self.assertEqual(len(storage.list_results()), result_count)
                self.assertEqual(len(list((root / "assets" / "output" / "text" / "articles").glob("*.html"))), 1)
                self.assertEqual(len(list((root / "assets" / "output" / "image" / "articles").glob("*.png"))), 1)
                fetched = client.get(path).json()["article"]["variants"]["moyu-green"]
                self.assertTrue(fetched["result_available"])
                self.assertEqual(fetched["result_id"], variant["result_id"])

                # 模拟旧文章 JSON：GET 幂等补登记，并只写回稳定 result_id，不抬升用户修订号。
                record_path = root / "data" / "studio_projects" / f"{project['id']}.json"
                record = json.loads(record_path.read_text(encoding="utf-8"))
                stored_variant = record["article"]["variants"]["moyu-green"]
                stored_variant.pop("result_id", None)
                stored_variant.pop("result_url", None)
                stored_variant.pop("result_kind", None)
                stored_variant.pop("result_mime", None)
                record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
                storage._save_index(storage.result_index_path, {"version": 2, "items": []})
                before_revision = record["revision"]
                migrated = client.get(path)
                self.assertEqual(migrated.status_code, 200, migrated.text)
                migrated_variant = migrated.json()["article"]["variants"]["moyu-green"]
                self.assertTrue(migrated_variant["result_id"].startswith("res_"))
                self.assertTrue(migrated_variant["result_available"])
                after_record = json.loads(record_path.read_text(encoding="utf-8"))
                self.assertEqual(after_record["revision"], before_revision)
                self.assertEqual(len(storage.list_results()), result_count)
                self.assertEqual(after_record["article"]["variants"]["moyu-green"]["result_id"], migrated_variant["result_id"])
                repeated_get = client.get(path).json()["article"]["variants"]["moyu-green"]
                self.assertEqual(repeated_get["result_id"], migrated_variant["result_id"])

    def test_embedded_image_reuses_existing_shared_material_without_copy(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            storage = ProjectStorage(root)
            storage.ensure_layout()
            match = re.search(r"data:image/png;base64,([^\" ]+)", GOOD_HTML)
            png = base64.b64decode(match.group(1))
            original = storage.store_material_bytes(png, "共享图片.png", scope="asset", content_type="image/png")
            original_path = storage.material_path(original["id"])
            before_files = sorted(path.relative_to(root) for path in (root / "assets").rglob("*") if path.is_file())
            with client_for(root, project_storage=storage) as client:
                project = client.post("/api/studio/projects", json={"module": "article", "name": "复用已有图片"}).json()["project"]
                article_path = f"/api/studio/articles/{project['id']}"
                article = client.get(article_path).json()["article"]
                saved = client.put(article_path, json={
                    "expected_revision": article["revision"],
                    "title": "已有素材",
                    "source_markdown": "正文",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                variant = saved.json()["article"]["variants"]["moyu-green"]
                self.assertEqual(variant["embedded_media_ids"], [original["id"]])
                self.assertFalse((root / "assets" / "output" / "image" / "articles").exists())
                references = saved.json()["article"]["media_refs"]
                self.assertTrue(any(item["asset_id"] == original["id"] and item["valid"] for item in references))
                after_files = sorted(path.relative_to(root) for path in (root / "assets").rglob("*") if path.is_file())
                self.assertEqual(
                    after_files,
                    sorted(before_files + [Path("assets/output/text/articles") / f"{variant['html_sha256']}.html"]),
                )
                self.assertEqual(storage.material_path(original["id"]), original_path)

    def test_embedded_image_reuses_existing_shared_result_without_copy(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            storage = ProjectStorage(root)
            storage.ensure_layout()
            match = re.search(r"data:image/png;base64,([^\" ]+)", GOOD_HTML)
            png = base64.b64decode(match.group(1))
            existing_path = root / "assets" / "output" / "image" / "shared" / "existing.png"
            existing_path.parent.mkdir(parents=True, exist_ok=True)
            existing_path.write_bytes(png)
            original = storage.register_managed_result(existing_path, "共享图片.png")
            before_files = sorted(path.relative_to(root) for path in (root / "assets").rglob("*") if path.is_file())
            before_results = len(storage.list_results())

            with client_for(root, project_storage=storage) as client:
                project = client.post("/api/studio/projects", json={"module": "article", "name": "复用图片结果"}).json()["project"]
                article_path = f"/api/studio/articles/{project['id']}"
                article = client.get(article_path).json()["article"]
                saved = client.put(article_path, json={
                    "expected_revision": article["revision"],
                    "title": "已有图片结果",
                    "source_markdown": "正文",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                variant = saved.json()["article"]["variants"]["moyu-green"]
                self.assertEqual(variant["embedded_media_ids"], [original["id"]])
                self.assertFalse((root / "assets" / "output" / "image" / "articles").exists())
                self.assertEqual(storage.result_path(original["id"]), existing_path)
                self.assertEqual(len(storage.list_results()), before_results + 1)  # 仅新增 HTML 正文结果
                after_files = sorted(path.relative_to(root) for path in (root / "assets").rglob("*") if path.is_file())
                self.assertEqual(
                    after_files,
                    sorted(before_files + [Path("assets/output/text/articles") / f"{variant['html_sha256']}.html"]),
                )

    def test_corrupt_shared_result_index_blocks_article_write_without_overwrite(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            storage = ProjectStorage(root)
            with client_for(root, project_storage=storage) as client:
                project = client.post("/api/studio/projects", json={"module": "article", "name": "索引保护"}).json()["project"]
                article_path = f"/api/studio/articles/{project['id']}"
                article = client.get(article_path).json()["article"]
                record_path = root / "data" / "studio_projects" / f"{project['id']}.json"
                before_record = record_path.read_bytes()
                index_path = storage.result_index_path
                damaged_index = b"{broken index"
                index_path.write_bytes(damaged_index)

                failed = client.put(article_path, json={
                    "expected_revision": article["revision"],
                    "title": "不应提交",
                    "source_markdown": "原稿应保留",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })

                self.assertEqual(failed.status_code, 500)
                self.assertIn("共享素材索引不可读取", failed.json()["detail"])
                self.assertEqual(index_path.read_bytes(), damaged_index)
                self.assertEqual(record_path.read_bytes(), before_record)
                self.assertFalse((root / "assets" / "output" / "text" / "articles").exists())
                self.assertFalse((root / "assets" / "output" / "image" / "articles").exists())

    def test_html_variant_reuses_existing_shared_text_result_path(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            storage = ProjectStorage(root)
            storage.ensure_layout()
            existing_path = root / "assets" / "output" / "text" / "archive" / "shared-copy.html"
            existing_path.parent.mkdir(parents=True, exist_ok=True)
            existing_path.write_text(GOOD_HTML, encoding="utf-8")
            existing_hash = hashlib.sha256(GOOD_HTML.encode("utf-8")).hexdigest()
            existing = storage.register_managed_result(existing_path, "shared-copy.html")
            before_files = sorted(path.relative_to(root) for path in (root / "assets").rglob("*") if path.is_file())
            before_results = len(storage.list_results())
            with client_for(root, project_storage=storage) as client:
                project = client.post("/api/studio/projects", json={"module": "article", "name": "复用排版"}).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                article = client.get(path).json()["article"]
                saved = client.put(path, json={
                    "expected_revision": article["revision"],
                    "title": "已有排版结果",
                    "source_markdown": "正文",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                variant = saved.json()["article"]["variants"]["moyu-green"]
                self.assertEqual(variant["html_sha256"], existing_hash)
                self.assertEqual(variant["result_id"], existing["id"])
                self.assertEqual(variant["result_url"], existing["url"])
                self.assertEqual(variant["body_html"], GOOD_HTML)
                self.assertEqual(len(storage.list_results()), before_results + 1)
                record_path = root / "data" / "studio_projects" / f"{project['id']}.json"
                record = json.loads(record_path.read_text(encoding="utf-8"))
                self.assertEqual(
                    record["article"]["variants"]["moyu-green"]["path"],
                    "assets/output/text/archive/shared-copy.html",
                )
                self.assertFalse((root / "assets" / "output" / "text" / "articles").exists())
                after_files = sorted(path.relative_to(root) for path in (root / "assets").rglob("*") if path.is_file())
                embedded_id = variant["embedded_media_ids"][0]
                embedded_path = storage.result_path(embedded_id)
                self.assertEqual(after_files, sorted(before_files + [embedded_path.relative_to(root)]))

    def test_nested_spans_do_not_end_a_leaf_and_gallery_css_properties_are_supported(self):
        from studio_articles import ArticleValidationError, validate_article_html
        validate_article_html(
            '<section><p style="background-color:#fff;padding-right:12px">'
            '<span leaf="">正文<span style="font-weight:700">嵌套强调</span>继续正文</span>'
            '</p></section>'
        )
        with self.assertRaises(ArticleValidationError):
            validate_article_html('<section><p><span leaf="">正文</span><span>叶子外文字</span></p></section>')
        with self.assertRaises(ArticleValidationError):
            validate_article_html('<section><img src="data:image/png;base64,aGVsbG8=" /></section>')

    def test_title_and_cover_history_are_immutable_and_old_media_loss_does_not_break_article_read(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            missing_ids = set()
            def resolver(asset_id, result_id):
                if (asset_id or result_id) in missing_ids:
                    return None
                return fake_media_reference(asset_id, result_id)
            with client_for(Path(temporary), resolve_media_reference=resolver) as client:
                project = client.post("/api/studio/projects", json={"module": "article", "name": "版本测试"}).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                first = client.get(path).json()["article"]
                saved = client.put(path, json={
                    "expected_revision": first["revision"],
                    "title": "标题甲",
                    "source_markdown": "正文甲",
                    "title_variants": {
                        "title_candidate_b": {"title": "候选标题乙"},
                    },
                    "cover_variants": [{"asset_id": "mat_cover"}],
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                article = saved.json()["article"]
                self.assertEqual(article["title_variants"]["title_candidate_b"]["title"], "候选标题乙")
                cover = article["cover_variants"][0]
                self.assertEqual(cover["asset_id"], "mat_cover")
                self.assertEqual(cover["url"], "/api/materials/mat_cover")
                self.assertTrue(cover["valid"])

                # 历史标题可应用到新正文；服务端另记当前组合，不覆盖原历史候选。
                changed = client.put(path, json={
                    "expected_revision": article["revision"],
                    "source_markdown": "正文乙",
                    "selected_title_variant_id": "title_candidate_b",
                    "selected_cover_variant_id": cover["id"],
                })
                self.assertEqual(changed.status_code, 200, changed.text)
                current = changed.json()["article"]
                self.assertEqual(current["title"], "候选标题乙")
                self.assertNotEqual(current["selected_title_variant_id"], "title_candidate_b")
                self.assertEqual(current["title_variants"]["title_candidate_b"]["title"], "候选标题乙")
                self.assertFalse(current["title_variants"]["title_candidate_b"]["source_matches"])
                self.assertEqual(current["title_variants"][current["selected_title_variant_id"]]["title"], "候选标题乙")
                self.assertTrue(current["title_variants"][current["selected_title_variant_id"]]["source_matches"])
                self.assertEqual(current["selected_cover_variant_id"], cover["id"])
                self.assertTrue(current["cover_variants"][0]["valid"])
                self.assertFalse(current["cover_variants"][0]["source_matches"])

                # 失联历史素材保留为不可用版本，正文本身仍可读取。
                missing_ids.add("mat_cover")
                unavailable = client.get(path)
                self.assertEqual(unavailable.status_code, 200, unavailable.text)
                unavailable_article = unavailable.json()["article"]
                self.assertEqual(unavailable_article["source_markdown"], "正文乙")
                self.assertFalse(unavailable_article["cover_variants"][0]["valid"])
                self.assertTrue(unavailable_article["cover_variants"][0]["error"])

    def test_three_article_version_streams_restore_cas_and_preserve_same_theme_layouts(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            with client_for(Path(temporary)) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "版本恢复",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                initial = client.get(path).json()["article"]
                initial_versions = client.get(f"{path}/versions")
                self.assertEqual(initial_versions.status_code, 200, initial_versions.text)
                self.assertEqual([item["kind"] for item in initial_versions.json()["streams"]], ["title", "cover", "body"])
                self.assertTrue(all(not item["versions"] for item in initial_versions.json()["streams"]))
                openapi = client.get("/openapi.json").json()
                self.assertIn("/api/studio/articles/{project_id}/versions", openapi["paths"])
                restore_schema = openapi["components"]["schemas"]["ArticleVersionRestoreRequest"]
                self.assertEqual(restore_schema["required"], ["expected_revision"])
                self.assertFalse(restore_schema["additionalProperties"])
                self.assertIn("body_view", restore_schema["properties"])
                self.assertIn("兼容能力", restore_schema["properties"]["body_view"]["description"])
                self.assertIn(
                    {"type": "string", "enum": ["source", "preview"]},
                    restore_schema["properties"]["body_view"]["anyOf"],
                )
                put_schema = openapi["components"]["schemas"]["ArticlePutRequest"]
                self.assertIn("不单独形成", put_schema["properties"]["source_markdown"]["description"])
                self.assertIn("仅新的 HTML 内容", put_schema["properties"]["variants"]["description"])
                variant_schema = openapi["components"]["schemas"]["VariantInput"]
                self.assertIn("中间排版草稿不得提交", variant_schema["properties"]["body_html"]["description"])

                first = client.put(path, json={
                    "expected_revision": initial["revision"],
                    "title": "标题甲",
                    "source_markdown": "第一版正文\n保留空白",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(first.status_code, 200, first.text)
                first_article = first.json()["article"]
                first_revision = first_article["revision"]
                first_versions = client.get(f"{path}/versions").json()
                self.assertEqual(len(first_versions["streams"][0]["versions"]), 1)
                self.assertEqual(len(first_versions["streams"][2]["versions"]), 1)
                self.assertEqual({item["kind"] for item in first_versions["streams"]}, {"title", "cover", "body"})
                first_body = client.get(f"{path}/versions/body/body_v1")
                self.assertEqual(first_body.status_code, 200, first_body.text)
                first_snapshot = first_body.json()["snapshot"]
                self.assertNotIn("source_markdown", first_snapshot)
                self.assertNotIn("source_markdown_sha256", first_snapshot)
                self.assertEqual(first_snapshot["layouts"][0]["body_html"], GOOD_HTML)
                self.assertTrue(first_snapshot["layouts"][0]["valid_for_current"])
                self.assertNotIn("path", first_snapshot["layouts"][0])

                second = client.put(path, json={
                    "expected_revision": first_revision,
                    "source_markdown": "第二版正文",
                    "variants": {"moyu-green": {"body_html": SECOND_GOOD_HTML}},
                })
                self.assertEqual(second.status_code, 200, second.text)
                second_article = second.json()["article"]
                self.assertEqual(second_article["title"], "标题甲")
                second_versions = client.get(f"{path}/versions").json()
                # A body-only edit creates no duplicate title-history event.
                self.assertEqual(len(second_versions["streams"][0]["versions"]), 1)
                self.assertEqual(len(second_versions["streams"][2]["versions"]), 2)
                second_body = client.get(f"{path}/versions/body/body_v2").json()["snapshot"]
                self.assertNotIn("source_markdown", second_body)
                self.assertEqual(second_body["layouts"][0]["body_html"], SECOND_GOOD_HTML)
                historical_body = client.get(f"{path}/versions/body/body_v1").json()["snapshot"]["layouts"][0]
                self.assertTrue(historical_body["available"])
                self.assertFalse(historical_body["valid_for_current"])
                self.assertFalse(historical_body["source_matches"])
                self.assertTrue(historical_body["catalog_matches"])
                self.assertEqual(historical_body["body_html"], GOOD_HTML)

                no_op = client.put(path, json={
                    "expected_revision": second_article["revision"],
                    "source_markdown": "第二版正文",
                    "variants": {"moyu-green": {"body_html": SECOND_GOOD_HTML}},
                })
                self.assertEqual(no_op.status_code, 200, no_op.text)
                self.assertEqual(len(client.get(f"{path}/versions").json()["streams"][2]["versions"]), 2)

                restored = client.post(f"{path}/versions/body/body_v1/restore", json={
                    "expected_revision": no_op.json()["article"]["revision"],
                })
                self.assertEqual(restored.status_code, 200, restored.text)
                restored_article = restored.json()["article"]
                self.assertEqual(restored_article["source_markdown"], "第一版正文\n保留空白")
                self.assertEqual(restored_article["title"], "标题甲")
                self.assertEqual(restored_article["variants"]["moyu-green"]["body_html"], GOOD_HTML)
                self.assertEqual(restored_article["revision"], no_op.json()["article"]["revision"] + 1)
                restored_versions = client.get(f"{path}/versions").json()
                self.assertEqual(len(restored_versions["streams"][2]["versions"]), 2)
                self.assertTrue(restored_versions["streams"][2]["versions"][0]["active"])
                self.assertFalse(restored_versions["streams"][2]["versions"][1]["active"])

                repeated = client.post(f"{path}/versions/body/body_v1/restore", json={
                    "expected_revision": restored_article["revision"],
                })
                self.assertEqual(repeated.status_code, 200, repeated.text)
                self.assertEqual(repeated.json()["revision"], restored_article["revision"])
                self.assertEqual(client.get(f"{path}/versions").json()["streams"][2]["versions"],
                                 restored_versions["streams"][2]["versions"])
                stale = client.post(f"{path}/versions/body/body_v2/restore", json={
                    "expected_revision": second_article["revision"],
                })
                self.assertEqual(stale.status_code, 409, stale.text)
                rejected_history = client.put(path, json={
                    "expected_revision": restored_article["revision"],
                    "version_history": {"schema_version": 1, "streams": {}},
                })
                self.assertEqual(rejected_history.status_code, 422, rejected_history.text)

    def test_body_source_and_preview_restore_are_independent_and_preserve_other_themes(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            with client_for(Path(temporary)) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "正文分域恢复",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                theme_ids = [item["id"] for item in client.get("/api/studio/articles/templates").json()["templates"]]
                self.assertGreaterEqual(len(theme_ids), 2)
                theme_a, theme_b = theme_ids[:2]
                current = client.get(path).json()["article"]
                first = client.put(path, json={
                    "expected_revision": current["revision"],
                    "title": "保持标题",
                    "source_markdown": "旧 Markdown",
                    "selected_theme_id": theme_a,
                    "cover_variants": [{"asset_id": "mat_cover"}],
                    "variants": {theme_a: {"body_html": GOOD_HTML}},
                })
                self.assertEqual(first.status_code, 200, first.text)
                first_article = first.json()["article"]
                first_cover = first_article["selected_cover_variant_id"]

                second = client.put(path, json={
                    "expected_revision": first_article["revision"],
                    "source_markdown": "新 Markdown",
                    "variants": {
                        theme_a: {"body_html": SECOND_GOOD_HTML},
                        theme_b: {"body_html": GOOD_HTML},
                    },
                })
                self.assertEqual(second.status_code, 200, second.text)
                second_article = second.json()["article"]
                second_versions = client.get(f"{path}/versions").json()["streams"][2]["versions"]
                self.assertTrue(second_versions[-1]["layout_active"])
                self.assertTrue(all("source_active" not in item for item in second_versions))
                layout_pointer_before = next(item["id"] for item in second_versions if item["layout_active"])

                source_restore = client.post(f"{path}/versions/body/body_v1/restore", json={
                    "expected_revision": second_article["revision"],
                    "body_view": "source",
                })
                self.assertEqual(source_restore.status_code, 200, source_restore.text)
                source_article = source_restore.json()["article"]
                self.assertEqual(source_article["source_markdown"], "旧 Markdown")
                self.assertEqual(source_article["variants"][theme_a]["body_html"], SECOND_GOOD_HTML)
                self.assertEqual(source_article["variants"][theme_b]["body_html"], GOOD_HTML)
                self.assertEqual(source_article["title"], "保持标题")
                self.assertEqual(source_article["selected_cover_variant_id"], first_cover)
                self.assertEqual(source_article["selected_theme_id"], theme_a)
                source_versions = client.get(f"{path}/versions").json()["streams"][2]["versions"]
                self.assertEqual(next(item["id"] for item in source_versions if item["layout_active"]), layout_pointer_before)
                self.assertTrue(all("source_active" not in item for item in source_versions))

                later = client.put(path, json={
                    "expected_revision": source_article["revision"],
                    "source_markdown": "最新 Markdown",
                })
                self.assertEqual(later.status_code, 200, later.text)
                later_article = later.json()["article"]
                latest_versions = client.get(f"{path}/versions").json()["streams"][2]["versions"]
                self.assertEqual(len(latest_versions), 2)
                layout_pointer_before_preview = next(item["id"] for item in latest_versions if item["layout_active"])

                preview_restore = client.post(f"{path}/versions/body/body_v1/restore", json={
                    "expected_revision": later_article["revision"],
                    "body_view": "preview",
                })
                self.assertEqual(preview_restore.status_code, 200, preview_restore.text)
                preview_article = preview_restore.json()["article"]
                self.assertEqual(preview_article["source_markdown"], "最新 Markdown")
                self.assertEqual(preview_article["variants"][theme_a]["body_html"], GOOD_HTML)
                self.assertEqual(preview_article["variants"][theme_b]["body_html"], GOOD_HTML)
                self.assertEqual(preview_article["title"], "保持标题")
                self.assertEqual(preview_article["selected_cover_variant_id"], first_cover)
                self.assertEqual(preview_article["selected_theme_id"], theme_a)
                preview_versions = client.get(f"{path}/versions").json()["streams"][2]["versions"]
                self.assertEqual(next(item["id"] for item in preview_versions if item["layout_active"]), "body_v1")
                self.assertNotEqual(layout_pointer_before_preview, "body_v1")
                self.assertEqual(sum(bool(item["layout_active"]) for item in preview_versions), 1)

                detail = client.get(f"{path}/versions/body/body_v1").json()
                self.assertNotIn("source_available", detail)
                self.assertTrue(detail["layout_available"])
                self.assertTrue(detail["layout_active"])
                self.assertNotIn("source_markdown", detail["snapshot"])
                self.assertTrue(detail["snapshot"]["layouts"][0]["body_html"])

    def test_html_history_ignores_source_only_changes_and_survives_corrupt_source_snapshot(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            storage = ProjectStorage(root)
            with client_for(root, project_storage=storage) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "HTML 正文版本身份",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                initial = client.get(path).json()["article"]
                saved = client.put(path, json={
                    "expected_revision": initial["revision"],
                    "title": "标题保持独立",
                    "source_markdown": "原始 Markdown",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                first_revision = saved.json()["article"]["revision"]
                manifest_before = client.get(f"{path}/versions").json()["streams"][2]["versions"]
                self.assertEqual([(item["id"], item["number"]) for item in manifest_before], [("body_v1", 1)])

                source_only = client.put(path, json={
                    "expected_revision": first_revision,
                    "source_markdown": "只改内部源稿",
                })
                self.assertEqual(source_only.status_code, 200, source_only.text)
                manifest_after = client.get(f"{path}/versions").json()["streams"][2]["versions"]
                self.assertEqual([(item["id"], item["number"]) for item in manifest_after], [("body_v1", 1)])
                self.assertTrue(manifest_after[0]["layout_active"])
                self.assertNotIn("source_active", manifest_after[0])
                self.assertNotIn("source_available", manifest_after[0])

                same_html_new_source = client.put(path, json={
                    "expected_revision": source_only.json()["article"]["revision"],
                    "source_markdown": "同一 HTML 配新源稿",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(same_html_new_source.status_code, 200, same_html_new_source.text)
                same_html_manifest = client.get(f"{path}/versions").json()["streams"][2]["versions"]
                self.assertEqual([(item["id"], item["number"]) for item in same_html_manifest], [("body_v1", 1)])

                cross_theme = client.put(path, json={
                    "expected_revision": same_html_new_source.json()["article"]["revision"],
                    "selected_theme_id": "red-white",
                    "variants": {"red-white": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(cross_theme.status_code, 200, cross_theme.text)
                cross_theme_manifest = client.get(f"{path}/versions").json()["streams"][2]["versions"]
                self.assertEqual([(item["id"], item["number"]) for item in cross_theme_manifest], [("body_v1", 1)])

                record_path = root / "data" / "studio_projects" / f"{project['id']}.json"
                record = json.loads(record_path.read_text(encoding="utf-8"))
                raw_body = record["article"]["version_history"]["streams"]["body"]
                self.assertEqual(len(raw_body), 1)
                # The internal immutable source snapshot remains intact even
                # though the public version is now HTML-only.
                self.assertEqual(raw_body[0]["snapshot"]["source_markdown"], "原始 Markdown")

                raw_body[0]["snapshot"]["source_markdown"] = "损坏的内部源稿"
                record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
                detail_response = client.get(f"{path}/versions/body/body_v1")
                self.assertEqual(detail_response.status_code, 200, detail_response.text)
                detail = detail_response.json()
                self.assertTrue(detail["layout_available"])
                self.assertTrue(detail["snapshot"]["layouts"][0]["available"])
                self.assertFalse(detail["snapshot"]["layouts"][0]["valid_for_current"])
                self.assertFalse(detail["snapshot"]["layouts"][0]["source_matches"])
                self.assertEqual(detail["snapshot"]["layouts"][0]["body_html"], GOOD_HTML)
                self.assertNotIn("source_markdown", detail["snapshot"])
                self.assertNotIn("source_markdown_sha256", detail["snapshot"])
                self.assertNotIn("损坏的内部源稿", detail_response.text)
                after_read = json.loads(record_path.read_text(encoding="utf-8"))
                self.assertEqual(
                    after_read["article"]["version_history"]["streams"]["body"][0]["snapshot"]["source_markdown"],
                    "损坏的内部源稿",
                )

                # Older installations may already contain source-only events
                # or repeated HTML snapshots. Keep those immutable records,
                # but project only the first occurrence of each HTML digest.
                body_stream = after_read["article"]["version_history"]["streams"]["body"]
                first_snapshot = body_stream[0]["snapshot"]
                duplicate_source = "另一份仅用于历史的源稿"
                module = importlib.import_module("studio_articles")
                duplicate_source_hash = module.article_source_sha256("标题保持独立", duplicate_source)
                duplicate_snapshot = {
                    "title_at_save": "标题保持独立",
                    "source_markdown": duplicate_source,
                    "source_markdown_available": True,
                    "source_markdown_sha256": hashlib.sha256(duplicate_source.encode("utf-8")).hexdigest(),
                    "source_sha256_at_save": duplicate_source_hash,
                    "layouts": [{**first_snapshot["layouts"][0], "source_sha256": duplicate_source_hash}],
                }
                empty_source = ""
                empty_source_hash = module.article_source_sha256("标题保持独立", empty_source)
                after_read["article"]["version_history"]["streams"]["body"].extend([
                    {
                        "id": "body_v2", "number": 2, "created_at": 2,
                        "source_revision": 2, "origin": "legacy", "snapshot": duplicate_snapshot,
                    },
                    {
                        "id": "body_v3", "number": 3, "created_at": 3,
                        "source_revision": 3, "origin": "legacy",
                        "snapshot": {
                            "title_at_save": "标题保持独立",
                            "source_markdown": empty_source,
                            "source_markdown_available": True,
                            "source_markdown_sha256": hashlib.sha256(empty_source.encode("utf-8")).hexdigest(),
                            "source_sha256_at_save": empty_source_hash,
                            "layouts": [],
                        },
                    },
                ])
                record_path.write_text(json.dumps(after_read, ensure_ascii=False), encoding="utf-8")
                before_read = record_path.read_bytes()
                projected = client.get(f"{path}/versions")
                self.assertEqual(projected.status_code, 200, projected.text)
                projected_body = projected.json()["streams"][2]["versions"]
                self.assertEqual([(item["id"], item["number"]) for item in projected_body], [("body_v1", 1)])
                self.assertEqual(record_path.read_bytes(), before_read)

                restored = client.post(f"{path}/versions/body/body_v1/restore", json={
                    "expected_revision": cross_theme.json()["article"]["revision"],
                    "body_view": "preview",
                })
                self.assertEqual(restored.status_code, 200, restored.text)
                self.assertEqual(restored.json()["article"]["source_markdown"], "同一 HTML 配新源稿")
                self.assertEqual(restored.json()["article"]["selected_theme_id"], "moyu-green")
                self.assertEqual(restored.json()["article"]["variants"]["moyu-green"]["body_html"], GOOD_HTML)

    def test_multi_layout_body_snapshot_projects_stable_unique_html_ids_and_restores_one(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            with client_for(Path(temporary)) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "一个事件多个 HTML",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                initial = client.get(path).json()["article"]
                saved = client.put(path, json={
                    "expected_revision": initial["revision"],
                    "title": "当前标题",
                    "source_markdown": "内部正文",
                    "selected_theme_id": "red-white",
                    "variants": {
                        "red-white": {"body_html": GOOD_HTML},
                        "graphite-minimal": {"body_html": SECOND_GOOD_HTML},
                    },
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                article = saved.json()["article"]
                versions = client.get(f"{path}/versions").json()["streams"][2]["versions"]
                self.assertEqual(
                    [(item["id"], item["number"]) for item in versions],
                    [("body_v1__red-white", 1), ("body_v1__graphite-minimal", 2)],
                )
                red = client.get(f"{path}/versions/body/body_v1__red-white")
                graphite = client.get(f"{path}/versions/body/body_v1__graphite-minimal")
                self.assertEqual(red.status_code, 200, red.text)
                self.assertEqual(graphite.status_code, 200, graphite.text)
                red_detail = red.json()
                graphite_detail = graphite.json()
                self.assertEqual(len(red_detail["snapshot"]["layouts"]), 1)
                self.assertEqual(len(graphite_detail["snapshot"]["layouts"]), 1)
                self.assertEqual(red_detail["snapshot"]["layouts"][0]["body_html"], GOOD_HTML)
                self.assertEqual(graphite_detail["snapshot"]["layouts"][0]["body_html"], SECOND_GOOD_HTML)
                self.assertNotIn("source_markdown", graphite_detail["snapshot"])
                self.assertEqual(client.get(f"{path}/versions/body/body_v1__madeup").status_code, 404)

                invalid_restore = client.post(f"{path}/versions/body/body_v1__madeup/restore", json={
                    "expected_revision": article["revision"], "body_view": "preview",
                })
                self.assertEqual(invalid_restore.status_code, 404, invalid_restore.text)
                restored = client.post(f"{path}/versions/body/body_v1__graphite-minimal/restore", json={
                    "expected_revision": article["revision"], "body_view": "preview",
                })
                self.assertEqual(restored.status_code, 200, restored.text)
                restored_article = restored.json()["article"]
                self.assertEqual(restored_article["selected_theme_id"], "graphite-minimal")
                self.assertEqual(restored_article["variants"]["graphite-minimal"]["body_html"], SECOND_GOOD_HTML)
                self.assertEqual(restored_article["variants"]["red-white"]["body_html"], GOOD_HTML)
                self.assertEqual(restored_article["source_markdown"], "内部正文")
                self.assertEqual(restored_article["title"], "当前标题")
                after = client.get(f"{path}/versions").json()["streams"][2]["versions"]
                self.assertEqual(sum(bool(item["layout_active"]) for item in after), 1)
                self.assertTrue(next(item for item in after if item["id"] == "body_v1__graphite-minimal")["layout_active"])

    def test_body_version_text_edit_pins_ids_and_only_adopts_exact_stable_current_version(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            storage = ProjectStorage(root)
            with client_for(root, project_storage=storage) as client:
                first_project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "历史正文原位编辑",
                }).json()["project"]
                first_path = f"/api/studio/articles/{first_project['id']}"
                initial = client.get(first_path).json()["article"]
                theme_a, theme_b = "red-white", "graphite-minimal"
                html_a = GOOD_HTML
                html_b = GOOD_HTML.replace("一段保留原文的正文。", "另一主题正文。")
                saved = client.put(first_path, json={
                    "expected_revision": initial["revision"],
                    "title": "标题不改",
                    "source_markdown": "内部 Markdown 原稿",
                    "selected_theme_id": theme_a,
                    "variants": {theme_a: {"body_html": html_a}, theme_b: {"body_html": html_b}},
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                article = saved.json()["article"]
                source_hash = article["source_sha256"]
                old_hash_a = hashlib.sha256(html_a.encode()).hexdigest()
                old_hash_b = hashlib.sha256(html_b.encode()).hexdigest()
                original_media_ids = {
                    str(item.get("asset_id") or item.get("result_id") or "")
                    for item in article["media_refs"] if isinstance(item, dict)
                }
                history_path = f"{first_path}/versions"
                before_manifest = client.get(history_path).json()
                before_body = next(item["versions"] for item in before_manifest["streams"] if item["kind"] == "body")
                self.assertEqual(
                    [(item["id"], item["number"]) for item in before_body],
                    [("body_v1__red-white", 1), ("body_v1__graphite-minimal", 2)],
                )
                self.assertEqual(before_manifest["active_body_version"]["id"], "body_v1__red-white")

                second_project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "共享哈希保持原文",
                }).json()["project"]
                second_path = f"/api/studio/articles/{second_project['id']}"
                second_initial = client.get(second_path).json()["article"]
                second_saved = client.put(second_path, json={
                    "expected_revision": second_initial["revision"],
                    "title": "另一项目",
                    "source_markdown": "独立原稿",
                    "variants": {"moyu-green": {"body_html": html_a}},
                })
                self.assertEqual(second_saved.status_code, 200, second_saved.text)
                old_blob = root / "assets" / "output" / "text" / "articles" / f"{old_hash_a}.html"
                self.assertEqual(old_blob.read_text(encoding="utf-8"), html_a)

                edit_b = html_b.replace("另一主题正文。", "手工编辑后的共享正文。<br>第二行")
                request_b = {
                    "expected_revision": article["revision"],
                    "theme_id": theme_b,
                    "expected_html_sha256": old_hash_b,
                    "body_html": edit_b,
                    "client_operation_id": "edit-history-b-001",
                }
                response_b = client.put(f"{first_path}/versions/body/body_v1__{theme_b}", json=request_b)
                self.assertEqual(response_b.status_code, 200, response_b.text)
                data_b = response_b.json()
                self.assertFalse(data_b["adopted"])
                self.assertEqual(data_b["version"]["id"], f"body_v1__{theme_b}")
                self.assertEqual(data_b["version"]["number"], 2)
                self.assertEqual(data_b["version"]["body_html"], edit_b)
                self.assertEqual(data_b["version"]["html_sha256"], hashlib.sha256(edit_b.encode()).hexdigest())
                new_hash_b = hashlib.sha256(edit_b.encode()).hexdigest()
                self.assertRegex(data_b["version"]["result_id"], r"^res_[a-f0-9]{24}$")
                new_blob_b = root / "assets" / "output" / "text" / "articles" / f"{new_hash_b}.html"
                self.assertEqual(new_blob_b.read_text(encoding="utf-8"), edit_b)
                self.assertEqual(hashlib.sha256(new_blob_b.read_bytes()).hexdigest(), new_hash_b)
                result_record = storage.get_result(data_b["version"]["result_id"])
                self.assertIsNotNone(result_record)
                self.assertEqual(result_record["sha256"], new_hash_b)
                result_path = storage.result_path(data_b["version"]["result_id"])
                self.assertIsNotNone(result_path)
                self.assertEqual(result_path.read_text(encoding="utf-8"), edit_b)
                self.assertEqual(hashlib.sha256(result_path.read_bytes()).hexdigest(), new_hash_b)
                self.assertEqual(data_b["version"]["content_revision"], 1)
                self.assertEqual(data_b["version"]["manual_html_edit"]["original_html_sha256"], old_hash_b)
                self.assertEqual(data_b["article"]["selected_theme_id"], theme_a)
                self.assertEqual(data_b["article"]["variants"][theme_a]["body_html"], html_a)
                self.assertEqual(data_b["article"]["variants"][theme_b]["body_html"], edit_b,
                                 "非当前主题索引若精确指向唯一被编辑版本，应同步其HTML引用")
                self.assertEqual(data_b["article"]["source_markdown"], "内部 Markdown 原稿")
                self.assertEqual(data_b["article"]["source_sha256"], source_hash)
                self.assertTrue(original_media_ids)
                updated_media_ids = {
                    str(item.get("asset_id") or item.get("result_id") or "")
                    for item in data_b["article"]["media_refs"] if isinstance(item, dict)
                }
                self.assertTrue(original_media_ids.issubset(updated_media_ids))
                self.assertTrue(all(item.get("valid") for item in data_b["article"]["media_refs"]))
                self.assertEqual(len(data_b["article"]["media_refs"]), len(article["media_refs"]))
                self.assertEqual(old_blob.read_text(encoding="utf-8"), html_a)
                old_blob_b = root / "assets" / "output" / "text" / "articles" / f"{old_hash_b}.html"
                self.assertEqual(old_blob_b.read_text(encoding="utf-8"), html_b)
                other_article = client.get(second_path).json()["article"]
                self.assertEqual(other_article["variants"]["moyu-green"]["body_html"], html_a)
                self.assertEqual(other_article["source_markdown"], "独立原稿")

                # Make the current layout content-identical to the other pinned version.
                # Both public version IDs/numbers must survive hash de-duplication.
                revision_after_b = data_b["revision"]
                request_a = {
                    "expected_revision": revision_after_b,
                    "theme_id": theme_a,
                    "expected_html_sha256": old_hash_a,
                    "body_html": edit_b,
                    "client_operation_id": "edit-current-a-001",
                }
                response_a = client.put(f"{first_path}/versions/body/body_v1__{theme_a}", json=request_a)
                self.assertEqual(response_a.status_code, 200, response_a.text)
                data_a = response_a.json()
                self.assertTrue(data_a["adopted"])
                self.assertEqual(data_a["version"]["id"], f"body_v1__{theme_a}")
                self.assertEqual(data_a["version"]["number"], 1)
                self.assertEqual(data_a["article"]["variants"][theme_a]["body_html"], edit_b)
                self.assertEqual(data_a["article"]["variants"][theme_b]["body_html"], edit_b)
                self.assertEqual(data_a["article"]["selected_theme_id"], theme_a)
                manifest = client.get(history_path).json()
                body_versions = next(item["versions"] for item in manifest["streams"] if item["kind"] == "body")
                self.assertEqual(
                    [(item["id"], item["number"]) for item in body_versions],
                    [("body_v1__red-white", 1), ("body_v1__graphite-minimal", 2)],
                )
                self.assertEqual(
                    [item["html_sha256"] for item in (
                        client.get(f"{first_path}/versions/body/body_v1__{theme_a}").json()["snapshot"]["layouts"][0],
                        client.get(f"{first_path}/versions/body/body_v1__{theme_b}").json()["snapshot"]["layouts"][0],
                    )],
                    [hashlib.sha256(edit_b.encode()).hexdigest()] * 2,
                )
                self.assertEqual(manifest["active_body_version"]["id"], f"body_v1__{theme_a}")
                self.assertEqual(manifest["active_body_version"]["theme_id"], theme_a)

                # Restore uses the edited historical pointer and selects only its theme.
                restore = client.post(f"{first_path}/versions/body/body_v1__{theme_b}/restore", json={
                    "expected_revision": data_a["revision"], "body_view": "preview",
                })
                self.assertEqual(restore.status_code, 200, restore.text)
                restored = restore.json()["article"]
                self.assertEqual(restored["selected_theme_id"], theme_b)
                self.assertEqual(restored["variants"][theme_b]["body_html"], edit_b)
                self.assertEqual(restored["variants"][theme_a]["body_html"], edit_b)
                active = client.get(history_path).json()["active_body_version"]
                self.assertEqual(active["id"], f"body_v1__{theme_b}")
                self.assertEqual(active["theme_id"], theme_b)

                # Normal later article PUT still creates a new body version after pinned IDs.
                later_html = GOOD_HTML.replace("一段保留原文的正文。", "后续正式排版。")
                later = client.put(first_path, json={
                    "expected_revision": restore.json()["revision"],
                    "variants": {theme_b: {"body_html": later_html}},
                })
                self.assertEqual(later.status_code, 200, later.text)
                later_versions = next(item["versions"] for item in client.get(history_path).json()["streams"] if item["kind"] == "body")
                self.assertEqual(
                    [(item["id"], item["number"]) for item in later_versions],
                    [("body_v1__red-white", 1), ("body_v1__graphite-minimal", 2), ("body_v3", 3)],
                )

    def test_nonselected_theme_layout_edit_keeps_stable_identity_and_can_be_reedited_after_switch(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            with client_for(Path(temporary)) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "非当前主题正文可继续编辑",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                initial = client.get(path).json()["article"]
                theme_a, theme_b = "red-white", "graphite-minimal"
                html_a = GOOD_HTML
                html_b = GOOD_HTML.replace("一段保留原文的正文。", "另一主题原始正文。")
                saved = client.put(path, json={
                    "expected_revision": initial["revision"],
                    "title": "当前仍是A主题",
                    "source_markdown": "内部源稿保持不变",
                    "selected_theme_id": theme_a,
                    "variants": {theme_a: {"body_html": html_a}, theme_b: {"body_html": html_b}},
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                before = client.get(f"{path}/versions").json()
                body_versions = next(item["versions"] for item in before["streams"] if item["kind"] == "body")
                target = next(item for item in body_versions if item["theme_id"] == theme_b)
                self.assertEqual((target["id"], target["number"]), ("body_v1__graphite-minimal", 2))
                self.assertEqual(before["active_body_version"]["theme_id"], theme_a)

                edited_b = html_b.replace("另一主题原始正文。", "非当前主题已手工编辑。")
                edit = client.put(f"{path}/versions/body/{target['id']}", json={
                    "expected_revision": before["revision"],
                    "theme_id": theme_b,
                    "expected_html_sha256": target["html_sha256"],
                    "body_html": edited_b,
                    "client_operation_id": "nonselected-theme-edit-001",
                })
                self.assertEqual(edit.status_code, 200, edit.text)
                self.assertFalse(edit.json()["adopted"])
                self.assertEqual(edit.json()["version"]["id"], target["id"])
                self.assertEqual(edit.json()["version"]["number"], target["number"])
                self.assertEqual(edit.json()["article"]["selected_theme_id"], theme_a)
                self.assertEqual(edit.json()["article"]["variants"][theme_a]["body_html"], html_a)
                self.assertEqual(edit.json()["article"]["variants"][theme_b]["body_html"], edited_b)
                self.assertEqual(edit.json()["article"]["source_markdown"], "内部源稿保持不变")
                after_edit = client.get(f"{path}/versions").json()
                self.assertEqual(after_edit["active_body_version"]["theme_id"], theme_a)
                self.assertEqual(len(next(item["versions"] for item in after_edit["streams"] if item["kind"] == "body")), 2)

                switch = client.put(path, json={
                    "expected_revision": after_edit["revision"],
                    "selected_theme_id": theme_b,
                })
                self.assertEqual(switch.status_code, 200, switch.text)
                active = client.get(f"{path}/versions").json()["active_body_version"]
                self.assertEqual(active["id"], target["id"])
                self.assertEqual(active["number"], target["number"])
                self.assertEqual(active["theme_id"], theme_b)
                self.assertEqual(active["html_sha256"], hashlib.sha256(edited_b.encode()).hexdigest())

                edited_again = edited_b.replace("非当前主题已手工编辑。", "切换后仍是同一版继续编辑。")
                second_edit = client.put(f"{path}/versions/body/{target['id']}", json={
                    "expected_revision": switch.json()["article"]["revision"],
                    "theme_id": theme_b,
                    "expected_html_sha256": active["html_sha256"],
                    "body_html": edited_again,
                    "client_operation_id": "nonselected-theme-edit-002",
                })
                self.assertEqual(second_edit.status_code, 200, second_edit.text)
                self.assertTrue(second_edit.json()["adopted"])
                self.assertEqual(second_edit.json()["version"]["id"], target["id"])
                self.assertEqual(second_edit.json()["version"]["number"], target["number"])
                self.assertEqual(second_edit.json()["article"]["variants"][theme_b]["body_html"], edited_again)
                self.assertEqual(second_edit.json()["article"]["variants"][theme_a]["body_html"], html_a)
                final_manifest = client.get(f"{path}/versions").json()
                final_versions = next(item["versions"] for item in final_manifest["streams"] if item["kind"] == "body")
                self.assertEqual([(item["id"], item["number"]) for item in final_versions],
                                 [("body_v1__red-white", 1), ("body_v1__graphite-minimal", 2)])
                self.assertEqual(final_manifest["active_body_version"]["id"], target["id"])
                self.assertEqual(final_manifest["active_body_version"]["html_sha256"], hashlib.sha256(edited_again.encode()).hexdigest())

    def test_body_version_edit_receipt_conflicts_noop_and_text_only_html_guard(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        calls = []
        def submit_generation(*args, **kwargs):
            calls.append((args, kwargs))
            raise AssertionError("原位正文编辑不得触发生成")
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            with client_for(root, submit_generation=submit_generation) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "正文保存回执",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                article = client.get(path).json()["article"]
                saved = client.put(path, json={
                    "expected_revision": article["revision"],
                    "title": "固定标题",
                    "source_markdown": "固定 Markdown",
                    "selected_theme_id": "moyu-green",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML.replace('leaf=""', "leaf")}},
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                article = saved.json()["article"]
                original_html = GOOD_HTML.replace('leaf=""', "leaf")
                old_hash = hashlib.sha256(original_html.encode()).hexdigest()
                edit_one = GOOD_HTML.replace("一段保留原文的正文。", "第一轮手工编辑。")
                request_one = {
                    "expected_revision": article["revision"],
                    "theme_id": "moyu-green",
                    "expected_html_sha256": old_hash,
                    "body_html": edit_one,
                    "client_operation_id": "stable-op-001",
                }
                first = client.put(f"{path}/versions/body/body_v1", json=request_one)
                self.assertEqual(first.status_code, 200, first.text)
                first_data = first.json()
                self.assertEqual(first_data["version"]["body_html"], edit_one)
                revision_one = first_data["revision"]

                edit_two = edit_one.replace("第一轮手工编辑。", "第二轮手工编辑。")
                request_two = {
                    "expected_revision": revision_one,
                    "theme_id": "moyu-green",
                    "expected_html_sha256": hashlib.sha256(edit_one.encode()).hexdigest(),
                    "body_html": edit_two,
                    "client_operation_id": "stable-op-002",
                }
                second = client.put(f"{path}/versions/body/body_v1", json=request_two)
                self.assertEqual(second.status_code, 200, second.text)
                self.assertEqual(second.json()["revision"], revision_one + 1)

                replay = client.put(f"{path}/versions/body/body_v1", json=request_one)
                self.assertEqual(replay.status_code, 200, replay.text)
                replay_data = replay.json()
                self.assertTrue(replay_data["operation"]["replayed"])
                self.assertEqual(replay_data["operation"]["committed_html_sha256"], hashlib.sha256(edit_one.encode()).hexdigest())
                self.assertEqual(replay_data["operation"]["committed_revision"], revision_one)
                self.assertEqual(replay_data["revision"], revision_one + 1)
                self.assertEqual(replay_data["version"]["body_html"], edit_two)
                self.assertEqual(replay_data["version"]["html_sha256"], hashlib.sha256(edit_two.encode()).hexdigest())

                reused = dict(request_one)
                reused["body_html"] = request_one["body_html"].replace("第一轮", "不同内容")
                conflict_op = client.put(f"{path}/versions/body/body_v1", json=reused)
                self.assertEqual(conflict_op.status_code, 409, conflict_op.text)
                self.assertEqual(conflict_op.json()["detail"]["revision"], revision_one + 1)
                stale = dict(request_two)
                stale["client_operation_id"] = "stable-op-003"
                stale["expected_revision"] = revision_one
                conflict_revision = client.put(f"{path}/versions/body/body_v1", json=stale)
                self.assertEqual(conflict_revision.status_code, 409, conflict_revision.text)
                self.assertEqual(conflict_revision.json()["detail"]["revision"], revision_one + 1)

                unchanged = dict(request_two)
                unchanged.update({
                    "expected_revision": revision_one + 1,
                    "expected_html_sha256": hashlib.sha256(edit_two.encode()).hexdigest(),
                    "body_html": edit_two,
                    "client_operation_id": "stable-op-noop",
                })
                no_op = client.put(f"{path}/versions/body/body_v1", json=unchanged)
                self.assertEqual(no_op.status_code, 200, no_op.text)
                self.assertEqual(no_op.json()["revision"], revision_one + 1)
                self.assertEqual(no_op.json()["version"]["content_revision"], 2)
                body_versions = next(item["versions"] for item in client.get(f"{path}/versions").json()["streams"] if item["kind"] == "body")
                self.assertEqual([(item["id"], item["number"]) for item in body_versions], [("body_v1", 1)])

                changed_style = edit_two.replace("max-width:100%", "max-width:99%")
                unsafe_edit = dict(unchanged)
                unsafe_edit.update({
                    "body_html": changed_style,
                    "client_operation_id": "stable-op-style",
                })
                rejected = client.put(f"{path}/versions/body/body_v1", json=unsafe_edit)
                self.assertEqual(rejected.status_code, 400, rejected.text)
                changed_image_source = re.sub(
                    r'src="[^"]+"', 'src="https://example.test/another.png"', edit_two, count=1,
                )
                changed_image = dict(unsafe_edit)
                changed_image.update({
                    "body_html": changed_image_source,
                    "client_operation_id": "stable-op-image-source",
                })
                rejected_image_change = client.put(f"{path}/versions/body/body_v1", json=changed_image)
                self.assertEqual(rejected_image_change.status_code, 400, rejected_image_change.text)
                self.assertEqual(client.get(path).json()["article"]["revision"], revision_one + 1)
                self.assertEqual(calls, [])

    def test_body_version_edit_pins_only_visible_history_and_does_not_reuse_hidden_duplicate(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            with client_for(root) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "隐藏重复历史",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                article = client.get(path).json()["article"]
                saved = client.put(path, json={
                    "expected_revision": article["revision"],
                    "title": "固定标题",
                    "source_markdown": "固定来源",
                    "selected_theme_id": "moyu-green",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                record_path = root / "data" / "studio_projects" / f"{project['id']}.json"
                record = json.loads(record_path.read_text(encoding="utf-8"))
                history = record["article"]["version_history"]
                duplicate = json.loads(json.dumps(history["streams"]["body"][0], ensure_ascii=False))
                duplicate.update({"id": "body_v2", "number": 2, "origin": "legacy_duplicate"})
                history["streams"]["body"].append(duplicate)
                record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
                before_get = record_path.read_bytes()
                manifest = client.get(f"{path}/versions").json()
                self.assertEqual(
                    [(item["id"], item["number"]) for item in next(s["versions"] for s in manifest["streams"] if s["kind"] == "body")],
                    [("body_v1", 1)],
                )
                self.assertEqual(record_path.read_bytes(), before_get, "GET不得写入可见身份pin或恢复隐藏历史")

                edited_html = GOOD_HTML.replace("一段保留原文的正文。", "只编辑可见版本。")
                edit = client.put(f"{path}/versions/body/body_v1", json={
                    "expected_revision": saved.json()["article"]["revision"],
                    "theme_id": "moyu-green",
                    "expected_html_sha256": hashlib.sha256(GOOD_HTML.encode()).hexdigest(),
                    "body_html": edited_html,
                    "client_operation_id": "visible-version-only",
                })
                self.assertEqual(edit.status_code, 200, edit.text)
                body_after_edit = next(s["versions"] for s in client.get(f"{path}/versions").json()["streams"] if s["kind"] == "body")
                self.assertEqual([(item["id"], item["number"]) for item in body_after_edit], [("body_v1", 1)])
                hidden_edit = client.put(f"{path}/versions/body/body_v2", json={
                    "expected_revision": edit.json()["revision"],
                    "theme_id": "moyu-green",
                    "expected_html_sha256": hashlib.sha256(GOOD_HTML.encode()).hexdigest(),
                    "body_html": GOOD_HTML.replace("一段保留原文的正文。", "不允许复活隐藏项。"),
                    "client_operation_id": "hidden-version",
                })
                self.assertEqual(hidden_edit.status_code, 404, hidden_edit.text)

                # A future normal save matching a pre-pin hidden hash must create a new
                # visible tail entry instead of reusing/resurrecting hidden body_v2.
                later = client.put(path, json={
                    "expected_revision": edit.json()["revision"],
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(later.status_code, 200, later.text)
                latest = next(s["versions"] for s in client.get(f"{path}/versions").json()["streams"] if s["kind"] == "body")
                self.assertEqual([(item["id"], item["number"]) for item in latest], [("body_v1", 1), ("body_v3", 2)])
                self.assertEqual(client.get(f"{path}/versions/body/body_v3").status_code, 200)

    def test_body_edit_can_target_selected_theme_hidden_by_cross_theme_hash_dedup(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            with client_for(root) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "跨主题同哈希正文编辑",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                initial = client.get(path).json()["article"]
                theme_a, theme_b = "red-white", "graphite-minimal"
                saved = client.put(path, json={
                    "expected_revision": initial["revision"],
                    "title": "共享哈希标题",
                    "source_markdown": "仅保留原始 Markdown 来源",
                    "selected_theme_id": theme_b,
                    "variants": {
                        theme_a: {"body_html": GOOD_HTML},
                        theme_b: {"body_html": GOOD_HTML},
                    },
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                record_path = root / "data" / "studio_projects" / f"{project['id']}.json"
                before_get = record_path.read_bytes()
                manifest = client.get(f"{path}/versions").json()
                self.assertEqual(record_path.read_bytes(), before_get, "active theme别名读取不能写pin")
                body_versions = next(item["versions"] for item in manifest["streams"] if item["kind"] == "body")
                self.assertEqual(len(body_versions), 1, "相同HTML仍只显示一个正文版本")
                active = manifest["active_body_version"]
                self.assertEqual(active["id"], body_versions[0]["id"])
                self.assertEqual(active["theme_id"], theme_b)
                self.assertEqual(active["html_sha256"], hashlib.sha256(GOOD_HTML.encode()).hexdigest())

                edited = GOOD_HTML.replace("一段保留原文的正文。", "对当前主题的手工修改。")
                response = client.put(f"{path}/versions/body/{active['id']}", json={
                    "expected_revision": manifest["revision"],
                    "theme_id": active["theme_id"],
                    "expected_html_sha256": active["html_sha256"],
                    "body_html": edited,
                    "client_operation_id": "cross-theme-active-edit",
                })
                self.assertEqual(response.status_code, 200, response.text)
                result = response.json()
                self.assertTrue(result["adopted"])
                self.assertEqual(result["version"]["id"], active["id"])
                self.assertEqual(result["version"]["theme_id"], theme_b)
                self.assertEqual(result["article"]["variants"][theme_b]["body_html"], edited)
                self.assertEqual(result["article"]["variants"][theme_a]["body_html"], GOOD_HTML)
                self.assertEqual(result["article"]["source_markdown"], "仅保留原始 Markdown 来源")
                preview_restore = client.post(f"{path}/versions/body/{active['id']}/restore", json={
                    "expected_revision": result["revision"], "body_view": "preview",
                })
                self.assertEqual(preview_restore.status_code, 200, preview_restore.text)
                preview_article = preview_restore.json()["article"]
                self.assertEqual(preview_article["selected_theme_id"], theme_b,
                                 "正文预览恢复必须按当前主题选择同一公开版本中的有效layout")
                self.assertEqual(preview_article["variants"][theme_a]["body_html"], GOOD_HTML,
                                 "恢复B主题布局不得改写同版本中A主题的布局引用")
                self.assertEqual(preview_article["variants"][theme_b]["body_html"], edited)
                self.assertEqual(preview_restore.json()["revision"], result["revision"],
                                 "已显示的当前主题layout再次恢复应为幂等无写入")
                after = client.get(f"{path}/versions").json()
                self.assertEqual(after["active_body_version"]["id"], active["id"])
                self.assertEqual(after["active_body_version"]["theme_id"], theme_b)
                after_versions = next(item["versions"] for item in after["streams"] if item["kind"] == "body")
                self.assertEqual([(item["id"], item["number"]) for item in after_versions],
                                 [(active["id"], active["number"])])
                selected_other_theme = client.put(path, json={
                    "expected_revision": after["revision"],
                    "selected_theme_id": theme_a,
                })
                self.assertEqual(selected_other_theme.status_code, 200, selected_other_theme.text)
                switched = client.get(f"{path}/versions").json()["active_body_version"]
                self.assertEqual(switched["id"], active["id"])
                self.assertEqual(switched["theme_id"], theme_a)
                self.assertEqual(switched["html_sha256"], hashlib.sha256(GOOD_HTML.encode()).hexdigest())

    def test_body_edit_pins_new_normal_version_before_editing_it_to_existing_hash(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            with client_for(Path(temporary)) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "后续新增版继续原位编辑",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                initial = client.get(path).json()["article"]
                theme = "moyu-green"
                saved = client.put(path, json={
                    "expected_revision": initial["revision"],
                    "title": "后续新增版",
                    "source_markdown": "真实来源原文保持不变",
                    "selected_theme_id": theme,
                    "variants": {theme: {"body_html": GOOD_HTML}},
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                first_edit = GOOD_HTML.replace("一段保留原文的正文。", "首个版本的手工文字。")
                first = client.put(f"{path}/versions/body/body_v1", json={
                    "expected_revision": saved.json()["article"]["revision"],
                    "theme_id": theme,
                    "expected_html_sha256": hashlib.sha256(GOOD_HTML.encode()).hexdigest(),
                    "body_html": first_edit,
                    "client_operation_id": "first-version-edit",
                })
                self.assertEqual(first.status_code, 200, first.text)
                new_html = GOOD_HTML.replace("一段保留原文的正文。", "后来重新排版的正文。")
                normal_save = client.put(path, json={
                    "expected_revision": first.json()["revision"],
                    "variants": {theme: {"body_html": new_html}},
                })
                self.assertEqual(normal_save.status_code, 200, normal_save.text)
                manifest = client.get(f"{path}/versions").json()
                versions = next(item["versions"] for item in manifest["streams"] if item["kind"] == "body")
                new_version = next(item for item in versions if item["html_sha256"] == hashlib.sha256(new_html.encode()).hexdigest())
                self.assertNotEqual(new_version["id"], "body_v1")
                self.assertGreaterEqual(new_version["number"], 2)

                # Turn an older same-theme version into the current version's
                # HTML. Both stable IDs remain visible, so the adopted pointer
                # must disambiguate them across a normal article PUT.
                first_version = client.get(f"{path}/versions/body/body_v1").json()
                old_first_hash = first_version["snapshot"]["layouts"][0]["html_sha256"]
                merge_hash_edit = client.put(f"{path}/versions/body/body_v1", json={
                    "expected_revision": manifest["revision"],
                    "theme_id": theme,
                    "expected_html_sha256": old_first_hash,
                    "body_html": new_html,
                    "client_operation_id": "older-version-to-current-hash",
                })
                self.assertEqual(merge_hash_edit.status_code, 200, merge_hash_edit.text)
                self.assertFalse(merge_hash_edit.json()["adopted"])
                duplicate_manifest = client.get(f"{path}/versions").json()
                duplicate_versions = next(item["versions"] for item in duplicate_manifest["streams"]
                                          if item["kind"] == "body")
                self.assertEqual([item["id"] for item in duplicate_versions], ["body_v1", new_version["id"]])
                self.assertEqual(duplicate_manifest["active_body_version"]["id"], new_version["id"])

                title_update = client.put(path, json={
                    "expected_revision": duplicate_manifest["revision"],
                    "title": "标题来源更新，但当前排版身份保留",
                })
                self.assertEqual(title_update.status_code, 200, title_update.text)
                after_title = client.get(f"{path}/versions").json()
                self.assertEqual(after_title["active_body_version"]["id"], new_version["id"])
                self.assertEqual(after_title["active_body_version"]["html_sha256"], hashlib.sha256(new_html.encode()).hexdigest())

                edited_new_html = new_html.replace("后来重新排版的正文。", "新版本内直接修改成旧版文字。")
                second_edit = client.put(f"{path}/versions/body/{new_version['id']}", json={
                    "expected_revision": after_title["revision"],
                    "theme_id": theme,
                    "expected_html_sha256": new_version["html_sha256"],
                    "body_html": edited_new_html,
                    "client_operation_id": "new-version-edit-to-existing-hash",
                })
                self.assertEqual(second_edit.status_code, 200, second_edit.text)
                self.assertTrue(second_edit.json()["adopted"])
                self.assertEqual(second_edit.json()["version"]["id"], new_version["id"])
                self.assertEqual(second_edit.json()["version"]["number"], new_version["number"])
                self.assertEqual(second_edit.json()["version"]["html_sha256"], hashlib.sha256(edited_new_html.encode()).hexdigest())
                self.assertEqual(second_edit.json()["article"]["variants"][theme]["body_html"], edited_new_html)
                first_after = client.get(f"{path}/versions/body/body_v1").json()
                first_layout_after = first_after["snapshot"]["layouts"][0]
                self.assertEqual(first_layout_after["body_html"], new_html)
                self.assertEqual(first_layout_after["html_sha256"], hashlib.sha256(new_html.encode()).hexdigest())
                final = client.get(f"{path}/versions").json()
                final_versions = next(item["versions"] for item in final["streams"] if item["kind"] == "body")
                self.assertEqual([(item["id"], item["number"]) for item in final_versions],
                                 [("body_v1", 1), (new_version["id"], new_version["number"])])

    def test_body_restore_can_select_an_existing_same_source_version_without_duplicate_history(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            with client_for(Path(temporary)) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "正文同源版本选择",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                initial = client.get(path).json()["article"]
                first = client.put(path, json={
                    "expected_revision": initial["revision"],
                    "title": "同一标题",
                    "source_markdown": "相同 Markdown",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(first.status_code, 200, first.text)
                second = client.put(path, json={
                    "expected_revision": first.json()["article"]["revision"],
                    "variants": {"moyu-green": {"body_html": SECOND_GOOD_HTML}},
                })
                self.assertEqual(second.status_code, 200, second.text)
                second_article = second.json()["article"]
                versions_before = client.get(f"{path}/versions").json()["streams"][2]["versions"]
                self.assertEqual(len(versions_before), 2)
                self.assertEqual(next(item["id"] for item in versions_before if item["layout_active"]), "body_v2")

                selected = client.post(f"{path}/versions/body/body_v2/restore", json={
                    "expected_revision": second_article["revision"],
                    "body_view": "source",
                })
                self.assertEqual(selected.status_code, 200, selected.text)
                selected_article = selected.json()["article"]
                self.assertEqual(selected_article["revision"], second_article["revision"] + 1)
                self.assertEqual(selected_article["source_markdown"], "相同 Markdown")
                self.assertEqual(selected_article["variants"]["moyu-green"]["body_html"], SECOND_GOOD_HTML)
                versions_after = client.get(f"{path}/versions").json()["streams"][2]["versions"]
                self.assertEqual(len(versions_after), 2)
                self.assertEqual(next(item["id"] for item in versions_after if item["layout_active"]), "body_v2")

                repeated = client.post(f"{path}/versions/body/body_v2/restore", json={
                    "expected_revision": selected_article["revision"],
                    "body_view": "source",
                })
                self.assertEqual(repeated.status_code, 200, repeated.text)
                self.assertEqual(repeated.json()["revision"], selected_article["revision"])

    def test_title_and_cover_restore_keep_other_fields_and_reuse_existing_versions(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            with client_for(Path(temporary)) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "标题与封面恢复",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                initial = client.get(path).json()["article"]
                first = client.put(path, json={
                    "expected_revision": initial["revision"],
                    "title": "标题甲",
                    "source_markdown": "正文不变",
                    "cover_variants": [{"asset_id": "mat_cover"}],
                })
                self.assertEqual(first.status_code, 200, first.text)
                first_article = first.json()["article"]
                first_cover_id = first_article["cover_variants"][0]["id"]
                second = client.put(path, json={
                    "expected_revision": first_article["revision"],
                    "title": "标题乙",
                    "cover_variants": [{"result_id": "res_cover"}],
                })
                self.assertEqual(second.status_code, 200, second.text)
                second_article = second.json()["article"]
                second_cover_id = next(item["id"] for item in second_article["cover_variants"]
                                       if item.get("result_id") == "res_cover")
                selected_second = client.put(path, json={
                    "expected_revision": second_article["revision"],
                    "selected_cover_variant_id": second_cover_id,
                })
                self.assertEqual(selected_second.status_code, 200, selected_second.text)
                selected_article = selected_second.json()["article"]

                title_restore = client.post(f"{path}/versions/title/title_v1/restore", json={
                    "expected_revision": selected_article["revision"],
                })
                self.assertEqual(title_restore.status_code, 200, title_restore.text)
                after_title = title_restore.json()["article"]
                self.assertEqual(after_title["title"], "标题甲")
                self.assertEqual(after_title["source_markdown"], "正文不变")
                self.assertEqual(after_title["selected_cover_variant_id"], second_cover_id)
                title_versions = client.get(f"{path}/versions").json()["streams"][0]["versions"]
                self.assertEqual(len(title_versions), 2)
                self.assertTrue(title_versions[0]["active"])

                cover_restore = client.post(f"{path}/versions/cover/cover_v1/restore", json={
                    "expected_revision": after_title["revision"],
                })
                self.assertEqual(cover_restore.status_code, 200, cover_restore.text)
                after_cover = cover_restore.json()["article"]
                self.assertEqual(after_cover["title"], "标题甲")
                self.assertEqual(after_cover["source_markdown"], "正文不变")
                self.assertEqual(after_cover["selected_cover_variant_id"], first_cover_id)
                cover_versions = client.get(f"{path}/versions").json()["streams"][1]["versions"]
                self.assertEqual(len(cover_versions), 2)
                self.assertTrue(cover_versions[0]["active"])

    def test_legacy_article_history_is_derived_read_only_then_backfilled_on_first_write(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            with client_for(root) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "旧记录迁移",
                }).json()["project"]
                record_path = root / "data" / "studio_projects" / f"{project['id']}.json"
                record = json.loads(record_path.read_text(encoding="utf-8"))
                article = record["article"]
                article["title"] = "当前标题"
                article["source_markdown"] = "旧正文"
                article["source_sha256"] = importlib.import_module("studio_articles").article_source_sha256(
                    "当前标题", "旧正文",
                )
                article["title_variants"] = {
                    "legacy_candidate": {
                        "title": "旧候选标题",
                        "source_sha256": importlib.import_module("studio_articles").article_source_sha256(
                            "旧候选标题", "旧正文",
                        ),
                    },
                }
                article["selected_title_variant_id"] = "legacy_candidate"
                record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

                path = f"/api/studio/articles/{project['id']}"
                derived = client.get(f"{path}/versions")
                self.assertEqual(derived.status_code, 200, derived.text)
                titles = derived.json()["streams"][0]["versions"]
                self.assertEqual([item["origin"] for item in titles], ["legacy", "legacy"])
                self.assertTrue(all(item["created_at"] is None for item in titles))
                untouched = json.loads(record_path.read_text(encoding="utf-8"))
                self.assertNotIn("version_history", untouched["article"])

                saved = client.put(path, json={
                    "expected_revision": record["revision"],
                    "source_markdown": "新正文",
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                persisted = json.loads(record_path.read_text(encoding="utf-8"))["article"]["version_history"]
                self.assertEqual(persisted["schema_version"], 1)
                self.assertEqual(len(persisted["streams"]["title"]), 2)
                self.assertEqual(len(persisted["streams"]["body"]), 1)
                self.assertEqual(persisted["streams"]["body"][0]["origin"], "legacy")
                # Editing only the internal source does not create a visible
                # HTML body version or a second raw history event.
                self.assertEqual(client.get(f"{path}/versions").json()["streams"][2]["versions"], [])

    def test_title_history_reuses_trimmed_title_across_source_and_candidate_ids(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            with client_for(root) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "标题版本去重",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                article = client.get(path).json()["article"]
                first = client.put(path, json={
                    "expected_revision": article["revision"],
                    "title": "同名标题",
                    "source_markdown": "稿件一",
                })
                self.assertEqual(first.status_code, 200, first.text)
                first_article = first.json()["article"]
                record_path = root / "data" / "studio_projects" / f"{project['id']}.json"
                first_history = json.loads(record_path.read_text(encoding="utf-8"))["article"]["version_history"]
                original_source_hash = first_history["streams"]["title"][0]["snapshot"]["source_sha256"]
                self.assertEqual(original_source_hash, importlib.import_module("studio_articles").article_source_sha256(
                    "同名标题", "稿件一",
                ))

                second = client.put(path, json={
                    "expected_revision": first_article["revision"],
                    "title": " 同名标题 ",
                    "source_markdown": "稿件二",
                    "title_variants": {"title_candidate_second": {"title": "同名标题"}},
                })
                self.assertEqual(second.status_code, 200, second.text)
                listed = client.get(f"{path}/versions").json()["streams"][0]["versions"]
                self.assertEqual(len(listed), 1)
                self.assertEqual(listed[0]["id"], "title_v1")
                self.assertTrue(listed[0]["active"])
                persisted = json.loads(record_path.read_text(encoding="utf-8"))["article"]["version_history"]
                self.assertEqual(len(persisted["streams"]["title"]), 1)
                self.assertEqual(persisted["streams"]["title"][0]["snapshot"]["source_sha256"], original_source_hash)

                third = client.put(path, json={
                    "expected_revision": second.json()["article"]["revision"],
                    "title": "同名标题！",
                })
                self.assertEqual(third.status_code, 200, third.text)
                before_restore = client.get(f"{path}/versions").json()["streams"][0]["versions"]
                self.assertEqual([item["id"] for item in before_restore], ["title_v1", "title_v2"])
                self.assertEqual([item["label"] for item in before_restore], ["同名标题", "同名标题！"])
                restored = client.post(f"{path}/versions/title/title_v1/restore", json={
                    "expected_revision": third.json()["article"]["revision"],
                })
                self.assertEqual(restored.status_code, 200, restored.text)
                after_restore = client.get(f"{path}/versions").json()["streams"][0]["versions"]
                self.assertEqual([item["id"] for item in after_restore], ["title_v1", "title_v2"])
                self.assertTrue(after_restore[0]["active"])
                persisted_after_restore = json.loads(record_path.read_text(encoding="utf-8"))["article"]["version_history"]
                self.assertEqual(persisted_after_restore["streams"]["title"][0]["snapshot"]["source_sha256"], original_source_hash)

    def test_version_manifest_has_safe_public_media_and_short_layout_previews(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            with client_for(root) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "历史预览摘要",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                article = client.get(path).json()["article"]
                source = "正文内容，" * 30
                long_layout_text = "布局字" * 100
                long_layout_html = f'<section><p><span leaf="">{long_layout_text}</span></p></section>'
                saved = client.put(path, json={
                    "expected_revision": article["revision"],
                    "title": "预览摘要",
                    "source_markdown": source,
                    "selected_theme_id": "red-white",
                    "cover_variants": [{"asset_id": "mat_cover"}],
                    "variants": {
                        "moyu-green": {"body_html": GOOD_HTML},
                        "red-white": {"body_html": SECOND_GOOD_HTML},
                        "olive-journal": {"body_html": long_layout_html},
                    },
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                versions_response = client.get(f"{path}/versions")
                self.assertEqual(versions_response.status_code, 200, versions_response.text)
                manifest = versions_response.json()
                cover = manifest["streams"][1]["versions"][0]
                self.assertEqual(cover["public_media"], {
                    "url": "/api/materials/mat_cover", "name": "cover.png",
                    "mime": "image/png", "available": True,
                })
                body_versions = manifest["streams"][2]["versions"]
                self.assertEqual([item["number"] for item in body_versions], [1, 2, 3])
                self.assertTrue(all("source_excerpt" not in item for item in body_versions))
                body = next(item for item in body_versions if item["preview_theme_id"] == "red-white")
                self.assertEqual(body["layout_excerpt"], "另一个真实主题结构 同一来源的第二种排版。")
                serialized = json.dumps(manifest, ensure_ascii=False)
                self.assertNotIn("body_html", serialized)
                self.assertNotIn('"path"', serialized)

                record_path = root / "data" / "studio_projects" / f"{project['id']}.json"
                record = json.loads(record_path.read_text(encoding="utf-8"))
                record["article"]["selected_theme_id"] = "olive-journal"
                record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
                long_preview = next(
                    item for item in client.get(f"{path}/versions").json()["streams"][2]["versions"]
                    if item["preview_theme_id"] == "olive-journal"
                )
                self.assertEqual(long_preview["layout_excerpt"], long_layout_text[:180])
                self.assertEqual(len(long_preview["layout_excerpt"]), 180)

                digest = record["article"]["variants"]["olive-journal"]["html_sha256"]
                layout_path = root / record["article"]["variants"]["olive-journal"]["path"]
                layout_path.write_text(
                    '<section><p><span leaf="">内容已改变但仍是安全HTML</span></p></section>',
                    encoding="utf-8",
                )
                stat = layout_path.stat()
                import os
                os.utime(layout_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
                invalidated = next(
                    item for item in client.get(f"{path}/versions").json()["streams"][2]["versions"]
                    if item["id"] == "body_v1__olive-journal"
                )
                self.assertIsNone(invalidated["preview_theme_id"])
                self.assertEqual(invalidated["layout_excerpt"], "")
                self.assertEqual(digest, record["article"]["variants"]["olive-journal"]["html_sha256"])

                unsafe_html = '<section><script>不安全内容</script><p><span leaf="">错误摘要</span></p></section>'
                unsafe_digest = hashlib.sha256(unsafe_html.encode("utf-8")).hexdigest()
                unsafe_path = root / "assets" / "output" / "text" / "articles" / f"{unsafe_digest}.html"
                unsafe_path.parent.mkdir(parents=True, exist_ok=True)
                unsafe_path.write_text(unsafe_html, encoding="utf-8")
                record = json.loads(record_path.read_text(encoding="utf-8"))
                record["article"]["selected_theme_id"] = "graphite-minimal"
                record["article"]["version_history"]["streams"]["body"][0]["snapshot"]["layouts"].append({
                    "theme_id": "graphite-minimal",
                    "html_sha256": unsafe_digest,
                    "path": unsafe_path.relative_to(root).as_posix(),
                    "source_sha256": record["article"]["source_sha256"],
                    "catalog_fingerprint": "fixture-catalog",
                })
                record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
                fallback = next(
                    item for item in client.get(f"{path}/versions").json()["streams"][2]["versions"]
                    if item["id"] == "body_v1__graphite-minimal"
                )
                self.assertIsNone(fallback["preview_theme_id"])
                self.assertEqual(fallback["layout_excerpt"], "")
                record = json.loads(record_path.read_text(encoding="utf-8"))
                layouts = record["article"]["version_history"]["streams"]["body"][0]["snapshot"]["layouts"]
                record["article"]["version_history"]["streams"]["body"][0]["snapshot"]["layouts"] = [layouts[-1]]
                record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
                unavailable = client.get(f"{path}/versions").json()["streams"][2]["versions"][0]
                self.assertEqual(unavailable["id"], "body_v1")
                self.assertIsNone(unavailable["preview_theme_id"])
                self.assertEqual(unavailable["layout_excerpt"], "")

    def test_legacy_title_manifest_deduplicates_without_persisting_or_renumbering(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            with client_for(root) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "旧标题重复",
                }).json()["project"]
                record_path = root / "data" / "studio_projects" / f"{project['id']}.json"
                record = json.loads(record_path.read_text(encoding="utf-8"))
                article = record["article"]
                article["title"] = " 标题 "
                article["source_markdown"] = "正文"
                module = importlib.import_module("studio_articles")
                article["source_sha256"] = module.article_source_sha256(" 标题 ", "正文")
                article["title_variants"] = {
                    "legacy_title_a": {
                        "title": "标题", "source_sha256": module.article_source_sha256("标题", "旧正文A"),
                    },
                    "legacy_title_b": {
                        "title": " 标题 ", "source_sha256": module.article_source_sha256(" 标题 ", "旧正文B"),
                    },
                }
                article["selected_title_variant_id"] = "legacy_title_b"
                record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
                response = client.get(f"/api/studio/articles/{project['id']}/versions")
                self.assertEqual(response.status_code, 200, response.text)
                titles = response.json()["streams"][0]["versions"]
                self.assertEqual(len(titles), 1)
                self.assertEqual(titles[0]["id"], "title_v3")
                self.assertTrue(titles[0]["active"])
                untouched = json.loads(record_path.read_text(encoding="utf-8"))
                self.assertNotIn("version_history", untouched["article"])
                self.assertEqual(list(untouched["article"]["title_variants"]), [
                    "legacy_title_a", "legacy_title_b",
                ])
                self.assertEqual(untouched["revision"], record["revision"])

    def test_generic_media_refs_preserve_all_supported_managed_kinds(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            with client_for(Path(temporary)) as client:
                project = client.post("/api/studio/projects", json={"module": "article", "name": "媒体引用"}).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                article = client.get(path).json()["article"]
                saved = client.put(path, json={
                    "expected_revision": article["revision"],
                    "media_refs": [
                        {"asset_id": "mat_cover"},
                        {"result_id": "res_cover"},
                        {"asset_id": "mat_video"},
                        {"result_id": "res_audio"},
                        {"asset_id": "mat_text"},
                        {"result_id": "res_text"},
                    ],
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                refs = saved.json()["article"]["media_refs"]
                self.assertEqual({item["kind"] for item in refs}, {"image", "video", "audio", "text"})
                self.assertEqual(len(refs), 6)
                wrong_cover = client.put(path, json={
                    "expected_revision": saved.json()["article"]["revision"],
                    "cover_variants": [{"asset_id": "mat_video"}],
                })
                self.assertEqual(wrong_cover.status_code, 400)

    def test_article_generation_uses_server_snapshot_and_requires_explicit_purpose(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            submit_calls = []
            poll_calls = []

            def submit(project_id, payload, article_snapshot):
                from fastapi import HTTPException

                requested_revision = article_snapshot.get("requested_revision")
                if requested_revision is not None and requested_revision != article_snapshot["accepted_revision"]:
                    raise HTTPException(status_code=409, detail="文章已更新，请重新读取后再生成。")
                submit_calls.append((project_id, payload, article_snapshot))
                return {"run_id": "run_fixture", "status": "queued", "slot": payload["slot"]}

            def poll(project_id, run_id):
                poll_calls.append((project_id, run_id))
                return {"run_id": run_id, "status": "processing", "slot": "image"}

            with client_for(Path(temporary), submit_generation=submit, get_generation=poll) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "生成关联",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                article = client.get(path).json()["article"]
                response = client.post(f"{path}/generations", json={
                    "slot": "image", "purpose": "cover", "output_node_id": "cover-output",
                    "client_operation_id": "article-op-1", "base_revision": article["revision"],
                    "request": {"prompt": "受限测试提示词"},
                })
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["generation"]["run_id"], "run_fixture")
                project_id, submitted, accepted = submit_calls[0]
                self.assertEqual(project_id, project["id"])
                self.assertEqual(submitted["purpose"], "cover")
                self.assertEqual(accepted["accepted_revision"], article["revision"])
                self.assertEqual(accepted["source_hash"], article["source_sha256"])

                omitted_purpose = client.post(f"{path}/generations", json={
                    "slot": "image", "output_node_id": "cover-output",
                    "client_operation_id": "article-op-2",
                })
                self.assertEqual(omitted_purpose.status_code, 422)
                wrong_cover_slot = client.post(f"{path}/generations", json={
                    "slot": "video", "purpose": "cover", "output_node_id": "video-output",
                    "client_operation_id": "article-op-3",
                })
                self.assertEqual(wrong_cover_slot.status_code, 400)
                self.assertEqual(len(submit_calls), 1)

                stale = client.post(f"{path}/generations", json={
                    "slot": "image", "purpose": "illustration", "output_node_id": "cover-output",
                    "client_operation_id": "article-op-4", "base_revision": article["revision"] + 1,
                })
                self.assertEqual(stale.status_code, 409)
                self.assertEqual(len(submit_calls), 1)

                polled = client.get(f"{path}/generations/run_fixture")
                self.assertEqual(polled.status_code, 200, polled.text)
                self.assertEqual(poll_calls, [(project["id"], "run_fixture")])

    def test_article_settings_uses_real_agent_commands_and_shared_three_argument_run(self):
        """文章配置图走标准 Agent 命令与 HeadlessCanvas，不需要自建命令路由。"""
        import copy
        import threading
        import time

        from canvas_agent import create_agent_router
        from canvas_core.headless_canvas import HeadlessCanvas
        from canvas_core.hypit_config import validate_hypit_settings_canvas
        from canvas_core.json_store import read_json, write_json
        from project_storage import ProjectStorage
        from studio_hypit_canvas import HypitSettingsCanvasService, create_hypit_settings_canvas_router

        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            canvas_path = root / "data" / "article-settings.json"
            canvas_path.parent.mkdir(parents=True, exist_ok=True)
            lock = threading.RLock()
            storage = ProjectStorage(root / "project-storage")
            storage.ensure_layout()

            def load_canvas(canvas_id):
                if canvas_id != "article-settings" or not canvas_path.is_file():
                    raise FileNotFoundError(canvas_id)
                return read_json(canvas_path)

            def save_canvas(canvas, *, increment_revision=True, touch_updated_at=True):
                with lock:
                    value = copy.deepcopy(canvas)
                    try:
                        current = read_json(canvas_path) if canvas_path.is_file() else None
                    except OSError:
                        current = None
                    if increment_revision and current:
                        value["revision"] = int(current.get("revision") or 1) + 1
                    if touch_updated_at:
                        value["updated_at"] = int(time.time() * 1000)
                    write_json(canvas_path, value)
                    return copy.deepcopy(value)

            service = HypitSettingsCanvasService(
                load_canvas=load_canvas,
                save_canvas=save_canvas,
                lock=lock,
                load_legacy_settings=lambda: None,
                backup_legacy_settings=lambda _record: None,
                migrate_legacy_settings=lambda _defaults, _canvas_id: {},
                validate_canvas=validate_hypit_settings_canvas,
                test_statuses=lambda _canvas_id, _canvas: {},
                broadcast_canvas_updated=lambda *_args: None,
                now_ms=lambda: int(time.time() * 1000),
                canvas_id="article-settings",
                module_id="article",
                migrate_legacy=False,
            )

            def load_article_canvas(canvas_id):
                if canvas_id != "article-settings":
                    raise FileNotFoundError(canvas_id)
                return service.ensure_canvas()

            run_calls = []

            async def submit_run(canvas, node, request_id):
                # 这是 HeadlessCanvas 唯一的既有运行回调：始终为 (canvas, node, request_id)。
                run_calls.append((canvas["id"], node["id"], request_id))
                task = storage.create_canvas_task({
                    "id": "article-node-run-fixture",
                    "canvas_id": canvas["id"],
                    "node_id": node["id"],
                    "kind": "studio_node_run",
                    "status": "succeeded",
                    "result": {"output_kind": "image", "media": []},
                })
                return {"task_ids": [task["id"]], "tasks": [{"id": task["id"], "status": task["status"]}]}

            async def cancel_run(_canvas, _node, _task_id):
                return None

            executor = HeadlessCanvas(
                load_canvas=load_article_canvas,
                save_canvas=service.save_agent_canvas,
                lock=lock,
                submit_run=submit_run,
                cancel_run=cancel_run,
                validate_model=lambda *_args: {"runnable": True, "parameters": {}, "family_id": "fixture"},
            )
            app = FastAPI()
            app.include_router(create_hypit_settings_canvas_router(service=service, include_test_routes=False))
            app.include_router(create_agent_router(
                root / "agent",
                load_article_canvas,
                executor=executor,
            ))

            with TestClient(app) as client:
                initial = client.get("/api/studio/articles/settings-canvas")
                self.assertEqual(initial.status_code, 200, initial.text)
                self.assertEqual(initial.json()["id"], "article-settings")
                self.assertEqual(initial.json()["canvas"]["nodes"], [])

                created = client.post("/api/agent/canvases/article-settings/commands", json={
                    "request_id": "article-create-image-node",
                    "action": "create_node",
                    "args": {"kind": "image", "title": "文章插图", "provider_id": "fixture",
                             "model": "image-fixture", "parameters": {}},
                })
                self.assertEqual(created.status_code, 200, created.text)
                command = created.json()
                deadline = time.monotonic() + 3
                while command.get("status") not in {"succeeded", "failed"} and time.monotonic() < deadline:
                    time.sleep(0.01)
                    command = client.get(f"/api/agent/canvases/article-settings/commands/{command['id']}").json()
                self.assertEqual(command["status"], "succeeded", command)
                node_id = command["result"]["node_id"]

                updated = client.post("/api/agent/canvases/article-settings/commands", json={
                    "request_id": "article-update-image-node",
                    "action": "update_node",
                    "args": {"node_id": node_id, "text": "本次测试提示词", "x": 160, "y": 80},
                })
                self.assertEqual(updated.status_code, 200, updated.text)
                command = updated.json()
                deadline = time.monotonic() + 3
                while command.get("status") not in {"succeeded", "failed"} and time.monotonic() < deadline:
                    time.sleep(0.01)
                    command = client.get(f"/api/agent/canvases/article-settings/commands/{command['id']}").json()
                self.assertEqual(command["status"], "succeeded", command)
                self.assertEqual(command["result"]["node"]["promptDraftText"], "本次测试提示词")

                run = client.post("/api/agent/canvases/article-settings/commands", json={
                    "request_id": "article-run-image-node",
                    "action": "run_node",
                    "args": {"node_id": node_id},
                })
                self.assertEqual(run.status_code, 200, run.text)
                command = run.json()
                deadline = time.monotonic() + 3
                while command.get("status") not in {"succeeded", "failed"} and time.monotonic() < deadline:
                    time.sleep(0.01)
                    command = client.get(f"/api/agent/canvases/article-settings/commands/{command['id']}").json()
                self.assertEqual(command["status"], "succeeded", command)
                self.assertEqual(run_calls, [("article-settings", node_id, "article-run-image-node")])
                self.assertEqual(command["result"]["task_ids"], ["article-node-run-fixture"])
                stored_task = storage.get_canvas_task("article-node-run-fixture")
                self.assertEqual(stored_task["canvas_id"], "article-settings")

    def test_title_and_source_changes_preserve_safe_layout_and_revision_conflict(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            with client_for(Path(temporary)) as client:
                project = client.post("/api/studio/projects", json={"module": "article", "name": "并发文章"}).json()["project"]
                first = client.get(f"/api/studio/articles/{project['id']}").json()["article"]
                saved = client.put(f"/api/studio/articles/{project['id']}", json={
                    "expected_revision": first["revision"],
                    "title": "标题一",
                    "source_markdown": "正文一",
                    "selected_theme_id": "moyu-green",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                }).json()["article"]
                original_layout = saved["variants"]["moyu-green"]
                original_digest = original_layout["source_sha256"]

                title_change = client.put(f"/api/studio/articles/{project['id']}", json={
                    "expected_revision": saved["revision"],
                    "title": "标题二",
                })
                self.assertEqual(title_change.status_code, 200, title_change.text)
                titled = title_change.json()["article"]
                titled_layout = titled["variants"]["moyu-green"]
                self.assertTrue(titled_layout["valid"])
                self.assertTrue(titled_layout["available"])
                self.assertFalse(titled_layout["source_matches"])
                self.assertTrue(titled_layout["catalog_matches"])
                self.assertEqual(titled_layout["source_sha256"], original_digest)
                self.assertEqual(titled_layout["html_sha256"], original_layout["html_sha256"])
                self.assertEqual(titled_layout["body_html"], GOOD_HTML)

                next_save = client.put(f"/api/studio/articles/{project['id']}", json={
                    "expected_revision": titled["revision"],
                    "source_markdown": "正文二",
                })
                self.assertEqual(next_save.status_code, 200, next_save.text)
                current = next_save.json()["article"]
                layout_after_source_change = current["variants"]["moyu-green"]
                self.assertTrue(layout_after_source_change["valid"])
                self.assertTrue(layout_after_source_change["available"])
                self.assertFalse(layout_after_source_change["source_matches"])
                self.assertTrue(layout_after_source_change["catalog_matches"])
                self.assertEqual(layout_after_source_change["source_sha256"], original_digest)
                self.assertEqual(layout_after_source_change["body_html"], GOOD_HTML)
                conflict = client.put(f"/api/studio/articles/{project['id']}", json={
                    "expected_revision": titled["revision"],
                    "source_markdown": "旧页面覆盖",
                })
                self.assertEqual(conflict.status_code, 409)
                reread = client.get(f"/api/studio/articles/{project['id']}").json()["article"]
                self.assertEqual(reread["source_markdown"], "正文二")

    def test_unsafe_html_rejected_atomically_without_losing_source(self):
        unsafe = (
            '<section><script>alert(1)</script></section>',
            '<section><p onclick="run()"><span leaf="">正文</span></p></section>',
            '<section><img src="file:///Users/private/photo.png"></section>',
            '<section><img src="/Users/private/photo.png"></section>',
            '<section><img src="https://example.test/x.png" style="background:url(javascript:alert(1))"></section>',
            '<section class="unsafe"><p><span leaf="">正文</span></p></section>',
        )
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            with client_for(Path(temporary)) as client:
                project = client.post("/api/studio/projects", json={"module": "article", "name": "安全测试"}).json()["project"]
                initial = client.get(f"/api/studio/articles/{project['id']}").json()["article"]
                saved = client.put(f"/api/studio/articles/{project['id']}", json={
                    "expected_revision": initial["revision"],
                    "source_markdown": "原文必须保留",
                }).json()["article"]
                for fragment in unsafe:
                    response = client.put(f"/api/studio/articles/{project['id']}", json={
                        "expected_revision": saved["revision"],
                        "source_markdown": "不应随恶意HTML提交",
                        "variants": {"moyu-green": {"body_html": fragment}},
                    })
                    self.assertEqual(response.status_code, 400, fragment)
                    current = client.get(f"/api/studio/articles/{project['id']}").json()["article"]
                    self.assertEqual(current["source_markdown"], "原文必须保留")

    def test_corrupt_stored_html_is_not_exposed_by_article_get(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            with client_for(root) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "排版读取安全测试",
                }).json()["project"]
                path = f"/api/studio/articles/{project['id']}"
                initial = client.get(path).json()["article"]
                saved = client.put(path, json={
                    "expected_revision": initial["revision"],
                    "source_markdown": "安全原文",
                    "selected_theme_id": "moyu-green",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                })
                self.assertEqual(saved.status_code, 200, saved.text)

                unsafe_html = '<section><script>alert(1)</script></section>'
                unsafe_digest = hashlib.sha256(unsafe_html.encode("utf-8")).hexdigest()
                unsafe_path = root / "assets" / "output" / "text" / "articles" / f"{unsafe_digest}.html"
                unsafe_path.parent.mkdir(parents=True, exist_ok=True)
                unsafe_path.write_text(unsafe_html, encoding="utf-8")

                record_path = root / "data" / "studio_projects" / f"{project['id']}.json"
                record = json.loads(record_path.read_text(encoding="utf-8"))
                raw_variant = record["article"]["variants"]["moyu-green"]
                raw_variant["path"] = unsafe_path.relative_to(root).as_posix()
                raw_variant["html_sha256"] = unsafe_digest
                record_path.write_text(json.dumps(record), encoding="utf-8")

                response = client.get(path)
                self.assertEqual(response.status_code, 200, response.text)
                variant = response.json()["article"]["variants"]["moyu-green"]
                self.assertFalse(variant["valid"])
                self.assertFalse(variant["available"])
                self.assertEqual(variant["body_html"], "")
                self.assertNotIn("alert(1)", response.text)

    def test_invalid_theme_unknown_id_and_corrupt_record_are_safe(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            with client_for(root) as client:
                project = client.post("/api/studio/projects", json={"module": "article", "name": "边界测试"}).json()["project"]
                unknown = client.get("/api/studio/articles/../outside")
                self.assertIn(unknown.status_code, {400, 404})
                current = client.get(f"/api/studio/articles/{project['id']}").json()["article"]
                invalid = client.put(f"/api/studio/articles/{project['id']}", json={
                    "expected_revision": current["revision"],
                    "selected_theme_id": "unknown-theme",
                })
                self.assertEqual(invalid.status_code, 400)
                record = root / "data" / "studio_projects" / f"{project['id']}.json"
                record.write_bytes(b"{corrupt")
                response = client.get(f"/api/studio/articles/{project['id']}")
                self.assertEqual(response.status_code, 500)
                self.assertEqual(record.read_bytes(), b"{corrupt")

    def test_delete_archives_article_record_but_keeps_immutable_html_asset(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            with client_for(root) as client:
                project = client.post("/api/studio/projects", json={"module": "article", "name": "归档测试"}).json()["project"]
                article = client.get(f"/api/studio/articles/{project['id']}").json()["article"]
                saved = client.put(f"/api/studio/articles/{project['id']}", json={
                    "expected_revision": article["revision"],
                    "source_markdown": "原文",
                    "variants": {"moyu-green": {"body_html": GOOD_HTML}},
                }).json()["article"]
                record = root / "data" / "studio_projects" / f"{project['id']}.json"
                raw = json.loads(record.read_text(encoding="utf-8"))
                html_path = root / raw["article"]["variants"]["moyu-green"]["path"]
                self.assertTrue(html_path.is_file())
                deleted = client.delete(
                    f"/api/studio/projects/{project['id']}?module=article&revision={saved['revision']}"
                )
                self.assertEqual(deleted.status_code, 200, deleted.text)
                self.assertTrue(deleted.json()["recycled"])
                self.assertFalse(record.exists())
                self.assertTrue(html_path.is_file())

    def test_shared_project_connection_and_article_routes_use_same_store(self):
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as temporary:
            root = Path(temporary)
            with client_for(root, include_connection=True) as client:
                project = client.post("/api/studio/projects", json={
                    "module": "article", "name": "连接集成稿",
                }).json()["project"]
                connection = client.get(
                    f"/api/studio/projects/{project['id']}/connection?module=article"
                )
                self.assertEqual(connection.status_code, 200, connection.text)
                document = client.get(connection.json()["document_url"])
                self.assertEqual(document.status_code, 200, document.text)
                self.assertIn(f"/api/studio/articles/{project['id']}", document.text)

                article_url = f"/api/studio/articles/{project['id']}"
                current = client.get(article_url).json()["article"]
                saved_source = client.put(article_url, json={
                    "expected_revision": current["revision"],
                    "title": "集成标题",
                    "source_markdown": "集成正文",
                    "selected_theme_id": "moyu-green",
                })
                self.assertEqual(saved_source.status_code, 200, saved_source.text)
                source_snapshot = client.get(article_url).json()["article"]
                saved = client.put(article_url, json={
                    "expected_revision": source_snapshot["revision"],
                    "expected_catalog_fingerprint": source_snapshot["catalog_fingerprint"],
                    "variants": {
                        "moyu-green": {"body_html": GOOD_HTML, "source_sha256": source_snapshot["source_sha256"]},
                        "red-white": {"body_html": SECOND_GOOD_HTML, "source_sha256": source_snapshot["source_sha256"]},
                    },
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                saved_article = saved.json()["article"]
                self.assertTrue(saved_article["variants"]["moyu-green"]["valid"])
                self.assertTrue(saved_article["variants"]["red-white"]["valid"])
                self.assertEqual(saved_article["variants"]["moyu-green"]["body_html"], GOOD_HTML)
                self.assertEqual(saved_article["variants"]["red-white"]["body_html"], SECOND_GOOD_HTML)
                record_path = root / "data" / "studio_projects" / f"{project['id']}.json"
                raw = json.loads(record_path.read_text(encoding="utf-8"))
                html_paths = [root / item["path"] for item in raw["article"]["variants"].values()]
                self.assertTrue(all(path.is_file() for path in html_paths))
                renamed = client.patch(
                    f"/api/studio/projects/{project['id']}?module=article",
                    json={"module": "article", "name": "改名后", "revision": saved_article["revision"]},
                )
                self.assertEqual(renamed.status_code, 200, renamed.text)
                after_rename = client.get(article_url).json()["article"]
                self.assertEqual(after_rename["source_markdown"], "集成正文")
                self.assertEqual(after_rename["variants"]["red-white"]["body_html"], SECOND_GOOD_HTML)
                deleted = client.delete(
                    f"/api/studio/projects/{project['id']}?module=article&revision={renamed.json()['project']['revision']}"
                )
                self.assertEqual(deleted.status_code, 200, deleted.text)
                self.assertTrue(deleted.json()["recycled"])
                self.assertFalse(record_path.exists())
                self.assertTrue(all(path.is_file() for path in html_paths))


if __name__ == "__main__":
    unittest.main()
