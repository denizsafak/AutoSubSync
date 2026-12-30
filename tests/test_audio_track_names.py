"""Reference track names in the Other options dialog."""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main")))

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QDialog, QVBoxLayout

import gui_automatic_tab as tab


class TestAudioTrackNames(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["-platform", "offscreen"])

    def setUp(self):
        self.dialog = QDialog()
        self.addCleanup(self.dialog.deleteLater)
        self.slider, self.label = tab._create_slider(
            self.dialog, QVBoxLayout(self.dialog), "Audio track", -1, 9, 1
        )
        self.slider.setToolTip("Choose an audio track")

    def test_audio_order_and_slider_changes(self):
        # Video and subtitle streams may precede or separate audio streams.
        streams = [
            {"index": 1, "tags": {"language": "eng"}},
            {"index": 3, "tags": {"title": "解说", "language": "zho"}},
        ]
        tab._set_audio_track_names(self.slider, streams)
        self.assertIn("1", self.label.text())
        self.assertIn("解说", self.label.text())
        self.assertIn("zho", self.label.text())
        self.assertIn("Choose an audio track", self.slider.toolTip())
        self.assertIn("eng", self.slider.toolTip())
        self.slider.setValue(0)
        self.assertIn("eng", self.label.text())
        self.assertNotIn("解说", self.label.text())
        for value in (-1, 2, 9):
            self.slider.setValue(value)
            self.assertEqual(self.label.text(), str(value))

    def test_missing_tags_do_not_shift_later_titles(self):
        streams = [{}, {"tags": {"language": "und"}}, {"tags": {"title": "<b>Mix</b>"}}]
        tab._set_audio_track_names(self.slider, streams)
        self.assertEqual(self.label.text(), "1")
        self.slider.setValue(2)
        self.assertIn("<b>Mix</b>", self.label.text())
        self.assertEqual(self.label.textFormat(), Qt.TextFormat.PlainText)
        self.assertNotIn("<b>Mix</b>", self.slider.toolTip())

    def test_mp4_handler_and_codec_fallback(self):
        streams = [
            {"tags": {"handler_name": "Commentary"}},
            {"tags": {"handler_name": "SoundHandler"}, "codec_name": "aac"},
        ]
        tab._set_audio_track_names(self.slider, streams)
        self.assertIn("aac", self.label.text())
        self.slider.setValue(0)
        self.assertIn("Commentary", self.label.text())

    def test_no_probe_for_non_video_references(self):
        with patch.object(tab, "QProcess") as process:
            for path in (None, "reference.srt", "https://example.org/video.mkv"):
                tab._load_audio_track_names(self.dialog, self.slider, path)
            process.assert_not_called()
        self.assertEqual(self.label.text(), "1")
