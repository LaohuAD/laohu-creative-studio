import json
import unittest
from pathlib import Path

import main
import studio_model_selection


ROOT = Path(__file__).resolve().parents[1]
AI_MONEY_PROFILE_PATH = ROOT / "data/model_capabilities/providers/ai-money.json"
IDENTITY_PATH = ROOT / "data/model_capabilities/model-identities.json"

NEW_IMAGE_IDS = {
    "seedream-v5.5-t2i",
    "seedream-v5.5-i2i",
    "seedream-v5.5-layer-decomposition",
    "dola-seedream-5.5-t2i",
    "dola-seedream-5.5-i2i",
    "dola-seedream-5.5-layer-decomposition",
    "minimax-h3-image",
    "qwen-image-2.1-turbo",
}
NEW_VIDEO_IDS = {
    "minimax-h3-comfyui-max",
    "kling-v4-flash",
    "laohu-video-g-omni-1.2-flash-lowprice",
    "seedance-2.5-standard-draft-to-video",
    "seedance-2.5-global-standard-draft-to-video",
}
TRIPO_IDS = {
    "tripo-convert",
    "tripo-h-v2.5-image-to-3d",
    "tripo-h-v2.5-multiview-to-3d",
    "tripo-h-v2.5-text-to-3d",
    "tripo-h-v3.0-image-to-3d",
    "tripo-h-v3.0-multiview-to-3d",
    "tripo-h-v3.0-text-to-3d",
    "tripo-h-v3.1-image-to-3d",
    "tripo-h-v3.1-multiview-to-3d",
    "tripo-h-v3.1-text-to-3d",
    "tripo-image-to-splat",
    "tripo-mesh-complete",
    "tripo-mesh-segment-v1",
    "tripo-mesh-segment-v2",
    "tripo-mesh-smartsegment",
    "tripo-p-p1-image-to-3d",
    "tripo-p-p1-multiview-to-3d",
    "tripo-p-p1-text-to-3d",
    "tripo-p-p2-image-to-3d",
    "tripo-p-p2-multiview-to-3d",
    "tripo-p-p2-text-to-3d",
    "tripo-retopology-v1",
    "tripo-retopology-v2",
    "tripo-texture-v2.5",
    "tripo-texture-v3.0",
}

EXPECTED_FAMILIES = {
    **{model_id: ("series-image-seedream", "Seedream") for model_id in {
        "seedream-v5.5-t2i", "seedream-v5.5-i2i", "seedream-v5.5-layer-decomposition",
        "dola-seedream-5.5-t2i", "dola-seedream-5.5-i2i", "dola-seedream-5.5-layer-decomposition",
    }},
    "minimax-h3-image": ("series-image-minimax-h3", "MiniMax H3 Image"),
    "qwen-image-2.1-turbo": ("series-image-qwen-image", "Qwen Image"),
    "minimax-h3-comfyui-max": ("series-video-minimax", "MiniMax"),
    "kling-v4-flash": ("kling", "Kling"),
    "laohu-video-g-omni-1.2-flash-lowprice": ("series-video-gemini-omni", "Gemini Omni"),
    "seedance-2.5-standard-draft-to-video": ("seedance", "Seedance"),
    "seedance-2.5-global-standard-draft-to-video": ("seedance", "Seedance"),
}
EXPECTED_DISPLAY_MODES = {
    "seedream-v5.5-t2i": ("5.5 · 国内 · 文生图", "5.5 · China · Text to image"),
    "seedream-v5.5-i2i": ("5.5 · 国内 · 图生图", "5.5 · China · Image to image"),
    "seedream-v5.5-layer-decomposition": ("5.5 · 国内 · 图层拆分", "5.5 · China · Layer decomposition"),
    "dola-seedream-5.5-t2i": ("5.5 · 海外 .ai · 文生图", "5.5 · Global .ai · Text to image"),
    "dola-seedream-5.5-i2i": ("5.5 · 海外 .ai · 图生图", "5.5 · Global .ai · Image to image"),
    "dola-seedream-5.5-layer-decomposition": ("5.5 · 海外 .ai · 图层拆分", "5.5 · Global .ai · Layer decomposition"),
    "minimax-h3-image": ("文生图 / 图生图", "Text to image / Image to image"),
    "qwen-image-2.1-turbo": ("2.1 · Turbo · 文生图 / 图生图", "2.1 · Turbo · Text to image / Image to image"),
    "minimax-h3-comfyui-max": ("H3 · ComfyUI Max · 多模态参考视频", "H3 · ComfyUI Max · Text/image-reference video"),
    "kling-v4-flash": ("4.0 · Flash · 多模态参考视频", "4.0 · Flash · Multimodal reference video"),
    "laohu-video-g-omni-1.2-flash-lowprice": ("1.2 · Flash · 低价渠道 · 多模态参考视频", "1.2 · Flash · Low-price channel · Multimodal reference video"),
    "seedance-2.5-standard-draft-to-video": ("2.5 · 国内 · 标准 · 样片转成片（样片任务 ID）", "2.5 · China · Standard · Draft-to-video (draft task ID)"),
    "seedance-2.5-global-standard-draft-to-video": ("2.5 · 海外 · 标准 · 样片转成片（样片任务 ID）", "2.5 · Global · Standard · Draft-to-video (draft task ID)"),
}


def registry_options():
    """Build candidates from exact profiles and synthetic user selection, never local enabled config."""
    profile_document = json.loads(AI_MONEY_PROFILE_PATH.read_text(encoding="utf-8"))
    expected_ids = NEW_IMAGE_IDS | NEW_VIDEO_IDS | TRIPO_IDS
    profiles = [item for item in profile_document.get("models", []) if item.get("model_id") in expected_ids]
    present_ids = {item.get("model_id") for item in profiles}
    missing = expected_ids - present_ids
    if missing:
        raise AssertionError(f"missing exact AI Money profiles: {sorted(missing)}")

    provider = {
        "id": "ai-money",
        "name": "老胡模型",
        "enabled": True,
        "chat_models": [],
        "image_models": [],
        "video_models": [],
        "audio_models": [],
    }
    field_by_node_type = {
        "text_generation": "chat_models",
        "image_generation": "image_models",
        "video_generation": "video_models",
        "audio_generation": "audio_models",
        "music_generation": "audio_models",
    }
    for profile in profiles:
        model_field = field_by_node_type.get(profile.get("node_type"))
        if model_field:
            provider[model_field].append(profile["model_id"])

    # This is the builder used by the shared /api/model-capabilities candidate
    # endpoint consumed by both ordinary canvas and module settings graphs.
    catalog = main.build_model_capability_catalog([provider])
    return profiles, catalog.get("options") or []


class LaohuNovemberModelSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profiles, cls.options = registry_options()
        cls.options_by_model = {}
        for option in cls.options:
            cls.options_by_model.setdefault(option["catalog_model_id"], []).append(option)

    def test_all_thirteen_new_image_and_video_ids_have_exact_runnable_selection(self):
        expected_ids = NEW_IMAGE_IDS | NEW_VIDEO_IDS
        self.assertEqual(set(EXPECTED_FAMILIES), expected_ids)
        selected_options = []
        for model_id in expected_ids:
            with self.subTest(model_id=model_id):
                options = self.options_by_model.get(model_id) or []
                self.assertEqual(len(options), 1)
                option = options[0]
                selected_options.append(option)
                profile = next(item for item in self.profiles if item.get("model_id") == model_id)
                self.assertEqual(option["catalog_model_id"], model_id)
                self.assertEqual(option["operation"], profile.get("operation"))
                self.assertEqual(option["readiness"], "ready")
                self.assertEqual(option["validation_mode"], "strict")
                self.assertTrue(option["runnable"])
                self.assertTrue(option["selectable"])
                self.assertEqual(
                    option["canonical_family_id"], EXPECTED_FAMILIES[model_id][0]
                )
                self.assertEqual(
                    option["canonical_family_label"]["en"], EXPECTED_FAMILIES[model_id][1]
                )
                self.assertTrue(option["option_id"].startswith("opt_"))
        self.assertEqual(
            len({option["option_id"] for option in selected_options}), len(expected_ids)
        )
        display_keys = {
            (
                option["node_type"],
                option["canonical_family_label"]["zh"],
                option["canonical_family_label"]["en"],
                option["display_label"]["zh"], option["display_label"]["en"],
            )
            for option in selected_options
        }
        self.assertEqual(len(display_keys), len(expected_ids))

    def test_new_selection_labels_are_bilingual_and_do_not_alias_veo(self):
        for model_id in NEW_IMAGE_IDS | NEW_VIDEO_IDS:
            with self.subTest(model_id=model_id):
                option = self.options_by_model[model_id][0]
                label = option["display_label"]
                self.assertEqual(
                    (label.get("zh"), label.get("en")), EXPECTED_DISPLAY_MODES[model_id]
                )
                identity = studio_model_selection.resolve_identity(
                    capability_provider_id="ai-money",
                    adapter_id="ai-money",
                    model_id=model_id,
                    family_id=option["legacy_family_id"],
                    node_type=option["node_type"],
                    identity_document=json.loads(IDENTITY_PATH.read_text(encoding="utf-8")),
                    operation=option["operation"],
                )
                self.assertEqual(
                    (identity.get("display_mode"), identity.get("display_mode_en")),
                    EXPECTED_DISPLAY_MODES[model_id],
                )
                self.assertNotEqual(option["canonical_family_id"], "series-video-veo")
                self.assertEqual(option["identity_mapping_status"], "mapped")

    def test_promptless_seedance_draft_to_video_is_a_distinct_selectable_operation(self):
        draft_options = [
            self.options_by_model[model_id][0]
            for model_id in sorted(NEW_VIDEO_IDS)
            if "draft-to-video" in model_id
        ]
        self.assertEqual(len(draft_options), 2)
        self.assertEqual(len({item["option_id"] for item in draft_options}), 2)
        for option in draft_options:
            profile = next(
                item for item in self.profiles
                if item.get("model_id") == option["catalog_model_id"]
            )
            self.assertEqual(profile.get("operation"), "draft_to_video")
            self.assertEqual(profile.get("inputs") or {}, {})
            draft_task_spec = (profile.get("parameters") or {}).get("draft_task_id") or {}
            self.assertEqual(draft_task_spec.get("level"), "required")
            self.assertEqual(draft_task_spec.get("type"), "string")
            self.assertEqual(draft_task_spec.get("source_field"), "metadata.draft_task_id")
            self.assertEqual(option["readiness"], "ready")
            self.assertTrue(option["selectable"])
            self.assertIn("draft", option["catalog_model_id"])

    def test_all_tripo_three_d_models_remain_strictly_unselectable(self):
        tripo_profiles = [item for item in self.profiles if item.get("model_id") in TRIPO_IDS]
        self.assertEqual({item["model_id"] for item in tripo_profiles}, TRIPO_IDS)
        for profile in tripo_profiles:
            with self.subTest(model_id=profile["model_id"]):
                self.assertEqual(profile.get("readiness"), "adapter_missing")
                self.assertFalse(profile.get("runnable"))
        tripo_options = [option for option in self.options if option["catalog_model_id"] in TRIPO_IDS]
        for option in tripo_options:
            with self.subTest(model_id=option["catalog_model_id"]):
                self.assertEqual(option["readiness"], "adapter_missing")
                self.assertFalse(option["runnable"])
                self.assertFalse(option["selectable"])
        self.assertFalse(
            [option for option in self.options if option.get("selectable") and option["catalog_model_id"] in TRIPO_IDS]
        )

    def test_minimax_identity_distinguishes_h3_image_from_comfyui_max_mode(self):
        identity_document = json.loads(IDENTITY_PATH.read_text(encoding="utf-8"))
        image_identity = studio_model_selection.resolve_identity(
            capability_provider_id="ai-money", adapter_id="ai-money",
            model_id="minimax-h3-image", family_id="ai-money-minimax-h3-image",
            node_type="image_generation", identity_document=identity_document,
        )
        video_identity = studio_model_selection.resolve_identity(
            capability_provider_id="ai-money", adapter_id="ai-money",
            model_id="minimax-h3-comfyui-max", family_id="ai-money-minimax-h3",
            node_type="video_generation", identity_document=identity_document,
        )
        self.assertEqual(image_identity["canonical_family_id"], "series-image-minimax-h3")
        self.assertEqual(image_identity["edition_id"], "")
        self.assertEqual(video_identity["canonical_family_id"], "series-video-minimax")
        self.assertEqual(video_identity["edition_id"], "max")


if __name__ == "__main__":
    unittest.main()
