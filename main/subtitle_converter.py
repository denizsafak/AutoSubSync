"""
Subtitle Converter Module

This module provides functionality to convert various subtitle formats to SRT format.
Supported formats include: SUB, ASS/SSA, TTML/DFXP/ITT, VTT, SBV, STL, and SMI.
"""

import html
import os
import re
import texts
import xml.etree.ElementTree as ET
from fractions import Fraction
from typing import Optional, Tuple, List
from utils import detect_encoding


def convert_sub_to_srt(input_file: str, output_file: str) -> None:
    """Convert SUB subtitle file to SRT format.

    Args:
        input_file: Path to the input SUB file
        output_file: Path to the output SRT file
    """
    encoding = detect_encoding(input_file)

    try:
        with (
            open(input_file, "r", encoding=encoding, errors="replace") as sub,
            open(output_file, "w", encoding="utf-8") as srt,
        ):
            srt_counter = 1
            # MicroDVD times are frame numbers; a first line "{1}{1}25.000"
            # gives the frame rate (23.976 without it, as ffmpeg assumes)
            fps = 23.976

            for line in sub:
                line = line.strip()

                match = re.match(r"\{(\d+)\}\{(\d+)\}(.*)", line)
                if match:
                    start, end, text = match.groups()
                    if srt_counter == 1 and start == end and start in ("0", "1"):
                        try:
                            fps = float(text)
                            continue
                        except ValueError:
                            pass
                    text_lines = text.split("|")
                    formatted_start = format_frame_time(int(start), fps)
                    formatted_end = format_frame_time(int(end), fps)

                    srt.write(f"{srt_counter}\n")
                    srt.write(f"{formatted_start} --> {formatted_end}\n")
                    srt.write("\n".join(text_lines) + "\n\n")
                    srt_counter += 1
                # Only a line with two times starts a SubViewer subtitle, so that
                # the header right above the first one is not taken for it
                elif re.fullmatch(r"[\d:.]+\s*,\s*[\d:.]+", line):
                    start, end = line.split(",")
                    text_lines = []

                    for next_line in sub:
                        next_line = next_line.strip()
                        if not next_line:
                            break
                        text_lines.append(next_line.replace("[br]", "\n"))

                    formatted_start = format_sub_time(start)
                    formatted_end = format_sub_time(end)

                    srt.write(f"{srt_counter}\n")
                    srt.write(f"{formatted_start} --> {formatted_end}\n")
                    srt.write("\n".join(text_lines) + "\n\n")
                    srt_counter += 1
    except Exception as e:
        raise IOError(texts.ERROR_CONVERTING_SUBTITLE.format(error=str(e)))


def format_frame_time(frame: int, fps: float) -> str:
    """Format a MicroDVD frame number as an SRT time string."""
    ms = round(frame * 1000 / fps)
    s, ms = divmod(ms, 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def format_sub_time(time_str: str) -> str:
    """Format SUB time string to SRT time format.

    Args:
        time_str: Time string from SUB file

    Returns:
        Formatted time string in SRT format
    """
    if time_str.isdigit():
        ms = int(time_str) * 10
        s, ms = divmod(ms, 1000)
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        return f"{h:02}:{m:02}:{s:02},{ms:03}"

    parts = re.split(r"[:.]", time_str)
    if len(parts) >= 4:
        h, m, s, ms = map(int, parts[:4])
        ms = ms * 10  # Convert to milliseconds
        return f"{h:02}:{m:02}:{s:02},{ms:03}"
    else:
        # Fallback for incomplete time format
        return "00:00:00,000"


_ASS_OVERRIDE_TAGS = {
    "\\i1": "<i>", "\\i0": "</i>",
    "\\b1": "<b>", "\\b0": "</b>",
    "\\u1": "<u>", "\\u0": "</u>",
}


def _ass_overrides_to_srt(text: str) -> str:
    """Turn ASS override blocks like {\\i1}...{\\i0} into SRT tags and drop the rest ({\\an8}, {\\pos(...)})."""

    def replace(match: re.Match) -> str:
        tags = re.findall(r"\\[a-z]+\d*", match.group(1))
        return "".join(_ASS_OVERRIDE_TAGS.get(tag, "") for tag in tags)

    return re.sub(r"\{(\\[^}]*)\}", replace, text)


def convert_ass_to_srt(input_file: str, output_file: str) -> None:
    """Convert ASS/SSA subtitle file to SRT format.

    Args:
        input_file: Path to the input ASS/SSA file
        output_file: Path to the output SRT file
    """
    encoding = detect_encoding(input_file)

    try:
        with (
            open(input_file, "r", encoding=encoding, errors="replace") as ass,
            open(output_file, "w", encoding="utf-8") as srt,
        ):
            srt_counter = 1
            buffer = ""
            collecting = False

            for line in ass:
                if line.startswith("[") and line.strip().endswith("]"):
                    # A new section (e.g. [Aegisub Project Garbage] after
                    # [Events]) is not part of the last subtitle
                    collecting = False
                    continue
                if line.startswith("Dialogue:"):
                    collecting = True
                    if buffer:
                        srt.write(f"{buffer}\n\n")
                        srt_counter += 1

                    parts = line.split(",", 9)
                    if len(parts) < 10:
                        continue

                    start = parts[1].strip()
                    end = parts[2].strip()
                    # \N and \n are line breaks, \h is a hard space
                    text = (
                        parts[9]
                        .replace("\\N", "\n")
                        .replace("\\n", "\n")
                        .replace("\\h", " ")
                        .strip()
                    )

                    # Replace ASS/SSA tags with SRT tags
                    text = _ass_overrides_to_srt(text)
                    text = text.replace("{i}", "<i>").replace("{/i}", "</i>")
                    text = text.replace("{u}", "<u>").replace("{/u}", "</u>")
                    text = text.replace("{b}", "<b>").replace("{/b}", "</b>")

                    buffer = f"{srt_counter}\n{format_ass_time(start)} --> {format_ass_time(end)}\n{text}"
                elif line.startswith("Comment:"):
                    # Commented-out events are not shown
                    continue
                elif collecting:
                    line = line.strip()
                    if not line:
                        continue
                    line = (
                        line.replace("\\N", "\n")
                        .replace("\\n", "\n")
                        .replace("\\h", " ")
                    )
                    # Replace ASS/SSA tags with SRT tags
                    line = line.replace("{i}", "<i>").replace("{/i}", "</i>")
                    line = line.replace("{u}", "<u>").replace("{/u}", "</u>")
                    line = line.replace("{b}", "<b>").replace("{/b}", "</b>")
                    buffer += f"\n{line}"

            if buffer:
                srt.write(f"{buffer}\n\n")
    except Exception as e:
        raise IOError(texts.ERROR_CONVERTING_SUBTITLE.format(error=str(e)))


def format_ass_time(time_str: str) -> str:
    """Format ASS/SSA time string to SRT time format.

    Args:
        time_str: Time string from ASS/SSA file (H:MM:SS.CC format)

    Returns:
        Formatted time string in SRT format (HH:MM:SS,mmm)
    """
    t = time_str.split(":")
    if len(t) < 3:
        return time_str
    try:
        hours = int(t[0])
        minutes = int(t[1])
        seconds = float(t[2])
        sec_int = int(seconds)
        ms = round((seconds - sec_int) * 1000)
        if ms >= 1000:
            sec_int += 1
            ms -= 1000
        if sec_int >= 60:
            minutes += sec_int // 60
            sec_int %= 60
        if minutes >= 60:
            hours += minutes // 60
            minutes %= 60
        return f"{hours:02}:{minutes:02}:{sec_int:02},{ms:03}"
    except (ValueError, TypeError):
        return time_str


def convert_ttml_or_dfxp_to_srt(input_file: str, output_file: str) -> None:
    """Convert TTML/DFXP subtitle file to SRT format.

    Args:
        input_file: Path to the input TTML/DFXP file
        output_file: Path to the output SRT file
    """
    try:
        with open(input_file, "rb") as file:
            data = file.read()
            encoding = detect_encoding(input_file)
            content = data.decode(encoding, errors="replace")
        root = ET.fromstring(content)
    except ET.ParseError as e:
        raise ValueError(texts.ERROR_PARSING_XML.format(error=str(e)))
    except Exception as e:
        raise IOError(texts.ERROR_READING_FILE.format(error=str(e)))
    captions = list(_ttml_captions(root))
    tick_rate = float(root.attrib.get("{http://www.w3.org/ns/ttml#parameter}tickRate", 1))
    frame_rate = _ttml_frame_rate(
        root.attrib.get("{http://www.w3.org/ns/ttml#parameter}frameRate"),
        root.attrib.get("{http://www.w3.org/ns/ttml#parameter}frameRateMultiplier"),
    )
    with open(output_file, "w", encoding="utf-8", errors="replace") as srt:
        for idx, (caption, keep_space) in enumerate(captions, 1):
            begin = format_ttml_time(caption.attrib.get("begin"), tick_rate, frame_rate)
            if "end" not in caption.attrib and "dur" in caption.attrib:
                start = _ttml_seconds(caption.attrib["begin"], tick_rate, frame_rate)
                duration = _ttml_seconds(caption.attrib["dur"], tick_rate, frame_rate)
                end = format_ms_to_srt_time(round((start + duration) * 1000))
            else:
                end = format_ttml_time(caption.attrib.get("end"), tick_rate, frame_rate)

            def process_element(elem):
                text = ""
                tag = strip_namespace(elem.tag)
                end_tags = []
                # Handle start tags
                if tag == "br":
                    text += "\n"
                elif tag in ["b", "i", "u", "font"]:
                    text += f"<{tag}>"
                    end_tags.insert(0, f"</{tag}>")
                elif tag == "span":
                    style = elem.attrib.get("style", "")
                    styles = style.strip().lower().split()
                    for style_attr in styles:
                        if style_attr == "bold":
                            text += "<b>"
                            end_tags.insert(0, "</b>")
                        elif style_attr == "italic":
                            text += "<i>"
                            end_tags.insert(0, "</i>")
                        elif style_attr == "underline":
                            text += "<u>"
                            end_tags.insert(0, "</u>")
                    if "color" in elem.attrib:
                        color = elem.attrib["color"]
                        text += f'<font color="{color}">'
                        end_tags.insert(0, "</font>")
                # Add text content
                if elem.text:
                    text += _ttml_text(elem.text, keep_space)
                # Recursively process child elements
                for child in elem:
                    text += process_element(child)
                # Handle end tags
                for end_tag in end_tags:
                    text += end_tag
                # Add tail text
                if elem.tail:
                    text += _ttml_text(elem.tail, keep_space)
                return text

            # Process caption content
            lines = process_element(caption).split("\n")
            if not keep_space:
                lines = [re.sub(r" {2,}", " ", line).strip() for line in lines]
            # A blank line would end the SRT subtitle and cut off the rest
            text = "\n".join(line for line in lines if line.strip())
            srt.write(f"{idx}\n")
            srt.write(f"{begin} --> {end}\n")
            srt.write(f"{text.strip()}\n\n")


def _ttml_captions(elem: ET.Element, keep_space: bool = False):
    """Yield every timed caption in document order, with whether xml:space="preserve" applies.

    Timing can sit on a `<p>` or, when the paragraph carries none, on its `<span>` children,
    so a span with a `begin` time is a caption in its own right. Descendants of a timed
    element are part of that caption and are not yielded again.
    """
    space = elem.attrib.get("{http://www.w3.org/XML/1998/namespace}space")
    if space is not None:
        keep_space = space == "preserve"
    if strip_namespace(elem.tag) in ("p", "span") and "begin" in elem.attrib:
        yield elem, keep_space
        return
    for child in elem:
        yield from _ttml_captions(child, keep_space)


def _ttml_text(text: str, keep_space: bool) -> str:
    """Collapse line breaks and indentation of the XML source, which TTML shows as one space."""
    return text if keep_space else re.sub(r"[ \t\r\n]+", " ", text)


def _ttml_frame_rate(rate: Optional[str], multiplier: Optional[str]) -> Fraction:
    """Frames per second: ttp:frameRate "30" with ttp:frameRateMultiplier "1000 1001" is 29.97."""
    frame_rate = Fraction(25 if rate is None else min(int(rate), 10**100))
    if frame_rate <= 0:
        raise ValueError("TTML frameRate must be positive")
    ratio = re.fullmatch(r"\s*0*([1-9]\d{0,99})\s+0*([1-9]\d{0,99})\s*", multiplier or "")
    return frame_rate * Fraction(int(ratio[1]), int(ratio[2])) if ratio else frame_rate


def _ttml_number(text: str) -> Fraction:
    """Read "1.5" exactly, and anything unusual like float(). "1e999999999" alone would keep Fraction busy for hours."""
    return Fraction(text if re.fullmatch(r"[\d.]{1,120}", text) else str(float(text)))


def _ttml_seconds(timestamp: str, tick_rate: float, frame_rate: Fraction = Fraction(25)) -> Fraction:
    """Read a TTML time without rounding it, so that a duration can still be added."""
    timestamp = timestamp.strip()
    if ":" not in timestamp:
        # Offset times: "1.5s", "1500ms", "2m", "1h", "36f", "10010000t"
        offset = re.fullmatch(r"(\d+(?:\.\d+)?)(h|ms|m|s|f|t)", timestamp)
        if not offset:
            return _ttml_number(timestamp)
        value, unit = _ttml_number(offset[1]), offset[2]
        if unit == "f":
            return value / frame_rate
        if unit == "t":
            return value / Fraction(min(tick_rate, 1e100))
        return value * {"h": 3600, "m": 60, "s": 1, "ms": Fraction(1, 1000)}[unit]
    # "00:00:01:12" ends in a frame number. One that the rate doesn't have (":30" at 30 fps) is not valid TTML.
    # It counts on into the next second, as players read it before, so that the subtitle isn't lost
    smpte = re.fullmatch(":".join([r"([^:]{1,100})"] * 4), timestamp)
    if smpte:
        hours, minutes, seconds, frame = map(int, smpte.groups())
        return hours * 3600 + minutes * 60 + seconds + frame / frame_rate
    clock = re.fullmatch(r"([^:]{1,100}):([^:]{1,100}):([^:]+)", timestamp)
    if not clock:
        # Shown in a translated message, so it has no words of its own
        raise ValueError(timestamp)
    return int(clock[1]) * 3600 + int(clock[2]) * 60 + _ttml_number(clock[3].replace(",", "."))


def format_ttml_time(timestamp: str, tick_rate: float = 1, frame_rate: Fraction = Fraction(25)) -> str:
    """Format TTML timestamp to SRT time format.

    Args:
        timestamp: TTML timestamp string
        tick_rate: ttp:tickRate of the document, for times in ticks ("10010000t")
        frame_rate: frames per second, for times in frames ("00:00:01:12", "36f")

    Returns:
        Formatted time string in SRT format, or the timestamp itself if it can't be read
    """
    if timestamp.count(":") not in (0, 3) and not re.fullmatch(r"\d+:\d+:\d+(?:\.\d+)?", timestamp.strip()):
        return timestamp.replace(".", ",")
    try:
        return format_ms_to_srt_time(round(_ttml_seconds(timestamp, tick_rate, frame_rate) * 1000))
    except ValueError:
        return timestamp


def convert_vtt_to_srt(input_file: str, output_file: str) -> None:
    """Convert VTT subtitle file to SRT format.

    Args:
        input_file: Path to the input VTT file
        output_file: Path to the output SRT file
    """
    try:
        with open(input_file, "rb") as vtt_file:
            vtt_data = vtt_file.read()
            encoding = detect_encoding(input_file)
        with (
            open(input_file, "r", encoding=encoding, errors="replace") as vtt,
            open(output_file, "w", encoding="utf-8") as srt,
        ):
            srt_counter = 1
            allowed_tags = ["b", "i", "u", "font"]
            tag_pattern = re.compile(r"</?(?!" + "|".join(allowed_tags) + r")\w+[^>]*>")
            for line in vtt:
                match = re.match(
                    r"((?:\d{2,}:)?\d{2}:\d{2}\.\d{3})[ \t]+-->[ \t]+((?:\d{2,}:)?\d{2}:\d{2}\.\d{3})(?=[ \t]|$)",
                    line,
                )
                if match:
                    # SRT needs the hours, which WebVTT allows to be left out
                    start, end = (t if t.count(":") == 2 else f"00:{t}" for t in match.groups())
                    srt.write(f"{srt_counter}\n")
                    srt.write(
                        f"{start.replace('.', ',')} --> {end.replace('.', ',')}\n"
                    )
                    srt_counter += 1
                    text = ""
                    while True:
                        try:
                            next_line = next(vtt).strip()
                        except StopIteration:
                            break
                        if not next_line:
                            break
                        cleaned_line = tag_pattern.sub("", next_line)
                        # SRT has neither tag classes (<i.loud>) nor character
                        # references (&amp;)
                        cleaned_line = re.sub(r"<([biu])[.\s][^>]*>", r"<\1>", cleaned_line)
                        cleaned_line = html.unescape(cleaned_line)
                        text += cleaned_line + "\n"
                    srt.write(f"{text.strip()}\n\n")
    except Exception as e:
        raise IOError(texts.ERROR_CONVERTING_SUBTITLE.format(error=str(e)))


def convert_sbv_to_srt(input_file: str, output_file: str) -> None:
    """Convert SBV subtitle file to SRT format.

    Args:
        input_file: Path to the input SBV file
        output_file: Path to the output SRT file
    """
    try:
        encoding = detect_encoding(input_file)
        with (
            open(input_file, "r", encoding=encoding, errors="replace") as sbv,
            open(output_file, "w", encoding="utf-8") as srt,
        ):
            srt_counter = 1
            allowed_tags = ["b", "i", "u", "font"]
            tag_pattern = re.compile(r"</?(?!" + "|".join(allowed_tags) + r")\w+[^>]*>")
            timestamp_pattern = re.compile(r"\d+:\d+:\d+\.\d+,\d+:\d+:\d+\.\d+")
            while True:
                timestamps = sbv.readline()
                if not timestamps:
                    break
                timestamps = timestamps.strip()
                if not timestamps or not timestamp_pattern.match(timestamps):
                    continue
                text_lines = []
                while True:
                    position = sbv.tell()
                    line = sbv.readline()
                    if not line:
                        break
                    line = line.strip()
                    if timestamp_pattern.match(line):
                        sbv.seek(position)
                        break
                    cleaned_line = tag_pattern.sub("", line)
                    # SubViewer marks a line break inside a cue with `[br]`
                    cleaned_line = re.sub(r"\[br\]", "\n", cleaned_line, flags=re.IGNORECASE)
                    text_lines.append(cleaned_line)
                if "," in timestamps:
                    start, end = timestamps.split(",")
                    srt.write(f"{srt_counter}\n")
                    srt.write(f"{format_sbv_time(start)} --> {format_sbv_time(end)}\n")
                    srt.write("\n".join(text_lines) + "\n\n")
                    srt_counter += 1
    except Exception as e:
        raise IOError(texts.ERROR_CONVERTING_SUBTITLE.format(error=str(e)))


def format_sbv_time(time_str: str) -> str:
    """Format SBV time string to SRT format.

    Args:
        time_str: Time string from SBV file

    Returns:
        Formatted time string in SRT format
    """
    h, m, s = time_str.split(":")
    s = s.replace(".", ",")
    return f"{int(h):02}:{int(m):02}:{s}"


def convert_stl_to_srt(input_file: str, output_file: str) -> None:
    """Convert STL subtitle file to SRT format.

    Args:
        input_file: Path to the input STL file
        output_file: Path to the output SRT file
    """
    try:
        with open(input_file, "rb") as stl:
            stl_data = stl.read()
            encoding = detect_encoding(input_file)
            lines = stl_data.decode(encoding, errors="replace").splitlines()
        with open(output_file, "w", encoding="utf-8", errors="replace") as srt:
            srt_counter = 1
            for line in lines:
                parts = line.strip().split(",", 2)  # Split only on the first two commas
                if len(parts) >= 3:
                    start = convert_stl_time(parts[0].strip())
                    end = convert_stl_time(parts[1].strip())
                    text = (
                        parts[2].strip().replace("| ", "\n").replace("|", "\n")
                    )  # Replace '|' with newline
                    if text:  # Ensure text is not empty
                        srt.write(f"{srt_counter}\n")
                        srt.write(f"{start} --> {end}\n")
                        srt.write(f"{text}\n\n")
                        srt_counter += 1
    except Exception as e:
        raise IOError(texts.ERROR_CONVERTING_SUBTITLE.format(error=str(e)))


def convert_stl_time(time_str: str) -> str:
    """Convert STL time format to SRT time format.

    Args:
        time_str: Time string from STL file

    Returns:
        Formatted time string in SRT format
    """
    h, m, s, f = map(int, time_str.split(":"))
    total_seconds = h * 3600 + m * 60 + s + f / 30
    ms = int((total_seconds - int(total_seconds)) * 1000)
    return f"{int(total_seconds)//3600:02}:{(int(total_seconds)%3600)//60:02}:{int(total_seconds)%60:02},{ms:03}"


def convert_smi_to_srt(input_file: str, output_file: str) -> None:
    """Convert SMI subtitle file to SRT format.

    Args:
        input_file: Path to the input SMI file
        output_file: Path to the output SRT file
    """
    encoding = detect_encoding(input_file)

    try:
        with open(input_file, "r", encoding=encoding, errors="replace") as smi:
            content = smi.read()

        # Extract all SYNC blocks with their timestamps
        sync_blocks = re.findall(
            r"<SYNC\s+Start=(\d+)(?:\s+[^>]*)?>(.*?)(?=<SYNC|</BODY|\Z)",
            content,
            re.DOTALL | re.IGNORECASE,
        )

        if not sync_blocks:
            raise ValueError(texts.NO_VALID_SYNC_BLOCKS_FOUND_SMI)

        with open(output_file, "w", encoding="utf-8", errors="replace") as srt:
            srt_counter = 1

            for i, (start_ms_str, text_block) in enumerate(sync_blocks):
                start_ms = int(start_ms_str)

                # Calculate end time
                if i < len(sync_blocks) - 1:
                    end_ms = int(sync_blocks[i + 1][0])
                else:
                    # Default duration for the last subtitle
                    end_ms = start_ms + 5000

                # Skip empty blocks that only serve to clear previous text
                if not text_block.strip() or text_block.strip() == "&nbsp;":
                    continue

                # Extract text from P tags and clean HTML formatting
                clean_text = ""

                # Find all P tags in the text block
                p_tags = re.finditer(
                    r"<P[^>]*>(.*?)(?=</P>|$)", text_block, re.DOTALL | re.IGNORECASE
                )

                for match in p_tags:
                    # Get the content between <P> and </P>
                    p_content = match.group(1).strip()

                    if not p_content or p_content == "&nbsp;":
                        continue

                    # First, handle <br> tags by replacing with a special marker
                    # This ensures they're preserved during other HTML tag removal
                    p_content = re.sub(
                        r"<br\s*/?>|<BR\s*/?>", "\n", p_content, flags=re.IGNORECASE
                    )

                    # Remove other HTML tags but preserve their content
                    p_content = re.sub(r"<[^>]*>", "", p_content)

                    # Decode once, after tag removal, so escaped markup stays visible.
                    p_content = html.unescape(p_content)

                    # Clean up whitespace while preserving newlines
                    lines = p_content.split("\n")
                    cleaned_lines = []
                    for line in lines:
                        # Replace multiple spaces with a single space and trim
                        cleaned_line = re.sub(r"\s+", " ", line).strip()
                        if cleaned_line:  # Only add non-empty lines
                            cleaned_lines.append(cleaned_line)

                    p_content = "\n".join(cleaned_lines)

                    if p_content:
                        clean_text += p_content + "\n"

                clean_text = clean_text.strip()

                # Skip if there's no text content after cleaning
                if not clean_text:
                    continue

                # Format timestamps for SRT
                start_time = format_ms_to_srt_time(start_ms)
                end_time = format_ms_to_srt_time(end_ms)

                # Write SRT entry
                srt.write(f"{srt_counter}\n")
                srt.write(f"{start_time} --> {end_time}\n")
                srt.write(f"{clean_text}\n\n")
                srt_counter += 1

    except Exception as e:
        raise IOError(texts.ERROR_CONVERTING_SUB_TO_SRT.format(error=str(e)))


def format_ms_to_srt_time(ms: int) -> str:
    """Convert milliseconds to SRT time format (HH:MM:SS,mmm).

    Args:
        ms: Time in milliseconds

    Returns:
        Formatted time string in SRT format
    """
    s, ms = divmod(ms, 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def strip_namespace(tag: str) -> str:
    """Remove namespace from XML tag name.

    Args:
        tag: XML tag name with potential namespace

    Returns:
        Tag name without namespace
    """
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def convert_to_srt(
    subtitle_file: str, output_dir: str
) -> Tuple[Optional[str], List[str]]:
    """Convert subtitle file to SRT format.

    Args:
        subtitle_file: Path to the input subtitle file
        output_dir: Directory to save the converted SRT file

    Returns:
        Tuple of (output_file_path, messages_list)
    """
    file_extension = os.path.splitext(subtitle_file)[-1].lower()
    original_base_name = os.path.basename(
        os.path.splitext(subtitle_file)[0]
    )  # Store original base name
    srt_file = os.path.join(output_dir, "converted_" + original_base_name + ".srt")
    messages = []

    converters = {
        ".ttml": convert_ttml_or_dfxp_to_srt,
        ".dfxp": convert_ttml_or_dfxp_to_srt,
        ".itt": convert_ttml_or_dfxp_to_srt,
        ".vtt": convert_vtt_to_srt,
        ".sbv": convert_sbv_to_srt,
        ".sub": convert_sub_to_srt,
        ".ass": convert_ass_to_srt,
        ".ssa": convert_ass_to_srt,
        ".stl": convert_stl_to_srt,
        ".smi": convert_smi_to_srt,
    }

    converter = converters.get(file_extension)
    if converter:
        try:
            messages.append(
                texts.CONVERTING_FORMAT_TO_SRT.format(format=file_extension.upper())
            )
            converter(subtitle_file, srt_file)
        except Exception as e:
            messages.append(texts.ERROR_CONVERTING_SUBTITLE.format(error=str(e)))
            return None, messages
        return srt_file, messages

    messages.append(
        texts.UNSUPPORTED_SUBTITLE_FORMAT_FOR_CONVERSION.format(
            extension=file_extension
        )
    )
    return None, messages
