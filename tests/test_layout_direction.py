"""Offscreen tests for layout direction and language changes."""

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(
    0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main"))
)

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QApplication, QMessageBox

import gui
from gui_log_window import LogWindow

LTR = Qt.LayoutDirection.LeftToRight
RTL = Qt.LayoutDirection.RightToLeft


class TestLayoutDirection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(
            ["test", "-platform", "offscreen"]
        )

    def setUp(self):
        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        self.app.setLayoutDirection(LTR)

    def window(self, locale):
        config = {"language": locale, "check_updates_startup": False}
        with (
            patch.object(gui, "load_config", return_value=config),
            patch.object(gui.autosubsyncapp, "initUI"),
            patch.object(gui.autosubsyncapp, "apply_theme"),
        ):
            widget = gui.autosubsyncapp()
        self.addCleanup(widget.deleteLater)
        return widget

    def test_startup_uses_the_selected_language(self):
        for locale in ("ar_SA", "fa_IR", "ur_PK", "en_US", "zh_CN"):
            with self.subTest(locale=locale):
                window = self.window(locale)
                expected = RTL if locale in ("ar_SA", "fa_IR", "ur_PK") else LTR
                self.assertEqual(self.app.layoutDirection(), expected)
                self.assertEqual(window.layoutDirection(), expected)
                self.assertEqual(window.batch_tree_view.layoutDirection(), LTR)

    @patch.object(gui, "restart_application")
    @patch.object(gui, "save_config")
    @patch.object(QMessageBox, "question")
    def test_switch_only_after_confirmation(self, question, save, restart):
        window = self.window("en_US")
        action = QAction(window)
        action.setCheckable(True)
        window.language_actions = {"en_US": action}
        question.return_value = QMessageBox.StandardButton.No
        window.change_language("fa_IR")
        save.assert_not_called()
        restart.assert_not_called()
        self.assertTrue(action.isChecked())
        self.assertEqual(self.app.layoutDirection(), LTR)

        question.return_value = QMessageBox.StandardButton.Yes
        window.change_language("fa_IR")
        self.assertEqual(self.app.layoutDirection(), RTL)
        self.assertEqual(window.config["language"], "fa_IR")
        save.assert_called_once_with(window.config)
        restart.assert_called_once()
        window.change_language("en_US")
        self.assertEqual(self.app.layoutDirection(), LTR)

    def test_scrollbar_padding_moves_to_the_left(self):
        self.app.setLayoutDirection(RTL)
        page, layout = gui.autosubsyncapp._container(None)
        self.addCleanup(page.deleteLater)
        bar = page._scroll_area.verticalScrollBar()
        bar.setRange(0, 100)
        self.assertEqual(layout.contentsMargins().left(), 10)
        self.assertEqual(layout.contentsMargins().right(), 0)
        bar.setRange(0, 0)
        self.assertEqual(layout.contentsMargins().left(), 0)

    def test_logs_and_file_names_remain_ltr(self):
        self.app.setLayoutDirection(RTL)
        log = LogWindow()
        self.addCleanup(log.deleteLater)
        self.assertEqual(log.layoutDirection(), RTL)
        self.assertEqual(log.log_text.layoutDirection(), LTR)
        box = gui.InputBox(input_type="subtitle")
        self.addCleanup(box.deleteLater)
        self.assertEqual(box.layoutDirection(), RTL)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "clip.العربية.03.srt")
            with open(path, "w", encoding="utf-8"):
                pass
            box.set_file(path)
            self.assertEqual(box.layoutDirection(), LTR)
            self.assertEqual(box.file_path, path)
            self.assertIn("العربية.\u200e", box.text())
            box.reset_to_default()
            self.assertEqual(box.layoutDirection(), RTL)
