"""Pure-Python subtitle sync orchestration.

No PyQt6, no GUI dependencies. Consumed by both the GUI (via the SyncProcess
adapter in sync_auto.py) and the CLI (cli.py). Progress, log lines, errors,
and cancellation flow through the SyncCallbacks dataclass.
"""

import os
import re
import sys
import time
import shutil
import logging
import tempfile
import platform
import importlib
import multiprocessing
from dataclasses import dataclass
from typing import Callable, Optional

import platformdirs
import texts
from constants import (
    SYNC_TOOLS,
    DEFAULT_OPTIONS,
    SUBTITLE_EXTENSIONS,
    AUDIO_EXTENSIONS,
    FFMPEG_EXECUTABLE,
)
from utils import (
    create_process,
    create_backup,
    default_encoding,
    detect_encoding,
    find_closest_encoding,
    check_file_readable,
    check_file_writable,
    pick_unique_path,
)
from subtitle_converter import convert_to_srt
from subtitle_extractor import resolve_sync_config_for_subtitle
from alass_encodings import enc_list

logger = logging.getLogger(__name__)


@dataclass
class SyncResult:
    ok: bool
    output_path: Optional[str]
    tool_used: str
    message: str
    returncode: Optional[int]
    elapsed_ms: int
    cancelled: bool = False
    # True when the tool produced an output it does not stand behind
    # (e.g. LAPSE's unsure/nothing verdict); callers should surface this
    # as "needs review" instead of counting the sync as plain success.
    needs_review: bool = False
    dual_output: Optional[str] = None
    dual_error: Optional[str] = None


class SyncProgressTracker:
    """Map multi-stage preparation and tool execution onto a monotonic 0..100 curve.

    A single subtitle conversion often runs multiple sequential phases that each
    emit their own 0..100% counters (e.g., embedded subtitle extraction, PGS
    packet scanning, alass FPS guessing, and alass synchronization). Without
    coordination the UI progress bar repeatedly jumps back to 0%. This tracker
    allocates bounded sub-ranges for each observed phase and enforces strict
    monotonic progress from 0 to 100 for the conversion.
    """

    def __init__(
        self,
        on_progress: Optional[Callable[[float], None]] = None,
        *,
        tool: str = "ffsubsync",
        config: Optional[dict] = None,
    ):
        self._on_progress = on_progress
        self.tool = tool
        self.config = config or {}
        self._started = False
        self._current = 0.0
        self._phase = "init"
        self._phase_start = 0.0
        self._phase_end = 100.0

    @property
    def current(self) -> float:
        return self._current

    def _emit(self, value: float, force: bool = False) -> None:
        clamped = max(0.0, min(100.0, float(value)))
        if force or clamped > self._current:
            self._current = max(self._current, clamped)
            if self._on_progress is not None:
                self._on_progress(self._current)

    def start(self) -> None:
        """Emit initial 0% progress once at the start of a conversion."""
        if not self._started:
            self._started = True
            self._emit(0.0, force=True)

    def begin_phase(self, phase: str, end_pct: float) -> None:
        """Anchor a new phase from the current progress up to ``end_pct``."""
        self.start()
        self._phase = phase
        self._phase_start = self._current
        self._phase_end = max(self._current, min(100.0, float(end_pct)))

    def update_phase(self, local_pct: float) -> None:
        """Translate a phase-local 0..100 percentage into overall conversion progress."""
        self.start()
        local = max(0.0, min(100.0, float(local_pct)))
        mapped = self._phase_start + (self._phase_end - self._phase_start) * (local / 100.0)
        self._emit(mapped)

    def advance_to(self, pct: float) -> None:
        """Advance monotonically to a milestone percentage."""
        self.start()
        self._emit(pct)

    def finish(self, success: bool = True) -> None:
        """Mark the conversion complete (reaches 100% on success)."""
        if success:
            self.start()
            self._emit(100.0)

    def handle_prep_stage(self, stage: str) -> None:
        """Advance or open phase budgets for pre-sync preparation steps."""
        if stage == "probe_streams":
            self.advance_to(2.0)
        elif stage == "extract_embedded":
            self.begin_phase("extract_embedded", 85.0)
        elif stage == "extract_embedded_done":
            self.advance_to(88.0)
        elif stage == "pgs_scan":
            self.begin_phase("pgs_scan", 85.0)
        elif stage == "pgs_scan_done":
            self.advance_to(88.0)
        elif stage == "audio_convert":
            self.begin_phase("audio_convert", min(20.0, max(self._current + 12.0, 15.0)))
        elif stage == "audio_convert_done":
            self.advance_to(max(self._current, 15.0))

    def handle_prep_progress(self, local_pct: float) -> None:
        """Map a local 0..100 prep percentage into the active prep phase."""
        if self._phase not in ("extract_embedded", "pgs_scan", "prep"):
            self.begin_phase("prep", 85.0)
        self.update_phase(local_pct)

    def handle_tool_output(
        self, tool: str, line: str, raw_percent: Optional[float]
    ) -> None:
        """Interpret tool output milestones and percentages within the remaining budget."""
        self.start()
        lower = (line or "").lower()

        if tool == "alass":
            if "extracting audio from reference file" in lower:
                self.advance_to(max(self._current, 12.0))
            elif "guessing framerate ratio" in lower:
                # Reserve ~35% of remaining headroom for FPS guessing and ~64% for sync
                fps_end = self._current + (99.0 - self._current) * 0.35
                self.begin_phase("alass_fps", fps_end)
            elif "synchronizing '" in lower:
                self.begin_phase("alass_sync", 99.0)
            elif "shifted block of" in lower:
                self.advance_to(99.5)

            if raw_percent is not None:
                if self._phase not in ("alass_fps", "alass_sync"):
                    self.begin_phase("alass_sync", 99.0)
                self.update_phase(raw_percent)
            return

        if tool == "ffsubsync":
            if "checking video for subtitles stream" in lower:
                self.advance_to(max(self._current, 5.0))
            elif "reading pgs timings" in lower:
                self.begin_phase("ffsubsync_pgs", 82.0)
            elif "extracting speech segments from reference" in lower:
                self.advance_to(max(self._current, 8.0))
                if self._phase != "ffsubsync_pgs":
                    self.begin_phase("ffsubsync_speech", 82.0)
            elif "extracting speech segments from subtitles" in lower:
                self.advance_to(max(self._current, 88.0))
            elif "computing alignments" in lower:
                self.advance_to(max(self._current, 93.0))
            elif "writing output to" in lower:
                self.advance_to(max(self._current, 98.0))

            if raw_percent is not None:
                if "scanning pgs subtitles" in lower:
                    if self._phase != "ffsubsync_pgs":
                        self.begin_phase("ffsubsync_pgs", 82.0)
                elif self._phase != "ffsubsync_speech":
                    end = 88.0 if self._phase == "ffsubsync_pgs" else 82.0
                    self.begin_phase("ffsubsync_speech", end)
                self.update_phase(raw_percent)
            return

        if tool == "lapse":
            if (
                "reusing the subtitle track" in lower
                or "reusing the speech" in lower
            ):
                self.advance_to(max(self._current, 15.0))
            elif "listening for words with" in lower:
                self.advance_to(max(self._current, 60.0))
            elif "whisper heard" in lower:
                self.advance_to(max(self._current, 75.0))
            elif "could not read this audio" in lower:
                self.begin_phase(
                    "lapse_ffmpeg", min(65.0, max(self._current + 8.0, 20.0))
                )

            if raw_percent is not None:
                if "checking the file in slices" in lower:
                    if self._phase != "lapse_slices":
                        slices_end = self._current + (99.0 - self._current) * 0.55
                        self.begin_phase("lapse_slices", slices_end)
                elif "looking for cuts" in lower:
                    if self._phase != "lapse_cuts":
                        self.begin_phase("lapse_cuts", 99.0)
                elif self._phase == "lapse_ffmpeg":
                    self.begin_phase("lapse_retry", 55.0)
                elif self._phase not in (
                    "lapse_listen",
                    "lapse_slices",
                    "lapse_cuts",
                    "lapse_retry",
                ):
                    self.begin_phase("lapse_listen", 55.0)
                self.update_phase(raw_percent)
            return

        if tool == "autosubsync":
            if "extracting audio using ffmpeg" in lower:
                self.advance_to(max(self._current, 15.0))
            elif "computing features for" in lower:
                self.advance_to(max(self._current, 35.0))
            elif "extracted features of size" in lower:
                self.advance_to(max(self._current, 55.0))
            elif "computing best fit with" in lower:
                self.advance_to(max(self._current, 75.0))
            elif "quality of fit:" in lower:
                self.advance_to(max(self._current, 90.0))
            elif "fit complete." in lower:
                self.advance_to(max(self._current, 96.0))
            elif lower.strip() == "success!":
                self.advance_to(99.0)
            return

        if raw_percent is not None:
            self.update_phase(raw_percent)


@dataclass
class SyncCallbacks:
    """Optional hooks for progress reporting, logging, error reporting, and cancellation.

    Any field left as None is treated as a no-op. is_cancelled returning True
    causes the sync to short-circuit at the next poll point.
    """

    on_log: Optional[Callable[[str, Optional[str]], None]] = None
    on_progress: Optional[Callable[[float], None]] = None
    on_subprocess_line: Optional[Callable[[str, bool], None]] = None
    on_error: Optional[Callable[[str], None]] = None
    is_cancelled: Optional[Callable[[], bool]] = None
    progress_tracker: Optional[SyncProgressTracker] = None

    def _log(self, msg, color=None):
        if self.on_log:
            self.on_log(msg, color)

    def _progress(self, percent):
        if self.on_progress:
            self.on_progress(percent)

    def _emit_tool_progress(self, sync_tool: str, cleaned: str, raw_percent: Optional[float]):
        if self.progress_tracker is not None:
            self.progress_tracker.handle_tool_output(sync_tool, cleaned, raw_percent)
        elif raw_percent is not None:
            self._progress(raw_percent)

    def _subprocess_line(self, line, is_overwrite):
        if self.on_subprocess_line:
            self.on_subprocess_line(line, is_overwrite)

    def _error(self, msg):
        if self.on_error:
            self.on_error(msg)

    def _cancelled(self):
        return bool(self.is_cancelled() if self.is_cancelled else False)


_ALASS_PROGRESS_BAR_RE = re.compile(
    r"^(\s*\d+\s*/\s*\d+\s+)(\[[=>\- ]+\])(\s*(\d{1,3}(?:\.\d+)?)\s*%.*)$"
)


def shorten_progress_bar(line: str) -> str:
    """Compress an alass-style progress bar line down to 25-char width."""
    match = _ALASS_PROGRESS_BAR_RE.match(line)
    if not match:
        return line
    try:
        percent = float(match.group(4))
    except ValueError:
        return line
    if not (0.0 <= percent <= 100.0):
        return line
    width = 25
    filled = max(0, min(width, int(width * percent / 100)))
    if filled <= 0:
        new_bar = "[" + "-" * width + "]"
    elif filled >= width:
        new_bar = "[" + "=" * width + "]"
    else:
        new_bar = "[" + "=" * (filled - 1) + ">" + "-" * (width - filled) + "]"
    return f"{match.group(1)}{new_bar}{match.group(3)}"


_LAPSE_PROGRESS_PREFIX_RE = re.compile(
    r"^(Listening to the audio|Checking the file in slices|Looking for cuts)\s+\d{1,3}(?:\.\d+)?\s*%$"
)


def _resolve_line_overwrite(
    sync_tool: str, cleaned: str, is_overwrite: bool, last_prefix: Optional[str]
):
    """Mark repeatable lapse percentage rows for in-place overwrite even when newline-delimited."""
    if sync_tool == "lapse" and cleaned:
        match = _LAPSE_PROGRESS_PREFIX_RE.match(cleaned)
        if match:
            return True, match.group(1)
        return is_overwrite, None
    return is_overwrite, last_prefix


def _extract_progress_percent(cleaned_lines: list, sync_tool: str) -> Optional[float]:
    """Extract a validated 0..100 progress percentage specific to ``sync_tool``.

    Tool-specific matching avoids mistaking filenames (e.g. ``100%.mkv``) or
    warning messages (e.g. ``differ by 42%``) for progress bar updates.
    """
    if sync_tool == "alass":
        for line in reversed(cleaned_lines):
            match = _ALASS_PROGRESS_BAR_RE.match(line)
            if not match:
                continue
            try:
                val = float(match.group(4))
            except ValueError:
                continue
            if 0.0 <= val <= 100.0:
                return val
        return None
    elif sync_tool == "ffsubsync":
        pattern = re.compile(
            r"(?:^|\|)\s*(\d{1,3}(?:\.\d+)?)\s*%\|"
            r"|Scanning PGS subtitles\.\.\.\s*(\d{1,3}(?:\.\d+)?)\s*%"
        )
    elif sync_tool == "lapse":
        pattern = re.compile(
            r"(?:Listening to the audio|Checking the file in slices|Looking for cuts|Scanning[^\r\n]*?)\s+(\d{1,3}(?:\.\d+)?)\s*%"
            r"|^\s*(\d{1,3}(?:\.\d+)?)\s*%$"
        )
    else:
        pattern = re.compile(r"^\s*(\d{1,3}(?:\.\d+)?)\s*%$")

    for line in reversed(cleaned_lines):
        match = pattern.search(line)
        if not match:
            continue
        raw = next((g for g in match.groups() if g is not None), None)
        if raw is None:
            continue
        try:
            val = float(raw)
        except ValueError:
            continue
        if 0.0 <= val <= 100.0:
            return val
    return None


def process_output(message: str, sync_tool: str):
    """Clean a chunk of subprocess output and extract its percent-complete value."""
    if not message:
        return "", None
    lines = message.split("\n")
    cleaned_lines = []
    for line in lines:
        # Strip standard ANSI escape sequences (e.g. \x1b[A, \x1b[K, \x1b[2K)
        line = re.sub(r"\x1b(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])", "", line)
        # Strip stray cursor movement / clear line sequences without ESC prefix (e.g. [A, [A[A, [K)
        line = re.sub(r"(?:^|(?<=\s))(?:\[[0-9;]*[A-Za-z])+(?=\s|$)", "", line)
        stripped = line.strip()
        if not stripped:
            continue
        # Suppress harmless container demuxer warnings from FFmpeg / libavformat
        if (
            "Could not find codec parameters for stream" in stripped
            or "Consider increasing the value for the 'analyzeduration'" in stripped
            or "invalid as first byte of an EBML number" in stripped
            or "EBML number" in stripped
        ):
            continue
        if sync_tool == "alass" and "[" in stripped and "]" in stripped:
            cleaned_lines.append(shorten_progress_bar(stripped))
        else:
            cleaned_lines.append(stripped)
    percent = _extract_progress_percent(cleaned_lines, sync_tool)
    return "\n".join(cleaned_lines), percent


def get_tool_with_fallback(
    ref_path: str, *, config: dict, callbacks: Optional[SyncCallbacks] = None
):
    """Resolve the configured sync tool. Falls back to the default if the
    configured tool does not support subtitle-as-reference and a subtitle
    reference was provided. Returns (tool_name, tool_info, tool_type).
    """
    t = config.get("sync_tool", DEFAULT_OPTIONS["sync_tool"])
    info = SYNC_TOOLS[t]
    t_type = info.get("type", "executable")
    supports_sub_ref = info.get("supports_subtitle_as_reference", True)
    ref_ext = os.path.splitext(ref_path)[1].lower()
    is_video = ref_ext not in SUBTITLE_EXTENSIONS
    if not supports_sub_ref and not is_video:
        fallback = DEFAULT_OPTIONS["sync_tool"]
        if callbacks:
            callbacks._log(
                str(texts.TOOL_DOES_NOT_SUPPORT_SUBTITLE_REFERENCE).format(
                    tool=t, fallback=fallback
                ),
                "orange",
            )
        logger.info(
            f"{t} does not support subtitle files as reference. Falling back to {fallback}."
        )
        t = fallback
        info = SYNC_TOOLS[t]
        t_type = info.get("type", "executable")
    return t, info, t_type


def determine_output_path(
    reference: str,
    subtitle: str,
    *,
    config: dict,
    subtitle_was_converted: bool = False,
) -> str:
    """Compute the output subtitle path according to the config's save mode."""
    save_loc = config.get(
        "automatic_save_location", DEFAULT_OPTIONS["automatic_save_location"]
    )
    add_prefix = config.get("add_tool_prefix", DEFAULT_OPTIONS["add_tool_prefix"])
    sub_dir, sub_file = os.path.dirname(subtitle), os.path.basename(subtitle)
    sub_name, sub_ext = os.path.splitext(sub_file)
    from constants import is_remote_url

    if is_remote_url(reference):
        clean_url = reference.split("?")[0].rstrip("/")
        url_basename = os.path.basename(clean_url)
        ref_name = os.path.splitext(url_basename)[0] if url_basename else sub_name
        ref_dir = sub_dir
    else:
        ref_dir, vid_file = os.path.dirname(reference), os.path.basename(reference)
        ref_name, _ = os.path.splitext(vid_file)
    tool = config.get("sync_tool", DEFAULT_OPTIONS["sync_tool"])
    prefix = f"{tool}_" if add_prefix else ""
    suffix = config.get("custom_suffix", DEFAULT_OPTIONS.get("custom_suffix", ""))
    
    if subtitle_was_converted:
        sub_ext = ".srt"
        
    if save_loc == "save_next_to_input_subtitle":
        out_dir, out_name = sub_dir, f"{prefix}{sub_name}{suffix}{sub_ext}"
    elif save_loc == "overwrite_input_subtitle":
        if suffix:
            out_dir, out_name = sub_dir, f"{sub_name}{suffix}{sub_ext}"
        else:
            out_dir, out_name = (
                sub_dir,
                (sub_file if not subtitle_was_converted else f"{sub_name}{sub_ext}"),
            )
    elif save_loc == "save_next_to_video":
        out_dir, out_name = ref_dir, f"{prefix}{sub_name}{suffix}{sub_ext}"
    elif save_loc == "save_next_to_video_with_same_filename":
        out_dir, out_name = ref_dir, f"{ref_name}{suffix}{sub_ext}"
    elif save_loc == "save_to_desktop":
        out_dir, out_name = (
            platformdirs.user_desktop_path(),
            f"{prefix}{sub_name}{suffix}{sub_ext}",
        )
    elif save_loc == "select_destination_folder":
        folder = config.get("automatic_save_folder", "")
        out_dir = folder if folder and os.path.isdir(folder) else sub_dir
        out_name = f"{prefix}{sub_name}{sub_ext}"
    else:
        out_dir, out_name = sub_dir, f"{prefix}{sub_name}{sub_ext}"
    output_path = os.path.join(out_dir, out_name)
    if save_loc not in (
        "save_next_to_video_with_same_filename",
        "overwrite_input_subtitle",
    ):
        output_path = pick_unique_path(output_path)
    return output_path


def _pick_audio_mp4_target(stem: str) -> Optional[str]:
    """Pick the target path for a converted audio .mp4 without overwriting.

    Walks the candidates stem.mp4, stem_2.mp4, stem_3.mp4, ... via
    ``pick_unique_path`` and returns the first path that does not exist yet,
    leaving any existing file untouched.
    """
    base_candidate = f"{stem}.mp4"
    chosen = pick_unique_path(base_candidate)
    if chosen != base_candidate:
        logger.info(
            "Existing file '%s' will not be overwritten; using numbered "
            "name '%s' for the converted audio",
            base_candidate,
            chosen,
        )
    return chosen


def convert_audio_to_mp4(
    audio_path: str,
    callbacks: Optional[SyncCallbacks] = None,
    process_holder: Optional[dict] = None,
) -> Optional[str]:
    """Convert an audio-only file to an audio-only .mp4 next to it.

    The sync tools expect a video container, so an audio reference is wrapped
    into an .mp4 with the same basename in the same directory. Existing files
    are never overwritten: if the candidate name (or any of its "_2",
    "_3", ... numbered fallbacks, see _pick_audio_mp4_target) already exists,
    it is skipped and the conversion is written to the next free name. The
    stream is first remuxed without re-encoding; codecs the MP4 container
    cannot hold (e.g. FLAC, Vorbis, WMA) fall back to an AAC re-encode, which
    is fine for synchronization purposes.

    Returns the converted file path, or None when no free name is available
    or ffmpeg fails to produce a non-empty output.
    """
    stem = os.path.splitext(audio_path)[0]
    target_path = _pick_audio_mp4_target(stem)
    if target_path is None:
        logger.error(
            "No free '_N'-numbered .mp4 name next to '%s' to hold the "
            "converted audio",
            audio_path,
        )
        return None

    base_cmd = [
        FFMPEG_EXECUTABLE,
        "-y",
        "-loglevel",
        "error",
        "-i",
        audio_path,
        "-vn",
        "-map",
        "0:a:0",
    ]
    # Fast path: container remux (stream copy) for MP4-compatible codecs.
    attempts = [
        base_cmd + ["-c:a", "copy", target_path],
        # Fallback: re-encode to AAC for codecs MP4 cannot store as-is.
        base_cmd + ["-c:a", "aac", "-b:a", "192k", target_path],
    ]
    callbacks = callbacks or SyncCallbacks()
    for index, cmd in enumerate(attempts):
        try:
            rc = run_executable_tool(
                cmd,
                callbacks,
                sync_tool="ffmpeg",
                process_holder=process_holder,
            )
        except Exception as e:
            # A missing or crashing ffmpeg binary must surface as a sync
            # error, not an unhandled exception in the caller.
            logger.error("Audio conversion command failed: %s", e)
            rc = 1
        if rc == 0 and os.path.isfile(target_path) and os.path.getsize(target_path) > 0:
            logger.info("Converted audio reference '%s' -> '%s'", audio_path, target_path)
            return target_path
        # Remove a partial/empty target before retrying or giving up.
        try:
            if os.path.exists(target_path):
                os.remove(target_path)
        except OSError as e:
            logger.warning("Failed to remove partial conversion '%s': %s", target_path, e)
        if index == 0:
            logger.info("Stream copy to MP4 failed, retrying with AAC re-encode")
    return None


def build_cmd(
    tool: str,
    exe: Optional[str],
    reference: str,
    subtitle: str,
    output: str,
    *,
    config: dict,
):
    """Build the invocation argv for a sync tool.

    For executable tools, exe is the path/name and it appears as cmd[0].
    For module tools, pass exe=None; the returned list contains only the args.
    """
    cmd_structure = SYNC_TOOLS[tool].get("cmd_structure")
    head = [exe] if exe else []
    cmd = head + [
        part.format(reference=reference, subtitle=subtitle, output=output)
        for part in cmd_structure
    ]
    if tool == "alass":
        try:
            subtitle_encoding = detect_encoding(subtitle)
            new_subtitle_encoding = (
                subtitle_encoding
                if subtitle_encoding in enc_list
                else find_closest_encoding(subtitle_encoding)
            )
            cmd.extend(["--encoding-inc", new_subtitle_encoding])
        except Exception as e:
            logger.warning(f"Failed to detect subtitle encoding: {e}")
        ref_ext = os.path.splitext(reference)[1].lower()
        if ref_ext in SUBTITLE_EXTENSIONS:
            try:
                ref_encoding = detect_encoding(reference)
                new_ref_encoding = (
                    ref_encoding
                    if ref_encoding in enc_list
                    else find_closest_encoding(ref_encoding)
                )
                cmd.extend(["--encoding-ref", new_ref_encoding])
            except Exception as e:
                logger.warning(f"Failed to detect reference encoding: {e}")
    elif tool == "lapse":
        extra_str = config.get(f"{tool}_arguments", "").strip()
        try:
            import shlex

            extra_tokens = shlex.split(extra_str)
        except Exception:
            extra_tokens = extra_str.split()
        has_mode_in_extra = any(
            t in ("auto", "split", "nosplit", "ols") for t in extra_tokens
        )
        if not has_mode_in_extra:
            mode = config.get("lapse_mode", DEFAULT_OPTIONS.get("lapse_mode", "auto"))
            default_penalty = DEFAULT_OPTIONS.get("lapse_split_penalty", 6)
            penalty = config.get("lapse_split_penalty", default_penalty)
            if mode in ("nosplit", "ols"):
                cmd.append(mode)
            elif mode == "split":
                cmd.append("split")
                cmd.append(str(penalty))
            elif mode == "auto":
                if penalty != default_penalty:
                    cmd.append("auto")
                    cmd.append(str(penalty))
        if (
            config.get("lapse_use_whisper", DEFAULT_OPTIONS.get("lapse_use_whisper", False))
            and os.path.splitext(reference)[1].lower() not in SUBTITLE_EXTENSIONS
            and not _is_flag_in_extra("--whisper", extra_tokens)
        ):
            from resources import whisper_download

            model_path = (
                config.get("_lapse_whisper_model")
                or whisper_download.installed_model(whisper_download.selected_model(config))
            )
            if model_path:
                cmd.extend(["--whisper", model_path])
    return _append_opts(cmd, tool, config)


def _is_flag_in_extra(flag_or_flags, extra_tokens):
    """Check if a CLI flag or any of its aliases is present in extra_tokens."""
    if not flag_or_flags or not extra_tokens:
        return False
    flags = [flag_or_flags] if isinstance(flag_or_flags, str) else list(flag_or_flags)
    for token in extra_tokens:
        tok_clean = token.split("=")[0].strip()
        for f in flags:
            if tok_clean == f:
                return True
    return False


def _append_opts(cmd, tool: str, config: dict, extra_tokens: list = None):
    if extra_tokens is None:
        extra_str = config.get(f"{tool}_arguments", "").strip()
        try:
            import shlex

            extra_tokens = shlex.split(extra_str)
        except Exception:
            extra_tokens = extra_str.split()

    info = SYNC_TOOLS.get(tool, {})
    all_options = {**info.get("options", {}), **info.get("other_options", {})}
    for name, opt in all_options.items():
        arg, default = opt.get("argument"), opt.get("default")
        val = config.get(f"{tool}_{name}", default)
        if opt.get("type") == "dropdown":
            allowed_values = opt.get("values", [])
            if allowed_values and val not in allowed_values:
                logger.warning(
                    "Invalid value %r for %s_%s (expected one of %s). Falling back to default %r.",
                    val,
                    tool,
                    name,
                    allowed_values,
                    default,
                )
                val = default

        # Handle special cases with flag override detection
        if tool == "ffsubsync" and name == "audio_track":
            if not _is_flag_in_extra(
                [
                    "--reference-stream",
                    "--refstream",
                    "--reference-track",
                    "--reftrack",
                ],
                extra_tokens,
            ):
                if val is not None and val >= 0:
                    cmd.extend(["--reference-stream", f"a:{val}"])
            continue

        if tool == "ffsubsync" and name == "max_duration_seconds":
            if not _is_flag_in_extra("--max-duration-seconds", extra_tokens):
                if val is not None and val > 0:
                    cmd.extend(["--max-duration-seconds", str(val)])
            continue

        if tool == "ffsubsync" and name == "use_pgs_subtitles":
            if not _is_flag_in_extra(["--pgs-ref-stream", "--pgsstream"], extra_tokens):
                if val:
                    cmd.append(arg)
            continue

        if tool == "alass" and name == "split_penalty":
            if not _is_flag_in_extra(
                ["-p", "--split-penalty", "-l", "--no-split"], extra_tokens
            ):
                if val == -1:
                    cmd.append("--no-split")
                elif val != default:
                    cmd.extend([arg, str(val)])
            continue

        flags_to_check = [arg] if arg else []
        no_splits_arg = opt.get("no_split_argument")
        if no_splits_arg:
            flags_to_check.append(no_splits_arg)

        # If user explicitly supplied this flag in additional arguments, let additional arguments override it
        if _is_flag_in_extra(flags_to_check, extra_tokens):
            continue

        if arg and val != default:
            if name == "split_penalty" and val == -1:
                if no_splits_arg:
                    cmd.append(no_splits_arg)
            elif isinstance(default, bool):
                cmd.append(arg)
            else:
                cmd.extend([arg, str(val)])

    return cmd + extra_tokens if extra_tokens else cmd


def module_worker(module_name, args, conn, idx, total):
    """Top-level multiprocessing target for module-based sync tools.

    Must live at module scope so spawn-based multiprocessing (Windows/macOS)
    can pickle the target. idx and total are kept for call-site API stability;
    they aren't used internally.
    """
    try:
        module = importlib.import_module(module_name)

        class PipeStream:
            def __init__(self, conn):
                self.conn = conn
                self._buffer = ""
                self._last_was_cr = False

            def write(self, s):
                self._buffer += s
                while True:
                    cr_pos = self._buffer.find("\r")
                    lf_pos = self._buffer.find("\n")
                    if cr_pos == -1 and lf_pos == -1:
                        break

                    if cr_pos != -1 and lf_pos == cr_pos + 1:
                        part = self._buffer[:cr_pos]
                        self._buffer = self._buffer[cr_pos + 2 :]
                        is_overwrite = self._last_was_cr
                        self._last_was_cr = False
                    elif cr_pos != -1 and (lf_pos == -1 or cr_pos < lf_pos):
                        if cr_pos == len(self._buffer) - 1:
                            break
                        part = self._buffer[:cr_pos]
                        self._buffer = self._buffer[cr_pos + 1 :]
                        is_overwrite = True
                        self._last_was_cr = True
                    elif lf_pos != -1:
                        part = self._buffer[:lf_pos]
                        self._buffer = self._buffer[lf_pos + 1 :]
                        is_overwrite = self._last_was_cr
                        self._last_was_cr = False
                    else:
                        break

                    self.conn.send(("progress", part, is_overwrite))

            def flush(self):
                if self._buffer:
                    cleaned = self._buffer.rstrip("\r\n")
                    if cleaned:
                        self.conn.send(("progress", cleaned, self._last_was_cr))
                    self._buffer = ""
                    self._last_was_cr = False

        log_stream = PipeStream(conn)
        root_logger = logging.getLogger()
        old_handlers = root_logger.handlers[:]
        handler = logging.StreamHandler(log_stream)
        handler.setFormatter(logging.Formatter("%(levelname)-6s %(message)s"))
        root_logger.handlers = [handler]
        old_stdout, old_stderr = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = log_stream
        try:
            rc = module.cli_entry(args) if hasattr(module, "cli_entry") else 1
        except SystemExit as e:
            rc = e.code if hasattr(e, "code") else 1
        except Exception as e:
            conn.send(("error", f"Module execution failed: {e}"))
            rc = 1
        finally:
            log_stream.flush()
            root_logger.handlers = old_handlers
            sys.stdout, sys.stderr = old_stdout, old_stderr
        conn.send(("finished", rc))
    except Exception as e:
        conn.send(("error", f"Failed to import module '{module_name}': {e}"))
        conn.send(("finished", 1))


def run_module_tool(
    module_name: str,
    args,
    callbacks: SyncCallbacks,
    *,
    sync_tool: str,
    process_holder: Optional[dict] = None,
):
    """Run a module-based sync tool (autosubsync) in a child process.

    Streams progress/error/finished messages back via Pipe and forwards them
    through callbacks. Returns the child's returncode. If process_holder is
    given, the multiprocessing.Process handle is stored at key "module_proc"
    so an external cancel can call .terminate().
    """
    parent_conn, child_conn = multiprocessing.Pipe()
    proc = multiprocessing.Process(
        target=module_worker,
        args=(module_name, args, child_conn, None, None),
    )
    if process_holder is not None:
        process_holder["module_proc"] = proc
    proc.start()
    rc = 1
    while True:
        if callbacks._cancelled():
            break
        if parent_conn.poll(0.1):
            msg = parent_conn.recv()
            if msg[0] == "progress":
                cleaned, percent = process_output(msg[1], sync_tool)
                if cleaned:
                    callbacks._subprocess_line(cleaned, msg[2])
                if cleaned or percent is not None:
                    callbacks._emit_tool_progress(sync_tool, cleaned, percent)
            elif msg[0] == "error":
                callbacks._error(msg[1])
            elif msg[0] == "finished":
                rc = msg[1]
                break
    proc.join(timeout=1)
    return rc


def run_executable_tool(
    cmd,
    callbacks: SyncCallbacks,
    *,
    sync_tool: str,
    process_holder: Optional[dict] = None,
    extra_env: Optional[dict] = None,
):
    """Run an external sync tool binary, streaming its stdout/stderr.

    Reads in 128-byte chunks and handles CRLF (\\r\\n), LF (\\n), and standalone CR (\\r)
    so progress bars that rewrite the same line are forwarded with is_overwrite=True,
    while standard CRLF/LF newlines are forwarded with is_overwrite=False.
    """
    process = create_process(cmd, extra_env=extra_env) if extra_env else create_process(cmd)
    if process_holder is not None:
        process_holder["process"] = process
    buffer = b""
    last_was_cr = False
    last_progress_prefix = None
    try:
        while True:
            if callbacks._cancelled():
                break
            chunk = process.stdout.read(128)
            if not chunk:
                break
            buffer += chunk
            while True:
                cr_pos = buffer.find(b"\r")
                lf_pos = buffer.find(b"\n")
                if cr_pos == -1 and lf_pos == -1:
                    break

                if cr_pos != -1 and lf_pos == cr_pos + 1:
                    # CRLF (\r\n): standard Windows newline
                    part = buffer[:cr_pos]
                    buffer = buffer[cr_pos + 2 :]
                    is_overwrite = last_was_cr
                    last_was_cr = False
                elif cr_pos != -1 and (lf_pos == -1 or cr_pos < lf_pos):
                    if cr_pos == len(buffer) - 1:
                        # Trailing \r at end of chunk: wait for next read to see if \n follows
                        break
                    part = buffer[:cr_pos]
                    buffer = buffer[cr_pos + 1 :]
                    is_overwrite = True
                    last_was_cr = True
                elif lf_pos != -1:
                    # LF (\n): standard Unix newline
                    part = buffer[:lf_pos]
                    buffer = buffer[lf_pos + 1 :]
                    is_overwrite = last_was_cr
                    last_was_cr = False
                else:
                    break

                cleaned, percent = process_output(
                    part.decode(default_encoding, errors="replace"), sync_tool
                )
                effective_overwrite, last_progress_prefix = _resolve_line_overwrite(
                    sync_tool, cleaned, is_overwrite, last_progress_prefix
                )
                if cleaned:
                    callbacks._subprocess_line(cleaned, effective_overwrite)
                if cleaned or percent is not None:
                    callbacks._emit_tool_progress(sync_tool, cleaned, percent)

        if buffer and not callbacks._cancelled():
            cleaned, percent = process_output(
                buffer.decode(default_encoding, errors="replace").rstrip("\r\n"),
                sync_tool,
            )
            effective_overwrite, last_progress_prefix = _resolve_line_overwrite(
                sync_tool, cleaned, last_was_cr, last_progress_prefix
            )
            if cleaned:
                callbacks._subprocess_line(cleaned, effective_overwrite)
            if cleaned or percent is not None:
                callbacks._emit_tool_progress(sync_tool, cleaned, percent)
    finally:
        if process.stdout is not None:
            try:
                process.stdout.close()
            except OSError:
                pass
    return process.wait() if not callbacks._cancelled() else 1


def run_sync(
    reference: str,
    subtitle: str,
    *,
    tool: str,
    output: Optional[str] = None,
    config: dict,
    callbacks: Optional[SyncCallbacks] = None,
    process_holder: Optional[dict] = None,
) -> SyncResult:
    """Orchestrate a single subtitle sync. Pure logic, no Qt.

    Performs path validation, tool fallback, format conversion, output-path resolution,
    backup, autosubsync overwrite-protection, tool execution, and post-replace of the
    temp output file. Returns a SyncResult; errors/progress are also reported
    through callbacks as they happen. Low-confidence results are flagged with
    SyncResult.needs_review instead of failing silently or being counted as a
    plain success: for LAPSE, the final stdout verdict tag
    ([solid]/[unsure]/[nothing]) is captured so that exit code 3 (unsure or
    nothing) can be recovered from the sidecar file, and for autosubsync, a
    "low quality of fit" warning with a written output (exit code 1) keeps the
    resynced subtitle it already produced.
    """
    callbacks = callbacks or SyncCallbacks()
    start = time.monotonic()
    needs_review = False
    tracker = callbacks.progress_tracker
    if tracker is None and callbacks.on_progress is not None:
        tracker = SyncProgressTracker(
            callbacks.on_progress, tool=tool, config=config
        )
        callbacks.progress_tracker = tracker
    if tracker is not None:
        tracker.start()

    # LAPSE prints its verdict as a trailing [solid]/[unsure]/[nothing] tag on
    # stdout, and autosubsync warns on stderr when the fit quality is below
    # its confidence threshold; remember both so exit codes can be
    # interpreted after the run.
    lapse_verdict = {"name": None}
    autosubsync_low_quality = {"warned": False}
    original_subprocess_line = callbacks.on_subprocess_line

    def _capture_tool_verdicts(line, is_overwrite):
        """Forward a subprocess line and record tool confidence signals."""
        match = re.search(r"\[(solid|unsure|nothing)\]\s*$", line or "")
        if match:
            lapse_verdict["name"] = match.group(1)
        if "low quality of fit" in (line or ""):
            autosubsync_low_quality["warned"] = True
        if original_subprocess_line:
            original_subprocess_line(line, is_overwrite)

    if tool in ("lapse", "autosubsync"):
        callbacks.on_subprocess_line = _capture_tool_verdicts

    from constants import is_remote_url

    ref_is_url = is_remote_url(reference)
    if not ref_is_url and not os.path.exists(reference) and not os.path.exists(subtitle):
        callbacks._error(str(texts.SKIPPING_BOTH_FILES_DO_NOT_EXIST))
        return SyncResult(
            False, None, tool, "both files missing", None, _elapsed(start)
        )
    if not ref_is_url and not os.path.exists(reference):
        callbacks._error(str(texts.SKIPPING_REFERENCE_FILE_DOES_NOT_EXIST))
        return SyncResult(False, None, tool, "reference missing", None, _elapsed(start))
    if not os.path.exists(subtitle):
        callbacks._error(str(texts.SKIPPING_SUBTITLE_FILE_DOES_NOT_EXIST))
        return SyncResult(False, None, tool, "subtitle missing", None, _elapsed(start))
    if tool not in SYNC_TOOLS:
        msg = str(texts.UNKNOWN_SYNC_TOOL).format(tool=tool)
        callbacks._error(msg)
        return SyncResult(False, None, tool, "unknown tool", None, _elapsed(start))

    # Validate file readability
    ref_readable, ref_err = check_file_readable(reference)
    if not ref_readable:
        err_msg = str(texts.COULD_NOT_ACCESS_REFERENCE_FILE).format(
            path=reference, error=ref_err
        )
        callbacks._error(err_msg)
        return SyncResult(False, None, tool, err_msg, None, _elapsed(start))

    sub_readable, sub_err = check_file_readable(subtitle)
    if not sub_readable:
        err_msg = str(texts.COULD_NOT_ACCESS_OR_WRITE_SUBTITLE).format(
            path=subtitle, error=sub_err
        )
        callbacks._error(err_msg)
        return SyncResult(False, None, tool, err_msg, None, _elapsed(start))

    current_tool = tool
    current_tool_info = SYNC_TOOLS[tool]
    current_tool_type = current_tool_info.get("type", "executable")
    supports_sub_ref = current_tool_info.get("supports_subtitle_as_reference", True)
    ref_ext = (
        os.path.splitext(reference.split("?")[0])[1].lower()
        if ref_is_url
        else os.path.splitext(reference)[1].lower()
    )
    is_video_ref = ref_ext not in SUBTITLE_EXTENSIONS
    if not supports_sub_ref and not is_video_ref:
        default_tool = DEFAULT_OPTIONS["sync_tool"]
        callbacks._log(
            str(texts.TOOL_DOES_NOT_SUPPORT_SUBTITLE_REFERENCE).format(
                tool=current_tool, fallback=default_tool
            ),
            "orange",
        )
        logger.info(
            f"{current_tool} does not support subtitle files as reference. "
            f"Falling back to {default_tool}."
        )
        current_tool = default_tool
        current_tool_info = SYNC_TOOLS[current_tool]
        current_tool_type = current_tool_info.get("type", "executable")

    supported_formats = current_tool_info.get("supported_formats", [])
    converted_files_to_clean = []
    effective_subtitle = subtitle
    subtitle_was_converted = False

    # Convert subtitle if not supported by the tool
    sub_ext = os.path.splitext(subtitle)[1].lower()
    if sub_ext in SUBTITLE_EXTENSIONS and sub_ext not in supported_formats:
        temp_dir = (
            os.path.dirname(os.path.abspath(output))
            if output
            else os.path.dirname(os.path.abspath(subtitle))
        )
        converted, msgs = convert_to_srt(subtitle, temp_dir)
        for msg in msgs:
            callbacks._log(msg, "grey")
        if not converted:
            err_msg = str(texts.CONVERSION_FAILED_FOR_FILE).format(
                filename=os.path.basename(subtitle)
            )
            callbacks._error(err_msg)
            return SyncResult(False, None, current_tool, err_msg, 1, _elapsed(start))
        effective_subtitle = converted
        subtitle_was_converted = True
        if not config.get(
            "keep_converted_subtitles",
            DEFAULT_OPTIONS["keep_converted_subtitles"],
        ):
            converted_files_to_clean.append(converted)

    # Convert an audio-only reference (e.g. .mp3) to an audio-only .mp4 next
    # to it, since the sync tools expect a video container.
    effective_reference = reference
    if not ref_is_url and ref_ext in AUDIO_EXTENSIONS:
        callbacks._log(
            str(texts.CONVERTING_AUDIO_TO_MP4).format(
                filename=os.path.basename(reference)
            ),
            "grey",
        )
        if tracker is not None:
            tracker.handle_prep_stage("audio_convert")
        converted_ref = convert_audio_to_mp4(
            reference, callbacks=callbacks, process_holder=process_holder
        )
        if tracker is not None:
            tracker.handle_prep_stage("audio_convert_done")
        if not converted_ref:
            err_msg = str(texts.CONVERSION_FAILED_FOR_FILE).format(
                filename=os.path.basename(reference)
            )
            callbacks._error(err_msg)
            return SyncResult(False, None, current_tool, err_msg, 1, _elapsed(start))
        effective_reference = converted_ref
        if not config.get(
            "keep_converted_audio_files",
            DEFAULT_OPTIONS["keep_converted_audio_files"],
        ):
            converted_files_to_clean.append(converted_ref)

    # Convert reference if it is a subtitle and not supported by the tool
    if ref_ext in SUBTITLE_EXTENSIONS and ref_ext not in supported_formats:
        temp_dir = (
            os.path.dirname(os.path.abspath(output))
            if output
            else os.path.dirname(os.path.abspath(subtitle))
        )
        converted, msgs = convert_to_srt(reference, temp_dir)
        for msg in msgs:
            callbacks._log(msg, "grey")
        if not converted:
            err_msg = str(texts.CONVERSION_FAILED_FOR_FILE).format(
                filename=os.path.basename(reference)
            )
            callbacks._error(err_msg)
            return SyncResult(False, None, current_tool, err_msg, 1, _elapsed(start))
        effective_reference = converted
        if not config.get(
            "keep_converted_subtitles",
            DEFAULT_OPTIONS["keep_converted_subtitles"],
        ):
            converted_files_to_clean.append(converted)

    effective_config = resolve_sync_config_for_subtitle(
        reference,
        subtitle,
        dict(config or DEFAULT_OPTIONS),
    )

    if not output:
        output = determine_output_path(
            reference,
            subtitle,
            config=effective_config,
            subtitle_was_converted=subtitle_was_converted,
        )

    # Validate output path writability
    out_writable, out_err = check_file_writable(output)
    if not out_writable:
        err_msg = str(texts.COULD_NOT_WRITE_OUTPUT_FILE).format(
            path=output, error=out_err
        )
        callbacks._error(err_msg)
        for f in converted_files_to_clean:
            try:
                if os.path.exists(f):
                    os.remove(f)
            except Exception:
                pass
        return SyncResult(False, None, current_tool, err_msg, None, _elapsed(start))

    backup_enabled = effective_config.get(
        "backup_subtitles_before_overwriting",
        DEFAULT_OPTIONS["backup_subtitles_before_overwriting"],
    )
    if backup_enabled and os.path.exists(output):
        try:
            create_backup(output)
        except Exception as e:
            logger.error(f"Failed to create backup: {e}")

    # Verify or extract embedded PGS subtitle timings when applicable
    is_local_video_ref = (
        not ref_is_url
        and ref_ext not in AUDIO_EXTENSIONS
        and os.path.splitext(effective_reference)[1].lower() not in SUBTITLE_EXTENSIONS
    )
    if current_tool == "ffsubsync" and effective_config.get(
        "ffsubsync_use_pgs_subtitles",
        DEFAULT_OPTIONS.get("ffsubsync_use_pgs_subtitles", True),
    ):
        if not is_local_video_ref:
            effective_config["ffsubsync_use_pgs_subtitles"] = False
        else:
            callbacks._log(str(texts.CHECKING_VIDEO_FOR_PGS_SUBTITLES), "grey")
            from utils import check_pgs_subtitles_usable

            usable, reason = check_pgs_subtitles_usable(effective_reference)
            if not usable:
                callbacks._log(
                    str(texts.NO_USABLE_PGS_FALLBACK_AUDIO_VAD).format(reason=reason),
                    "grey",
                )
                logger.info(
                    "No usable PGS stream in reference (%s). Skipping --pgs-ref-stream.",
                    reason,
                )
                effective_config["ffsubsync_use_pgs_subtitles"] = False
            else:
                callbacks._log(
                    str(texts.USING_PGS_SUBTITLES_AS_REFERENCE).format(reason=reason),
                    "green",
                )
                logger.info("Found usable PGS stream in reference: %s", reason)
    elif (
        current_tool == "alass"
        and is_local_video_ref
        and not effective_config.get("_pgs_already_checked")
        and effective_config.get(
            "alass_check_video_for_subtitles",
            DEFAULT_OPTIONS.get("alass_check_video_for_subtitles", True),
        )
    ):
        callbacks._log(str(texts.CHECKING_VIDEO_FOR_PGS_SUBTITLES), "grey")
        from utils import extract_pgs_timings_to_srt

        if tracker is not None:
            tracker.handle_prep_stage("pgs_scan")
            pgs_srt, reason, cue_count = extract_pgs_timings_to_srt(
                effective_reference,
                min_cues=1,
                progress_cb=tracker.handle_prep_progress,
                is_cancelled=callbacks.is_cancelled,
                process_holder=process_holder,
            )
            tracker.handle_prep_stage("pgs_scan_done")
        else:
            pgs_srt, reason, cue_count = extract_pgs_timings_to_srt(
                effective_reference, min_cues=1
            )
        if pgs_srt:
            effective_reference = pgs_srt
            converted_files_to_clean.append(pgs_srt)
            callbacks._log(
                str(texts.USING_EMBEDDED_PGS_SUBTITLES_AS_REFERENCE).format(
                    reason=reason, cue_count=cue_count
                ),
                "green",
            )
            logger.info(
                "Using temporary PGS reference SRT '%s' (%s; %d cues)",
                pgs_srt,
                reason,
                cue_count,
            )
        else:
            callbacks._log(
                str(texts.NO_USABLE_PGS_FALLBACK_VIDEO_AUDIO).format(reason=reason),
                "grey",
            )
            logger.info(
                "No usable PGS timings extracted from '%s' (%s). Using video audio.",
                effective_reference,
                reason,
            )

    effective_output = output
    use_temp_output = False
    temp_output_path = None
    if current_tool == "autosubsync" and (
        os.path.abspath(output) == os.path.abspath(effective_subtitle)
        or os.path.abspath(output) == os.path.abspath(subtitle)
    ):
        base, ext = os.path.splitext(output)
        temp_output_path = f"{base}.autosubsync-tmp{ext}"
        counter = 2
        while os.path.exists(temp_output_path):
            temp_output_path = f"{base}.autosubsync-tmp-{counter}{ext}"
            counter += 1
        effective_output = temp_output_path
        use_temp_output = True
        logger.info(
            "Autosubsync overwrite avoided: using temp output '%s'", effective_output
        )

    rc = None
    try:
        if current_tool_type == "module":
            module_name = current_tool_info.get("module")
            cmd_args = build_cmd(
                current_tool,
                None,
                effective_reference,
                effective_subtitle,
                effective_output,
                config=effective_config,
            )
            logger.info(f"Executing: {module_name} {' '.join(cmd_args)}")
            rc = run_module_tool(
                module_name,
                cmd_args,
                callbacks,
                sync_tool=current_tool,
                process_holder=process_holder,
            )
        else:
            exe_info = current_tool_info["executable"]
            current_os = platform.system()
            exe = exe_info.get(current_os) if isinstance(exe_info, dict) else exe_info
            tool_extra_env = None
            used_cuda_whisper = False
            whisper_model_name = None
            if current_tool == "lapse":
                try:
                    from resources import lapse_download

                    # constants.py caches this path at import, an update may have moved it
                    exe = lapse_download.installed(exe)
                    if not exe or not (os.path.isfile(exe) or shutil.which(exe)):
                        if callbacks:
                            callbacks._log("Lapse executable not found. Downloading...", "grey")
                        exe = lapse_download.download()
                except Exception as e:
                    logger.error(f"Failed to download lapse: {e}")
                if (
                    effective_config.get(
                        "lapse_use_whisper", DEFAULT_OPTIONS.get("lapse_use_whisper", False)
                    )
                    and os.path.splitext(effective_reference)[1].lower()
                    not in SUBTITLE_EXTENSIONS
                ):
                    extra_str = effective_config.get("lapse_arguments", "").strip()
                    try:
                        import shlex

                        extra_tokens = shlex.split(extra_str)
                    except Exception:
                        extra_tokens = extra_str.split()
                    if not _is_flag_in_extra("--whisper", extra_tokens):
                        try:
                            from resources import whisper_download

                            whisper_model_name = whisper_download.selected_model(effective_config)
                            use_cuda = whisper_download.cuda_requested(effective_config)
                            ensure_kwargs = {
                                "model_name": whisper_model_name,
                                "log_cb": lambda m: callbacks._log(m, "grey"),
                            }
                            if use_cuda:
                                ensure_kwargs["use_cuda"] = True
                            cli_path, model_path = whisper_download.ensure_whisper(
                                **ensure_kwargs
                            )
                            effective_config["_lapse_whisper_model"] = model_path
                            if use_cuda and cli_path and "LAPSE_WHISPER_CLI" not in os.environ:
                                cuda_dir = os.path.normcase(
                                    os.path.abspath(whisper_download.get_cuda_bin_path())
                                )
                                cli_dir = os.path.normcase(
                                    os.path.dirname(os.path.abspath(cli_path))
                                )
                                if cli_dir == cuda_dir:
                                    used_cuda_whisper = True
                                    tool_extra_env = {"LAPSE_WHISPER_CLI": cli_path}
                        except Exception as e:
                            err_msg = f"Failed to prepare Whisper for LAPSE: {e}"
                            callbacks._error(err_msg)
                            return SyncResult(
                                False, None, current_tool, err_msg, None, _elapsed(start)
                            )
            if current_tool == "alass":
                if current_os == "Darwin" and (
                    not exe or not (os.path.isfile(exe) or shutil.which(exe))
                ):
                    exe = shutil.which("alass-cli") or exe
                if (
                    os.name != "nt"
                    and exe
                    and os.path.isfile(exe)
                    and not os.access(exe, os.X_OK)
                ):
                    try:
                        import stat as _stat

                        os.chmod(
                            exe,
                            os.stat(exe).st_mode
                            | _stat.S_IXUSR
                            | _stat.S_IXGRP
                            | _stat.S_IXOTH,
                        )
                    except OSError:
                        pass
            if not exe or not (os.path.isfile(exe) or shutil.which(exe)):
                msg = str(texts.NO_EXECUTABLE_FOUND).format(
                    tool=current_tool, os=current_os
                )
                callbacks._error(msg)
                return SyncResult(
                    False, None, current_tool, msg, None, _elapsed(start)
                )
            cmd = build_cmd(
                current_tool,
                exe,
                effective_reference,
                effective_subtitle,
                effective_output,
                config=effective_config,
            )
            if callbacks._cancelled():
                return SyncResult(
                    False, None, current_tool, "cancelled", None, _elapsed(start), True
                )

            cuda_whisper_failed = False

            def _run_tool_cmd(run_cmd, run_env=None):
                nonlocal cuda_whisper_failed
                run_cb = callbacks
                if used_cuda_whisper and run_env == tool_extra_env:
                    orig_sub_line = callbacks.on_subprocess_line

                    def _watch_sub_line(line, is_overwrite):
                        nonlocal cuda_whisper_failed
                        if line and "whisper-cli did not run" in line.lower():
                            cuda_whisper_failed = True
                        if orig_sub_line:
                            orig_sub_line(line, is_overwrite)

                    run_cb = SyncCallbacks(
                        on_log=callbacks.on_log,
                        on_progress=callbacks.on_progress,
                        on_subprocess_line=_watch_sub_line,
                        on_error=callbacks.on_error,
                        is_cancelled=callbacks.is_cancelled,
                        progress_tracker=callbacks.progress_tracker,
                    )
                run_kwargs = {
                    "sync_tool": current_tool,
                    "process_holder": process_holder,
                }
                if run_env:
                    run_kwargs["extra_env"] = run_env
                return run_executable_tool(run_cmd, run_cb, **run_kwargs)

            rc = _run_tool_cmd(cmd, tool_extra_env)
            if (
                current_tool == "lapse"
                and rc == 1
                and not cuda_whisper_failed
                and ref_ext not in SUBTITLE_EXTENSIONS
                and not callbacks._cancelled()
            ):
                # LAPSE only ships some containers and codecs, ffmpeg can read the rest
                fallback_msg = "Lapse could not read this audio, converting it with ffmpeg..."
                callbacks._log(fallback_msg, "grey")
                if tracker is not None:
                    tracker.handle_tool_output("lapse", fallback_msg, None)
                audio_fd, audio = tempfile.mkstemp(suffix=".flac")
                os.close(audio_fd)
                converted_files_to_clean.append(audio)
                if not run_executable_tool(
                    [FFMPEG_EXECUTABLE, "-y", "-loglevel", "error", "-i", effective_reference, "-vn", "-map", "0:a:0", "-c:a", "flac", audio],
                    callbacks,
                    sync_tool=current_tool,
                    process_holder=process_holder,
                ):
                    cmd[cmd.index(effective_reference)] = audio
                    rc = _run_tool_cmd(cmd, tool_extra_env)

            if (
                current_tool == "lapse"
                and used_cuda_whisper
                and cuda_whisper_failed
                and not callbacks._cancelled()
            ):
                callbacks._log(
                    "CUDA whisper-cli failed; falling back to CPU whisper-cli...",
                    "orange",
                )
                try:
                    from resources import whisper_download

                    whisper_download.disable_cuda_for_session(
                        "CUDA whisper-cli failed at runtime"
                    )
                    cpu_cli, _ = whisper_download.ensure_whisper(
                        model_name=whisper_model_name or whisper_download.DEFAULT_MODEL_NAME,
                        use_cuda=False,
                        log_cb=lambda m: callbacks._log(m, "grey"),
                    )
                    used_cuda_whisper = False
                    rc = _run_tool_cmd(cmd, {"LAPSE_WHISPER_CLI": cpu_cli})
                except Exception as e:
                    logger.error(f"CPU whisper-cli fallback failed: {e}")

        if (
            current_tool == "autosubsync"
            and rc == 1
            and autosubsync_low_quality["warned"]
            and not callbacks._cancelled()
            and os.path.exists(effective_output)
            and os.path.getsize(effective_output) > 0
        ):
            # autosubsync writes the resynced subtitle even when the fit
            # quality is below its confidence threshold, then exits 1. The
            # file on disk is a genuine (if doubtful) result: surface it as
            # needs-review instead of failing, mirroring the LAPSE unsure
            # verdict flow above.
            callbacks._log(str(texts.AUTOSUBSYNC_LOW_QUALITY_SAVED), "orange")
            logger.info(
                "Autosubsync reported low fit quality; keeping output as needs-review"
            )
            needs_review = True
            rc = 0

        if current_tool == "lapse" and rc == 3:
            # LAPSE exits 3 for both unsure and nothing verdicts: the result is
            # only a best guess and the original subtitle was left untouched.
            # Promote the sidecar to the output and flag the result as needing
            # review instead of counting it as a plain success.
            root, ext = os.path.splitext(effective_output)
            unsure_sidecar = f"{root}.lapse-unsure{ext}"
            if os.path.exists(unsure_sidecar):
                os.replace(unsure_sidecar, effective_output)
                logger.info(
                    "Lapse produced output with a low-confidence verdict (%s)",
                    lapse_verdict["name"],
                )
                if lapse_verdict["name"] == "nothing":
                    callbacks._log(str(texts.LAPSE_NOTHING_RESULT), "orange")
                else:
                    callbacks._log(str(texts.LAPSE_UNSURE_RESULT), "orange")
                needs_review = True
                rc = 0
            else:
                # --no-sidecar mode: LAPSE deliberately wrote nothing, so the
                # sync below fails; explain why instead of a generic
                # missing-output error.
                callbacks._log(str(texts.LAPSE_RESULT_NOT_WRITTEN), "orange")

        # A .idx is only an index, it needs the .sub with the pictures beside it
        if rc == 0 and current_tool == "lapse" and output.lower().endswith(".idx"):
            pictures = os.path.splitext(effective_subtitle)[0] + ".sub"
            if os.path.exists(pictures) and os.path.abspath(pictures) != os.path.abspath(os.path.splitext(output)[0] + ".sub"):
                shutil.copy2(pictures, os.path.splitext(output)[0] + ".sub")

        # Check output file existence and non-zero size
        if rc == 0 and not callbacks._cancelled():
            if not os.path.exists(effective_output) or os.path.getsize(effective_output) == 0:
                callbacks._error("Sync tool produced an empty or missing output file.")
                rc = 1

        if rc == 0 and use_temp_output and not callbacks._cancelled():
            try:
                if not os.path.exists(temp_output_path):
                    callbacks._error("Autosubsync did not produce an output file.")
                    rc = 1
                else:
                    logger.info(
                        "Replacing original output '%s' with temp '%s'",
                        output,
                        temp_output_path,
                    )
                    os.replace(temp_output_path, output)
                    logger.info("Replacement successful")
            except Exception as e:
                callbacks._error(f"Failed to replace original subtitle: {e}")
                logger.error("Replacement failed: %s", e)
                rc = 1

        if (
            (rc != 0 or callbacks._cancelled())
            and use_temp_output
            and temp_output_path
            and os.path.exists(temp_output_path)
        ):
            try:
                os.remove(temp_output_path)
                logger.info("Removed temp output '%s'", temp_output_path)
            except Exception:
                logger.warning("Failed to remove temp output '%s'", temp_output_path)

        if callbacks._cancelled():
            return SyncResult(
                False, None, current_tool, "cancelled", rc, _elapsed(start), True
            )
        if rc != 0:
            msg = str(texts.TOOL_FAILED_WITH_CODE).format(tool=tool, code=rc)
            callbacks._error(msg)
            return SyncResult(False, None, current_tool, msg, rc, _elapsed(start))
        dual_output = dual_error = None
        if config.get("dual_ass") and not is_video_ref and not ref_is_url:
            try:
                from dual_ass import write_dual_ass

                dual_output = write_dual_ass(effective_reference, output)
            except Exception as exc:
                # The primary sync already succeeded. Preserve it even if the
                # optional export fails, e.g. with an image-based subtitle.
                dual_error = str(exc)
                callbacks._log(f"Dual ASS export failed: {dual_error}", "orange")
            else:
                callbacks._log(f"Dual ASS: {dual_output}", "green")
        if tracker is not None:
            tracker.finish(True)
        return SyncResult(
            True, output, current_tool, "ok", rc, _elapsed(start), False, needs_review,
            dual_output=dual_output, dual_error=dual_error,
        )
    except Exception as e:
        if callbacks._cancelled():
            return SyncResult(
                False, None, current_tool, "cancelled", rc, _elapsed(start), True
            )
        error_msg = str(texts.ERROR_PREFIX) + " " + str(e)
        if tool == "alass" and "could not convert string to float" in str(e):
            if any(c in reference or c in subtitle for c in ["[", "]"]):
                error_msg += "\n\n" + str(texts.ALASS_BRACKETS_ERROR)
        callbacks._error(error_msg)
        return SyncResult(False, None, current_tool, error_msg, rc, _elapsed(start))
    finally:
        for f in converted_files_to_clean:
            try:
                if os.path.exists(f):
                    os.remove(f)
                    logger.info("Cleaned up converted file: %s", f)
            except Exception as e:
                logger.warning("Failed to remove converted file '%s': %s", f, e)


def _elapsed(start: float) -> int:
    return int((time.monotonic() - start) * 1000)
