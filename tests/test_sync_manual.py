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

    def test_shift_srt_hours_and_spacing(self):
        shifted = {
            "0:00:01,000 --> 0:00:04,000": "00:00:03,000 --> 00:00:06,000",
            "00:00:05,000  -->\t00:00:06,000": "00:00:07,000  -->\t00:00:08,000",
            "00:00:07,000-->00:00:08,000": "00:00:09,000-->00:00:10,000",
            "99:59:59,000 --> 100:00:01,000": "100:00:01,000 --> 100:00:03,000",
        }
        source = os.path.join(self.temp_dir, "movie.srt")
        output = os.path.join(self.temp_dir, "shifted.srt")
        with open(source, "w", encoding="utf-8") as f:
            f.writelines(f"{i}\n{times}\nHello\n\n" for i, times in enumerate(shifted, 1))

        shift_subtitle(source, 2000, output)

        with open(output, encoding="utf-8") as f:
            self.assertEqual(f.read().splitlines()[1::4], list(shifted.values()))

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

    def test_shift_ttml_time_formats(self):
        shifted = {
            'begin="10010000t" end="30030000t"': 'begin="3.001s" end="5.003s"',
            'begin="1500ms" end="1.5m"': 'begin="3.5s" end="92s"',
            'begin="4.5s" region="top" end="5.25s"': 'begin="6.5s" region="top" end="7.25s"',
            'begin="00:00:59" dur="500ms"': 'begin="00:01:01.000" dur="500ms"',
            'begin="00:00:01:12" end="00:00:02:00"': 'begin="00:00:03:12" end="00:00:04:00"',
        }
        for extension in (".ttml", ".dfxp", ".itt"):
            with self.subTest(extension):
                source = os.path.join(self.temp_dir, f"times{extension}")
                output = os.path.join(self.temp_dir, f"shifted{extension}")
                with open(source, "w", encoding="utf-8") as f:
                    f.write('<tt xmlns="http://www.w3.org/ns/ttml" '
                            'xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:tickRate="10000000"><body><div>\n')
                    f.writelines(f"<p {times}>Line</p>\n" for times in shifted)
                    f.write("</div></body></tt>\n")

                shift_subtitle(source, 2000, output)

                with open(output, encoding="utf-8") as f:
                    lines = f.read().splitlines()
                self.assertEqual(lines[1:-1], [f"<p {times}>Line</p>" for times in shifted.values()])

    def test_shift_ttml_uses_the_declared_frame_rate(self):
        source = os.path.join(self.temp_dir, "frames.itt")
        output = os.path.join(self.temp_dir, "shifted.itt")
        with open(source, "w", encoding="utf-8") as f:
            f.write('<tt xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:frameRate="30"><body><div>\n'
                    '<p begin="00:00:01:29" end="00:00:59:15">Line</p>\n'
                    '<p begin="30f" end="75f">Line</p>\n</div></body></tt>')

        shift_subtitle(source, 1000, output)

        with open(output, encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[1], '<p begin="00:00:02:29" end="00:01:00:15">Line</p>')
        self.assertEqual(lines[2], '<p begin="2s" end="3.5s">Line</p>')

    def test_shift_microdvd_sub_frames(self):
        sub_file = os.path.join(self.temp_dir, "movie.sub")
        with open(sub_file, "w", encoding="utf-8") as f:
            f.write("{1}{1}25.000\n{25}{75}Hello there\n")
        out_file = os.path.join(self.temp_dir, "shifted.sub")

        shift_subtitle(sub_file, 2000, out_file)

        with open(out_file, "r", encoding="utf-8") as f:
            self.assertEqual(f.read().splitlines(), ["{1}{1}25.000", "{75}{125}Hello there"])

    def test_shift_smi_sync_tag_in_any_case(self):
        smi_file = os.path.join(self.temp_dir, "movie.smi")
        with open(smi_file, "w", encoding="utf-8") as f:
            f.write("<SYNC Start=1000><P Class=KRCC>One\n"
                    "<Sync Start=2000><P Class=KRCC>Two\n"
                    "<SYNC  START=3000><P Class=KRCC>Three\n")
        out_file = os.path.join(self.temp_dir, "shifted.smi")

        shift_subtitle(smi_file, 500, out_file)

        with open(out_file, "r", encoding="utf-8") as f:
            self.assertEqual(f.read().splitlines(), [
                "<SYNC Start=1500><P Class=KRCC>One",
                "<Sync Start=2500><P Class=KRCC>Two",
                "<SYNC  START=3500><P Class=KRCC>Three",
            ])


if __name__ == "__main__":
    unittest.main()
