import json
import hashlib
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio_connection import create_connection_router
from studio_projects import StudioProjectNotFound
from studio_articles import validate_article_html


ROOT = Path(__file__).resolve().parents[1]


class _VisibleArticleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        if data.strip():
            self.parts.append(" ".join(data.split()))


class _TemplateStructureSignature(HTMLParser):
    """锁定 Git 原画廊的 DOM 顺序与样式，只允许替换正文和内容属性。"""

    CONTENT_ATTRIBUTES = {"alt", "href", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.events = []
        self.leaf_count = 0

    def handle_starttag(self, tag, attrs):
        normalized = []
        for name, value in sorted(attrs):
            if name == "style":
                normalized.append((name, value))
            elif name in self.CONTENT_ATTRIBUTES:
                normalized.append((name, "<content>"))
            else:
                normalized.append((name, value))
        self.events.append(("open", tag, tuple(normalized)))
        if tag == "span" and "leaf" in dict(attrs):
            self.leaf_count += 1

    def handle_endtag(self, tag):
        self.events.append(("close", tag))


TEMPLATE_STRUCTURE_BASELINES = {
    "graphite-minimal": ("1fc07a36688f727eab5b3c62e0554b7b47c852f7313e989c196ad81f35902776", 120),
    "moyu-green": ("19887dca53617cd1c7d0972d6a3075e1aa9de2f746276b0df44bf76f7313d853", 146),
    "moyu-ticket": ("56be60037a8262344b18987ec7bac969c0e422b575155c9972c84c3b453e565a", 136),
    "olive-journal": ("8215509ee488a67fc7d9d2ac1e7f57e2afad7696e4a767296e8d010872bca5af", 143),
    "red-white": ("3b1849d5985e5994cced3b6a6821a34317fe658855acdac3d06f5a833d8ef50c", 118),
    "zen-whitespace": ("1045c6db8cbc3e470c9930d7fbcd279b635324ac12e63d33cc36d961648add45", 109),
}


class StudioArticleConnectionTests(unittest.TestCase):
    def setUp(self):
        self.project_calls = []

        def get_project(project_id, module):
            self.project_calls.append((project_id, module))
            return {"id": project_id, "module": module, "name": "保留原文的文章"}

        app = FastAPI()
        app.include_router(create_connection_router(get_project))
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()

    def test_article_connection_uses_revisioned_article_and_template_api_in_both_languages(self):
        for lang in ("zh", "en"):
            with self.subTest(lang=lang):
                prompt = self.client.get(
                    f"/api/studio/projects/article-1/connection?module=article&lang={lang}"
                ).json()
                self.assertEqual(prompt["project_id"], "article-1")
                self.assertEqual(prompt["module"], "article")
                self.assertIn("article-1", prompt["text"])
                self.assertIn(prompt["document_url"], prompt["text"])
                self.assertIn("保留原文的文章", prompt["text"])

                response = self.client.get(prompt["document_url"])
                self.assertEqual(response.status_code, 200)
                self.assertIn("/api/studio/articles/article-1", response.text)
                self.assertIn("/api/studio/articles/templates", response.text)
                self.assertIn("templates", response.text)
                self.assertIn("preview_url", response.text)
                self.assertIn("catalog_fingerprint", response.text)
                self.assertIn("expected_catalog_fingerprint", response.text)
                self.assertIn(
                    "预览示例仅供浏览" if lang == "zh" else "Previews are for browsing",
                    response.text,
                )
                self.assertIn("source_sha256", response.text)
                self.assertIn("expected_revision", response.text)
                self.assertIn("409", response.text)
                self.assertIn("selected_theme_id", response.text)
                self.assertIn("title_variants", response.text)
                self.assertIn("cover_variants", response.text)
                self.assertIn("media_refs", response.text)
                self.assertIn("data:image", response.text)
                self.assertIn("stable asset_id/result_id" if lang == "en" else "稳定 asset_id/result_id", response.text)
                self.assertIn("does not fetch arbitrary HTTPS images" if lang == "en" else "不会自动抓取任意 HTTPS 图片", response.text)
                self.assertIn(
                    "仅限用户明确要求相关创作时" if lang == "zh" else "only for explicitly requested work",
                    response.text,
                )
                self.assertIn("client_operation_id", response.text)
                self.assertIn("output_node_id", response.text)
                self.assertIn("purpose", response.text)
                self.assertIn("run_id", response.text)
                self.assertIn("标题和正文 HTML 不会由文本/媒体任务自动改写" if lang == "zh" else "Text generation does not rewrite the title", response.text)
                self.assertIn("POST 受理不确定时先查原任务" if lang == "zh" else "If POST acceptance is uncertain, query the original task", response.text)
                self.assertIn("缺少有效版本时" if lang == "zh" else "If no valid version exists", response.text)
                prep_path = f"/api/studio/modules/article/preparation.md?lang={lang}"
                self.assertIn(prep_path, response.text)
                prep = self.client.get(prep_path).text
                for term in ("/laohu-update", "tools/install.py", "laohu-htmlshow-gzh", "不直接发布" if lang == "zh" else "does not publish"):
                    self.assertIn(term, prep)
                self.assertNotIn("仍在实现" if lang == "zh" else "still being integrated", response.text)
                self.assertIn("text/markdown", response.headers["content-type"])

        self.assertEqual(self.project_calls, [("article-1", "article")] * 4)

    def test_fresh_article_connection_explains_final_html_version_workflow(self):
        for lang in ("zh", "en"):
            with self.subTest(lang=lang):
                connection = self.client.get(
                    f"/api/studio/projects/article-1/connection?module=article&lang={lang}"
                ).json()
                text = self.client.get(connection["document_url"]).text
                for fragment in (
                    "/api/studio/articles/article-1/versions",
                    '/versions/body/{version_id}/restore',
                    'body_view:"preview"', "expected_revision", "409",
                    "spoken_title", "spoken_text", "spoken_voice_text", "↗ ↘ ↑ ↓",
                    "body_version_id", "spoken_cover_variants", "selected_spoken_covers",
                    "spoken_cover_ratio", "21:9", "3:4", "4:3", "16:9",
                ):
                    self.assertIn(fragment, text)
                if lang == "zh":
                    for fragment in ("不展示 Markdown 原文", "内部创作源稿", "过程稿", "相同 HTML", "一次", "读取或选择历史时，正文对比只 GET", "双击已有文字叶片编辑", "versions/body/{version_id}", "保持原版本 ID/V", "回执不确定"):
                        self.assertIn(fragment, text)
                    self.assertNotIn("任一改变都会让旧排版版本过期", text)
                    self.assertNotIn("且 source_sha256 匹配当前文章的版本才能复制", text)
                else:
                    for fragment in ("no Markdown source", "internal authoring input", "process drafts", "identical HTML", "one expected_revision-protected PUT", "When reading or selecting history, comparison only GETs", "double-clicks an existing text leaf to edit", "/versions/body/{version_id}", "Keep the existing version ID/V", "Recover an uncertain receipt"):
                        self.assertIn(fragment, text)
                    self.assertNotIn("either changing makes an old layout stale", text)
                    self.assertNotIn("only valid=true with a source_sha256 matching", text)

    def test_article_skill_preparation_reuses_parent_entry_and_official_installer_instructions(self):
        for lang in ("zh", "en"):
            with self.subTest(lang=lang):
                prompt = self.client.get(
                    f"/api/studio/modules/article/preparation?lang={lang}"
                ).json()
                detail = self.client.get(prompt["document_url"])
                self.assertEqual(detail.status_code, 200)
                self.assertIn("github.com/LaohuAD/laohu-creative-skills.git", detail.text)
                self.assertIn("/laohu-htmlshow", detail.text)
                self.assertIn("laohu-htmlshow-gzh", detail.text)
                self.assertIn("tools/install.py", detail.text)
                self.assertIn("/laohu-update", detail.text)
                self.assertIn("preserve local changes" if lang == "en" else "保留本地修改", detail.text)
                self.assertIn("ask before updating" if lang == "en" else "询问", detail.text)
                self.assertIn("安装" if lang == "zh" else "install", detail.text.lower())
                self.assertIn("不" if lang == "zh" else "not", detail.text.lower())
                self.assertIn(prompt["document_url"], prompt["text"])

    def test_canvas_preparation_keeps_manual_canvas_available_and_points_to_real_skill_repository(self):
        for lang in ("zh", "en"):
            with self.subTest(lang=lang):
                prompt = self.client.get(
                    f"/api/studio/modules/canvas/preparation?lang={lang}"
                ).json()
                detail = self.client.get(prompt["document_url"])
                self.assertEqual(detail.status_code, 200)
                self.assertIn("github.com/LaohuAD/laohu-creative-skills.git", detail.text)
                self.assertIn("/laohu", detail.text)
                self.assertIn("/laohu-update", detail.text)
                self.assertIn("保留本地修改" if lang == "zh" else "preserve local changes", detail.text)
                self.assertIn("手动" if lang == "zh" else "manual", detail.text.lower())
                self.assertIn("已有" if lang == "zh" else "reuse", detail.text.lower())

    def test_module_preparation_waits_for_project_choice_without_claiming_project_connection(self):
        for module in ("canvas", "hypit", "article"):
            for lang in ("zh", "en"):
                with self.subTest(module=module, lang=lang):
                    prompt = self.client.get(
                        f"/api/studio/modules/{module}/preparation?lang={lang}"
                    ).json()
                    detail = self.client.get(prompt["document_url"])
                    self.assertEqual(detail.status_code, 200)
                    if lang == "zh":
                        self.assertIn("等待我选择", prompt["text"])
                        self.assertIn("等待用户选择", detail.text)
                        self.assertNotIn("关联当前项目", prompt["text"])
                        self.assertNotIn("接入当前项目", detail.text)
                        self.assertNotIn("接入当前文章", detail.text)
                    else:
                        self.assertIn("wait for me to choose", prompt["text"])
                        self.assertIn("wait for the user to choose", detail.text)
                        self.assertNotIn("connect the project", prompt["text"].lower())
                        self.assertNotIn("connect to the current project", detail.text.lower())
                        self.assertNotIn("connect to the current article", detail.text.lower())

    def test_catalog_templates_keep_the_original_full_gallery_structure(self):
        catalog = json.loads((ROOT / "static" / "article-templates" / "catalog.json").read_text(encoding="utf-8"))
        originals = [item for item in catalog["templates"] if item["id"] in TEMPLATE_STRUCTURE_BASELINES]
        self.assertEqual({item["id"] for item in originals}, set(TEMPLATE_STRUCTURE_BASELINES))
        signatures = set()
        # 六套原画廊仍逐项锁定；新阅读主题由独立迁入回归覆盖。
        for item in originals:
            path = ROOT / "static" / item["preview_url"].removeprefix("/static/")
            preview = path.read_text(encoding="utf-8")
            signature = _TemplateStructureSignature()
            signature.feed(preview)
            expected_signature, expected_leaf_count = TEMPLATE_STRUCTURE_BASELINES[item["id"]]
            actual_signature = hashlib.sha256(repr(signature.events).encode("utf-8")).hexdigest()
            self.assertEqual(actual_signature, expected_signature, f"{item['id']} 的原组件、顺序、样式或属性被改动")
            self.assertEqual(signature.leaf_count, expected_leaf_count, item["id"])
            signatures.add(actual_signature)
        self.assertEqual(len(signatures), 6, "六种 gallery 版式应保留各自的完整结构差异")

    def test_catalog_examples_replace_gallery_copy_and_preserve_license(self):
        catalog_path = ROOT / "static" / "article-templates" / "catalog.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        self.assertEqual(len(catalog["templates"]), 11)
        self.assertEqual(len({item["id"] for item in catalog["templates"]}), 11)
        self.assertEqual(catalog["source_repository"], "https://github.com/LaohuAD/laohu-creative-skills.git")
        fingerprints = catalog["source_fingerprints"]
        self.assertRegex(fingerprints["theme_index"], r"^[a-f0-9]{64}$")
        self.assertRegex(fingerprints["common_components"], r"^[a-f0-9]{64}$")
        self.assertEqual(set(fingerprints["themes"]), {item["id"] for item in catalog["templates"]})

        shared_copy = (
            "我是老胡", "老胡画梦枋", "视频克隆", "老胡造梦技能",
            "画布", "公众号", "标题", "封面", "正文", "作品",
        )
        reference_copy = (
            "教程", "开源", "https://lao-hu.com/", "https://lao-hu.com/projects/",
            "https://lao-hu.com/learn/", "https://github.com/LaohuAD/laohu-creative-skills",
        )
        removed_gallery_copy = (
            "甲木", "Moyu Xiaoli", "2026.07", "Agent 不抹平能力差距",
            "个人产品的复利飞轮", "点赞、在看、转发三连",
        )
        format_markers = {
            "graphite-minimal": ("大标题", "引用", "有序列表示例", "表格示例"),
            "moyu-green": ("大标题", "引用", "有序列表示例", "表格示例"),
            "moyu-ticket": ("从念头到作品", "四个入口", "共享素材示意"),
            "olive-journal": ("开始前可以记下", "创作入口", "共享素材示意"),
            "red-white": ("大标题", "引用", "有序列表示例", "表格示例"),
            "zen-whitespace": ("大标题", "引用", "竖向编号重点示例", "图片说明示例"),
        }
        all_visible = []
        for item in catalog["templates"]:
            if item["id"] not in TEMPLATE_STRUCTURE_BASELINES:
                continue  # WeDraft 的原创预览与 MIT 归属在专门测试中核对。
            self.assertTrue(item["name"] and item["name_en"])
            self.assertTrue(item["description"] and item["description_en"])
            self.assertRegex(item["color"], r"^#[A-Fa-f0-9]{6}$")
            preview_path = ROOT / "static" / item["preview_url"].removeprefix("/static/")
            self.assertTrue(preview_path.is_file(), item["id"])
            preview = preview_path.read_text(encoding="utf-8")
            self.assertTrue(preview.startswith("<!-- 主题示例预览，非用户文章。"))
            self.assertIn(f"docs-gallery/{item['id']}.html", preview)

            visible_parser = _VisibleArticleText()
            visible_parser.feed(preview)
            visible = " ".join(visible_parser.parts)
            all_visible.append(visible)
            for phrase in shared_copy:
                self.assertIn(phrase, visible, f"{item['id']} is missing {phrase}")
            for marker in format_markers[item["id"]]:
                self.assertIn(marker, visible, f"{item['id']} lost an original-layout teaching marker")
            for removed in removed_gallery_copy:
                self.assertNotIn(removed, visible, f"{item['id']} leaks prior gallery copy: {removed}")
            self.assertNotIn("<script", preview.lower())
            self.assertNotIn("<style", preview.lower())
            self.assertNotIn("<svg", preview.lower())
            self.assertNotIn("<mp-style-type", preview.lower())
            validate_article_html(preview)

        # 原模板的页脚容量不同；站点入口在六篇合计中完整出现即可，不要求每种排版重复塞入全部长 URL。
        combined_visible = " ".join(all_visible)
        for phrase in reference_copy:
            self.assertIn(phrase, combined_visible, f"六种预览都应保留真实创作信息入口：{phrase}")

        notice = (ROOT / "static" / "article-templates" / "NOTICE.md").read_text(encoding="utf-8")
        self.assertIn("Copyright (C) 2026 甲木", notice)
        self.assertIn("AGPL-3.0-or-later", notice)
        self.assertTrue((ROOT / "static" / "article-templates" / "LICENSE").is_file())

    def test_unknown_module_remains_a_404(self):
        response = self.client.get("/api/studio/modules/not-a-module/preparation.md")
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()


class StudioConnectionTests(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()

        def get_project(project_id: str, module: str):
            return {"id": project_id, "module": module, "name": "真实项目名"}

        self.app.include_router(create_connection_router(get_project))
        self.client = TestClient(self.app, base_url="http://studio.test:8123", client=("127.0.0.1", 42001))

    def test_screenplay_production_workflow_is_available_in_both_languages(self):
        for lang in ("zh", "en"):
            for module, expected in {
                "canvas": ("duplicate_node", "group_nodes", "group_id", "positions", "bounds", "expected_canvas_revision",
                           "State assets" if lang == "en" else "状态资产",
                           "Layout alone does not create video nodes" if lang == "en" else "仅整理布局时不创建视频节点"),
                "script": ("set_production_parts", "source_spans", "laohu-video-planning", "laohu-script", "scope=creative-notes", "set_creative_notes"),
            }.items():
                guide = self.client.get(f"/api/studio/projects/work/connection.md?module={module}&lang={lang}")
                guide.raise_for_status()
                for token in expected:
                    self.assertIn(token, guide.text)
                if module == "script":
                    policy = ("at most 30 seconds per part without asking" if lang == "en"
                              else "未指定时直接按每段最多 30 秒规划，无需追问")
                    self.assertIn(policy, guide.text)
                    self.assertIn("update_node", guide.text)
                    self.assertIn("To edit the text in an imported node" if lang == "en" else "在已导入的节点内改正文", guide.text)

    def test_each_module_connects_with_read_only_project_specific_evidence(self):
        reads = {
            "canvas": ("/api/agent/canvases/work/nodes", "canvas_revision"),
            "hypit": ("/api/studio/hypit/projects/work/files", "files"),
            "article": ("/api/studio/articles/work/versions", "streams"),
            "music": ("/api/studio/music/work", "audio_variants"),
            "script": ("/api/studio/scripts/work", "statistics.episodes"),
            "novel": ("/api/studio/novels/work/manifest", "inventory.chapters"),
        }
        for module, (read_path, field) in reads.items():
            for lang in ("zh", "en"):
                with self.subTest(module=module, lang=lang):
                    response = self.client.get(f"/api/studio/projects/work/connection?module={module}&lang={lang}")
                    response.raise_for_status()
                    prompt = response.json()
                    self.assertLess(len(prompt["text"]), 420)
                    self.assertIn(prompt["document_url"], prompt["text"])
                    document = self.client.get(prompt["document_url"]).text
                    heading = "## Working on the project after connection" if lang == "en" else "## 接入后的作品操作"
                    intake, later = document.split(heading, 1)
                    base = "GET http://studio.test:8123"
                    self.assertIn(base + f"/api/studio/projects/work?module={module}", intake)
                    self.assertIn(base + read_path, intake)
                    self.assertIn(field, intake)
                    self.assertNotRegex(intake, r"\b(POST|PUT|PATCH|DELETE)\b")
                    if module == "canvas":
                        guard = later.split("## Protecting saved canvas edits" if lang == "en" else "## 保护已保存的画布修改")[1]
                        self.assertIn("/canvases/work/nodes", guard)
                        self.assertNotIn("/canvases/canvas-settings/nodes", guard)
                        self.assertIn("commands/{command_id}", later)

    def test_missing_project_has_no_connection_instructions(self):
        def missing(project_id, module):
            raise StudioProjectNotFound("项目不存在")

        app = FastAPI()
        app.include_router(create_connection_router(missing))
        with TestClient(app) as client:
            for suffix in ("connection", "connection.md"):
                response = client.get(f"/api/studio/projects/missing/{suffix}?module=canvas")
                self.assertEqual(response.status_code, 404)
                self.assertNotIn("document_url", response.json())

    def test_all_project_guides_resolve_capabilities_without_changing_project_scope(self):
        scopes = {
            "canvas": ("canvas-settings", ("text", "image", "video", "voice", "audio", "music")),
            "hypit": ("hypit-settings", ("text", "image", "video", "audio", "music", "voice")),
            "article": ("article-settings", ("text", "image", "video", "audio", "music", "voice")),
            "music": ("music-settings", ("text", "image", "video", "audio", "music", "voice")),
            "script": ("script-settings", ("text", "image", "video", "audio", "music", "voice")),
            "novel": ("novel-settings", ("text", "image", "video", "audio", "music", "voice")),
        }
        for module, (graph_id, slots) in scopes.items():
            for lang in ("zh", "en"):
                with self.subTest(module=module, lang=lang):
                    response = self.client.get(
                        f"/api/studio/projects/{module}-work/connection?module={module}&lang={lang}"
                    )
                    self.assertEqual(response.status_code, 200)
                    connected = response.json()
                    self.assertEqual(connected["module"], module)
                    self.assertEqual(connected["project_id"], f"{module}-work")
                    document = self.client.get(connected["document_url"])
                    self.assertEqual(document.status_code, 200)
                    usage = document.text.split("## Calling AI capabilities" if lang == "en" else "## 怎么调用 AI 能力")[1]
                    purposes = usage.splitlines()[2]
                    self.assertEqual(re.findall(r"`(text|image|video|voice|audio|music)`", purposes), list(slots))
                    for path in (
                        "/openapi.json", f"/api/canvases/{graph_id}",
                        f"/api/agent/canvases/{graph_id}/nodes", f"/api/agent/canvases/{graph_id}/commands",
                    ):
                        self.assertIn("http://studio.test:8123" + path, usage)
                    self.assertIn('action:"run_node"', usage)
                    self.assertIn("task_ids", usage)
                    self.assertIn("return the result only" if lang == "en" and module == "hypit" else
                                  "shared results" if lang == "en" else "共享结果", usage)
                    self.assertIn("locked materials" if lang == "en" else "锁定素材", usage)
                    self.assertIn("never generate" if lang == "en" else "均不生成", usage)
                    if module in {"article", "music", "novel"}:
                        collection = {"article": "articles", "music": "music", "script": "scripts", "novel": "novels"}[module]
                        self.assertIn(f"/api/studio/{collection}/{module}-work/generations", usage)
                    if module == "hypit":
                        self.assertIn("Video Cloning" if lang == "en" else "视频克隆", connected["text"])
                        self.assertIn("/api/hypit/settings-canvas", document.text)
                        self.assertNotIn("不要把工作流当作模型", document.text)

    def test_connection_links_to_full_retry_contract_for_all_modules(self):
        for module in ("canvas", "hypit", "article", "music", "script", "novel"):
            project_id = f"{module}-retry"
            for lang in ("zh", "en"):
                with self.subTest(module=module, lang=lang):
                    prompt = self.client.get(
                        f"/api/studio/projects/{project_id}/connection?module={module}&lang={lang}"
                    )
                    self.assertEqual(prompt.status_code, 200)
                    short_text = prompt.json()["text"]
                    document = self.client.get(prompt.json()["document_url"])
                    self.assertEqual(document.status_code, 200)
                    long_text = document.text
                    if lang == "zh":
                        long_fragments = (
                            "最多 3 次", "第二次前等待 2 秒", "第三次前等待 5 秒", "Retry-After", "60 秒", "询问用户下一步",
                            "前两次可恢复失败自动继续，不逐次询问", "显式授权生成的真实任务确认终态 failed（不含 cancelled）",
                            "必须在同一剩余预算内自动用新 operation ID 重试", "新 ID 不重置预算", "保留并复用原请求值",
                            "只核对模块契约实际提供且适用的请求身份字段", "不要求缺失字段", "若无法保留/识别原请求，或可用字段显示变化/冲突",
                            "cancelled 或用户取消不自动重试",
                            "唯一预算覆盖模型接入与配置读取、无副作用预检、提交受理恢复、原任务轮询、受管结果收集/关联", "成功查询返回 queued/running 是正常轮询，不计失败", "状态查询网络/超时/临时HTTP失败计入预算", "不取消仍运行的任务",
                            "取消即停", "权限、余额、Schema、缺少输入", "原 ID/载荷恢复",
                            "提交受理恢复", "受管结果收集/关联", "收集/关联失败只恢复原任务，不重跑供应商", "真实接口保证幂等", "只查询核验",
                            "原 ID/载荷恢复", "queued/running", "模块/项目/节点", "平台/精确模型/模式",
                            "事实/推断", "不含密钥或私有载荷", "第三次仍失败时停止", "本次逻辑操作成功即结束恢复", "不自动进入第 4 次", "预算耗尽后请用户决定", "连接/查看/读取不生成",
                        )
                    else:
                        long_fragments = (
                            "capped at 3 total", "initial attempt and all prior recovery attempts", "one shared Agent-wide retry budget", "2 seconds before the second attempt", "5 seconds before the third", "Retry-After", "60 seconds",
                            "Automatically continue after the first two recoverable failures", "confirmed terminal `failed` (not `cancelled`)",
                            "within the same remaining budget", "a new ID does not reset or expand the budget", "Retain and reuse the original authorized request values",
                            "identity fields applicable and available under the module’s actual contract", "do not require absent fields",
                            "original request cannot be retained/identified or available applicable evidence shows a change/conflict", "`cancelled` and user cancellation are not retryable failures",
                            "If the third total attempt also fails, stop without a fourth", "Successful completion of the logical operation ends recovery",
                            "submit-acceptance recovery", "managed-result collection/association recovery", "never reruns the supplier",
                            "Successful queued/running status is normal polling", "failed status-query calls consume this budget", "cancel an already-running task", "Stop immediately on user stop", "Permission, balance, Schema, missing-input",
                            "when the endpoint guarantees idempotency", "otherwise query/check only", "Never infer that an operation was not accepted", "queued/running", "module/project/node",
                            "platform, exact model ID/mode", "Separate facts from inference", "never include keys, tokens, credentials", "private payloads",
                            "without a fourth", "concrete next step", "after exhaustion, not between attempts",
                            "Connection, listing, and reading never generate",
                        )
                    for fragment in long_fragments:
                        self.assertIn(fragment, long_text)
                    self.assertIn(prompt.json()["document_url"], short_text)
                    self.assertIn(f"{project_id}", short_text)
                    self.assertIn(f"{project_id}", long_text)
                    self.assertNotIn("/generations", short_text)
                    self.assertNotIn("/api/canvas-runs", short_text)
                    self.assertNotIn("client_operation_id", short_text)
                    if module in ("article", "music"):
                        if lang == "zh":
                            if module == "article":
                                self.assertIn("按文章契约核对实际可用的 article revision/source_sha256 与原请求/配置身份", long_text)
                                self.assertIn("原 generation 明确终态 failed（cancelled 不算）后，在同一剩余三次总预算内自动用新 operation ID 重试", long_text)
                                self.assertNotIn("原 generation 明确终态 failed 且用户明确要求重试", long_text)
                            else:
                                self.assertIn("按音乐契约核对实际可用的歌曲 revision/source 摘要与原请求/配置身份", long_text)
                                self.assertIn("原 generation 明确终态 failed 后，在同一剩余三次总预算内自动用新 operation ID 重试", long_text)
                                self.assertNotIn("原 generation 明确终态 failed 且用户明确要求重试", long_text)
                        else:
                            if module == "article":
                                self.assertIn("Compare only article revision/source_sha256 and request/configuration identity fields available and applicable under the real contract", long_text)
                                self.assertIn("automatically starts a fresh-ID retry within the same remaining three-attempt budget", long_text)
                            else:
                                self.assertIn("Compare only source revision/hash, settings revision and request/config identity fields applicable and available under the module contract", long_text)
                                self.assertIn("automatically retries a confirmed terminal `failed` task with a fresh operation ID within the same remaining three-attempt budget", long_text)
                            self.assertNotIn("and an explicit user request", long_text)

    def test_all_module_guides_explain_saved_state_conflict_checks_and_canvas_cas(self):
        for module in ("canvas", "hypit", "article", "music", "script", "novel"):
            project_id = f"{module}-write-protection"
            for lang in ("zh", "en"):
                with self.subTest(module=module, lang=lang):
                    response = self.client.get(
                        f"/api/studio/projects/{project_id}/connection?module={module}&lang={lang}"
                    )
                    self.assertEqual(response.status_code, 200)
                    short_text = response.json()["text"]
                    long_response = self.client.get(response.json()["document_url"])
                    self.assertEqual(long_response.status_code, 200)
                    long_text = long_response.text
                    if lang == "zh":
                        long_required = (
                            "先读取 GET http://studio.test:8123/api/agent/capabilities", "content_write_guard.server_enforced",
                            "写入内容前，先读取当前目标", "待改字段", "配对生成拟写载荷时读取的同一快照", "不能把新 revision 贴到旧载荷上", "args.expected_canvas_revision",
                            "update_node.args.expected_revision", "公开当前 `canvas_revision`", "同一把锁内完成检查、修改和保存",
                            "执行器以冲突状态 409 报告过期 guard", "POST 通常返回 HTTP 200 的 queued/running 命令回执",
                            "error_status:409", "POST 已受理不等于写入成功", "相同 `request_id` 与相同载荷",
                            "不同载荷要用新的 `request_id`", "回执不确定时先查询原命令",
                            "无关字段或节点变化", "目标已删除", "停止受影响的写入", "实际当前值",
                            "覆盖或重建的后果", "询问用户如何处理", "兼容旧调用可省略 guard",
                            "浏览器尚未提交的草稿", "作品对象继续使用各自 OpenAPI 规定的真实 `expected_revision`",
                        )
                    else:
                        long_required = (
                            "First read GET http://studio.test:8123/api/agent/capabilities", "content_write_guard.server_enforced",
                            "Before a content write, read the current target", "affected field", "Pair a revision with the exact snapshot used to derive its payload", "never attach a newer revision to stale content", "args.expected_canvas_revision",
                            "update_node.args.expected_revision", "expose the current `canvas_revision`",
                            "checks, mutates, and saves under one lock", "conflict status 409",
                            "HTTP 200 queued/running command receipt", "error_status:409", "POST acceptance is not a successful write",
                            "same `request_id` and payload", "changed payload after a confirmed conflict uses a new `request_id`",
                            "query the original command for uncertain acceptance", "unrelated field/node changes", "target was deleted",
                            "stop the affected write", "actual current value", "consequence of overwriting or recreating",
                            "ask the user what to do", "Older calls may omit the guard", "unsaved browser drafts",
                            "other project objects keep their own real OpenAPI `expected_revision`",
                        )
                    for term in long_required:
                        self.assertIn(term, long_text)
                    self.assertNotIn("expected_canvas_revision", short_text)

    def test_script_and_novel_preparation_and_connection_docs_use_the_requested_module_and_origin(self):
        for module, route, title in (
            ("script", "scripts", "短剧创作"),
            ("novel", "novels", "小说"),
        ):
            project_id = f"{module}-actual-id"
            for lang in ("zh", "en"):
                with self.subTest(module=module, lang=lang):
                    prep = self.client.get(f"/api/studio/modules/{module}/preparation?lang={lang}")
                    self.assertEqual(prep.status_code, 200, prep.text)
                    self.assertEqual(
                        prep.json()["document_url"],
                        f"http://studio.test:8123/api/studio/modules/{module}/preparation.md?lang={lang}",
                    )
                    self.assertIn("Read the preparation guide" if lang == "en" else "技能准备文档", prep.json()["text"])
                    prep_text = prep.json()["text"].lower() if lang == "en" else prep.json()["text"]
                    self.assertIn("do not call a model" if lang == "en" else "不自动调用模型", prep_text)
                    if module == "novel":
                        self.assertIn("explicit request to optimize" if lang == "en" else "明确要求优化", prep_text)

                    prep_doc = self.client.get(f"/api/studio/modules/{module}/preparation.md?lang={lang}")
                    self.assertEqual(prep_doc.status_code, 200, prep_doc.text)
                    self.assertIn("creative", prep_doc.text.lower() if lang == "en" else prep_doc.text)

                    connected = self.client.get(
                        f"/api/studio/projects/{project_id}/connection?module={module}&lang={lang}"
                    )
                    self.assertEqual(connected.status_code, 200, connected.text)
                    expected_doc = (
                        f"http://studio.test:8123/api/studio/projects/{project_id}/connection.md"
                        f"?module={module}&lang={lang}"
                    )
                    self.assertEqual(connected.json()["project_id"], project_id)
                    self.assertEqual(connected.json()["module"], module)
                    self.assertEqual(connected.json()["document_url"], expected_doc)
                    self.assertIn(project_id, connected.json()["text"])
                    if lang == "en":
                        self.assertIn(f"({module})", connected.json()["text"])
                        self.assertNotIn("music", connected.json()["text"].lower())
                    else:
                        self.assertIn(title, connected.json()["text"])
                        self.assertNotIn("音乐", connected.json()["text"])

                    connection_doc = self.client.get(expected_doc)
                    self.assertEqual(connection_doc.status_code, 200, connection_doc.text)
                    self.assertIn(f"http://studio.test:8123/api/studio/{route}/{project_id}", connection_doc.text)
                    if module == "script":
                        self.assertIn("/view?scope=creative-notes", connection_doc.text)
                        self.assertIn("set_creative_notes", connection_doc.text)
                        for contract in ("production-assets", "save_asset_prompt", "set_video_prompt", "episode_id", "part_id"):
                            self.assertIn(contract, connection_doc.text)
                        self.assertIn("import_script_segments", connection_doc.text)
                        self.assertIn("history/{content_sha256}", connection_doc.text)
                        self.assertIn("restore_draft", connection_doc.text)
                        self.assertNotIn("set_episode_outline", connection_doc.text)
                        self.assertNotIn(f"/api/studio/{route}/{project_id}/generations", connection_doc.text)
                        continue
                    self.assertIn(f"/api/studio/{route}/{project_id}/generations", connection_doc.text)
                    self.assertIn("Only after an explicit request to optimize non-empty saved text" if lang == "en" else "只有用户明确要求优化非空的已保存文本后", connection_doc.text)
                    self.assertIn("non-empty saved text" if lang == "en" else "非空的已保存文本", connection_doc.text)
                    self.assertIn("cannot be optimized" if lang == "en" else "才能优化", connection_doc.text)
                    self.assertNotIn("the script module does not generate text", connection_doc.text.lower())
                    self.assertNotIn("it does not generate prose", connection_doc.text.lower())
                    outline_parent = "episodes" if module == "script" else "chapters"
                    outline_action = "set_episode_outline" if module == "script" else "set_chapter_outline"
                    outline_id_arg = "episode_id" if module == "script" else "chapter_id"
                    self.assertIn(
                        f"http://studio.test:8123/api/studio/{route}/{project_id}/{outline_parent}/{{{outline_id_arg}}}/outline",
                        connection_doc.text,
                    )
                    self.assertIn(outline_action, connection_doc.text)
                    self.assertIn(f"{{{outline_id_arg},body_markdown}}", connection_doc.text)
                    for field in ("project_id", "revision", "parent_id", "outline_revision", "current_outline_revision", "outline_sha256", "outline_markdown"):
                        self.assertIn(field, connection_doc.text)
                    self.assertIn("selected_revision is current or history" if lang == "en" else "selected_revision 为 current 或 history", connection_doc.text)
                    if lang == "en":
                        self.assertIn("OpenAPI", connection_doc.text)
                        self.assertNotIn("/api/studio/music/", connection_doc.text)
                        if module == "script":
                            self.assertIn("excluded from screenplay Markdown export, scene body/ranges", connection_doc.text)
                            self.assertIn("import_script_segments", connection_doc.text)
                            self.assertIn("history/{content_sha256}", connection_doc.text)
                            self.assertIn("restore_draft", connection_doc.text)
                            self.assertIn("replace_structured:true", connection_doc.text)
                        else:
                            self.assertIn("excluded from novel Markdown export, chapter body fingerprints, and body statistics", connection_doc.text)
                            self.assertIn("/manifest", connection_doc.text)
                            self.assertIn("exists:false,record:null", connection_doc.text)
                            self.assertIn("include_drafts=true", connection_doc.text)
                            self.assertIn("excluded by default" if lang == "en" else "默认不搜索 draft", connection_doc.text)
                    else:
                        self.assertIn("运行服务 OpenAPI", connection_doc.text)
                        self.assertNotIn("/api/studio/music/", connection_doc.text)
                        if module == "script":
                            self.assertIn("章纲不进入剧本 Markdown 导出、场次正文、分段范围", connection_doc.text)
                            self.assertIn("import_script_segments", connection_doc.text)
                            self.assertIn("history/{content_sha256}", connection_doc.text)
                            self.assertIn("restore_draft", connection_doc.text)
                            self.assertIn("replace_structured:true", connection_doc.text)
                        else:
                            self.assertIn("章纲不是章节正文，不进入小说 Markdown 导出、正文指纹或正文统计", connection_doc.text)
                            self.assertIn("/manifest", connection_doc.text)
                            self.assertIn("exists:false,record:null", connection_doc.text)
                            self.assertIn("include_drafts=true", connection_doc.text)
                            self.assertIn("默认不搜索 draft", connection_doc.text)
