import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class SiteDialogTests(unittest.TestCase):
    CURRENT_PRODUCT_FILES = (
        "static/js/api-settings.js",
        "static/js/comfyui-settings.js",
        "static/index.html",
        "static/js/asset-manager.js",
    )

    def test_theme_exposes_shared_async_dialog_api(self):
        source = (ROOT / "static/js/theme.js").read_text(encoding="utf-8")

        self.assertIn("window.StudioDialog", source)
        self.assertIn("alert(message", source)
        self.assertIn("confirm(message", source)
        self.assertIn("prompt(message", source)
        self.assertIn("studio-dialog-overlay", source)
        self.assertIn("aria-modal", source)
        self.assertIn("previousFocus", source)
        self.assertIn("event.key === 'Escape'", source)
        self.assertIn("event.key === 'Tab'", source)
        self.assertIn("html.studio-theme-dark > .studio-dialog-overlay", source)
        self.assertIn("--studio-dialog-panel", source)

    def test_choose_dialog_returns_explicit_values_and_null_for_dismissal(self):
        source = (ROOT / "static/js/theme.js").read_text(encoding="utf-8")

        self.assertIn("choose(message, options={})", source)
        self.assertIn("enqueueStudioDialog({kind:'choose', message, ...options})", source)
        self.assertIn("request.kind === 'choose' || request.kind === 'prompt' ? null", source)
        self.assertIn("typeof choice.value !== 'string'", source)
        self.assertIn("button.textContent = String(choice.text ?? '')", source)
        self.assertIn("close(choice.value)", source)
        self.assertIn("if(event.target === overlay) cancel()", source)
        self.assertIn("event.key === 'Escape'", source)
        self.assertIn("request.kind === 'confirm' ? false", source)
        self.assertIn("request.kind === 'confirm' ? true", source)
        self.assertIn("request.kind === 'prompt' ? input.value", source)

    def test_choose_is_cancel_focused_and_enter_activates_only_focused_button(self):
        source = (ROOT / "static/js/theme.js").read_text(encoding="utf-8")

        self.assertIn("request.kind === 'choose' ? cancelButton", source)
        self.assertIn("activeButton.click()", source)
        self.assertIn("request.kind === 'choose'", source)
        self.assertIn("event.key === 'Tab'", source)
        self.assertIn("previousFocus", source)
        self.assertIn("studioDialogQueue", source)

    def test_dialog_choices_wrap_on_narrow_screens(self):
        source = (ROOT / "static/js/theme.js").read_text(encoding="utf-8")

        self.assertRegex(source, r"\.studio-dialog-actions\s*\{[^}]*flex-wrap:\s*wrap")
        self.assertIn("@media (max-width: 420px)", source)

    def test_current_product_has_no_browser_native_dialog_calls(self):
        pattern = re.compile(r"(?<![\w.])(alert|confirm|prompt)\s*\(")
        for relative in self.CURRENT_PRODUCT_FILES:
            source = (ROOT / relative).read_text(encoding="utf-8")
            self.assertIsNone(pattern.search(source), relative)
            self.assertNotIn("window.alert(", source, relative)
            self.assertNotIn("window.confirm(", source, relative)
            self.assertNotIn("window.prompt(", source, relative)

    def test_api_and_comfy_settings_use_shared_dialogs(self):
        api = (ROOT / "static/js/api-settings.js").read_text(encoding="utf-8")
        comfy = (ROOT / "static/js/comfyui-settings.js").read_text(encoding="utf-8")

        self.assertIn("await StudioDialog.confirm(trf('api.rhEnableUnverifiedConfirm'", api)
        self.assertIn("await StudioDialog.prompt(tr('comfy.namePrompt')", comfy)
        self.assertIn("type:'danger'", api)
        self.assertIn("type:'danger'", comfy)

    def test_home_uses_async_dialogs(self):
        home = (ROOT / "static/index.html").read_text(encoding="utf-8")

        self.assertIn("await StudioDialog.prompt(promptMsg", home)
        self.assertIn("await StudioDialog.confirm", home)

    def test_retired_asset_preferences_no_longer_require_a_dialog(self):
        assets = (ROOT / "static/js/asset-manager.js").read_text(encoding="utf-8")

        self.assertNotIn("storageSettingsModal", assets)
        self.assertIn("pendingDeleteAssetId !== id", assets)


if __name__ == "__main__":
    unittest.main()
