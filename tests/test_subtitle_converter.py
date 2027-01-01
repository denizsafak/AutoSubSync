import os
import sys
import tempfile
import unittest
import shutil
from unittest.mock import ANY, patch

# Ensure main directory is in path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main")))

from subtitle_converter import (
    convert_to_srt,
    format_ass_time,
    convert_ass_to_srt,
    convert_vtt_to_srt,
    convert_sbv_to_srt,
    convert_sub_to_srt,
)


class TestSubtitleConverter(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_format_ass_time_precision_and_overflows(self):
        # Exact milliseconds
        self.assertEqual(format_ass_time("0:00:01.00"), "00:00:01,000")
        self.assertEqual(format_ass_time("0:00:08.20"), "00:00:08,200")
        self.assertEqual(format_ass_time("0:00:05.50"), "00:00:05,500")
        # Floating point rounding boundary
        self.assertEqual(format_ass_time("1:02:59.99"), "01:02:59,990")
        self.assertEqual(format_ass_time("0:59:59.99"), "00:59:59,990")

    def test_convert_ass_with_formatting_and_styles(self):
        ass_content = """[Script Info]
Title: Sample ASS
ScriptType: v4.00+

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:01:05.12,0:01:09.85,Default,,0,0,0,,Line 1 with {i}italics{/i} and {b}bold{/b}
Dialogue: 0,0:01:10.00,0:01:14.25,Default,,0,0,0,,Line 2 standard text
Dialogue: 0,0:01:15.00,0:01:18.00,Default,,0,0,0,,Line 3\\Nwith line break
"""
        ass_file = os.path.join(self.temp_dir, "test.ass")
        with open(ass_file, "w", encoding="utf-8") as f:
            f.write(ass_content)

        out_srt = os.path.join(self.temp_dir, "test.srt")
        convert_ass_to_srt(ass_file, out_srt)

        self.assertTrue(os.path.exists(out_srt))
        with open(out_srt, "r", encoding="utf-8") as f:
            srt_content = f.read()

        self.assertIn("00:01:05,120 --> 00:01:09,850", srt_content)
        self.assertIn("Line 1 with <i>italics</i> and <b>bold</b>", srt_content)
        self.assertIn("00:01:10,000 --> 00:01:14,250", srt_content)
        self.assertIn("Line 2 standard text", srt_content)
        self.assertIn("Line 3\nwith line break", srt_content)

    def test_convert_ass_override_tags_and_comment_lines(self):
        ass_content = """[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,{\\an8}{\\i1}Italic{\\i0} start and {\\b1}bold{\\b0}
Comment: 0,0:00:03.50,0:00:04.00,Default,,0,0,0,,translator note, not shown
Dialogue: 0,0:00:05.00,0:00:06.00,Default,,0,0,0,,Next line
"""
        ass_file = os.path.join(self.temp_dir, "tags.ass")
        with open(ass_file, "w", encoding="utf-8") as f:
            f.write(ass_content)

        out_srt = os.path.join(self.temp_dir, "tags.srt")
        convert_ass_to_srt(ass_file, out_srt)
        with open(out_srt, "r", encoding="utf-8") as f:
            srt_content = f.read()

        self.assertIn("00:00:01,000 --> 00:00:03,000\n<i>Italic</i> start and <b>bold</b>\n\n", srt_content)
        self.assertNotIn("translator note", srt_content)

    def test_convert_ass_escapes_and_trailing_section(self):
        ass_content = """[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,First\\hpart\\nsecond part
Dialogue: 0,0:00:05.00,0:00:06.00,Default,,0,0,0,,Last line

[Aegisub Project Garbage]
Audio File: episode.mkv
Video File: episode.mkv
"""
        ass_file = os.path.join(self.temp_dir, "escapes.ass")
        with open(ass_file, "w", encoding="utf-8") as f:
            f.write(ass_content)

        out_srt = os.path.join(self.temp_dir, "escapes.srt")
        convert_ass_to_srt(ass_file, out_srt)
        with open(out_srt, "r", encoding="utf-8") as f:
            srt_content = f.read()

        self.assertEqual(
            srt_content,
            "1\n00:00:01,000 --> 00:00:03,000\nFirst part\nsecond part\n\n"
            "2\n00:00:05,000 --> 00:00:06,000\nLast line\n\n",
        )

    def test_convert_microdvd_frames(self):
        sub_file = os.path.join(self.temp_dir, "frames.sub")
        with open(sub_file, "w", encoding="utf-8") as f:
            f.write("{1}{1}25.000\n{250}{500}Hello|world\n{1000}{1100}Second\n")

        out_srt = os.path.join(self.temp_dir, "frames.srt")
        convert_sub_to_srt(sub_file, out_srt)
        with open(out_srt, "r", encoding="utf-8") as f:
            srt_content = f.read()

        self.assertTrue(srt_content.startswith("1\n00:00:10,000 --> 00:00:20,000\nHello\nworld\n\n"))
        self.assertIn("2\n00:00:40,000 --> 00:00:44,000\nSecond", srt_content)

    def test_convert_sub_keeps_every_subtitle(self):
        subviewer = "00:00:01.00,00:00:02.00\nFirst\n\n{}00:00:03.00,00:00:04.00\nSecond\n"
        microdvd = "{{1}}{{1}}25.000\n{}{{25}}{{50}}First\n{}{{75}}{{100}}Second\n"
        header = ("[INFORMATION]\n[TITLE]Movie\n[END INFORMATION]\n[SUBTITLE]\n"
                  "[COLF]&HFFFFFF,[STYLE]bd,[SIZE]18,[FONT]Arial\n")
        files = {
            "subviewer_header": header + subviewer.format(""),
            "subviewer_empty_line": subviewer.format("\n"),
            "microdvd_empty_line": microdvd.format("", "\n"),
            "microdvd_default_style": microdvd.format("{DEFAULT}{}{c:$ffffff}\n", ""),
        }
        for name, content in files.items():
            with self.subTest(name):
                sub_file = os.path.join(self.temp_dir, f"{name}.sub")
                with open(sub_file, "w", encoding="utf-8") as f:
                    f.write(content)

                out_srt = os.path.join(self.temp_dir, f"{name}.srt")
                convert_sub_to_srt(sub_file, out_srt)
                with open(out_srt, "r", encoding="utf-8") as f:
                    self.assertEqual(
                        f.read(),
                        "1\n00:00:01,000 --> 00:00:02,000\nFirst\n\n"
                        "2\n00:00:03,000 --> 00:00:04,000\nSecond\n\n",
                    )

    def test_convert_vtt_to_srt(self):
        vtt_content = """WEBVTT

00:00:01.000 --> 00:00:04.000
Hello VTT world

00:00:05.500 --> 00:00:08.200
Second VTT line
"""
        vtt_file = os.path.join(self.temp_dir, "test.vtt")
        with open(vtt_file, "w", encoding="utf-8") as f:
            f.write(vtt_content)

        out_srt = os.path.join(self.temp_dir, "test_vtt.srt")
        convert_vtt_to_srt(vtt_file, out_srt)

        self.assertTrue(os.path.exists(out_srt))
        with open(out_srt, "r", encoding="utf-8") as f:
            srt_content = f.read()
        self.assertIn("00:00:01,000 --> 00:00:04,000", srt_content)
        self.assertIn("Hello VTT world", srt_content)

    def test_convert_vtt_without_hours_to_srt(self):
        vtt_file = os.path.join(self.temp_dir, "short.vtt")
        with open(vtt_file, "w", encoding="utf-8") as f:
            f.write("WEBVTT\n\n00:01.000 --> 00:04.000\nHello\n\n01:02:03.000 --> 01:02:05.000\nLate\n")

        out_srt = os.path.join(self.temp_dir, "short.srt")
        convert_vtt_to_srt(vtt_file, out_srt)

        with open(out_srt, "r", encoding="utf-8") as f:
            srt_content = f.read()
        self.assertIn("00:00:01,000 --> 00:00:04,000\nHello", srt_content)
        self.assertIn("01:02:03,000 --> 01:02:05,000\nLate", srt_content)

    def test_convert_vtt_decodes_references_and_drops_tag_classes(self):
        vtt_file = os.path.join(self.temp_dir, "references.vtt")
        with open(vtt_file, "w", encoding="utf-8") as f:
            f.write(
                "WEBVTT\n\n00:01.000 --> 00:03.000\n"
                "Q&amp;A with <i.loud>AT&amp;T</i>\n<b>I</b> &lt;3 you&nbsp;too &amp;lt;\n"
            )

        converted, messages = convert_to_srt(vtt_file, self.temp_dir)
        self.assertIsNotNone(converted, messages)
        with open(converted, encoding="utf-8") as f:
            srt_content = f.read()
        self.assertEqual(
            srt_content,
            "1\n00:00:01,000 --> 00:00:03,000\n"
            "Q&A with <i>AT&T</i>\n<b>I</b> <3 you\u00a0too &lt;\n\n",
        )

    def test_convert_vtt_with_tabs_and_spaces(self):
        source = os.path.join(self.temp_dir, "mixed.vtt")
        output = os.path.join(self.temp_dir, "mixed.srt")
        with open(source, "w", encoding="utf-8") as f:
            f.write("WEBVTT\n\n00:01.000 --> 00:02.000\nFirst\n\n"
                    "00:00:03.000  -->\t00:00:04.000 align:start\nSecond\n")

        convert_vtt_to_srt(source, output)

        with open(output, encoding="utf-8") as f:
            self.assertIn("2\n00:00:03,000 --> 00:00:04,000\nSecond", f.read())

    def test_convert_smi_decodes_entities_once_after_removing_tags(self):
        smi_file = os.path.join(self.temp_dir, "entities.smi")
        with open(smi_file, "w", encoding="utf-8") as f:
            f.write("""<SAMI><BODY>
<SYNC Start=500><P>&lsquo;Hello&rsquo;<br><b>&#x4E16;&#30028;</b></P>
<SYNC Start=2000><P>&nbsp;</P>
<SYNC Start=3500><P>&lt;test&gt; &amp;quot; &amp; more</P>
</BODY></SAMI>""")

        converted, messages = convert_to_srt(smi_file, self.temp_dir)
        self.assertIsNotNone(converted, messages)
        with open(converted, encoding="utf-8") as f:
            self.assertEqual(
                f.read(),
                "1\n00:00:00,500 --> 00:00:02,000\n‘Hello’\n世界\n\n"
                "2\n00:00:03,500 --> 00:00:08,500\n<test> &quot; & more\n\n",
            )

    def test_convert_sbv_to_srt(self):
        sbv_content = """0:00:01.000,0:00:04.000
Hello SBV world

0:00:05.500,0:00:08.200
Second SBV line
"""
        sbv_file = os.path.join(self.temp_dir, "test.sbv")
        with open(sbv_file, "w", encoding="utf-8") as f:
            f.write(sbv_content)

        out_srt = os.path.join(self.temp_dir, "test_sbv.srt")
        convert_sbv_to_srt(sbv_file, out_srt)

        self.assertTrue(os.path.exists(out_srt))
        with open(out_srt, "r", encoding="utf-8") as f:
            srt_content = f.read()
        self.assertIn("00:00:01,000 --> 00:00:04,000", srt_content)
        self.assertIn("Hello SBV world", srt_content)

    def test_convert_sbv_to_srt_line_breaks(self):
        """SubViewer marks a line break inside a cue with `[br]`, which SRT needs as a newline."""
        sbv_content = """0:00:01.000,0:00:04.000
First line[br]Second line[BR]Third line
"""
        sbv_file = os.path.join(self.temp_dir, "breaks.sbv")
        with open(sbv_file, "w", encoding="utf-8") as f:
            f.write(sbv_content)

        out_srt = os.path.join(self.temp_dir, "breaks.srt")
        convert_sbv_to_srt(sbv_file, out_srt)

        with open(out_srt, "r", encoding="utf-8") as f:
            srt_content = f.read()
        self.assertIn("First line\nSecond line\nThird line", srt_content)
        self.assertNotIn("[br]", srt_content.lower())

    def test_convert_to_srt_wrapper(self):
        ass_file = os.path.join(self.temp_dir, "test_wrapper.ass")
        with open(ass_file, "w", encoding="utf-8") as f:
            f.write("""[Script Info]
ScriptType: v4.00+
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Wrapper test
""")
        converted, msgs = convert_to_srt(ass_file, self.temp_dir)
        self.assertIsNotNone(converted)
        self.assertTrue(os.path.exists(converted))
        self.assertTrue(converted.endswith(".srt"))

    def test_convert_ttml_frame_clock(self):
        for attr, fraction in [
            ('ttp:frameRate="30"', "500"),
            ('ttp:frameRate="25"', "600"),
            ("", "600"),
        ]:
            with self.subTest(frame_rate=attr):
                source = os.path.join(self.temp_dir, "frames.ttml")
                with open(source, "w", encoding="utf-8") as f:
                    f.write(f"""<tt xmlns="http://www.w3.org/ns/ttml"
                        xmlns:ttp="http://www.w3.org/ns/ttml#parameter"
                        ttp:timeBase="smpte" {attr}><body><div>
<p begin="00:00:01:15" end="00:00:02:15">End</p>
<p begin="00:00:03:00" dur="00:00:00:15">Duration</p>
</div></body></tt>""")
                converted, messages = convert_to_srt(source, self.temp_dir)
                self.assertIsNotNone(converted, messages)
                with open(converted, encoding="utf-8") as f:
                    content = f.read()
                self.assertIn(f"00:00:01,{fraction} --> 00:00:02,{fraction}", content)
                self.assertIn(f"00:00:03,000 --> 00:00:03,{fraction}", content)

    def test_invalid_ttml_frame_rate_does_not_create_output(self):
        source = os.path.join(self.temp_dir, "invalid.ttml")
        with open(source, "w", encoding="utf-8") as f:
            f.write('<tt xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:frameRate="0"/>')
        converted, _ = convert_to_srt(source, self.temp_dir)
        self.assertIsNone(converted)
        self.assertFalse(os.path.exists(os.path.join(self.temp_dir, "converted_invalid.srt")))

    def test_convert_ttml_duration_without_end(self):
        source = os.path.join(self.temp_dir, "duration.ttml")
        with open(source, "w", encoding="utf-8") as f:
            f.write("""<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:tickRate="1000"><body><div>
<p begin="00:00:59.750" dur="500ms">Next minute</p>
<p begin="3599.9s" dur="250t">Next hour</p>
<p begin="1h" dur="00:00:02.5">Clock duration</p>
<p begin="3900s" end="3901s">Explicit end</p>
<p begin="01:05:02.4" end="01:05:04.25">Keep clock precision</p>
</div></body></tt>""")
        converted, messages = convert_to_srt(source, self.temp_dir)
        self.assertIsNotNone(converted, messages)
        with open(converted, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("00:00:59,750 --> 00:01:00,250", content)
        self.assertIn("00:59:59,900 --> 01:00:00,150", content)
        self.assertIn("01:00:00,000 --> 01:00:02,500", content)
        self.assertIn("01:05:00,000 --> 01:05:01,000", content)
        self.assertIn("01:05:02,400 --> 01:05:04,250", content)

    def test_convert_ttml_cues_timed_on_spans(self):
        """TTML can carry the timing on a <span> instead of the <p>, which must not crash."""
        source = os.path.join(self.temp_dir, "span_timed.ttml")
        with open(source, "w", encoding="utf-8") as f:
            f.write("""<tt xmlns="http://www.w3.org/ns/ttml"><body><div>
<p><span begin="00:00:01.000" end="00:00:02.000">Hello</span></p>
<p begin="00:00:03.000" end="00:00:04.000">Plain <span style="italic">cue</span></p>
</div></body></tt>""")
        converted, messages = convert_to_srt(source, self.temp_dir)
        self.assertIsNotNone(converted, messages)
        with open(converted, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("00:00:01,000 --> 00:00:02,000", content)
        self.assertIn("Hello", content)
        self.assertIn("00:00:03,000 --> 00:00:04,000", content)
        self.assertIn("Plain <i>cue</i>", content)

    def test_convert_ttml_times_have_three_decimals(self):
        # Players read "00:00:01,5" as 1.005 seconds and skip "00:00:01" and "30f"
        times = {
            'begin="00:00:01" end="00:00:03"': "00:00:01,000 --> 00:00:03,000",
            'begin="00:00:01.5" end="00:00:03.25"': "00:00:01,500 --> 00:00:03,250",
            'begin="00:00:01.250000" end="00:00:59.9996"': "00:00:01,250 --> 00:01:00,000",
            'begin="30f" end="75f"': "00:00:01,000 --> 00:00:02,500",
            'begin="00:00:01.5" dur="15f"': "00:00:01,500 --> 00:00:02,000",
        }
        source = os.path.join(self.temp_dir, "decimals.ttml")
        with open(source, "w", encoding="utf-8") as f:
            f.write('<tt xmlns="http://www.w3.org/ns/ttml" '
                    'xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:frameRate="30"><body><div>\n')
            f.writelines(f"<p {time}>Line</p>\n" for time in times)
            f.write("</div></body></tt>")
        converted, messages = convert_to_srt(source, self.temp_dir)
        self.assertIsNotNone(converted, messages)
        with open(converted, encoding="utf-8") as f:
            self.assertEqual([line for line in f.read().splitlines() if "-->" in line], list(times.values()))

    def _convert_ttml_body(self, body, root_attrs=""):
        source = os.path.join(self.temp_dir, "whitespace.ttml")
        with open(source, "w", encoding="utf-8") as f:
            f.write(
                f'<tt xmlns="http://www.w3.org/ns/ttml" {root_attrs}>'
                f"<body><div>{body}</div></body></tt>"
            )
        converted, messages = convert_to_srt(source, self.temp_dir)
        self.assertIsNotNone(converted, messages)
        with open(converted, encoding="utf-8") as f:
            return f.read()

    def test_convert_indented_ttml_has_no_blank_lines_inside_a_subtitle(self):
        # A blank line ends an SRT subtitle, so "Second line" was cut off
        content = self._convert_ttml_body("""
      <p begin="00:00:01.000" end="00:00:03.000">
        <span>First line</span>
        <br/>
        <span style="italic">Second line</span>
      </p>
      <p begin="00:00:04.000" end="00:00:06.000">
        One sentence that the
        editor wrapped.
      </p>
      <p begin="00:00:07.000" end="00:00:08.000">Top<br/><br/>Bottom</p>
    """)
        self.assertEqual(
            content,
            "1\n00:00:01,000 --> 00:00:03,000\nFirst line\n<i>Second line</i>\n\n"
            "2\n00:00:04,000 --> 00:00:06,000\nOne sentence that the editor wrapped.\n\n"
            "3\n00:00:07,000 --> 00:00:08,000\nTop\nBottom\n\n",
        )

    def test_convert_ttml_keeps_whitespace_when_the_document_asks_for_it(self):
        text = '<p begin="1s" end="2s">- One   two\n  - Three\n\n  - Four</p>'
        expected = "1\n00:00:01,000 --> 00:00:02,000\n- One   two\n  - Three\n  - Four\n\n"
        # Inherited from the root element, and set on the subtitle itself
        self.assertEqual(self._convert_ttml_body(text, 'xml:space="preserve"'), expected)
        self.assertEqual(
            self._convert_ttml_body(text.replace("<p ", '<p xml:space="preserve" ')), expected
        )
        # The nearest setting wins
        self.assertIn(
            "- One two - Three - Four\n",
            self._convert_ttml_body(
                text.replace("<p ", '<p xml:space="default" '), 'xml:space="preserve"'
            ),
        )

    def _ttml_times(self, times, root_attrs):
        body = "\n".join(f"<p {time}>Line</p>" for time in times)
        return [line for line in self._convert_ttml_body(body, root_attrs).splitlines() if "-->" in line]

    def test_convert_ttml_rounds_only_the_final_time(self):
        times = {
            'begin="00:00:01.0004" dur="0.0004s"': "00:00:01,000 --> 00:00:01,001",
            'begin="00:00:01.0004" dur="00:00:00.0004"': "00:00:01,000 --> 00:00:01,001",
            # The end of one subtitle is the start of the next, at 1.9666... seconds
            'begin="00:00:01:01" dur="28f"': "00:00:01,033 --> 00:00:01,967",
            'begin="00:00:01:29" end="59.9996s"': "00:00:01,967 --> 00:01:00,000",
        }
        root = 'xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:frameRate="30"'
        self.assertEqual(self._ttml_times(times, root), list(times.values()))

    def test_convert_ttml_frame_rate_multiplier(self):
        times = {
            'begin="107892f" end="108000f"': "00:59:59,996 --> 01:00:03,600",
            'begin="01:00:00.000" end="01:00:00:10"': "01:00:00,000 --> 01:00:00,334",
            'begin="00:00:01:29" end="00:00:02:00"': "00:00:01,968 --> 00:00:02,000",
        }
        root = "xmlns:p='http://www.w3.org/ns/ttml#parameter' p:frameRate='30' p:frameRateMultiplier='{}'"
        self.assertEqual(self._ttml_times(times, root.format("1000 1001")), list(times.values()))
        for invalid in ("", "1000", "1000/1001", "1000 0"):
            with self.subTest(invalid):
                self.assertEqual(
                    self._ttml_times(['begin="30f" end="108000f"'], root.format(invalid)),
                    ["00:00:01,000 --> 01:00:00,000"],
                )

    def test_convert_ttml_keeps_subtitles_with_a_frame_number_out_of_range(self):
        # There is no frame 30 at 30 fps, or 29 at the 25 fps used without ttp:frameRate
        declared = {
            'begin="00:00:01:30" end="00:00:03:00"': "00:00:02,000 --> 00:00:03,000",
            'begin="00:00:01:30" dur="1s"': "00:00:02,000 --> 00:00:03,000",
            'begin="1s" dur="00:00:01:30"': "00:00:01,000 --> 00:00:03,000",
            'begin="00:00:01:29" end="00:00:04:00" dur="1s"': "00:00:01,967 --> 00:00:04,000",
        }
        root = 'xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:frameRate="30"'
        self.assertEqual(self._ttml_times(declared, root), list(declared.values()))
        missing = {'begin="00:00:01:29" dur="1s"': "00:00:02,160 --> 00:00:03,160"}
        self.assertEqual(self._ttml_times(missing, ""), list(missing.values()))

    def test_convert_ttml_reads_broken_numbers_quickly(self):
        times = {
            # Without subTest, so that code that expands an exponent fails here and never tries the next one
            "1e400": "1e400",
            "1e999999999": "1e999999999",
            "00:00:1e999999999": "00:00:1e999999999",
            "1e-999999999": "00:00:00,000",
            "1e1": "00:00:10,000",
            "9" * 5000: "9" * 5000,
            f"0.{'1' * 5000}s": "00:00:00,111",
            "3/2": "3/2",
            "1.2.3s": "1.2.3s",
            "inf": "inf",
            "00:01.5": "00:01,5",
            "00:00:1e1": "00:00:1e1",
            "00:00:01.5:03": "00:00:01.5:03",
        }
        for time, expected in times.items():
            lines = self._ttml_times([f'begin="{time}" end="99s"'], "")
            self.assertEqual(lines, [f"{expected} --> 00:01:39,000"])
        for rate in ("9" * 400, "9" * 4000):
            root = f'xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:frameRate="{rate}" ttp:tickRate="{rate}"'
            self.assertEqual(self._ttml_times(['begin="20t" end="20f"'], root), ["00:00:00,000 --> 00:00:00,000"])

    def test_convert_ttml_error_for_a_time_that_is_not_valid(self):
        source = os.path.join(self.temp_dir, "source.ttml")
        with open(source, "w", encoding="utf-8") as f:
            f.write('<tt xmlns="http://www.w3.org/ns/ttml"><body><p begin="01:02" dur="2s">Hi</p></body></tt>')
        messages = {
            "en_US": "Error converting subtitle: 01:02",
            "es_ES": "Error al convertir subtítulo: 01:02",
        }
        for language, message in messages.items():
            with self.subTest(language), patch("utils._locale_cache", language):
                self.assertEqual(convert_to_srt(source, self.temp_dir), (None, [ANY, message]))

    def test_convert_ttml_long_times(self):
        times = {
            'begin="99:59:59.9996" dur="0.0008s"': "100:00:00,000 --> 100:00:00,000",
            'begin="100:00:00.0004" dur="0.0004s"': "100:00:00,000 --> 100:00:00,001",
            'begin="359999.9994s" end="10000m"': "99:59:59,999 --> 166:40:00,000",
            'begin="250h" end="9000000000001t"': "250:00:00,000 --> 250:00:00,000",
            'begin="10789200f" end="240:00:00:15"': "99:59:59,640 --> 240:00:00,500",
        }
        root = ('xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:tickRate="10000000" '
                'ttp:frameRate="30" ttp:frameRateMultiplier="1000 1001"')
        self.assertEqual(self._ttml_times(times, root), list(times.values()))

    def test_convert_ttml_spans_keep_the_spaces_between_words(self):
        content = self._convert_ttml_body(
            '<p begin="1s" end="2s">co<span style="italic">op</span>erate</p>'
            '<p begin="3s" end="4s"><span>first</span> <span>second</span></p>'
        )
        self.assertIn("\nco<i>op</i>erate\n", content)
        self.assertIn("\nfirst second\n", content)

    def test_convert_dfxp_offset_times(self):
        dfxp_file = os.path.join(self.temp_dir, "ticks.dfxp")
        with open(dfxp_file, "w", encoding="utf-8") as f:
            f.write("""<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:tickRate="10000000"><body><div>
<p begin="10010000t" end="30030000t">Ticks</p>
<p begin="4500ms" end="5.25s">Offsets</p>
</div></body></tt>""")
        converted, _ = convert_to_srt(dfxp_file, self.temp_dir)
        with open(converted, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("00:00:01,001 --> 00:00:03,003", content)
        self.assertIn("00:00:04,500 --> 00:00:05,250", content)


if __name__ == "__main__":
    unittest.main()
