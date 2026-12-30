"""Offline tests for dual-language ASS export after synchronization."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pysubs2

sys.path.insert(
    0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main"))
)

import cli
import sync_core
from constants import DEFAULT_OPTIONS, LANGUAGES
from dual_ass import write_dual_ass

TOP = "1\n00:00:01,100 --> 00:00:04,250\nCafé\nLine two\n"
BOTTOM = "1\n00:00:02,300 --> 00:00:05,100\n你好！\n"


class TestDualASS(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.ref = self.folder / "reference.srt"
        self.ref.write_text(TOP, encoding="utf-16")
        self.sub = self.folder / "source.srt"
        self.sub.write_text(BOTTOM.replace("02,300", "01,000"), encoding="utf-8")
        self.out = self.folder / "synced.srt"

    def test_separate_tracks_keep_their_own_times_and_line_breaks(self):
        self.out.write_text(BOTTOM, encoding="utf-8")
        path = write_dual_ass(self.ref, self.out)
        self.assertEqual(Path(path), self.folder / "synced.dual.ass")
        dual = pysubs2.load(path, encoding="utf-8-sig")
        self.assertEqual([c.plaintext for c in dual], ["Café\nLine two", "你好！"])
        self.assertEqual([(c.start, c.end) for c in dual], [(1100, 4250), (2300, 5100)])
        self.assertEqual([int(dual.styles[c.style].alignment) for c in dual], [8, 2])
        self.assertEqual(self.ref.read_text(encoding="utf-16"), TOP)
        self.assertEqual(self.out.read_text(encoding="utf-8"), BOTTOM)

    def test_style_overrides_comments_and_existing_output(self):
        ref = self.folder / "positioned.ass"
        track = pysubs2.SSAFile()
        track.append(
            pysubs2.SSAEvent(start=3000, end=4000, text=r"{\an2\pos(20,30)}Top")
        )
        track.append(
            pysubs2.SSAEvent(start=3100, end=3200, type="Comment", text="editor")
        )
        track.save(str(ref))
        self.out.write_text(BOTTOM, encoding="utf-8")
        existing = self.folder / "synced.dual.ass"
        existing.write_bytes(b"keep me")
        path = write_dual_ass(ref, self.out)
        self.assertNotEqual(Path(path), existing)
        self.assertEqual(existing.read_bytes(), b"keep me")
        dual = pysubs2.load(path, encoding="utf-8-sig")
        self.assertEqual([c.text for c in dual], ["你好！", "Top"])
        self.assertEqual(int(dual.styles[dual[1].style].alignment), 8)

    def test_webvtt_and_ssa_with_different_cue_counts(self):
        top = self.folder / "reference.vtt"
        top.write_text(
            "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nOne\n\n"
            "00:00:01.000 --> 00:00:02.000\nTwo\n",
            encoding="utf-8",
        )
        bottom = self.folder / "synced.ssa"
        track = pysubs2.SSAFile()
        track.append(pysubs2.SSAEvent(start=500, end=2000, text="Both"))
        track.save(str(bottom))
        path = write_dual_ass(top, bottom)
        dual = pysubs2.load(path, encoding="utf-8-sig")
        self.assertEqual([cue.text for cue in dual], ["One", "Both", "Two"])

    def test_binary_input_is_skipped_before_reading_it_as_text(self):
        with patch("dual_ass.detect_encoding") as detect:
            with self.assertRaises(ValueError):
                write_dual_ass(self.folder / "track.sup", self.out)
        detect.assert_not_called()

    def test_french_track_with_low_and_high_confidence_macroman_guesses(self):
        top = "1\n00:00:00,000 --> 00:00:01,000\nÇa va bien ?\n"
        self.out.write_text(BOTTOM, encoding="utf-8")
        detector = Mock()
        normalizer = Mock()
        normalizer.from_bytes.return_value.best.return_value.language = "French"
        for encoding, confidence in [("cp1252", 0.08), ("macroman", 0.98)]:
            with (
                self.subTest(encoding=encoding),
                patch("utils.cchardet", None),
                patch("utils.chardet", detector),
                patch("utils.charset_normalizer", normalizer),
            ):
                self.ref.write_bytes(top.encode(encoding))
                detector.detect.return_value = {
                    "encoding": "MacRoman",
                    "confidence": confidence,
                }
                path = write_dual_ass(self.ref, self.out)
                dual = pysubs2.load(path, encoding="utf-8-sig")
                self.assertEqual(dual[0].plaintext, "Ça va bien ?")

    def run_sync(self, enabled=True, code=0):
        def tool(cmd, callbacks, **kwargs):
            if not code:
                self.out.write_text(BOTTOM, encoding="utf-8")
            return code

        with (
            patch("resources.lapse_download.installed", return_value=sys.executable),
            patch.object(sync_core, "run_executable_tool", side_effect=tool),
        ):
            return sync_core.run_sync(
                str(self.ref),
                str(self.sub),
                tool="lapse",
                output=str(self.out),
                config=dict(DEFAULT_OPTIONS, dual_ass=enabled),
            )

    def test_sidecar_uses_the_synced_file(self):
        result = self.run_sync()
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.output_path, str(self.out))
        self.assertIsNone(result.dual_error)
        dual = pysubs2.load(result.dual_output, encoding="utf-8-sig")
        self.assertEqual(dual[1].start, 2300)

    def test_no_sidecar_when_disabled_or_sync_fails(self):
        self.assertFalse(DEFAULT_OPTIONS["dual_ass"])
        self.assertTrue(self.run_sync(enabled=False).ok)
        self.assertFalse(self.run_sync(code=1).ok)
        self.assertFalse(list(self.folder.glob("*.ass")))

    def test_empty_track_reports_separate_error_and_keeps_sync(self):
        self.ref.write_text("no subtitle cues", encoding="utf-8")
        result = self.run_sync()
        self.assertTrue(result.ok)
        self.assertIsNone(result.dual_output)
        self.assertTrue(result.dual_error)
        self.assertEqual(self.out.read_text(encoding="utf-8"), BOTTOM)
        self.assertFalse(list(self.folder.glob("*.ass")))

    def test_cli_flags_override_saved_preferences(self):
        import texts

        self.assertEqual(set(texts.DUAL_ASS._translations), set(LANGUAGES.values()))
        parser = cli.build_parser()
        for prefix in (["sync", "a.srt", "b.srt"], ["batch", "--folder", "."]):
            with self.subTest(prefix=prefix):
                for flag, expected in [("--dual-ass", True), ("--no-dual-ass", False)]:
                    args = parser.parse_args(prefix + [flag])
                    config = {"dual_ass": not expected}
                    cli._apply_common_overrides(config, args)
                    self.assertEqual(config["dual_ass"], expected)
