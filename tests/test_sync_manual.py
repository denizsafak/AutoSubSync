"""Manual shift of subtitle timings (main/sync_manual.py)."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(
    0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main"))
)

from subtitle_converter import convert_to_srt  # noqa: E402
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

    def _shift_ttml(self, content, milliseconds):
        source = os.path.join(self.temp_dir, "source.ttml")
        output = os.path.join(self.temp_dir, "shifted.ttml")
        # Without newline translation, so that every byte can be compared
        with open(source, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        shift_subtitle(source, milliseconds, output)
        with open(output, encoding="utf-8", newline="") as f:
            return f.read()

    def _assert_only_the_times_move(self, *bodies):
        # The bodies hold double quotes, and have to work with single quotes as well
        for body in bodies + tuple(body.translate(str.maketrans("\"'", "'\"")) for body in bodies):
            with self.subTest(body):
                content = ('<tt xmlns="http://www.w3.org/ns/ttml"><body>\n'
                           f'<p begin="{{}}" end="{{}}">{body}</p>\n<p begin="{{}}">Next</p></body></tt>')
                self.assertEqual(self._shift_ttml(content.format("1s", "2s", "00:00:03.000"), 1000),
                                 content.format("2s", "3s", "00:00:04.000"))

    def test_shift_ttml_keeps_the_text(self):
        self._assert_only_the_times_move(
            'He typed begin="3s" and end="4s"',
            'It\'s &lt;p begin="3s"&gt;, "quoted" &amp; <span>end="4s"</span>',
            "Two lines with a\u2028line separator",
        )

    def test_shift_ttml_keeps_line_endings(self):
        content = '<tt>\r\n<p begin="{}">One\r\nTwo</p>\n</tt>\r\n'
        self.assertEqual(self._shift_ttml(content.format("1s"), 1000), content.format("2s"))

    def test_shift_ttml_keeps_cdata_sections(self):
        self._assert_only_the_times_move(
            '<![CDATA[He typed <p begin="3s"\nend="4s">]]>',
            '<![CDATA[<!--]]> and <![CDATA[end="4s" -->]]>',
        )

    def test_shift_ttml_keeps_comments(self):
        self._assert_only_the_times_move(
            '<!-- It\'s the old line: <p begin="3s"\nend="4s"> -->Text',
            '<!--<![CDATA[-->Text<!--end="4s"-->',
        )

    def test_shift_ttml_keeps_processing_instructions(self):
        self._assert_only_the_times_move('<?editor begin="3s"\nend="4s"?>Text', '<?editor <p begin="3s"> ?>Text')

    def test_shift_ttml_keeps_the_doctype(self):
        parameters = "xmlns:ttp='http://www.w3.org/ns/ttml#parameter' ttp:frameRate='{}' ttp:tickRate='{}'"
        declarations = (
            # The root of this file is not in here
            f'<!ENTITY dummy "<tt {parameters.format(60, 10)}/>">',
            """<!ENTITY text "<span begin='3s' end='4s'>Text</span>"><!ENTITY other 'begin="3s" ]>'>""",
            f"""<!-- It's "]>" <tt {parameters.format(60, 10)}> --><?editor it's "]>" <p begin="3s"> ?>""",
            f"<!-- ]> <tt {parameters.format(60, 10)}> -->",
            f"<?editor ]> <tt {parameters.format(60, 10)}> ?>",
            '<!ELEMENT p (#PCDATA)>\n<!ATTLIST p title CDATA "begin=\'3s\' ]>">',
        )
        for declaration in declarations:
            for start, end in (("", ""), ("SYSTEM 'a>[\".dtd' ", "\n")):
                doctype = f"<!DOCTYPE tt {start}[{end}{declaration}]{end}>"
                with self.subTest(doctype):
                    content = f'{doctype}<tt {parameters.format(30, 1000)}><p begin="{{}}" end="{{}}">Line</p></tt>'
                    self.assertEqual(self._shift_ttml(content.format("30f", "2000t"), 1000), content.format("2s", "3s"))
        # The parameters of the root can come from the DOCTYPE
        content = ('<!DOCTYPE tt [<!ENTITY ttp "http://www.w3.org/ns/ttml#parameter"><!ENTITY rate "30">'
                   '<!ATTLIST tt ttp:tickRate CDATA "1000">]>'
                   '<tt xmlns:ttp="&ttp;" ttp:frameRate="&rate;"><p begin="{}" end="{}"/></tt>')
        self.assertEqual(self._shift_ttml(content.format("30f", "2000t"), 1000), content.format("2s", "3s"))
        # A declaration has no place outside the DOCTYPE, but it isn't a subtitle there either
        content = f'<tt>{declarations[1]}<p begin="{{}}"/></tt>'
        self.assertEqual(self._shift_ttml(content.format("1s"), 1000), content.format("2s"))

    def test_shift_ttml_after_something_unclosed(self):
        # Not valid XML, so it isn't known what is a subtitle. The usual spelling moves, to keep the file in sync
        for unclosed in ("<!--", "<![CDATA[", "<?", "<!DOCTYPE tt [", '<!DOCTYPE tt [<!ENTITY a "'):
            with self.subTest(unclosed):
                content = (f"""<tt><p begin='{{}}'/>{unclosed}{unclosed}<p begin='3s' end = "4s">begin="5s"</p>"""
                           '<p begin="{}" end="{}"/></tt>')
                self.assertEqual(self._shift_ttml(content.format("1s", "6s", "7s"), 1000),
                                 content.format("2s", "7s", "8s"))

    def test_shift_ttml_keeps_other_attributes(self):
        self._assert_only_the_times_move(
            """<span title="say begin='3s' > end='4s'">Text</span>""",
            '<span xmlns:x="urn:x" x:begin="3s" data-end="4s" beginning="5s" dur="6s">Text</span>',
        )

    def test_shift_ttml_finds_every_way_to_write_the_times(self):
        content = ('<tt><!-- Q&A isn\'t valid XML, but the times can still move -->'
                   "<p\n  begin = '{}'\n  end\n=\n\"{}\"\n>Q&A I <3 you</p>"
                   """<p title="it's > 1" begin="{}"/><x:p\tend='{}'>Text</x:p></tt>""")
        self.assertEqual(self._shift_ttml(content.format("1s", "2s", "3s", "4s"), 1000),
                         content.format("2s", "3s", "4s", "5s"))

    def test_shift_ttml_ignores_rates_that_are_not_parameters(self):
        parameters = 'xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:frameRate="30" ttp:tickRate="1000"'
        other = 'x:frameRate="50" x:tickRate="7"'
        roots = (
            f"<!-- <tt {other.replace('x:', 'ttp:')}> --><tt {parameters}>",
            f"<?x <tt {other.replace('x:', 'ttp:')}> ?><tt {parameters}>",
            f'<tt xmlns:x="urn:x" {other} {parameters}>',
            f'<tt {parameters} xmlns:x="http://example.com/ttml#parameter" {other}>',
            f'<tt {parameters} xmlns:x="http://www.w3.org/9999/99/ttaf1#parameter" {other}>',
            f'<tt xmlns:x="http://www.w3.org/2006/10/ttaf1#parameter" {other} {parameters}>',
            # Two different values, but in drafts that don't count here
            f'<tt xmlns:x="http://www.w3.org/2006/10/ttaf1#parameter" {other} '
            f'xmlns:y="http://www.w3.org/2006/04/ttaf1#parameter" y:frameRate="60" {parameters}>',
            # Declared, so it counts before the ttp prefix that isn't
            '<tt ttp:frameRate="50" ttp:tickRate="7" xmlns:p="http://www.w3.org/ns/ttml#parameter" '
            'p:frameRate="30" p:tickRate="1000">',
            f"<tt {parameters} {other}>",
            f"<tt {other.replace('x:', '')} {parameters}>",
            f"<tt {parameters} {other.replace('x:', '')}>",
            f"<tt title='{other.replace('x:', 'ttp:')}' {parameters}>",
            f"<!DOCTYPE tt [<!ENTITY cue '<p {other}/>'>]><tt {parameters}>",
        )
        for root in roots:
            with self.subTest(root):
                content = root + '<p begin="{}" end="{}">Line</p></tt>'
                self.assertEqual(self._shift_ttml(content.format("60f", "3000t"), 1000), content.format("3s", "4s"))

        # Without any parameter there are 25 frames per second, and one tick
        for root in ('<tt xmlns:ttp="urn:x" ttp:frameRate="50" ttp:tickRate="7">', f"<tt {other}>", "<tt>"):
            with self.subTest(root):
                content = root + '<p begin="{}" end="{}">Line</p></tt>'
                self.assertEqual(self._shift_ttml(content.format("50f", "3t"), 1000), content.format("3s", "4s"))

    def test_shift_ttml_refuses_two_different_rates(self):
        namespace = "http://www.w3.org/ns/ttml#parameter"
        for name in ("frameRate", "frameRateMultiplier", "tickRate"):
            with self.subTest(name):
                source = os.path.join(self.temp_dir, "source.ttml")
                output = os.path.join(self.temp_dir, "refused.ttml")
                with open(source, "w", encoding="utf-8") as f:
                    f.write(f'<tt xmlns:a="{namespace}" xmlns:b="{namespace}" a:{name}="30 1" b:{name}="60 1"/>')
                messages = {
                    "en_US": f'Error loading subtitle file: {name}="30 1", {name}="60 1"',
                    "es_ES": f'Error al cargar el archivo de subtítulos: {name}="30 1", {name}="60 1"',
                }
                for language, message in messages.items():
                    with patch("utils._locale_cache", language):
                        self.assertEqual(shift_subtitle(source, 1000, output), (None, False, message))
                    self.assertFalse(os.path.exists(output))

    def test_shift_ttml_writes_only_frame_numbers_that_exist(self):
        cases = (
            # frameRate, frameRateMultiplier, milliseconds, before, after
            ("24", "1001 1000", 42, "00:00:01:23", "00:00:02:00"),
            ("24", "1001 1000", 21, "00:00:01:22", "00:00:01:23"),
            # A second has 60 frames here, but their numbers end at 29. No frame is near 1.5003 seconds
            ("30", "2 1", 17, "00:00:01:29", "1.500333333s"),
            ("30", "2 1", -17, "00:00:02:00", "1.983s"),
            ("30", "2 1", 509, "00:00:01:29", "00:00:02:00"),
            # And 15 frames here
            ("30", "1 2", 40, "00:59:59:14", "01:00:00:00"),
            ("30", "1000 1001", 34, "00:00:01:29", "00:00:02:00"),
            ("30", "1 1", 33, "00:00:01:28", "00:00:01:29"),
        )
        for rate, multiplier, milliseconds, before, after in cases:
            with self.subTest(rate=rate, multiplier=multiplier, milliseconds=milliseconds):
                content = f'<tt ttp:frameRate="{rate}" ttp:frameRateMultiplier="{multiplier}"><p begin="{{}}"/></tt>'
                self.assertEqual(self._shift_ttml(content.format(before), milliseconds), content.format(after))

    def test_shift_ttml_reads_and_writes_the_effective_frame_rate(self):
        # Any prefix, and a root element over two lines
        content = ("<tt xmlns:p='http://www.w3.org/ns/ttml#parameter' p:frameRate = '30'\n"
                   "p:frameRateMultiplier='1000 1001'><body><div>\n"
                   "<p begin='{}' end='{}'>Line</p>\n<p begin='{}' end='{}'>Line</p>")
        original = content.format("00:00:01:29", "00:00:02:00", "01:00:00:10", "108000f")
        shifts = {
            0: ("00:00:01:29", "00:00:02:00", "01:00:00:10", "3603.6s"),
            1000: ("00:00:02:29", "00:00:03:00", "01:00:01:10", "3604.6s"),
            # 2.999 seconds is nearest to the next second, because there is no frame 30
            999: ("00:00:02:29", "00:00:03:00", "01:00:01:10", "3604.599s"),
            -1500: ("00:00:00:14", "00:00:00:15", "00:59:58:25", "3602.1s"),
        }
        for milliseconds, times in shifts.items():
            with self.subTest(milliseconds):
                self.assertEqual(self._shift_ttml(original, milliseconds), content.format(*times))

    def test_shift_ttml_frame_rate_of_the_drafts(self):
        namespaces = (
            'xmlns:ttp="http://www.w3.org/2006/10/ttaf1#parameter"',
            'xmlns:ttp="http://www.w3.org/2006/04/ttaf1#parameter"',
            'xmlns:ttp="http://www.w3.org/2004/11/ttaf1#parameter"',
            "",  # Not declared
        )
        for namespace in namespaces:
            with self.subTest(namespace):
                # Frame 30 is out of range, but the subtitle still has to move
                content = f'<tt {namespace} ttp:frameRate="30"><p begin="00:00:01:29" end="{{}}">Line</p></tt>'
                self.assertEqual(
                    self._shift_ttml(content.format("00:00:03:30"), 1000),
                    content.format("00:00:05:00").replace("01:29", "02:29"),
                )

    def test_shift_ttml_keeps_all_decimals(self):
        cues = (
            # Before, after shifting by one second, and then converted to SRT
            ("00:00:01.0004", "0.0004s", "00:00:02.0004", "00:00:02,000 --> 00:00:02,001"),
            ("10004000t", "0.0004s", "2.0004s", "00:00:02,000 --> 00:00:02,001"),
            # Just above half a millisecond, so nine decimals would round it down
            ("1.0005000001s", "1s", "2.0005000001s", "00:00:02,001 --> 00:00:03,001"),
            ("00:00:01.0005000001", "1s", "00:00:02.0005000001", "00:00:02,001 --> 00:00:03,001"),
        )
        for begin, duration, shifted, srt in cues:
            with self.subTest(begin):
                content = ('<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttp="http://www.w3.org/ns/ttml#parameter" '
                           f'ttp:tickRate="10000000"><p begin="{{}}" dur="{duration}">Line</p></tt>')
                self.assertEqual(self._shift_ttml(content.format(begin), 1000), content.format(shifted))
                converted, _ = convert_to_srt(os.path.join(self.temp_dir, "shifted.ttml"), self.temp_dir)
                with open(converted, encoding="utf-8") as f:
                    self.assertIn(srt, f.read())

    def test_shift_ttml_reads_broken_numbers_quickly(self):
        # Without subTest, so that code that expands an exponent fails at the first one and never tries the next
        unreadable = ("1e400", "1e999999999", "00:00:1e999999999", "9" * 5000 + "s", "9" * 4000 + ":00:00",
                      "00:00:01:" + "9" * 4000, "00:00:01.5:03", "3/2", "1.2.3s", "inf", "nan")
        for time in unreadable:
            content = f'<tt><p begin="{time}" end="{{}}">Line</p></tt>'
            self.assertEqual(self._shift_ttml(content.format("1e1"), 1000), content.format("11s"))
        for rate in ("9" * 400, "9" * 4000, "9" * 5000):
            content = f'<tt ttp:tickRate="{rate}"><p begin="{{}}" end="{{}}">Line</p></tt>'
            self.assertEqual(self._shift_ttml(content.format("20t", "1e-999999999"), 1000), content.format("1s", "1s"))

    def test_shift_ttml_long_times(self):
        content = '<tt ttp:frameRate="30"><p begin="{}" end="{}"/><p begin="{}" end="{}"/></tt>'
        self.assertEqual(
            self._shift_ttml(content.format("99:59:59.9996", "359999.5s", "99:59:59:29", "10800000f"), 1000),
            content.format("100:00:00.9996", "360000.5s", "100:00:00:29", "360001s"),
        )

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
