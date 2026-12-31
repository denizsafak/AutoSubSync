"""
Subtitle Shifter Module

This module provides functionality to shift subtitle timing by a specified number of milliseconds.
Supported formats include: SRT, VTT, SBV, SUB, STL, DFXP, TTML/ITT, ASS/SSA, and SMI.
"""

import os
import re
import logging
import texts
from typing import Optional, Tuple
from subtitle_converter import _ttml_seconds
from utils import detect_encoding
from constants import DEFAULT_OPTIONS
import platformdirs

logger = logging.getLogger(__name__)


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

    # Load and decode file
    try:
        with open(subtitle_file, "rb") as file:
            raw_data = file.read()
            encoding = detect_encoding(subtitle_file)
            lines = raw_data.decode(encoding).splitlines()
    except Exception as e:
        error_msg = texts.ERROR_LOADING_SUBTITLE_FILE.format(error=str(e))
        logger.error(error_msg)
        return None, False, error_msg

    file_extension = os.path.splitext(subtitle_file)[-1].lower()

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
                return round(_ttml_seconds(time_str, tick_rate, frame_rate) * 1000)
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
            if original and ":" not in original:
                # Offset time ("1.5s", "1500ms", "10010000t"), written in seconds
                total_seconds = ms / 1000
                return f"{total_seconds:.3f}".rstrip("0").rstrip(".") + "s"
            elif original and original.count(":") == 3:
                # SMPTE format
                seconds, frames = divmod(round(ms * frame_rate / 1000), frame_rate)
                return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}:{frames:02}"
            else:
                # Clock time: a comma (SRT style) is not valid here
                return f"{h:02}:{m:02}:{s:02}.{ms_remainder:03}"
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

    # TTML times can be ticks ("10010000t"), ttp:tickRate of them per second
    tick_header = next((m for m in map(re.compile(r'tickRate="(\d+)"').search, lines) if m), None)
    tick_rate = float(tick_header.group(1)) if tick_header else 1
    # Times can end in a frame number ("00:00:01:12"), ttp:frameRate of them per second
    frame_header = next((m for m in map(re.compile(r'frameRate="([1-9]\d*)"').search, lines) if m), None)
    frame_rate = int(frame_header.group(1)) if frame_header else 25

    def shift_ttml(line: str) -> str:
        return re.sub(
            r'\b(begin|end)="([^"]+)"',
            lambda m: f'{m.group(1)}="{shift_timestamp(m.group(2), "ttml", m.group(2))}"',
            line,
        )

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
        ".dfxp": shift_ttml,
        ".ttml": shift_ttml,
        ".itt": shift_ttml,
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

    # Process lines
    shift_func = shift_functions.get(file_extension, lambda line: line)
    new_lines = [shift_func(line) for line in lines]

    # Write output file
    try:
        with open(output_file, "w", encoding=encoding, errors="replace") as file:
            file.write("\n".join(new_lines))

        success_msg = texts.SUBTITLE_SHIFTED_SUCCESSFULLY.format(
            milliseconds=milliseconds, output_file=output_file
        )
        logger.info(f"Successfully shifted subtitle by {milliseconds}ms: {output_file}")

        return output_file, True, success_msg

    except Exception as e:
        error_msg = texts.ERROR_SAVING_SHIFTED_SUBTITLE.format(error=str(e))
        logger.error(f"Error saving shifted subtitle: {str(e)}")
        return None, False, error_msg
