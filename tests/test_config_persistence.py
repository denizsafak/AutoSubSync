import os
import sys
import tempfile
import unittest
import json
import shutil
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main")))

import utils
from constants import (
    AUTOMATIC_SAVE_MAP,
    MANUAL_SAVE_MAP,
    DEFAULT_OPTIONS,
    SYNC_TOOLS,
    TranslationDict,
)


class TestConfigPersistence(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.config_file = os.path.join(self.temp_dir, "config.json")
        utils._config_cache = None
        utils._locale_cache = None

    def tearDown(self):
        utils._config_cache = None
        utils._locale_cache = None
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_translation_dict_equality_and_hash_across_locales(self):
        translations = {
            "en_US": "Save next to video",
            "tr_TR": "Videonun yanına kaydet",
            "es_ES": "Guardar junto al vídeo",
            "zh_CN": "保存在视频旁边",
        }
        td = TranslationDict(translations)

        # Default locale (en_US)
        utils._locale_cache = "en_US"
        self.assertEqual(str(td), "Save next to video")
        self.assertEqual(td, "Save next to video")
        self.assertEqual(hash(td), hash("Save next to video"))

        # Inverted mapping dictionary lookup with Turkish
        utils._locale_cache = "tr_TR"
        self.assertEqual(str(td), "Videonun yanına kaydet")
        self.assertEqual(td, "Videonun yanına kaydet")
        self.assertEqual(hash(td), hash("Videonun yanına kaydet"))

        mapping = {td: "save_next_to_video"}
        self.assertEqual(mapping.get("Videonun yanına kaydet"), "save_next_to_video")

        # Spanish
        utils._locale_cache = "es_ES"
        self.assertEqual(str(td), "Guardar junto al vídeo")
        self.assertEqual(td, "Guardar junto al vídeo")
        self.assertEqual(hash(td), hash("Guardar junto al vídeo"))

        mapping_es = {td: "save_next_to_video"}
        self.assertEqual(mapping_es.get("Guardar junto al vídeo"), "save_next_to_video")

    def test_automatic_save_map_inversion_lookup(self):
        for loc in ["en_US", "tr_TR", "es_ES", "ru_RU", "ja_JP", "zh_CN"]:
            utils._locale_cache = loc
            save_map = {str(v): k for k, v in AUTOMATIC_SAVE_MAP.items()}
            for internal_key, trans in AUTOMATIC_SAVE_MAP.items():
                display_str = str(trans)
                self.assertEqual(
                    save_map.get(display_str),
                    internal_key,
                    f"Failed lookup for {internal_key} in locale {loc}",
                )

    def test_manual_save_map_inversion_lookup(self):
        for loc in ["en_US", "tr_TR", "es_ES", "de_DE", "fr_FR"]:
            utils._locale_cache = loc
            save_map = {str(v): k for k, v in MANUAL_SAVE_MAP.items()}
            for internal_key, trans in MANUAL_SAVE_MAP.items():
                display_str = str(trans)
                self.assertEqual(
                    save_map.get(display_str),
                    internal_key,
                    f"Failed manual lookup for {internal_key} in locale {loc}",
                )

    def test_handle_save_location_dropdown_with_current_data(self):
        mock_obj = MagicMock()
        mock_obj.config = {"remember_changes": True}
        mock_label = MagicMock()

        mock_dropdown = MagicMock()
        mock_dropdown.currentData.return_value = "save_next_to_video"
        mock_dropdown.currentText.return_value = "Videonun yanına kaydet"

        with patch("utils.save_config"):
            utils.handle_save_location_dropdown(
                mock_obj,
                mock_dropdown,
                {str(v): k for k, v in AUTOMATIC_SAVE_MAP.items()},
                "automatic_save_location",
                "automatic_save_folder",
                mock_label,
                DEFAULT_OPTIONS["automatic_save_location"],
            )

        self.assertEqual(mock_obj.config["automatic_save_location"], "save_next_to_video")

    def test_handle_save_location_dropdown_fallback_string_match(self):
        mock_obj = MagicMock()
        mock_obj.config = {"remember_changes": True}
        mock_label = MagicMock()

        utils._locale_cache = "tr_TR"
        mock_dropdown = MagicMock()
        mock_dropdown.currentData.return_value = None
        mock_dropdown.currentText.return_value = str(AUTOMATIC_SAVE_MAP["save_to_desktop"])

        with patch("utils.save_config"):
            utils.handle_save_location_dropdown(
                mock_obj,
                mock_dropdown,
                {str(v): k for k, v in AUTOMATIC_SAVE_MAP.items()},
                "automatic_save_location",
                "automatic_save_folder",
                mock_label,
                DEFAULT_OPTIONS["automatic_save_location"],
            )

        self.assertEqual(mock_obj.config["automatic_save_location"], "save_to_desktop")

    def test_atomic_save_and_load_config(self):
        with patch("utils.get_user_config_path", return_value=self.config_file):
            test_data = {"sync_tool": "lapse", "theme": "dark", "lapse_mode": "auto"}
            utils.save_config(test_data)
            self.assertTrue(os.path.exists(self.config_file))

            utils._config_cache = None
            loaded = utils.load_config()
            self.assertEqual(loaded, test_data)

    def test_reset_to_defaults_cleans_up_file_and_cache(self):
        with patch("utils.get_user_config_path", return_value=self.config_file):
            utils.save_config({"sync_tool": "lapse"})
            self.assertTrue(os.path.exists(self.config_file))

            from PyQt6.QtWidgets import QMessageBox
            with patch("PyQt6.QtWidgets.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                with patch("utils.restart_application"):
                    utils.reset_to_defaults(MagicMock())

            self.assertFalse(os.path.exists(self.config_file))
            self.assertIsNone(utils._config_cache)

    def test_handle_save_location_dropdown_ignores_negative_index(self):
        mock_obj = MagicMock()
        mock_obj.config = {"automatic_save_location": "save_to_desktop", "remember_changes": True}
        mock_label = MagicMock()

        mock_dropdown = MagicMock()
        mock_dropdown.currentIndex.return_value = -1
        mock_dropdown.currentData.return_value = None
        mock_dropdown.currentText.return_value = ""

        with patch("utils.save_config") as mock_save:
            utils.handle_save_location_dropdown(
                mock_obj,
                mock_dropdown,
                {str(v): k for k, v in AUTOMATIC_SAVE_MAP.items()},
                "automatic_save_location",
                "automatic_save_folder",
                mock_label,
                DEFAULT_OPTIONS["automatic_save_location"],
            )
            # Must NOT call save_config or overwrite with default
            mock_save.assert_not_called()
        self.assertEqual(mock_obj.config["automatic_save_location"], "save_to_desktop")

    def test_handle_save_location_dropdown_ignores_unresolved_data(self):
        mock_obj = MagicMock()
        mock_obj.config = {"automatic_save_location": "save_to_desktop", "remember_changes": True}
        mock_label = MagicMock()

        mock_dropdown = MagicMock()
        mock_dropdown.currentIndex.return_value = 0
        mock_dropdown.currentData.return_value = None
        mock_dropdown.currentText.return_value = ""

        with patch("utils.save_config") as mock_save:
            utils.handle_save_location_dropdown(
                mock_obj,
                mock_dropdown,
                {str(v): k for k, v in AUTOMATIC_SAVE_MAP.items()},
                "automatic_save_location",
                "automatic_save_folder",
                mock_label,
                DEFAULT_OPTIONS["automatic_save_location"],
            )
            mock_save.assert_not_called()
        self.assertEqual(mock_obj.config["automatic_save_location"], "save_to_desktop")

    def test_load_config_corrupted_preserves_corrupt_file_and_returns_empty(self):
        with patch("utils.get_user_config_path", return_value=self.config_file):
            with open(self.config_file, "w", encoding="utf-8") as f:
                f.write("invalid json contents")

            utils._config_cache = None
            loaded = utils.load_config()
            self.assertEqual(loaded, {})

            # Verify a .corrupt file was preserved
            corrupt_files = [f for f in os.listdir(self.temp_dir) if ".corrupt." in f]
            self.assertTrue(len(corrupt_files) > 0)

    def test_save_config_non_serializable_does_not_corrupt_existing_file(self):
        with patch("utils.get_user_config_path", return_value=self.config_file):
            good_data = {"sync_tool": "ffsubsync"}
            utils.save_config(good_data)

            # Try saving an un-serializable object (e.g. a set)
            bad_data = {"sync_tool": "ffsubsync", "bad_value": {1, 2, 3}}
            utils.save_config(bad_data)

            # Main config should still be intact with good_data
            utils._config_cache = None
            loaded = utils.load_config()
            self.assertEqual(loaded, good_data)

    def test_default_options_contains_sync_tool_options(self):
        self.assertIn("lapse_mode", DEFAULT_OPTIONS)
        self.assertIn("lapse_split_penalty", DEFAULT_OPTIONS)
        self.assertIn("alass_split_penalty", DEFAULT_OPTIONS)
        self.assertIn("ffsubsync_dont_fix_framerate", DEFAULT_OPTIONS)
        self.assertEqual(DEFAULT_OPTIONS["lapse_split_penalty"], 6)
        self.assertEqual(DEFAULT_OPTIONS["alass_split_penalty"], 7)
        self.assertEqual(DEFAULT_OPTIONS["lapse_mode"], "auto")

    def test_atomic_write_config_retries_transient_permission_error(self):
        real_replace = os.replace
        calls = {"count": 0}

        def flaky_replace(src, dst):
            calls["count"] += 1
            if calls["count"] < 3:
                raise PermissionError("locked by antivirus")
            return real_replace(src, dst)

        with (
            patch("utils.get_user_config_path", return_value=self.config_file),
            patch("utils.os.replace", side_effect=flaky_replace),
            patch("utils.time.sleep"),
        ):
            utils.save_config({"automatic_save_location": "save_to_desktop"})

        self.assertEqual(calls["count"], 3)
        utils._config_cache = None
        with patch("utils.get_user_config_path", return_value=self.config_file):
            loaded = utils.load_config()
        self.assertEqual(loaded["automatic_save_location"], "save_to_desktop")

    def test_lapse_skip_version_survives_subsequent_update_config(self):
        from PyQt6.QtWidgets import QApplication, QMessageBox

        _app = QApplication.instance() or QApplication(["-platform", "offscreen"])
        parent = MagicMock()
        parent.config = dict(DEFAULT_OPTIONS)
        parent.config["automatic_save_location"] = "save_to_desktop"

        with patch("utils.get_user_config_path", return_value=self.config_file):
            utils.save_config(parent.config)

            class FakeMsgBox:
                def __init__(self, _parent):
                    self._buttons = []

                def setIcon(self, *_a):
                    pass

                def setWindowTitle(self, *_a):
                    pass

                def setText(self, *_a):
                    pass

                def setInformativeText(self, *_a):
                    pass

                def addButton(self, *args):
                    btn = object()
                    self._buttons.append(btn)
                    return btn

                def setDefaultButton(self, *_a):
                    pass

                def setEscapeButton(self, *_a):
                    pass

                def exec(self):
                    return 0

                def clickedButton(self):
                    return self._buttons[2]  # skip_button

            with patch.object(QMessageBox, "__new__", side_effect=lambda cls, p=None: FakeMsgBox(p)):
                utils._show_lapse_update_dialog(parent, "9.9.9", "2.6.0")

            # Now simulate another setting change via update_config(parent, ...)
            utils.update_config(parent, "add_tool_prefix", True)

            utils._config_cache = None
            reloaded = utils.load_config()
            self.assertEqual(reloaded["lapse_skip_version"], "9.9.9")
            self.assertEqual(reloaded["automatic_save_location"], "save_to_desktop")
            self.assertTrue(reloaded["add_tool_prefix"])

    def test_gui_save_to_desktop_persists_across_restart(self):
        from PyQt6.QtWidgets import QApplication
        from gui import autosubsyncapp
        from gui_automatic_tab import attach_functions_to_autosubsyncapp as attach_auto
        from gui_manual_tab import attach_functions_to_autosubsyncapp as attach_manual
        from gui_batch_mode import attach_functions_to_autosubsyncapp as attach_batch
        from gui_auto_pairing import attach_functions_to_autosubsyncapp as attach_pairing
        from gui_multiple_subs import attach_functions_to_autosubsyncapp as attach_multiple

        _app = QApplication.instance() or QApplication(["-platform", "offscreen"])
        attach_auto(autosubsyncapp)
        attach_manual(autosubsyncapp)
        attach_batch(autosubsyncapp)
        attach_pairing(autosubsyncapp)
        attach_multiple(autosubsyncapp)

        with (
            patch("utils.get_user_config_path", return_value=self.config_file),
            patch("gui.QTimer.singleShot", side_effect=lambda ms, cb: None),
            patch("gui.check_for_updates_startup"),
            patch("gui.check_for_lapse_updates_startup"),
        ):
            utils._config_cache = None
            w1 = autosubsyncapp()
            try:
                idx = w1.save_combo.findData("save_to_desktop")
                self.assertGreaterEqual(idx, 0)
                w1.save_combo.setCurrentIndex(idx)
                self.assertEqual(w1.config["automatic_save_location"], "save_to_desktop")
            finally:
                w1.close()
                w1.deleteLater()

            # Simulate a cold restart with cleared cache
            utils._config_cache = None
            w2 = autosubsyncapp()
            try:
                self.assertEqual(w2.config["automatic_save_location"], "save_to_desktop")
                self.assertEqual(w2.save_combo.currentData(), "save_to_desktop")
            finally:
                w2.close()
                w2.deleteLater()


if __name__ == "__main__":
    unittest.main()
