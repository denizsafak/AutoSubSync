"""
Subtitle Shifter Module

This module provides functionality to shift subtitle timing by a specified number of milliseconds.
Supported formats include: SRT, VTT, SBV, SUB, STL, DFXP, TTML/ITT, ASS/SSA, and SMI.
"""

import os
import re
import logging
import texts
from fractions import Fraction
from typing import Optional, Tuple
from xml.parsers import expat
from subtitle_converter import _ttml_frame_rate, _ttml_seconds
from utils import detect_encoding
from constants import DEFAULT_OPTIONS
import platformdirs

logger = logging.getLogger(__name__)

# A start tag, or in group 1 the start of something that can hold text that looks like one
_TTML_MARKUP = re.compile(
    r"""<(?:(!--|!\[CDATA\[|\?|!(?=[^\W\d]))|[^\W\d](?:[^<>"']|"[^"<]*"|'[^'<]*')*)"""
)
# The rest of these, up to the end. The last one is for <!DOCTYPE, which can hold any of the others
_TTML_SKIPPED = {
    "!--": re.compile(r".*?-->", re.DOTALL),
    "![CDATA[": re.compile(r".*?\]\]>", re.DOTALL),
    "?": re.compile(r".*?\?>", re.DOTALL),
    "!": re.compile(
        r"""(?:[^<>\["']|"[^"]*"|'[^']*')*(?:\[(?:[^\]<"']|"[^"]*"|'[^']*'|<!--(?:(?!-->).)*-->"""
        r"""|<\?(?:(?!\?>).)*\?>|<(?!!--|\?))*\]\s*)?>""", re.DOTALL
    ),
}
_TTML_ATTRIBUTE = re.compile(r"""(?<=[\s/"'])([^\s<>/"'=]+)(\s*=\s*)("[^"<]*"|'[^'<]*')""")
# ttp: in TTML, and in the drafts that files still use
_TTML_PARAMETER = "http://www.w3.org/ns/ttml#parameter"
_TTML_DRAFT_PARAMETERS = (
    "http://www.w3.org/2006/10/ttaf1#parameter",
    "http://www.w3.org/2006/04/ttaf1#parameter",
    "http://www.w3.org/2004/11/ttaf1#parameter",
)


def determine_manual_output_path(app, subtitle, shift_ms, add_prefix=True):
    """
    Determine output path for manual sync based on save location settings.
    """
    config = app.config
    save_loc = config.get(
        "manual_save_location", DEFAULT_OPTIONS["manual_save_location"]
    )

    sub_dir, sub_file = os.path.dirname(subtitle), os.path.basename(subtitle)
    sub_name, sub_ext = os.path.splitext(sub_file)

    # Format shift for filename (using prefix only if enabled)
    if add_prefix:
        if shift_ms >= 0:
            shift_prefix = f"+{shift_ms}ms_"
        else:
            shift_prefix = f"{shift_ms}ms_"
    else:
        shift_prefix = ""

    if save_loc == "same_folder":
        out_dir, out_name = sub_dir, f"{shift_prefix}{sub_name}{sub_ext}"
    elif save_loc == "overwrite_input_subtitle":
        out_dir, out_name = sub_dir, sub_file
    elif save_loc == "save_to_desktop":
        out_dir, out_name = (
            platformdirs.user_desktop_path(),
            f"{shift_prefix}{sub_name}{sub_ext}",
        )
    elif save_loc == "select_destination_folder":
        folder = config.get("manual_save_folder", "")
        out_dir = folder if folder and os.path.isdir(folder) else sub_dir
        out_name = f"{shift_prefix}{sub_name}{sub_ext}"
    else:
        # Default fallback
        out_dir, out_name = sub_dir, f"{shift_prefix}{sub_name}{sub_ext}"

    output_path = os.path.join(out_dir, out_name)
    return output_path


def _ttml_start_tags(content: str):
    """Yield a match for every start tag, but not for text, comments, CDATA sections or declarations.

    With it comes whether one of those has no end before it. That is not valid XML, and the tag may be a part of it.
    """
    position, unclosed = 0, set()
    while markup := _TTML_MARKUP.search(content, position):
        position = markup.end()
        if not markup[1]:
            yield markup, bool(unclosed)
        elif markup[1] not in unclosed:
            skipped = _TTML_SKIPPED[markup[1]].match(content, position)
            if skipped:
                position = skipped.end()
            else:
                # Don't search up to the end of the file for each one that follows
                unclosed.add(markup[1])


def _ttml_parameters(content: str) -> dict:
    """Return ttp:frameRate, ttp:frameRateMultiplier and ttp:tickRate of the root element."""
    root = next((tag for tag, _ in _ttml_start_tags(content)), None)
    if not root:
        return {}
    attributes = []
    parser = expat.ParserCreate()
    parser.StartElementHandler = lambda _, root_attributes: attributes.extend(root_attributes.items())
    try:
        # Up to the root element only, for values from the DOCTYPE: xmlns:ttp="&parameter;"
        parser.Parse(content[: root.end()] + ">", True)
    except expat.ExpatError:
        # Usually only that the root element has no end here. Files that aren't valid XML can be shifted too
        attributes = attributes or [(m[1], m[3][1:-1]) for m in _TTML_ATTRIBUTE.finditer(root[0])]
    namespaces = {name: value for name, value in attributes if name.startswith("xmlns:")}
    # TTML's own namespace counts first, then the drafts, then files that forget to declare "ttp"
    final, draft, undeclared = set(), set(), set()
    for name, value in attributes:
        prefix, _, local_name = name.partition(":")
        namespace = namespaces.get(f"xmlns:{prefix}")
        if local_name not in ("frameRate", "frameRateMultiplier", "tickRate"):
            continue
        if namespace == _TTML_PARAMETER:
            final.add((local_name, value))
        elif namespace in _TTML_DRAFT_PARAMETERS:
            draft.add((local_name, value))
        elif namespace is None and prefix == "ttp":
            undeclared.add((local_name, value))
    parameters = final or draft or undeclared
    ordered = sorted(parameters)
    for (name, value), (next_name, next_value) in zip(ordered, ordered[1:]):
        if name == next_name:
            # Shown in a translated message, so it has no words of its own
            raise ValueError(f'{name}="{value}", {name}="{next_value}"')
    return dict(parameters)


def shift_subtitle(
    subtitle_file: str, milliseconds: int, output_file: str = None
) -> Tuple[Optional[str], bool, str]:
    """
    Shift subtitle timing by specified milliseconds.

    Args:
        subtitle_file: Path to the input subtitle file
        milliseconds: Number of milliseconds to shift (positive for delay, negative for advance)
        output_file: Path for output file. If None, will be automatically generated

    Returns:
        Tuple of (output_file_path, success_flag, message)
    """

    file_extension = os.path.splitext(subtitle_file)[-1].lower()
    is_ttml = file_extension in (".ttml", ".dfxp", ".itt")

    # Load and decode file
    try:
        with open(subtitle_file, "rb") as file:
            raw_data = file.read()
            encoding = detect_encoding(subtitle_file)
            content = raw_data.decode(encoding)
            lines = content.splitlines()
            parameters = _ttml_parameters(content) if is_ttml else {}
    except Exception as e:
        error_msg = texts.ERROR_LOADING_SUBTITLE_FILE.format(error=str(e))
        logger.error(error_msg)
        return None, False, error_msg

    # Determine output file path
    if output_file is None:
        base_name = os.path.splitext(subtitle_file)[0]
        suffix = f"+{milliseconds}" if milliseconds >= 0 else str(milliseconds)
        output_file = f"{base_name}_{suffix}ms{file_extension}"

    # Time conversion functions
    def time_to_ms(time_str: str, fmt: str) -> Optional[int]:
        """Convert time string to milliseconds based on format."""
        try:
            if fmt in ["srt", "vtt"]:
                parts = re.split(r"[:,.]", time_str)
                # WebVTT allows the hours to be left out (00:01.000)
                if fmt == "vtt" and len(parts) == 3:
                    parts = ["0", *parts]
                h, m, s, ms = map(int, parts)
                return (h * 3600 + m * 60 + s) * 1000 + ms
            elif fmt == "sbv":
                parts = re.split(r"[:.]", time_str)
                h, m, s, ms = map(int, parts)
                return (h * 3600 + m * 60 + s) * 1000 + ms
            elif fmt in ["sub", "ass_ssa"]:
                parts = re.split(r"[:.]", time_str)
                h, m, s, cs = map(int, parts)
                return (h * 3600 + m * 60 + s) * 1000 + (cs * 10)
            elif fmt == "stl":
                parts = re.split(r"[:.]", time_str)
                h, m, s, f = map(int, parts)
                return (h * 3600 + m * 60 + s) * 1000 + (f * 40)  # 25 fps
            elif fmt == "ttml":
                return _ttml_seconds(time_str, tick_rate, frame_rate) * 1000
            return None
        except (ValueError, IndexError):
            return None

    def ms_to_time(ms: int, fmt: str, original: str = None) -> str:
        """Convert milliseconds to time string based on format."""
        h = ms // 3600000
        m = (ms // 60000) % 60
        s = (ms // 1000) % 60
        ms_remainder = ms % 1000

        if fmt == "srt":
            return f"{h:02}:{m:02}:{s:02},{ms_remainder:03}"
        elif fmt == "vtt":
            return f"{h:02}:{m:02}:{s:02}.{ms_remainder:03}"
        elif fmt == "sbv":
            return f"{h}:{m:02}:{s:02}.{ms_remainder:03}"
        elif fmt in ["sub", "ass_ssa"]:
            cs = ms_remainder // 10
            return f"{h:02}:{m:02}:{s:02}.{cs:02}"
        elif fmt == "stl":
            f = ms_remainder // 40  # 25 fps
            return f"{h:02}:{m:02}:{s:02}:{f:02}"
        elif fmt == "ttml":
            # Up to 99 decimals stay exact, because "dur" is added to them later. Longer or endless ones,
            # such as one frame at 30 fps, are rounded to nine
            exact = Fraction(ms, 1000)
            places = next((n for n in range(9, 100) if 10**n % exact.denominator == 0), 9)
            seconds, decimals = divmod(round(exact * 10**places), 10**places)
            decimals = f"{decimals:0{places}}".rstrip("0")
            if original and ":" not in original:
                # Offset time ("1.5s", "1500ms", "10010000t"), written in seconds
                return f"{seconds}.{decimals}".rstrip(".") + "s"
            elif original and original.count(":") == 3:
                # SMPTE format can only hold whole frames, so this is the nearest one. The numbers go up to
                # ttp:frameRate, but with a multiplier a second can be longer or shorter than that
                position = Fraction(ms_remainder) * frame_rate / 1000
                whole, frames = ms // 1000, round(position)
                if frames >= min(frame_rate, nominal_rate):
                    if frame_rate - position > Fraction(1, 2):
                        return f"{seconds}.{decimals}".rstrip(".") + "s"
                    whole, frames = whole + 1, 0
                return f"{whole // 3600:02}:{whole // 60 % 60:02}:{whole % 60:02}:{frames:02}"
            else:
                # Clock time: a comma (SRT style) is not valid here
                return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}.{decimals.ljust(3, '0')}"
        return str(ms)

    def shift_timestamp(timestamp: str, fmt: str, original: str = None) -> str:
        """Shift a single timestamp."""
        ms = time_to_ms(timestamp, fmt)
        if ms is None:
            logger.warning(f"Failed to parse timestamp: {timestamp}")
            return timestamp
        shifted_ms = max(0, ms + milliseconds)
        return ms_to_time(shifted_ms, fmt, original)

    # Format-specific shifting functions
    # MicroDVD .sub lines are "{start}{end}text" in frames. A "{1}{1}25.000" line
    # gives the frame rate (23.976 without one, as subtitle_converter assumes).
    microdvd_header = re.compile(r"^\ufeff?\{[01]\}\{[01]\}(\d+(?:\.\d+)?)\s*$")
    header = next((m for m in map(microdvd_header.match, lines) if m), None)
    frames = round(milliseconds * (float(header.group(1)) if header else 23.976) / 1000)

    def shift_microdvd(line: str) -> str:
        if microdvd_header.match(line):
            return line
        return re.sub(
            r"^\{(\d+)\}\{(\d+)\}",
            lambda m: f"{{{max(0, int(m.group(1)) + frames)}}}{{{max(0, int(m.group(2)) + frames)}}}",
            line,
        )

    # TTML times can be ticks ("10010000t"), ttp:tickRate of them per second,
    # or frames ("00:00:01:12", "36f"), ttp:frameRate of them per second
    tick_rate = parameters.get("tickRate", "")
    tick_rate = float(tick_rate) if re.fullmatch(r"0*[1-9]\d*", tick_rate) else 1
    try:
        nominal_rate = _ttml_frame_rate(parameters.get("frameRate"), None)
        frame_rate = _ttml_frame_rate(parameters.get("frameRate"), parameters.get("frameRateMultiplier"))
    except ValueError:
        logger.warning(f"Invalid frame rate, using 25: {parameters['frameRate']}")
        nominal_rate = frame_rate = _ttml_frame_rate(None, None)

    def shift_ttml_attribute(attribute: re.Match, unclosed: bool) -> str:
        name, equals, value = attribute.groups()
        # After a comment without an end, only the usual begin="..." moves, so that such a file stays in sync
        if name not in ("begin", "end") or (unclosed and equals + value[0] != '="'):
            return attribute[0]
        return f"{name}{equals}{value[0]}{shift_timestamp(value[1:-1], 'ttml', value[1:-1])}{value[0]}"

    def shift_ttml(content: str) -> str:
        shifted, end = [], 0
        for tag, unclosed in _ttml_start_tags(content):
            shifted.append(content[end : tag.start()])
            shifted.append(_TTML_ATTRIBUTE.sub(lambda m: shift_ttml_attribute(m, unclosed), tag[0]))
            end = tag.end()
        return "".join(shifted) + content[end:]

    shift_functions = {
        ".srt": lambda line: (
            re.sub(
                r"(\d+:\d{2}:\d{2}[,\.]\d{3})([ \t]*-->[ \t]*)(\d+:\d{2}:\d{2}[,\.]\d{3})",
                lambda m: f"{shift_timestamp(m.group(1), 'srt')}{m.group(2)}{shift_timestamp(m.group(3), 'srt')}",
                line,
            )
            if "-->" in line
            else line
        ),
        ".vtt": lambda line: (
            re.sub(
                r"^([ \t]*)((?:\d{2,}:)?\d{2}:\d{2}[,\.]\d{3})([ \t]+-->[ \t]+)((?:\d{2,}:)?\d{2}:\d{2}[,\.]\d{3})(?=[ \t]|$)",
                lambda m: (
                    f"{m.group(1)}{shift_timestamp(m.group(2), 'vtt')}"
                    f"{m.group(3)}{shift_timestamp(m.group(4), 'vtt')}"
                ),
                line,
            )
            if "-->" in line
            else line
        ),
        ".sbv": lambda line: (
            re.sub(
                r"(\d+:\d{2}:\d{2}\.\d{3}),(\d+:\d{2}:\d{2}\.\d{3})",
                lambda m: f"{shift_timestamp(m.group(1), 'sbv')},{shift_timestamp(m.group(2), 'sbv')}",
                line,
            )
            if "," in line
            else line
        ),
        ".sub": lambda line: (
            shift_microdvd(line)
            if line.startswith("{")
            else re.sub(
                r"(\d{2}:\d{2}:\d{2}\.\d{2})\s*,\s*(\d{2}:\d{2}:\d{2}\.\d{2})",
                lambda m: f"{shift_timestamp(m.group(1), 'sub')},{shift_timestamp(m.group(2), 'sub')}",
                line,
            )
            if "," in line
            else line
        ),
        ".stl": lambda line: (
            re.sub(
                r"(\d{1,2}:\d{2}:\d{2}:\d{2})\s*,\s*(\d{1,2}:\d{2}:\d{2}:\d{2})(.*)",
                lambda m: f"{shift_timestamp(m.group(1), 'stl')} , {shift_timestamp(m.group(2), 'stl')}{m.group(3)}",
                line,
            )
            if "," in line
            else line
        ),
        ".ass": lambda line: re.sub(
            r"(\d{1,2}:\d{2}:\d{2}\.\d{2}),(\d{1,2}:\d{2}:\d{2}\.\d{2})",
            lambda m: f"{shift_timestamp(m.group(1), 'ass_ssa')},{shift_timestamp(m.group(2), 'ass_ssa')}",
            line,
        ),
        ".ssa": lambda line: re.sub(
            r"(\d{1,2}:\d{2}:\d{2}\.\d{2}),(\d{1,2}:\d{2}:\d{2}\.\d{2})",
            lambda m: f"{shift_timestamp(m.group(1), 'ass_ssa')},{shift_timestamp(m.group(2), 'ass_ssa')}",
            line,
        ),
        ".smi": lambda line: re.sub(
            r"(<SYNC\s+Start=)(\d+)",
            lambda m: f"{m.group(1)}{max(0, int(m.group(2)) + milliseconds)}",
            line,
            flags=re.IGNORECASE,
        ),
    }

    if is_ttml:
        # Tags can span lines. Only the times may change, so line endings are kept too
        shifted, newline = shift_ttml(content), ""
    else:
        # Process lines
        shift_func = shift_functions.get(file_extension, lambda line: line)
        shifted, newline = "\n".join(shift_func(line) for line in lines), None

    # Write output file
    try:
        with open(output_file, "w", encoding=encoding, errors="replace", newline=newline) as file:
            file.write(shifted)

        success_msg = texts.SUBTITLE_SHIFTED_SUCCESSFULLY.format(
            milliseconds=milliseconds, output_file=output_file
        )
        logger.info(f"Successfully shifted subtitle by {milliseconds}ms: {output_file}")

        return output_file, True, success_msg

    except Exception as e:
        error_msg = texts.ERROR_SAVING_SHIFTED_SUBTITLE.format(error=str(e))
        logger.error(f"Error saving shifted subtitle: {str(e)}")
        return None, False, error_msg
