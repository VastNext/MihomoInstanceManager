import tempfile
import unittest
from pathlib import Path

from language_settings import resolve_language, load_language, save_language


class LanguageSettingsTests(unittest.TestCase):
    def test_auto_follows_windows_language_and_defaults_otherwise_to_english(self):
        self.assertEqual(resolve_language("auto", "zh-CN"), "zh-CN")
        self.assertEqual(resolve_language("auto", "ja-JP"), "en")
        self.assertEqual(resolve_language("auto", "en-US"), "en")

    def test_invalid_values_fall_back_to_auto_and_missing_file_is_auto(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "language.json"
            self.assertEqual(load_language(path), "auto")
            save_language(path, "fr")
            self.assertEqual(load_language(path), "auto")
            save_language(path, "en")
            self.assertEqual(load_language(path), "en")


if __name__ == "__main__":
    unittest.main()
