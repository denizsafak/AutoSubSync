"""Manual shift of subtitle timings (main/sync_manual.py)."""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(
    0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main"))
)

from sync_manual import shift_subtitle  # noqa: E402


class TestShiftSubtitle(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_shift_vtt_cues_without_hours(self):
        vtt_file = os.path.join(self.temp_dir, "short.vtt")
        with open(vtt_file, "w", encoding="utf-8") as f:
            f.write("WEBVTT\n\n00:01.000 --> 00:04.000\nHello\n")
        out_file = os.path.join(self.temp_dir, "shifted.vtt")

        shift_subtitle(vtt_file, 2000, out_file)

        with open(out_file, "r", encoding="utf-8") as f:
            self.assertIn("00:00:03.000 --> 00:00:06.000", f.read())

    def test_shift_vtt_with_tabs_and_spaces(self):
        source = os.path.join(self.temp_dir, "mixed.vtt")
        output = os.path.join(self.temp_dir, "shifted.vtt")
        header = "WEBVTT sample 00:01.000\t-->  00:02.000"
        with open(source, "w", encoding="utf-8") as f:
            f.write(header + "\n\n00:03.000\t-->  00:04.000 align:start\nHello\n")

        shift_subtitle(source, 1000, output)

        with open(output, encoding="utf-8") as f:
            lines = f.read().splitlines()
            self.assertEqual(lines[0], header)
            self.assertEqual(lines[2], "00:00:04.000\t-->  00:00:05.000 align:start")

    def test_shift_dfxp_keeps_ttml_clock_times(self):
        dfxp_file = os.path.join(self.temp_dir, "clock.dfxp")
        with open(dfxp_file, "w", encoding="utf-8") as f:
            f.write('<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
                    '<p begin="00:00:03.000" end="00:00:04.5">Line</p></div></body></tt>')
        out_file = os.path.join(self.temp_dir, "shifted.dfxp")

        shift_subtitle(dfxp_file, 2000, out_file)

        with open(out_file, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn('begin="00:00:05.000"', content)
        self.assertIn('end="00:00:06.500"', content)

    def test_shift_microdvd_sub_frames(self):
        sub_file = os.path.join(self.temp_dir, "movie.sub")
        with open(sub_file, "w", encoding="utf-8") as f:
            f.write("{1}{1}25.000\n{25}{75}Hello there\n")
        out_file = os.path.join(self.temp_dir, "shifted.sub")

        shift_subtitle(sub_file, 2000, out_file)

        with open(out_file, "r", encoding="utf-8") as f:
            self.assertEqual(f.read().splitlines(), ["{1}{1}25.000", "{75}{125}Hello there"])


if __name__ == "__main__":
    unittest.main()
