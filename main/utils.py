import os
import re
import sys
import codecs
import json
import tempfile
import threading
import logging
import subprocess
import platform
import signal
import time
import shutil
from typing import Optional
import texts

try:
    import cchardet
except:
    cchardet = None
try:
    import chardet
except:
    chardet = None
try:
    import charset_normalizer
except:
    charset_normalizer = None
from PyQt6.QtCore import pyqtSignal, QObject
import requests
import webbrowser

logger = logging.getLogger(__name__)

# Module-level cache for config path and config data
_config_path_cache = None
_config_path_logged = False
_config_cache = None
_config_cache_lock = threading.RLock()
_locale_cache = None
default_encoding = sys.getfilesystemencoding()

# Thread-safe process creation lock
_process_lock = threading.Lock()


def create_process(cmd, extra_env=None):
    """Create a subprocess with proper threading support and termination handling."""
    with _process_lock:
        logger.info(f"Executing: {' '.join(cmd) if isinstance(cmd, list) else cmd}")
        env = {**os.environ, "TERM": "dumb", "COLUMNS": "70"}
        if extra_env:
            env.update(extra_env)

        # If executing alass, point it at our resolved ffmpeg/ffprobe binaries so it
        # works reliably even when ffmpeg is not installed system-wide.
        if cmd and ("alass" in os.path.basename(cmd[0]).lower()):
            try:
                from constants import FFMPEG_EXECUTABLE, FFPROBE_EXECUTABLE

                if "ALASS_FFMPEG_PATH" not in env:
                    ff_path = (
                        FFMPEG_EXECUTABLE
                        if os.path.isfile(FFMPEG_EXECUTABLE)
                        else shutil.which(FFMPEG_EXECUTABLE)
                    )
                    if ff_path:
                        env["ALASS_FFMPEG_PATH"] = ff_path
                if "ALASS_FFPROBE_PATH" not in env:
                    fp_path = (
                        FFPROBE_EXECUTABLE
                        if os.path.isfile(FFPROBE_EXECUTABLE)
                        else shutil.which(FFPROBE_EXECUTABLE)
                    )
                    if fp_path:
                        env["ALASS_FFPROBE_PATH"] = fp_path
            except Exception:
                pass

        # If executing lapse, ensure LAPSE_ONNXRUNTIME and LAPSE_VAD_MODEL are provided
        if cmd and ("lapse" in os.path.basename(cmd[0]).lower()):
            exe_dir = os.path.dirname(cmd[0])
            base_dir = os.path.dirname(os.path.abspath(__file__))

            # Resolve silero_vad.onnx model path
            if "LAPSE_VAD_MODEL" not in env:
                candidates = [
                    os.path.join(exe_dir, "silero_vad.onnx"),
                    os.path.join(base_dir, "resources", "lapse", "silero_vad.onnx"),
                ]
                if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
                    candidates.append(
                        os.path.join(sys._MEIPASS, "resources", "lapse", "silero_vad.onnx")
                    )
                for candidate in candidates:
                    if os.path.isfile(candidate):
                        env["LAPSE_VAD_MODEL"] = candidate
                        break

            # Resolve onnxruntime shared library
            if "LAPSE_ONNXRUNTIME" not in env:
                lib_names = (
                    ("onnxruntime.dll",)
                    if platform.system() == "Windows"
                    else (
                        "libonnxruntime.dylib",
                        "libonnxruntime.1.dylib",
                    )
                    if platform.system() == "Darwin"
                    else ("libonnxruntime.so", "libonnxruntime.so.1")
                )
                search_dirs = [exe_dir, os.path.join(base_dir, "resources", "lapse")]
                if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
                    search_dirs.append(
                        os.path.join(sys._MEIPASS, "resources", "lapse")
                    )
                found_lib = None
                for sdir in search_dirs:
                    if os.path.isdir(sdir):
                        for lib_name in lib_names:
                            candidate = os.path.join(sdir, lib_name)
                            if os.path.isfile(candidate):
                                found_lib = candidate
                                break
                    if found_lib:
                        break

                if not found_lib:
                    try:
                        import onnxruntime

                        capi_dir = os.path.join(
                            os.path.dirname(onnxruntime.__file__), "capi"
                        )
                        if os.path.isdir(capi_dir):
                            for f in os.listdir(capi_dir):
                                if "libonnxruntime" in f or "onnxruntime.dll" in f:
                                    found_lib = os.path.join(capi_dir, f)
                                    break
                    except Exception:
                        pass

                if found_lib:
                    env["LAPSE_ONNXRUNTIME"] = found_lib

            # Resolve whisper-cli path if available
            if "LAPSE_WHISPER_CLI" not in env:
                try:
                    from resources import whisper_download

                    whisper_cli = whisper_download.installed_cli()
                    if whisper_cli:
                        env["LAPSE_WHISPER_CLI"] = whisper_cli
                        if platform.system() == "Linux":
                            whisper_dir = os.path.dirname(whisper_cli)
                            ld_path = env.get("LD_LIBRARY_PATH", "")
                            if whisper_dir and whisper_dir not in ld_path.split(":"):
                                env["LD_LIBRARY_PATH"] = (
                                    f"{whisper_dir}:{ld_path}" if ld_path else whisper_dir
                                )
                except Exception:
                    pass

            # Keep LAPSE's disk cache inside the portable folder when portable mode is active
            if "LAPSE_CACHE" not in env and is_portable_mode():
                portable_cache = get_portable_lapse_cache_dir()
                if portable_cache:
                    os.makedirs(portable_cache, exist_ok=True)
                    env["LAPSE_CACHE"] = portable_cache

        kwargs = {
            "shell": False,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "universal_newlines": False,
            "bufsize": 0,
            "env": env,
        }

        if platform.system() == "Windows" and hasattr(subprocess, "STARTUPINFO"):
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE
            kwargs.update(
                {
                    "startupinfo": startupinfo,
                    "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                }
            )
        elif platform.system() != "Windows":
            # On Unix-like systems, create a new session/process group via posix_spawn
            kwargs["start_new_session"] = True

        return subprocess.Popen(cmd, **kwargs)



def terminate_process_safely(process):
    """Safely terminate a process and its children using threading."""

    def _terminate():
        if not process or process.poll() is not None:
            return

        try:
            logger.info(f"Terminating process: {process.pid}")
            if platform.system() == "Windows":
                # On Windows, terminate the process group
                process.send_signal(signal.CTRL_BREAK_EVENT)
                time.sleep(0.5)
                if process.poll() is None:
                    process.terminate()
                    time.sleep(1)
                    if process.poll() is None:
                        process.kill()
            else:
                # On Unix-like systems, terminate the process group
                try:
                    os.killpg(os.getpgid(process.pid), signal.SIGTERM)
                    time.sleep(0.5)
                    if process.poll() is None:
                        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                except ProcessLookupError:
                    # Process already terminated
                    pass
                except OSError:
                    # Fallback to direct process termination
                    process.terminate()
                    time.sleep(1)
                    if process.poll() is None:
                        process.kill()
        except Exception as e:
            logger.error(f"Error terminating process: {e}")

    # Run termination in a separate thread to avoid blocking
    threading.Thread(target=_terminate, daemon=True).start()


def pick_unique_path(base_path: str, reserved: Optional[set[str]] = None) -> str:
    """Return a non-colliding file path by appending _2, _3, ... before the extension.

    Walks ``stem.ext``, ``stem_2.ext``, ``stem_3.ext``, ... until a path that
    neither exists on disk nor appears in ``reserved`` is found. When
    ``reserved`` is supplied, the chosen path is added to it so multiple
    files planned in a single operation never claim the same filename.
    """
    base, ext = os.path.splitext(base_path)
    reserved_norm = (
        {os.path.normcase(os.path.normpath(p)) for p in reserved}
        if reserved
        else set()
    )

    candidate = base_path
    counter = 2
    while (
        os.path.lexists(candidate)
        or os.path.normcase(os.path.normpath(candidate)) in reserved_norm
    ):
        candidate = f"{base}_{counter}{ext}"
        counter += 1

    if reserved is not None:
        reserved.add(candidate)
    return candidate


def create_backup(file_path):
    base_name, ext = os.path.splitext(os.path.basename(file_path))
    backup_dir = os.path.dirname(file_path)
    backup_file = os.path.join(backup_dir, f"backup_{base_name}{ext}")
    suffix = 2
    while os.path.exists(backup_file):
        backup_file = os.path.join(backup_dir, f"backup_{base_name}_{suffix}{ext}")
        suffix += 1
    shutil.copy2(file_path, backup_file)
    logger.info(f"Backup created at: {backup_file}")
    return backup_file


_AMBIGUOUS_WESTERN_ENCODINGS = frozenset(
    {"windows-1252", "cp1252", "iso-8859-1", "iso8859-1", "latin-1", "latin1"}
)
_LANGUAGE_LEGACY_ENCODINGS = {
    "Turkish": "cp1254",
}
_DETECTOR_ENCODING_ALIASES = {
    "windows-874": "cp874",
    "dos-874": "cp874",
    "x-mac-cyrillic": "mac_cyrillic",
    "x-mac-turkish": "mac_turkish",
    "x-mac-icelandic": "mac_iceland",
    "x-mac-roman": "mac_roman",
    "macintosh": "mac_roman",
    "csmacintosh": "mac_roman",
    "x-mac-greek": "mac_greek",
    "x-mac-ce": "mac_latin2",
    "x-mac-centraleurroman": "mac_latin2",
    "maclatin2": "mac_latin2",
    "x-sjis": "shift_jis",
    "x-euc-jp": "euc_jp",
    "uhc": "cp949",
}
_ALASS_ENCODING_ALIASES = {
    "cp949": "windows-949",
    "uhc": "windows-949",
    "ms949": "windows-949",
    "cp874": "windows-874",
    "cp857": "windows-1254",
    "mac_turkish": "windows-1254",
    "utf-8-sig": "utf-8",
    "utf_8_sig": "utf-8",
    "utf_8": "utf-8",
    "latin_1": "iso-8859-1",
    "latin-1": "iso-8859-1",
    "mac_cyrillic": "x-mac-cyrillic",
    "mac_roman": "x-mac-roman",
    "euc_jp": "euc-jp",
    "euc_kr": "euc-kr",
}
_WESTERN_LANGUAGES = frozenset(
    {
        "English",
        "French",
        "German",
        "Spanish",
        "Portuguese",
        "Italian",
        "Dutch",
        "Danish",
        "Norwegian",
        "Swedish",
        "Finnish",
        "Icelandic",
    }
)
_NON_REENCODABLE_EXTENSIONS = frozenset({".idx", ".sup"})
_XML_SUBTITLE_EXTENSIONS = frozenset({".ttml", ".dfxp", ".itt"})


def _canonical_encoding(encoding_name: str) -> str:
    """Return canonical Python codec name for comparison."""
    try:
        return codecs.lookup(encoding_name).name
    except LookupError:
        return encoding_name.strip().lower().replace("_", "-")


def _normalize_detected_encoding(raw_name: str) -> str:
    """Normalize detector-reported encoding names to valid Python codec names."""
    norm = raw_name.strip().lower()
    return _DETECTOR_ENCODING_ALIASES.get(norm, norm)


def _is_valid_encoding_for_bytes(raw_data: bytes, encoding: str) -> Optional[str]:
    """Return normalized encoding if raw_data decodes strictly with it, else None."""
    candidate = _normalize_detected_encoding(encoding)
    # TIS-620 / ISO-8859-11 leave 0x80..0x9F as C1 control codes; Windows-874 (CP874) maps them to punctuation.
    if candidate in ("tis-620", "iso-8859-11", "iso8859-11") and any(
        0x80 <= b <= 0x9F for b in raw_data
    ):
        candidate = "cp874"
    try:
        codecs.lookup(candidate)
        raw_data.decode(candidate)
        return candidate
    except (UnicodeDecodeError, LookupError):
        return None


def _has_binary_nul_bytes(raw_data: bytes) -> bool:
    """Return True if raw_data contains NUL bytes not explained by UTF-16/UTF-32."""
    if raw_data.startswith(
        (
            codecs.BOM_UTF16_LE,
            codecs.BOM_UTF16_BE,
            codecs.BOM_UTF32_LE,
            codecs.BOM_UTF32_BE,
        )
    ):
        return False
    return b"\x00" in raw_data[:4096]


def detect_encoding(file_path):
    with open(file_path, "rb") as f:
        raw_data = f.read()

    if raw_data.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if raw_data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return "utf-32"
    if raw_data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"

    # Strict UTF-8 fast-path for non-ASCII content prevents short/sparse UTF-8 files
    # in any script worldwide from being misclassified as legacy 8-bit encodings.
    if any(b >= 0x80 for b in raw_data):
        try:
            raw_data.decode("utf-8")
            return "utf-8"
        except UnicodeDecodeError:
            pass

    encoding = None
    for detectors in (cchardet, chardet, charset_normalizer):
        if detectors is None:
            continue
        try:
            res = detectors.detect(raw_data)
            result = res.get("encoding") if isinstance(res, dict) else None
            confidence = res.get("confidence") if isinstance(res, dict) else None
        except Exception:
            continue
        if result is None:
            continue

        candidate = _is_valid_encoding_for_bytes(raw_data, result)
        if candidate is None:
            continue

        # Text with NUL bytes cannot be ASCII / UTF-8 / 8-bit; let UTF-16/32 detectors win
        if b"\x00" in raw_data and not _canonical_encoding(candidate).startswith(
            ("utf-16", "utf-32")
        ):
            continue

        # cchardet can misclassify short Western European texts as Korean Johab
        if detectors is cchardet and candidate == "johab" and (confidence or 0) < 0.9:
            continue

        # Low-confidence Mac guesses can corrupt Western CP1252 text
        # (e.g. chardet 7 reads French "Ça" as "«a" with MacRoman).
        if (
            detectors is chardet
            and _canonical_encoding(candidate) in ("mac-latin2", "mac-roman")
            and (confidence or 0) < 0.2
            and charset_normalizer is not None
        ):
            try:
                best = charset_normalizer.from_bytes(raw_data).best()
                if best is not None and best.language in _WESTERN_LANGUAGES:
                    if _is_valid_encoding_for_bytes(raw_data, "cp1252"):
                        encoding = "cp1252"
                        break
            except Exception:
                pass

        encoding = candidate
        break

    if encoding is None:
        encoding = "utf-8"

    # Cross-check ambiguous Western encodings against language-aware detectors so
    # Turkish CP1254/ISO-8859-9 files are not labeled Windows-1252/Latin-1.
    if encoding in _AMBIGUOUS_WESTERN_ENCODINGS:
        if charset_normalizer is not None:
            try:
                best = charset_normalizer.from_bytes(raw_data).best()
                if best is not None:
                    mapped = _LANGUAGE_LEGACY_ENCODINGS.get(best.language)
                    if mapped and _is_valid_encoding_for_bytes(raw_data, mapped):
                        return mapped
            except Exception:
                pass
        if chardet is not None:
            try:
                ch = chardet.detect(raw_data)
                if (ch.get("language") or "").lower() == "tr" and ch.get("encoding"):
                    tr_enc = _is_valid_encoding_for_bytes(raw_data, ch["encoding"])
                    if tr_enc:
                        return tr_enc
            except Exception:
                pass

    return encoding


def levenshtein_distance(s1, s2):
    """Compute the Levenshtein distance between s1 and s2."""
    if len(s1) < len(s2):
        s1, s2 = s2, s1
    if not s2:
        return len(s1)
    previous = list(range(len(s2) + 1))
    for i, c1 in enumerate(s1, 1):
        current = [i]
        for j, c2 in enumerate(s2, 1):
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (c1 != c2))
            )
        previous = current
    return previous[-1]


def find_closest_encoding(unsupported_encoding):
    from alass_encodings import enc_list

    """Return the encoding from enc_list closest to unsupported_encoding."""
    norm = unsupported_encoding.strip().lower()
    if norm in _ALASS_ENCODING_ALIASES:
        alias = _ALASS_ENCODING_ALIASES[norm]
        if alias in enc_list:
            return alias
    hyphenated = norm.replace("_", "-")
    if hyphenated in enc_list:
        return hyphenated
    return min(
        enc_list,
        key=lambda enc: levenshtein_distance(enc.lower(), norm),
    )


def match_subtitle_encoding(
    input_subtitle_path, output_subtitle_path, log_window=None, target_encoding=None
):
    """
    Check if input and output subtitle files have different encodings.
    If they differ, re-encode the output file to match the target encoding.

    Args:
        input_subtitle_path (str): Path to the original input subtitle file
        output_subtitle_path (str): Path to the synced output subtitle file
        log_window: Optional log window to display results
        target_encoding (str): Target encoding to use. If None, uses input file's encoding

    Returns:
        bool: True if encoding was matched or files already match, False if failed
    """
    try:
        from constants import COLORS

        # Check if both files exist
        if not os.path.exists(input_subtitle_path) or not os.path.exists(
            output_subtitle_path
        ):
            msg = texts.CANNOT_MATCH_ENCODING_FILES_DO_NOT_EXIST
            logger.warning(msg)
            if log_window:
                log_window.append_message(msg, color=COLORS["ORANGE"])
            return False

        # Skip image/index/binary subtitle formats (e.g., VobSub .idx/.sub, PGS .sup)
        out_ext = os.path.splitext(output_subtitle_path)[1].lower()
        if out_ext in _NON_REENCODABLE_EXTENSIONS:
            logger.info(f"Skipping encoding modification for non-text format: {out_ext}")
            return True
        with open(output_subtitle_path, "rb") as f:
            out_raw_head = f.read(4096)
        if _has_binary_nul_bytes(out_raw_head):
            logger.info("Skipping encoding modification for binary subtitle output")
            return True

        # Detect encodings
        input_encoding = detect_encoding(input_subtitle_path)
        output_encoding = detect_encoding(output_subtitle_path)

        # Determine the target encoding
        if target_encoding:
            final_encoding = target_encoding
        else:
            final_encoding = input_encoding

        logger.info(f"Checking subtitle encodings...")
        logger.info(f"Input subtitle encoding: {input_encoding}")
        logger.info(f"Output subtitle encoding: {output_encoding}")
        logger.info(f"Target encoding: {final_encoding}")

        # if log_window:
        #     log_window.append_message(f"Checking subtitle encodings...", color=COLORS["GREY"])

        # If encodings are canonically the same, no action needed
        if _canonical_encoding(final_encoding) == _canonical_encoding(output_encoding):
            msg = "Subtitle encodings matched"
            logger.info(msg)
            # if log_window:
            #     log_window.append_message(msg, color=COLORS["GREY"])
            return True

        # Read output file content with detected encoding
        try:
            with open(output_subtitle_path, "r", encoding=output_encoding) as f:
                content = f.read()
        except UnicodeDecodeError:
            warning_msg = texts.FAILED_TO_READ_OUTPUT_WITH_ENCODING.format(
                encoding=output_encoding
            )
            logger.warning(warning_msg)
            if log_window:
                log_window.append_message(warning_msg, color=COLORS["ORANGE"])
            try:
                with open(output_subtitle_path, "r", encoding="utf-8") as f:
                    content = f.read()
            except UnicodeDecodeError:
                with open(
                    output_subtitle_path, "r", encoding="utf-8", errors="replace"
                ) as f:
                    content = f.read()

        # Avoid duplicating a UTF-8 BOM if input was read without stripping it
        if _canonical_encoding(final_encoding) == "utf-8-sig" and content.startswith(
            "\ufeff"
        ):
            content = content[1:]

        # Keep XML encoding declarations consistent when re-encoding XML subtitle formats
        if out_ext in _XML_SUBTITLE_EXTENSIONS and content.lstrip().startswith("<?xml"):
            xml_enc = (
                "UTF-8"
                if _canonical_encoding(final_encoding) in ("utf-8", "utf-8-sig")
                else _canonical_encoding(final_encoding).upper()
            )
            content = re.sub(
                r'^(\s*<\?xml\b[^>]*?\bencoding\s*=\s*["\'])([^"\']+)(["\'])',
                rf"\g<1>{xml_enc}\g<3>",
                content,
                count=1,
                flags=re.IGNORECASE,
            )

        # Write content back with target encoding (strictly validate before overwriting
        # so unrepresentable characters are never silently replaced with '?')
        try:
            content.encode(final_encoding)
            with open(output_subtitle_path, "w", encoding=final_encoding) as f:
                f.write(content)
            success_msg = texts.CHANGED_OUTPUT_SUBTITLE_ENCODING.format(
                output_encoding=output_encoding, final_encoding=final_encoding
            )
            logger.info(success_msg)
            if log_window:
                log_window.append_message(success_msg, color=COLORS["GREY"])
            return True
        except (UnicodeEncodeError, LookupError) as e:
            error_msg = texts.FAILED_TO_REENCODE_KEEPING_ORIGINAL.format(
                final_encoding=final_encoding, error=e
            )
            logger.warning(error_msg)
            if log_window:
                log_window.append_message(error_msg, color=COLORS["ORANGE"])
            return False

    except Exception as e:
        error_msg = texts.ERROR_MATCHING_SUBTITLE_ENCODING.format(error=e)
        logger.error(error_msg)
        if log_window:
            log_window.append_message(error_msg, color=COLORS["RED"])
        return False


def get_available_encodings():
    """Get a sorted list of available encodings with user-friendly names."""
    # Dictionary mapping Python codec names to their display names
    codec_display_names = {
        # Most common encodings listed first for easy access
        "utf_8_sig": str(texts.UTF8_WITH_BOM_RECOMMENDED),
        "utf_8": "UTF-8",
        "latin_1": "ISO-8859-1 (Latin-1)",
        "ascii": "ASCII",
        "cp1252": "Windows-1252",
        "utf_16": "UTF-16",
        "utf_16_le": "UTF-16 LE",
        "utf_16_be": "UTF-16 BE",
        "utf_32": "UTF-32",
        "utf_32_le": "UTF-32 LE",
        "utf_32_be": "UTF-32 BE",
        # East Asian encodings
        "big5": "Big5 (Chinese)",
        "big5hkscs": "Big5-HKSCS (Chinese)",
        "gb2312": "GB2312 (Chinese)",
        "gbk": "GBK (Chinese)",
        "gb18030": "GB18030 (Chinese)",
        "hz": "HZ (Chinese)",
        "cp932": "CP932 (Japanese)",
        "euc_jp": "EUC-JP (Japanese)",
        "shift_jis": "Shift-JIS (Japanese)",
        "shift_jis_2004": "Shift-JIS-2004 (Japanese)",
        "shift_jisx0213": "Shift-JISX0213 (Japanese)",
        "euc_jis_2004": "EUC-JIS-2004 (Japanese)",
        "euc_jisx0213": "EUC-JISX0213 (Japanese)",
        "iso2022_jp": "ISO-2022-JP (Japanese)",
        "iso2022_jp_1": "ISO-2022-JP-1 (Japanese)",
        "iso2022_jp_2": "ISO-2022-JP-2 (Japanese)",
        "iso2022_jp_2004": "ISO-2022-JP-2004 (Japanese)",
        "iso2022_jp_3": "ISO-2022-JP-3 (Japanese)",
        "iso2022_jp_ext": "ISO-2022-JP-EXT (Japanese)",
        "cp949": "CP949 (Korean)",
        "euc_kr": "EUC-KR (Korean)",
        "johab": "Johab (Korean)",
        "iso2022_kr": "ISO-2022-KR (Korean)",
        "cp950": "CP950 (Chinese)",
        # Cyrillic encodings
        "cp866": "CP866 (Cyrillic)",
        "cp1251": "Windows-1251 (Cyrillic)",
        "iso8859_5": "ISO-8859-5 (Cyrillic)",
        "koi8_r": "KOI8-R (Russian)",
        "koi8_u": "KOI8-U (Ukrainian)",
        "koi8_t": "KOI8-T",
        "kz1048": "KZ-1048",
        "cp1125": "CP1125 (Ukrainian)",
        "mac_cyrillic": "Mac Cyrillic",
        "ptcp154": "PTCP154 (Cyrillic Asian)",
        # European encodings
        "cp437": "CP437 (DOS)",
        "cp850": "CP850 (DOS)",
        "cp852": "CP852 (DOS)",
        "cp857": "CP857 (DOS Turkish)",
        "cp858": "CP858 (DOS with Euro)",
        "cp1250": "Windows-1250 (Central Europe)",
        "cp1253": "Windows-1253 (Greek)",
        "cp1254": "Windows-1254 (Turkish)",
        "cp1257": "Windows-1257 (Baltic)",
        "iso8859_2": "ISO-8859-2 (Central Europe)",
        "iso8859_3": "ISO-8859-3 (South Europe)",
        "iso8859_4": "ISO-8859-4 (North Europe)",
        "iso8859_9": "ISO-8859-9 (Turkish)",
        "iso8859_10": "ISO-8859-10 (Nordic)",
        "iso8859_13": "ISO-8859-13 (Baltic)",
        "iso8859_14": "ISO-8859-14 (Celtic)",
        "iso8859_15": "ISO-8859-15 (Western Europe)",
        "iso8859_16": "ISO-8859-16 (South-Eastern Europe)",
        "mac_latin2": "Mac Latin-2",
        "mac_roman": "Mac Roman",
        "mac_turkish": "Mac Turkish",
        "mac_iceland": "Mac Icelandic",
        # Middle Eastern encodings
        "cp856": "CP856 (Hebrew)",
        "cp862": "CP862 (DOS Hebrew)",
        "cp864": "CP864 (DOS Arabic)",
        "cp1255": "Windows-1255 (Hebrew)",
        "cp1256": "Windows-1256 (Arabic)",
        "iso8859_6": "ISO-8859-6 (Arabic)",
        "iso8859_7": "ISO-8859-7 (Greek)",
        "iso8859_8": "ISO-8859-8 (Hebrew)",
        "mac_greek": "Mac Greek",
        # Other encodings
        "cp037": "CP037 (IBM EBCDIC)",
        "cp273": "CP273 (IBM EBCDIC)",
        "cp424": "CP424 (IBM EBCDIC)",
        "cp500": "CP500 (IBM EBCDIC)",
        "cp720": "CP720 (Arabic)",
        "cp737": "CP737 (Greek)",
        "cp775": "CP775 (Baltic)",
        "cp855": "CP855 (DOS Cyrillic)",
        "cp860": "CP860 (Portuguese)",
        "cp861": "CP861 (Icelandic)",
        "cp863": "CP863 (Canadian)",
        "cp865": "CP865 (Nordic)",
        "cp869": "CP869 (Greek)",
        "cp874": "CP874 (Thai)",
        "cp875": "CP875 (EBCDIC Greek)",
        "cp1006": "CP1006 (Urdu)",
        "cp1026": "CP1026 (IBM EBCDIC)",
        "cp1140": "CP1140 (IBM EBCDIC)",
        "cp1258": "Windows-1258 (Vietnamese)",
        "iso8859_11": "ISO-8859-11 (Thai)",
        "utf_7": "UTF-7",
    }

    # Define the order of most common encodings
    common_encodings = [
        "utf_8_sig",
        "utf_8",
        "ascii",
        "utf_16",
        "utf_16_le",
        "utf_16_be",
        "utf_32",
        "utf_32_le",
        "utf_32_be",
        "cp1252",
        "latin_1",
    ]

    # Build result list with common encodings first, then others alphabetically
    result = []

    # Add common encodings in the specified order
    for enc in common_encodings:
        if enc in codec_display_names:
            result.append((enc, codec_display_names[enc]))

    # Add all other encodings alphabetically by display name
    for enc, name in sorted(codec_display_names.items(), key=lambda x: x[1]):
        if enc not in common_encodings:
            result.append((enc, name))

    return result


PORTABLE_DIR_NAME = "AutoSubSync_data"

_PORTABLE_CONFIG_EXACT_FILES = (
    "config.json",
    "config.json.bak",
    "processed_items.db",
    "processed_items.db-wal",
    "processed_items.db-shm",
    "processed_items.db-journal",
    "library_folders.db",
    "library_folders.db-wal",
    "library_folders.db-shm",
    "library_folders.db-journal",
)


def _get_portable_platform_tag():
    """Return normalized '<os>-<arch>' tag for portable binary subdirectories."""
    system = platform.system().lower()
    machine = platform.machine().lower()
    if machine in ("x86_64", "x64", "amd64"):
        arch = "amd64"
    elif machine in ("aarch64", "armv8l", "arm64"):
        arch = "arm64"
    else:
        arch = machine or "unknown"
    return f"{system}-{arch}"


def _is_directory_writable(directory):
    """Return True if a directory exists and files can be created and deleted inside it."""
    if not directory or not os.path.isdir(directory):
        return False
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".autosubsync_write_test_")
        os.close(fd)
        return True
    except OSError:
        return False
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _is_system_install_directory(directory):
    """Heuristic for system-managed read-only install directories."""
    if not directory:
        return False
    norm = os.path.normcase(os.path.abspath(directory))
    system = platform.system()
    if system == "Linux":
        return (
            norm == "/opt/autosubsync"
            or norm.startswith("/opt/autosubsync/")
            or norm.startswith("/usr/")
        )
    if system == "Darwin":
        norm_lower = norm.lower()
        return (
            norm_lower == "/applications"
            or norm_lower.startswith("/applications/")
            or norm_lower.startswith("/system/")
        )
    if system == "Windows":
        import ntpath

        norm_win = ntpath.normcase(ntpath.normpath(directory))
        for env_var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            pf = os.environ.get(env_var)
            if pf:
                pf_norm = ntpath.normcase(ntpath.normpath(pf))
                if norm_win == pf_norm or norm_win.startswith(pf_norm + ntpath.sep):
                    return True
    return False


def get_portable_mode_status():
    """Inspect whether portable mode is supported, usable, and active for this launch."""
    appimage = os.environ.get("APPIMAGE")
    if appimage:
        base_dir = os.path.dirname(os.path.abspath(appimage))
    elif getattr(sys, "frozen", False):
        exe_abs = os.path.abspath(sys.executable)
        exe_real = os.path.realpath(exe_abs)
        exe_resolved = exe_real if os.path.islink(exe_abs) else exe_abs
        if platform.system() == "Darwin":
            if "/AppTranslocation/" in exe_abs or "/AppTranslocation/" in exe_real:
                return {
                    "supported": False,
                    "usable": False,
                    "active": False,
                    "reason": "translocated",
                    "base_dir": None,
                    "portable_dir": None,
                }
            exe_dir = os.path.dirname(exe_resolved)
            contents_dir = os.path.dirname(exe_dir)
            bundle_dir = os.path.dirname(contents_dir)
            if (
                os.path.basename(exe_dir) == "MacOS"
                and os.path.basename(contents_dir) == "Contents"
                and bundle_dir.lower().endswith(".app")
            ):
                base_dir = os.path.dirname(bundle_dir)
            else:
                base_dir = exe_dir
        else:
            if platform.system() == "Linux" and _is_system_install_directory(os.path.dirname(exe_real)):
                return {
                    "supported": False,
                    "usable": False,
                    "active": False,
                    "reason": "system_install",
                    "base_dir": os.path.dirname(exe_real),
                    "portable_dir": None,
                }
            base_dir = os.path.dirname(exe_resolved)
    else:
        return {
            "supported": False,
            "usable": False,
            "active": False,
            "reason": "not_frozen",
            "base_dir": None,
            "portable_dir": None,
        }

    if _is_system_install_directory(base_dir):
        return {
            "supported": False,
            "usable": False,
            "active": False,
            "reason": "system_install",
            "base_dir": base_dir,
            "portable_dir": None,
        }

    portable_dir = os.path.join(base_dir, PORTABLE_DIR_NAME)
    active = os.path.isdir(portable_dir)
    base_writable = _is_directory_writable(base_dir)
    portable_writable = _is_directory_writable(portable_dir) if active else base_writable
    writable = base_writable and portable_writable

    reason = "ok" if writable else "not_writable"

    return {
        "supported": True,
        "usable": writable,
        "active": active,
        "reason": reason,
        "base_dir": base_dir,
        "portable_dir": portable_dir,
    }


def is_portable_mode():
    """Return True when running in portable mode (AutoSubSync_data next to executable)."""
    return bool(get_portable_mode_status()["active"])


def get_portable_data_dir():
    """Return the active portable data directory, or None when not in portable mode."""
    status = get_portable_mode_status()
    return status["portable_dir"] if status["active"] else None


def get_system_config_dir():
    """Return the standard OS user config directory for AutoSubSync."""
    from constants import PROGRAM_NAME
    from platformdirs import user_config_dir

    return user_config_dir(PROGRAM_NAME, appauthor=False, roaming=True)


def get_system_data_dir():
    """Return the standard OS user data directory for AutoSubSync."""
    from constants import PROGRAM_NAME
    from platformdirs import user_data_dir

    return user_data_dir(PROGRAM_NAME, appauthor=False)


def get_system_logs_directory():
    """Return the standard OS temp-based logs directory for AutoSubSync."""
    from constants import PROGRAM_NAME

    return os.path.join(tempfile.gettempdir(), PROGRAM_NAME)


def get_portable_lapse_cache_dir(portable_dir=None):
    """Return the portable LAPSE cache directory."""
    pdir = portable_dir or get_portable_data_dir()
    return os.path.join(pdir, "cache", "lapse") if pdir else None


def get_portable_lapse_bin_dir(portable_dir=None):
    """Return the OS/arch-scoped portable LAPSE binary directory."""
    pdir = portable_dir or get_portable_data_dir()
    return (
        os.path.join(pdir, "bin", "lapse", _get_portable_platform_tag())
        if pdir
        else None
    )


def get_portable_whisper_bin_dir(portable_dir=None):
    """Return the OS/arch-scoped portable whisper-cli binary directory."""
    pdir = portable_dir or get_portable_data_dir()
    return (
        os.path.join(pdir, "bin", "whisper", _get_portable_platform_tag())
        if pdir
        else None
    )


def get_portable_whisper_model_dir(portable_dir=None):
    """Return the shared portable directory for Whisper model weights."""
    pdir = portable_dir or get_portable_data_dir()
    return os.path.join(pdir, "bin", "whisper") if pdir else None


def get_user_config_path():
    global _config_path_cache, _config_path_logged
    if _config_path_cache is not None:
        return _config_path_cache

    config_dir = get_portable_data_dir() if is_portable_mode() else get_system_config_dir()
    os.makedirs(config_dir, exist_ok=True)
    _config_path_cache = os.path.join(config_dir, "config.json")
    if not _config_path_logged:
        logger.info(f"User config path: {_config_path_cache}")
        _config_path_logged = True
    return _config_path_cache


def get_logs_directory():
    portable_dir = get_portable_data_dir()
    if portable_dir:
        logs_dir = os.path.join(portable_dir, "logs")
    else:
        logs_dir = get_system_logs_directory()
    # Create the directory if it doesn't exist (thread/process-safe)
    os.makedirs(logs_dir, exist_ok=True)

    return logs_dir


def _atomic_write_config(config_path, config_dict):
    """
    Internal helper to atomically write config dict to disk via a temporary file and fsync.
    """
    config_dir = os.path.dirname(config_path)
    os.makedirs(config_dir, exist_ok=True)

    try:
        data = json.dumps(config_dict, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.error(f"Failed to serialize config to JSON: {e}")
        return False

    tmp_path = os.path.join(
        config_dir, f"config.json.tmp.{os.getpid()}.{threading.get_ident()}"
    )

    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())

        # On Windows, antivirus/indexers can briefly lock config.json during replace.
        last_err = None
        for attempt in range(5):
            try:
                os.replace(tmp_path, config_path)
                return True
            except PermissionError as e:
                last_err = e
                if attempt < 4:
                    time.sleep(0.05)
        raise last_err
    except Exception as e:
        logger.warning(f"Failed to write config file: {e}")
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
        return False


def load_config():
    """
    Load configuration with caching to avoid multiple file reads.
    Thread-safe implementation with atomic write integrity.
    """
    global _config_cache

    with _config_cache_lock:
        # Return cached config if available
        if _config_cache is not None:
            return (
                _config_cache.copy()
            )  # Return a copy to prevent external modifications

        config_path = get_user_config_path()

        if not os.path.exists(config_path):
            logger.info("Config file does not exist, using defaults")
            _config_cache = {}
            return {}

        try:
            with open(config_path, "r", encoding="utf-8") as f:
                content = f.read()

            if not content.strip():
                raise ValueError("Config file is empty (0 bytes)")

            config = json.loads(content)
            if not isinstance(config, dict):
                raise ValueError("Config root is not a dictionary")

            logger.info("Config file loaded successfully")
            _config_cache = config.copy()
            return config
        except Exception as e:
            logger.warning(f"Failed to load config ({e})")
            # Preserve corrupt config to prevent total loss before starting fresh
            try:
                corrupt_path = f"{config_path}.corrupt.{int(time.time())}"
                if os.path.exists(config_path):
                    shutil.copy2(config_path, corrupt_path)
                    logger.info(f"Preserved corrupted config at {corrupt_path}")
            except Exception:
                pass

            _config_cache = {}
            return {}


def save_config(config):
    """
    Save configuration atomically and update cache.
    Thread-safe implementation.
    """
    global _config_cache

    if not isinstance(config, dict):
        logger.warning("save_config called with non-dict config")
        return

    with _config_cache_lock:
        config_path = get_user_config_path()
        if _atomic_write_config(config_path, config):
            logger.info("Config file updated")
            _config_cache = config.copy()


def clear_config_cache():
    """
    Clear the config cache to force reload on next access.
    Useful when config needs to be reloaded from disk.
    """
    global _config_cache, _locale_cache, _config_path_cache, _config_path_logged

    with _config_cache_lock:
        _config_cache = None
        _locale_cache = None
        _config_path_cache = None
        _config_path_logged = False
    logger.debug("Config cache cleared")


def _iter_portable_config_files(config_dir):
    """Yield (src_path, filename) for AutoSubSync config and DB files in config_dir."""
    if not config_dir or not os.path.isdir(config_dir):
        return
    try:
        entries = sorted(os.listdir(config_dir))
    except OSError:
        return
    for name in entries:
        if name in _PORTABLE_CONFIG_EXACT_FILES or name.startswith("config.json.corrupt."):
            src = os.path.join(config_dir, name)
            if os.path.isfile(src):
                yield src, name


def _iter_portable_log_files(logs_dir):
    """Yield (src_path, filename) for persistent sync log files in logs_dir."""
    if not logs_dir or not os.path.isdir(logs_dir):
        return
    try:
        entries = sorted(os.listdir(logs_dir))
    except OSError:
        return
    for name in entries:
        if name.startswith("autosubsync_pgs_"):
            continue
        src = os.path.join(logs_dir, name)
        if os.path.isfile(src):
            yield src, name


def _iter_files_recursive(root_dir):
    """Yield (src_path, rel_path) for regular files (following valid symlinks) under root_dir."""
    if not root_dir or not os.path.isdir(root_dir):
        return
    for dirpath, _dirnames, filenames in os.walk(root_dir, followlinks=True):
        for fname in sorted(filenames):
            if (
                fname.endswith(".part")
                or ".migrating." in fname
                or ".pre_migrate_bak." in fname
            ):
                continue
            src = os.path.join(dirpath, fname)
            if os.path.isfile(src):
                rel = os.path.relpath(src, root_dir)
                yield src, rel


def _handle_rmtree_readonly(func, path, _exc):
    import stat

    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass
    func(path)


def _rmtree_force(path):
    """Remove a directory tree even when Windows read-only attributes are present."""
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_handle_rmtree_readonly)
    else:
        shutil.rmtree(path, onerror=_handle_rmtree_readonly)


def _remove_empty_dirs_bottom_up(root_dir):
    """Remove empty nested subdirectories and root_dir itself if completely empty."""
    if not root_dir or not os.path.isdir(root_dir):
        return
    for dirpath, _dirnames, _filenames in os.walk(root_dir, topdown=False):
        try:
            if not os.listdir(dirpath):
                os.rmdir(dirpath)
        except OSError:
            pass


def _ensure_portable_executable_mode(path):
    """Ensure copied UNIX executables and shared libraries keep execute bits."""
    if os.name == "nt":
        return
    base = os.path.basename(path)
    if (
        base in ("lapse", "whisper-cli")
        or base.endswith((".so", ".dylib"))
        or ".so." in base
    ):
        import stat

        try:
            mode = os.stat(path).st_mode
            if not (mode & stat.S_IXUSR):
                os.chmod(
                    path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
                )
        except OSError:
            pass


def _collect_portable_tool_pairs(enable, portable_dir, system_data_dir):
    """Return list of (src_path, dst_path) pairs for downloaded LAPSE / Whisper tools."""
    pairs = []
    if enable:
        src_lapse = os.path.join(system_data_dir, "lapse")
        dst_lapse = get_portable_lapse_bin_dir(portable_dir)
        for src, rel in _iter_files_recursive(src_lapse):
            pairs.append((src, os.path.join(dst_lapse, rel)))

        src_whisper = os.path.join(system_data_dir, "whisper")
        dst_whisper_bin = get_portable_whisper_bin_dir(portable_dir)
        dst_whisper_model = get_portable_whisper_model_dir(portable_dir)
        for src, rel in _iter_files_recursive(src_whisper):
            if rel == os.path.basename(rel) and rel.lower().endswith(".bin"):
                pairs.append((src, os.path.join(dst_whisper_model, rel)))
            else:
                pairs.append((src, os.path.join(dst_whisper_bin, rel)))
    else:
        src_lapse = get_portable_lapse_bin_dir(portable_dir)
        dst_lapse = os.path.join(system_data_dir, "lapse")
        for src, rel in _iter_files_recursive(src_lapse):
            pairs.append((src, os.path.join(dst_lapse, rel)))

        src_whisper_model = get_portable_whisper_model_dir(portable_dir)
        src_whisper_bin = get_portable_whisper_bin_dir(portable_dir)
        dst_whisper = os.path.join(system_data_dir, "whisper")
        if src_whisper_model and os.path.isdir(src_whisper_model):
            for fname in sorted(os.listdir(src_whisper_model)):
                src = os.path.join(src_whisper_model, fname)
                if os.path.isfile(src) and fname.lower().endswith(".bin"):
                    pairs.append((src, os.path.join(dst_whisper, fname)))
        for src, rel in _iter_files_recursive(src_whisper_bin):
            pairs.append((src, os.path.join(dst_whisper, rel)))
    return pairs


def _collect_portable_lapse_cache_pairs(enable, portable_dir):
    """Return list of (src_path, dst_path) pairs for LAPSE .spans/.words cache files."""
    pairs = []
    if not portable_dir:
        return pairs

    portable_cache = get_portable_lapse_cache_dir(portable_dir)
    sys_cache_dirs = _get_system_lapse_cache_directories()
    if not sys_cache_dirs:
        return pairs

    if enable:
        seen_names = set()
        for src_dir in sys_cache_dirs:
            if not src_dir or not os.path.isdir(src_dir):
                continue
            try:
                with os.scandir(src_dir) as entries:
                    for entry in sorted(entries, key=lambda e: e.name):
                        fname = entry.name
                        if (
                            fname not in seen_names
                            and entry.is_file()
                            and _is_lapse_cache_file(fname)
                            and not fname.endswith(".tmp")
                        ):
                            seen_names.add(fname)
                            pairs.append(
                                (entry.path, os.path.join(portable_cache, fname))
                            )
            except OSError:
                pass
    else:
        primary_sys_cache = sys_cache_dirs[0]
        if portable_cache and os.path.isdir(portable_cache):
            try:
                with os.scandir(portable_cache) as entries:
                    for entry in sorted(entries, key=lambda e: e.name):
                        fname = entry.name
                        if (
                            entry.is_file()
                            and _is_lapse_cache_file(fname)
                            and not fname.endswith(".tmp")
                        ):
                            pairs.append(
                                (entry.path, os.path.join(primary_sys_cache, fname))
                            )
            except OSError:
                pass
    return pairs


def get_portable_migration_info(enable):
    """Inspect files involved in toggling portable mode without modifying disk state."""
    status = get_portable_mode_status()
    portable_dir = status.get("portable_dir")
    sys_config_dir = get_system_config_dir()
    sys_data_dir = get_system_data_dir()
    sys_logs_dir = get_system_logs_directory()

    if enable:
        dst_config_dir = portable_dir
    else:
        dst_config_dir = sys_config_dir

    key_files = ("config.json", "processed_items.db", "library_folders.db")
    target_exists = bool(
        dst_config_dir
        and os.path.isdir(dst_config_dir)
        and any(os.path.isfile(os.path.join(dst_config_dir, k)) for k in key_files)
    )

    tool_pairs = (
        _collect_portable_tool_pairs(bool(enable), portable_dir, sys_data_dir)
        if portable_dir
        else []
    )
    tools_size_bytes = 0
    for src, _dst in tool_pairs:
        try:
            tools_size_bytes += os.path.getsize(src)
        except OSError:
            pass

    config_pairs = list(
        _iter_portable_config_files(sys_config_dir if enable else portable_dir)
    )
    src_logs = sys_logs_dir if enable else (os.path.join(portable_dir, "logs") if portable_dir else None)
    log_pairs = list(_iter_portable_log_files(src_logs))
    cache_pairs = _collect_portable_lapse_cache_pairs(bool(enable), portable_dir)

    return {
        "status": status,
        "portable_dir": portable_dir,
        "target_exists": target_exists,
        "has_downloaded_tools": len(tool_pairs) > 0,
        "tools_size_bytes": tools_size_bytes,
        "config_file_count": len(config_pairs),
        "log_file_count": len(log_pairs),
        "lapse_cache_count": len(cache_pairs),
    }


def _close_database_managers():
    """Close open SQLite connections before migrating database files."""
    try:
        from processed_items_manager import close_processed_items_manager

        close_processed_items_manager()
    except Exception as e:
        logger.warning(f"Failed to close processed items manager: {e}")

    try:
        from gui_load_library import close_library_folders_manager

        close_library_folders_manager()
    except Exception as e:
        logger.warning(f"Failed to close library folders manager: {e}")


def migrate_portable_mode(
    enable,
    *,
    overwrite_target=True,
    move_tools=True,
    progress_cb=None,
):
    """Migrate user data between system directories and the portable directory.

    Closes open SQLite connections, copies files safely with size verification,
    cleans up migrated source files only after verification, and resets config caches.
    """
    status = get_portable_mode_status()
    if not status["usable"]:
        raise RuntimeError(f"Portable mode is not usable ({status['reason']})")

    portable_dir = status["portable_dir"]
    enable = bool(enable)
    if not enable and not os.path.isdir(portable_dir):
        return

    sys_config_dir = get_system_config_dir()
    sys_data_dir = get_system_data_dir()
    sys_logs_dir = get_system_logs_directory()
    portable_logs_dir = os.path.join(portable_dir, "logs")

    _close_database_managers()

    if enable:
        src_config_dir = sys_config_dir
        dst_config_dir = portable_dir
        src_logs_dir = sys_logs_dir
        dst_logs_dir = portable_logs_dir
    else:
        src_config_dir = portable_dir
        dst_config_dir = sys_config_dir
        src_logs_dir = portable_logs_dir
        dst_logs_dir = sys_logs_dir

    copy_plan = []  # list of (src, dst, remove_src_after)

    config_files = dict((fname, src) for src, fname in _iter_portable_config_files(src_config_dir))
    sqlite_dbs = ("processed_items.db", "library_folders.db")
    sqlite_suffixes = ("-wal", "-shm", "-journal")
    db_copied = {}
    stale_dst_cleanup = []

    for db_name in sqlite_dbs:
        dst_db = os.path.join(dst_config_dir, db_name)
        src_db = config_files.get(db_name)
        if src_db is not None and (overwrite_target or not os.path.exists(dst_db)):
            db_copied[db_name] = True
            copy_plan.append((src_db, dst_db, enable))
            for suf in sqlite_suffixes:
                comp_name = db_name + suf
                src_comp = config_files.get(comp_name)
                dst_comp = os.path.join(dst_config_dir, comp_name)
                if src_comp is not None:
                    copy_plan.append((src_comp, dst_comp, enable))
                elif os.path.lexists(dst_comp):
                    stale_dst_cleanup.append(dst_comp)
        else:
            db_copied[db_name] = False

    sqlite_all = set(sqlite_dbs) | {
        db_name + suf for db_name in sqlite_dbs for suf in sqlite_suffixes
    }
    for src, fname in _iter_portable_config_files(src_config_dir):
        if fname in sqlite_all:
            continue
        dst = os.path.join(dst_config_dir, fname)
        if overwrite_target or not os.path.exists(dst):
            copy_plan.append((src, dst, enable))

    for src, fname in _iter_portable_log_files(src_logs_dir):
        dst = os.path.join(dst_logs_dir, fname)
        if overwrite_target or not os.path.exists(dst):
            copy_plan.append((src, dst, enable))

    for src, dst in _collect_portable_lapse_cache_pairs(enable, portable_dir):
        if overwrite_target or not os.path.exists(dst):
            copy_plan.append((src, dst, enable))

    if move_tools:
        for src, dst in _collect_portable_tool_pairs(enable, portable_dir, sys_data_dir):
            if overwrite_target or not os.path.exists(dst):
                copy_plan.append((src, dst, enable))

    total_bytes = 0
    for src, _dst, _rm in copy_plan:
        try:
            total_bytes += max(1, os.path.getsize(src))
        except OSError:
            total_bytes += 1

    portable_existed_before = os.path.isdir(portable_dir)
    created_dsts = []
    backed_up_dsts = []
    copied_bytes = 0
    last_pct = -1

    if progress_cb is not None:
        progress_cb(0 if copy_plan else 100)

    try:
        if enable:
            os.makedirs(portable_dir, exist_ok=True)
            os.makedirs(portable_logs_dir, exist_ok=True)

        for src, dst, _rm in copy_plan:
            dst_parent = os.path.dirname(dst)
            os.makedirs(dst_parent, exist_ok=True)
            tmp_dst = f"{dst}.migrating.{os.getpid()}"
            bak_dst = f"{dst}.pre_migrate_bak.{os.getpid()}"
            try:
                shutil.copy2(src, tmp_dst)
                src_size = os.path.getsize(src)
                tmp_size = os.path.getsize(tmp_dst)
                if tmp_size != src_size:
                    raise IOError(
                        f"Verification failed copying {os.path.basename(src)}: "
                        f"expected {src_size} bytes, got {tmp_size}"
                    )
                if os.path.lexists(dst):
                    os.replace(dst, bak_dst)
                    backed_up_dsts.append((dst, bak_dst))
                else:
                    created_dsts.append(dst)
                os.replace(tmp_dst, dst)
                _ensure_portable_executable_mode(dst)
            finally:
                if os.path.lexists(tmp_dst):
                    try:
                        os.remove(tmp_dst)
                    except OSError:
                        pass

            copied_bytes += max(1, src_size)
            if progress_cb is not None and total_bytes > 0:
                pct = min(100, int(copied_bytes * 100 / total_bytes))
                if pct != last_pct:
                    last_pct = pct
                    progress_cb(pct)

        for stale_dst in stale_dst_cleanup:
            if os.path.lexists(stale_dst):
                bak_dst = f"{stale_dst}.pre_migrate_bak.{os.getpid()}"
                os.replace(stale_dst, bak_dst)
                backed_up_dsts.append((stale_dst, bak_dst))

        for _dst, bak_dst in backed_up_dsts:
            if os.path.lexists(bak_dst):
                try:
                    os.remove(bak_dst)
                except OSError:
                    pass
    except Exception:
        for dst, bak_dst in reversed(backed_up_dsts):
            try:
                if os.path.lexists(bak_dst):
                    os.replace(bak_dst, dst)
            except OSError:
                pass
        for dst in reversed(created_dsts):
            try:
                if os.path.lexists(dst):
                    os.remove(dst)
            except OSError:
                pass
        if enable and not portable_existed_before and os.path.isdir(portable_dir):
            shutil.rmtree(portable_dir, ignore_errors=True)
        raise

    # All copies succeeded and verified; now remove migrated sources.
    if enable:
        for src, _dst, rm_src in copy_plan:
            if rm_src and os.path.exists(src):
                try:
                    os.remove(src)
                except OSError as e:
                    logger.warning(f"Failed to remove migrated source file {src}: {e}")
        if move_tools:
            for tool_dir in (
                os.path.join(sys_data_dir, "lapse"),
                os.path.join(sys_data_dir, "whisper"),
            ):
                _remove_empty_dirs_bottom_up(tool_dir)
        for cache_dir in _get_system_lapse_cache_directories():
            _remove_empty_dirs_bottom_up(cache_dir)
    else:
        _rmtree_force(portable_dir)
        if os.path.exists(portable_dir):
            raise RuntimeError(
                f"Could not remove portable folder: {portable_dir}"
            )

    clear_config_cache()
    if progress_cb is not None:
        progress_cb(100)


def restart_application():
    """Restart the application, handling AppImage, frozen executables, and pip installs."""
    from PyQt6.QtWidgets import QApplication

    appimage = os.environ.get("APPIMAGE")

    try:
        if appimage:
            # Running as AppImage
            logger.info(f"Restarting AppImage: {appimage}")
            logger.info(f"AppImage exists: {os.path.exists(appimage)}")
            logger.info(f"AppImage is executable: {os.access(appimage, os.X_OK)}")
            
            # Verify the AppImage file exists and is executable
            if not os.path.exists(appimage):
                logger.error(f"AppImage file not found: {appimage}")
                return
            
            if not os.access(appimage, os.X_OK):
                logger.warning(f"AppImage not executable, attempting to set execute permission")
                try:
                    import stat
                    os.chmod(appimage, os.stat(appimage).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                except Exception as e:
                    logger.error(f"Failed to set execute permission: {e}")
            
            # Clear mount-related env vars for clean restart
            env = os.environ.copy()
            for var in ("APPDIR", "ARGV0", "OWD", "APPIMAGE_SILENT_INSTALL"):
                env.pop(var, None)
            
            # Also restore LD_LIBRARY_PATH if modified by AppImage
            if "LD_LIBRARY_PATH_ORIG" in env:
                env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
            elif "LD_LIBRARY_PATH" in env:
                del env["LD_LIBRARY_PATH"]
            
            cmd = [appimage] + sys.argv[1:]
            logger.info(f"Restart command: {cmd}")
            subprocess.Popen(
                cmd,
                start_new_session=True,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif getattr(sys, "frozen", False):
            # Frozen executable (PyInstaller on Windows/macOS/Linux)
            # sys.executable is the frozen executable itself
            env = os.environ.copy()
            if "LD_LIBRARY_PATH_ORIG" in env:
                env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
            args = [a for a in sys.argv[1:] if not a.startswith("-psn_")]
            popen_kwargs = {
                "env": env,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            if platform.system() == "Windows":
                popen_kwargs["creationflags"] = getattr(
                    subprocess, "DETACHED_PROCESS", 0
                ) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            else:
                popen_kwargs["start_new_session"] = True
            subprocess.Popen([sys.executable] + args, **popen_kwargs)
        else:
            # Python script or pip-installed entry point
            # sys.argv[0] contains the script/entry point path
            argv0 = sys.argv[0]

            if argv0.endswith(".py"):
                # Running as a Python script directly
                cmd = [sys.executable] + sys.argv
            else:
                # Pip-installed entry point
                # On Windows, pip creates .exe wrapper files in Scripts folder
                # sys.argv[0] may not have .exe extension, so we need to find the actual executable
                if platform.system() == "Windows":
                    # Try to find the .exe file
                    if os.path.exists(argv0 + ".exe"):
                        cmd = [argv0 + ".exe"] + sys.argv[1:]
                    elif os.path.exists(argv0):
                        cmd = sys.argv
                    else:
                        # Fallback: use python -m to run the module
                        cmd = [sys.executable, "-m", "main.main"] + sys.argv[1:]
                else:
                    # On Unix, entry points are executable scripts
                    cmd = sys.argv

            logger.info(f"Restart command: {cmd}")
            subprocess.Popen(
                cmd,
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    except Exception as e:
        logger.error(f"Failed to restart application: {e}")
        return

    QApplication.quit()


def get_version():
    """Return the current version of the application."""
    try:
        with open(get_resource_path("/", "VERSION"), "r") as f:
            return f.read().strip()
    except Exception:
        return "Unknown"


def get_resource_path(package, resource):
    """
    Get the path to a resource file, with fallback to local file system.

    Args:
        package (str): Package name containing the resource (e.g., 'autosubsyncapp.assets')
        resource (str): Resource filename (e.g., 'icon.ico')

    Returns:
        str: Path to the resource file, or None if not found
    """
    from importlib import resources

    # Try using importlib.resources first
    try:
        with resources.path(package, resource) as resource_path:
            if os.path.exists(resource_path):
                return str(resource_path)
    except (ImportError, FileNotFoundError):
        pass

    # Always try to resolve as a relative path from this file
    base_dir = os.path.dirname(os.path.abspath(__file__))
    parts = package.split(".")
    rel_path = os.path.join(base_dir, *parts[1:], resource)
    if os.path.exists(rel_path):
        return rel_path

    full_rel_path = os.path.join(base_dir, *parts, resource)
    if os.path.exists(full_rel_path):
        return full_rel_path

    # Fallback to local file system
    try:
        # Extract the subdirectory from package name (e.g., 'assets' from 'autosubsyncapp.assets')
        subdir = package.split(".")[-1] if "." in package else package
        local_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), subdir, resource
        )
        if os.path.exists(local_path):
            return local_path
    except Exception:
        pass

    return None


def load_svg_icon(icon_path, size=20):
    """Render an SVG file into a QIcon at the given logical size.

    Reading the SVG into a pixmap ourselves avoids platform icon-loader
    caches that can keep returning the previous theme's pixmap after a
    light/dark theme switch.
    """
    from PyQt6.QtCore import QSize
    from PyQt6.QtGui import QIcon, QImageReader, QPixmap

    if not icon_path or not os.path.exists(icon_path):
        return QIcon()

    # Render larger than the logical size so the icon stays crisp on HiDPI.
    pixel_size = max(64, int(size) * 4)
    reader = QImageReader(icon_path)
    reader.setScaledSize(QSize(pixel_size, pixel_size))
    image = reader.read()
    if image.isNull():
        return QIcon(icon_path)
    return QIcon(QPixmap.fromImage(image))


def format_num(size):
    """Format file size in human readable format"""
    for unit in ["B", "KB", "MB", "GB"]:
        if size < 1024.0:
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} TB"


def shorten_path(path, maxlen=50):
    if len(path) <= maxlen:
        return path
    else:
        return path[: maxlen // 2 - 2] + "…" + path[-maxlen // 2 + 1 :]


def open_folder(path, parent=None):
    """
    Opens a folder in the system's file explorer.

    Args:
        path (str): Path to a file or directory to open
        parent: Optional parent widget for error messages

    Returns:
        bool: True if successful, False otherwise
    """
    from PyQt6.QtWidgets import QMessageBox
    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QDesktopServices

    if not path:
        return False

    try:
        # Check if path is a directory (for multiple chapter files)
        if os.path.isdir(path):
            folder = path
        else:
            folder = os.path.dirname(path)

        logger.info(f"Opening folder: {folder}")
        if platform.system() == "Linux" and getattr(sys, "frozen", False):
            # When bundled with PyInstaller on Linux, LD_LIBRARY_PATH is set,
            # which can cause conflicts with system utilities like xdg-open.
            # We invoke xdg-open with a cleaned environment.
            env = os.environ.copy()
            if "LD_LIBRARY_PATH_ORIG" in env:
                env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
            elif "LD_LIBRARY_PATH" in env:
                del env["LD_LIBRARY_PATH"]
            subprocess.Popen(["xdg-open", folder], env=env)
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        return True
    except Exception as e:
        logger.error(f"Could not open folder: {e}")
        if parent:
            QMessageBox.critical(
                parent,
                texts.OPEN_FOLDER_ERROR_TITLE,
                texts.COULD_NOT_OPEN_FOLDER.format(error=e),
            )
        return False


def open_filedialog(
    parent_instance,
    dialog_type,
    title,
    file_filter=None,
    initial_dir=None,
    multiple=False,
):
    """Helper function for file selection dialogs that update the last used directory.

    Args:
        parent_instance: The parent widget/window for the dialog
        dialog_type: 'file-open', 'files-open', or 'directory' for different QFileDialog types
        title: Title for the dialog
        file_filter: Optional filter for file types
        initial_dir: Initial directory to open the dialog at
        multiple: Whether to allow multiple selection

    Returns:
        Selected file path(s) or None if canceled
    """
    from PyQt6.QtWidgets import QFileDialog

    config_dir = (
        parent_instance.config.get("last_used_dir", "")
        if hasattr(parent_instance, "config")
        else ""
    )
    start_dir = initial_dir or config_dir or ""

    result = None

    if dialog_type == "file-open":
        result, _ = QFileDialog.getOpenFileName(
            parent_instance, title, start_dir, file_filter or ""
        )
    elif dialog_type == "files-open":
        result, _ = QFileDialog.getOpenFileNames(
            parent_instance, title, start_dir, file_filter or ""
        )
    elif dialog_type == "directory":
        result = QFileDialog.getExistingDirectory(parent_instance, title, start_dir)

    # Update the last used directory if a file/directory was selected
    if result:
        if isinstance(result, list) and result:  # Multiple files selected
            update_config(parent_instance, "last_used_dir", os.path.dirname(result[0]))
        elif isinstance(result, str) and result:  # Single file or directory
            if dialog_type == "directory":
                update_config(parent_instance, "last_used_dir", result)
            else:
                update_config(parent_instance, "last_used_dir", os.path.dirname(result))

    return result


# Settings menu


def update_config(obj, key, value):
    from constants import DEFAULT_OPTIONS

    # logger.info(f"Updating {key} to {value}")

    obj.config[key] = value
    # Only save settings if remember_changes is enabled (default: True)
    if obj.config.get("remember_changes", DEFAULT_OPTIONS["remember_changes"]):
        save_config(obj.config)


def toggle_remember_changes(obj, checked):
    # Always save this setting to the config file, regardless of the current remember_changes value
    obj.config["remember_changes"] = checked
    save_config(obj.config)


def reset_to_defaults(parent):
    from PyQt6.QtWidgets import QMessageBox

    # Show confirmation dialog
    reply = QMessageBox.question(
        parent,
        texts.RESET_SETTINGS_TITLE,
        texts.RESET_SETTINGS_CONFIRMATION,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )

    if reply == QMessageBox.StandardButton.Yes:
        config_path = get_user_config_path()
        bak_path = f"{config_path}.bak"
        try:
            if os.path.exists(config_path):
                os.remove(config_path)
                logger.info("Config file removed for reset to defaults.")
            if os.path.exists(bak_path):
                os.remove(bak_path)
                logger.info("Backup config file removed for reset to defaults.")
            clear_config_cache()
            restart_application()
        except Exception as e:
            logger.error(f"Failed to reset settings: {e}")
            QMessageBox.critical(
                parent, texts.ERROR, texts.FAILED_TO_RESET_SETTINGS.format(error=str(e))
            )


def open_config_directory(parent=None):
    """Open the config directory in the system file manager"""
    from PyQt6.QtWidgets import QMessageBox

    try:
        config_path = get_user_config_path()
        config_dir = os.path.dirname(config_path)
        open_folder(config_dir, parent)
    except Exception as e:
        logger.error(f"Could not open config location: {e}")
        QMessageBox.critical(
            parent, texts.ERROR, texts.COULD_NOT_OPEN_CONFIG_LOCATION.format(error=e)
        )


def open_logs_directory(parent=None):
    """Open the logs directory used by the program."""
    logs_dir = get_logs_directory()
    open_folder(logs_dir, parent)


def clear_logs_directory(parent=None):
    """Delete logs directory after user confirmation."""
    from PyQt6.QtWidgets import QMessageBox, QCheckBox

    try:
        logs_dir = get_logs_directory()

        # Count files in the directory
        total_files = len(
            [
                f
                for f in os.listdir(logs_dir)
                if os.path.isfile(os.path.join(logs_dir, f))
            ]
        )
        logger.info(
            f"Attempting to clear logs directory: {logs_dir} ({total_files} files)"
        )

        if total_files == 0:
            QMessageBox.information(
                parent, texts.LOGS_DIRECTORY_TITLE, texts.LOGS_DIRECTORY_EMPTY
            )
            return

        # Ask for confirmation with file count and optional Lapse cache cleanup
        lapse_cache_count = count_lapse_cache_files()
        msg_box = QMessageBox(parent)
        msg_box.setIcon(QMessageBox.Icon.Question)
        msg_box.setWindowTitle(str(texts.DELETE_LOGS_DIRECTORY_TITLE))
        msg_box.setText(
            str(texts.DELETE_LOGS_DIRECTORY_CONFIRMATION).format(total_files=total_files)
        )
        msg_box.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        msg_box.setDefaultButton(QMessageBox.StandardButton.No)

        lapse_checkbox = QCheckBox(
            str(texts.ALSO_CLEAR_LAPSE_CACHE).format(count=lapse_cache_count)
        )
        lapse_checkbox.setChecked(False)
        msg_box.setCheckBox(lapse_checkbox)

        if msg_box.exec() == QMessageBox.StandardButton.Yes:
            import shutil

            # Remove the entire directory
            shutil.rmtree(logs_dir)
            logger.info("Logs directory cleared.")

            if lapse_checkbox.isChecked():
                deleted_cache = clear_lapse_cache()
                logger.info(f"Lapse cache cleared ({deleted_cache} files).")

            QMessageBox.information(
                parent, texts.LOGS_DIRECTORY_CLEARED_TITLE, texts.LOGS_DIRECTORY_CLEARED
            )
    except Exception as e:
        logger.error(f"Failed to clear logs directory: {e}")
        QMessageBox.critical(
            parent,
            texts.ERROR,
            texts.FAILED_TO_CLEAR_LOGS_DIRECTORY.format(error=str(e)),
        )


def safe_open_url(url):
    """Open a URL in the default browser, handling PyInstaller LD_LIBRARY_PATH issues on Linux."""
    import sys
    import platform
    import subprocess

    if platform.system() == "Linux" and getattr(sys, "frozen", False):
        # Use xdg-open with a clean environment
        env = os.environ.copy()
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        elif "LD_LIBRARY_PATH" in env:
            del env["LD_LIBRARY_PATH"]
        try:
            subprocess.Popen(["xdg-open", url], env=env)
            return True
        except Exception as e:
            logger.error(f"Failed to open URL with xdg-open: {e}")
            return False
    else:
        try:
            return webbrowser.open(url, new=2)
        except Exception as e:
            logger.error(f"Failed to open URL with webbrowser: {e}")
            return False


def show_about_dialog(parent):
    """Show an About dialog with program information including GitHub link."""
    from PyQt6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QLabel
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QIcon
    from constants import (
        PROGRAM_NAME,
        VERSION,
        PROGRAM_TAGLINE,
        PROGRAM_DESCRIPTION,
        COLORS,
        GITHUB_URL,
    )

    icon = parent.windowIcon()
    dialog = QDialog(parent)
    dialog.setWindowTitle(texts.ABOUT_PROGRAM_TITLE.format(program_name=PROGRAM_NAME))
    dialog.setWindowFlags(
        dialog.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint
    )
    dialog.setFixedSize(400, 320)
    layout = QVBoxLayout(dialog)
    layout.setSpacing(10)
    header_layout = QHBoxLayout()
    icon_label = QLabel()
    if not icon.isNull():
        icon_label.setPixmap(icon.pixmap(64, 64))
    else:
        icon_label.setText("\U0001f4da")
        icon_label.setStyleSheet("font-size: 48px;")
    header_layout.addWidget(icon_label)
    title_label = QLabel(
        f"<h1 style='margin-bottom: 0;'>{PROGRAM_NAME} <span style='font-size: 12px; font-weight: normal; color: {COLORS['GREY']};'>v{VERSION}</span></h1><h3 style='margin-top: 5px;'>{PROGRAM_TAGLINE}</h3>"
    )
    title_label.setTextFormat(Qt.TextFormat.RichText)
    header_layout.addWidget(title_label, 1)
    layout.addLayout(header_layout)
    desc_label = QLabel(
        f"<p>{PROGRAM_DESCRIPTION}</p>" f"<p>{texts.VISIT_GITHUB_PAGE}</p>"
    )
    desc_label.setTextFormat(Qt.TextFormat.RichText)
    desc_label.setWordWrap(True)
    layout.addWidget(desc_label)
    github_btn = QPushButton(texts.VISIT_GITHUB_PAGE_BUTTON)
    github_btn.setIcon(QIcon(get_resource_path("autosubsyncapp.assets", "github.svg")))
    github_btn.clicked.connect(lambda: safe_open_url(GITHUB_URL))
    github_btn.setFixedHeight(32)
    layout.addWidget(github_btn)
    update_btn = QPushButton(texts.CHECK_FOR_UPDATES_BUTTON)
    update_btn.clicked.connect(lambda: manual_check_for_updates(parent))
    update_btn.setFixedHeight(32)
    layout.addWidget(update_btn)
    close_btn = QPushButton(texts.CLOSE_BUTTON)
    close_btn.clicked.connect(dialog.accept)
    close_btn.setFixedHeight(32)
    layout.addWidget(close_btn)
    dialog.exec()


def show_tool_info_dialog(parent):
    from PyQt6.QtWidgets import (
        QDialog,
        QVBoxLayout,
        QHBoxLayout,
        QPushButton,
        QLabel,
        QWidget,
        QStyle,
    )
    from PyQt6.QtCore import Qt, QUrl
    from PyQt6.QtGui import QIcon, QDesktopServices
    from PyQt6.QtWidgets import QApplication
    from constants import SYNC_TOOLS, COLORS
    from utils import get_resource_path, safe_open_url
    import platform

    tool_name = getattr(parent.sync_tool_combo, "currentText", lambda: "")()
    tool = SYNC_TOOLS.get(tool_name, {})
    if not tool:
        return
    d = QDialog(parent)
    d.setWindowTitle(texts.ABOUT_PROGRAM_TITLE.format(program_name=tool_name))
    d.setWindowFlags(d.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
    main_layout = QVBoxLayout(d)
    main_layout.setSpacing(10)
    main_layout.setContentsMargins(12, 14, 12, 12)
    header = QHBoxLayout()
    icon = QLabel()
    style = (
        parent.style() if hasattr(parent, "style") else QApplication.instance().style()
    )
    info_icon = style.standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation)
    icon.setPixmap(info_icon.pixmap(32, 32))
    header.addWidget(icon)
    version = tool.get("version", "")
    if tool_name == "lapse":
        from resources import lapse_download

        version = lapse_download.current_version(
            lapse_download.installed(tool["executable"].get(platform.system()))
        )
    t = QLabel(
        f"<h1 style='margin-bottom: 0;'>{tool_name} <span style='font-size: 12px; font-weight: normal; color: {COLORS['GREY']};'>v{version}</span></h1>"
    )
    t.setTextFormat(Qt.TextFormat.RichText)
    header.addWidget(t, 1)
    main_layout.addLayout(header)
    # Use row layouts for label-value pairs
    info_layout = QVBoxLayout()
    info_layout.setSpacing(6)
    info_layout.setContentsMargins(5, 0, 5, 5)

    def row(label_widget, value_widget):
        h = QHBoxLayout()
        h.addWidget(label_widget, alignment=Qt.AlignmentFlag.AlignTop)
        h.addWidget(value_widget, 1)
        return h

    def bold_label(text):
        lab = QLabel(f"<b>{text}</b>")
        lab.setTextFormat(Qt.TextFormat.RichText)
        return lab

    def wrap_label(text):
        if isinstance(text, list):
            text = ", ".join(str(x) for x in text)
        lab = QLabel(text)
        lab.setWordWrap(True)
        return lab

    desc = str(tool.get("description", ""))
    desc = desc.replace("<p>", "").replace("</p>", "").replace("\n", "<br>")
    desc_label = QLabel(desc)
    desc_label.setWordWrap(True)
    desc_label.setTextFormat(Qt.TextFormat.RichText)
    info_layout.addWidget(desc_label)
    typ = tool.get("type", "")
    if typ == "module":
        label = texts.MODULE_LABEL
        val = tool.get("module", "")
    elif typ == "executable":
        label = texts.EXECUTABLE_LABEL
        exe = tool.get("executable", "")
        val = exe.get(platform.system(), exe) if isinstance(exe, dict) else exe
    else:
        label = "Module/Executable"  # TODO
        val = tool.get("module", tool.get("executable", ""))
    cmd = tool.get("cmd_structure", [])
    cmd_str = " ".join(str(x) for x in cmd) if isinstance(cmd, list) else str(cmd)
    cmd_label = QLabel(f"<pre style='font-size:12px'>{cmd_str}</pre>")
    cmd_label.setTextFormat(Qt.TextFormat.RichText)
    cmd_label.setWordWrap(True)
    # Add each field as a row (label and value in same row)
    info_layout.addLayout(
        row(bold_label(texts.TYPE_LABEL), wrap_label(tool.get("type", "")))
    )
    info_layout.addLayout(row(bold_label(label + ":"), wrap_label(val)))
    info_layout.addLayout(row(bold_label(texts.COMMAND_STRUCTURE_LABEL), cmd_label))
    info_layout.addLayout(
        row(
            bold_label(texts.SUPPORTED_FORMATS_LABEL),
            wrap_label(tool.get("supported_formats", "")),
        )
    )
    info_layout.addLayout(
        row(
            bold_label(texts.SUPPORTS_SUBTITLE_REFERENCE_LABEL),
            wrap_label(
                texts.YES_LABEL
                if tool.get("supports_subtitle_as_reference", False)
                else texts.NO_LABEL
            ),
        )
    )
    form_widget = QWidget()
    form_widget.setLayout(info_layout)
    main_layout.addWidget(form_widget)
    if tool.get("github"):
        b = QPushButton(texts.VISIT_GITHUB_PAGE_BUTTON)
        b.setIcon(QIcon(get_resource_path("autosubsyncapp.assets", "github.svg")))
        b.clicked.connect(lambda: safe_open_url(tool["github"]))
        b.setFixedHeight(32)
        main_layout.addWidget(b)
    if tool.get("documentation"):
        b = QPushButton(texts.DOCUMENTATION_BUTTON)
        b.clicked.connect(lambda: safe_open_url(tool["documentation"]))
        b.setFixedHeight(32)
        main_layout.addWidget(b)
    c = QPushButton(texts.CLOSE_BUTTON)
    c.clicked.connect(d.accept)
    c.setFixedHeight(32)
    main_layout.addWidget(c)
    d.adjustSize()
    d.setFixedSize(d.sizeHint())
    d.exec()


def get_version_info(module_name):
    """Return version information of a package, compatible with PyInstaller."""
    try:
        try:
            from importlib.metadata import version
        except ImportError:
            from importlib_metadata import version  # type: ignore

        return version(module_name)
    except Exception:
        # Fallback: try to get __version__ attribute
        try:
            mod = __import__(module_name)
            return getattr(mod, "__version__", "0.0")
        except Exception:
            return "0.0"


# Update checking functionality
class UpdateSignals(QObject):
    update_available = pyqtSignal(str, str)
    up_to_date = pyqtSignal(str)
    check_failed = pyqtSignal(str)


class LapseUpdateSignals(QObject):
    update_available = pyqtSignal(str, str)
    update_complete = pyqtSignal(bool, str)
    progress = pyqtSignal(int)
    up_to_date = pyqtSignal(str)
    check_failed = pyqtSignal(str)


class UnifiedUpdateSignals(QObject):
    finished = pyqtSignal(dict)


def get_locale():
    """Get the current locale of the system using PyQt with caching."""
    global _locale_cache

    # Return cached locale if available
    if _locale_cache is not None:
        return _locale_cache

    from PyQt6.QtCore import QLocale
    from constants import LANGUAGES

    config = load_config()
    system_locale = QLocale().name()

    if config.get("language") in LANGUAGES.values():
        _locale_cache = config.get("language")
    elif system_locale in LANGUAGES.values():
        _locale_cache = system_locale
    else:
        # If not found, return default English locale
        _locale_cache = "en_US"

    return _locale_cache


def _show_update_message(parent, remote_version, local_version):
    from PyQt6.QtWidgets import QMessageBox
    from constants import GITHUB_LATEST_RELEASE_URL, PROGRAM_NAME
    from utils import safe_open_url

    msg_box = QMessageBox(parent)
    msg_box.setIcon(QMessageBox.Icon.Information)
    msg_box.setWindowTitle(texts.UPDATE_AVAILABLE_TITLE)
    msg_box.setText(
        texts.NEW_VERSION_AVAILABLE.format(
            program_name=PROGRAM_NAME,
            local_version=local_version,
            remote_version=remote_version,
        )
    )
    msg_box.setInformativeText(texts.VISIT_GITHUB_DOWNLOAD_LATEST)
    msg_box.setStandardButtons(
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
    )
    msg_box.setDefaultButton(QMessageBox.StandardButton.Yes)
    if msg_box.exec() == QMessageBox.StandardButton.Yes:
        try:
            safe_open_url(GITHUB_LATEST_RELEASE_URL)
        except Exception:
            pass


def _show_up_to_date(parent, version):
    from PyQt6.QtWidgets import QMessageBox
    from constants import PROGRAM_NAME

    QMessageBox.information(
        parent,
        texts.UP_TO_DATE_TITLE,
        texts.RUNNING_LATEST_VERSION.format(program_name=PROGRAM_NAME, version=version),
    )


def _show_check_failed(parent, error_message):
    from PyQt6.QtWidgets import QMessageBox

    QMessageBox.warning(
        parent,
        texts.UPDATE_CHECK_FAILED_TITLE,
        texts.COULD_NOT_CHECK_FOR_UPDATES.format(error_message=error_message),
    )


def manual_check_for_updates(parent):
    """Manually check for updates for both AutoSubSync and LAPSE, displaying a single unified dialog."""
    logger.info("Manual update check triggered.")
    from constants import (
        GITHUB_VERSION_URL,
        VERSION,
        GITHUB_LATEST_RELEASE_URL,
        PROGRAM_NAME,
        SYNC_TOOLS,
    )
    import platform
    import certifi
    from PyQt6.QtWidgets import QMessageBox

    signals = UnifiedUpdateSignals()

    def handle_unified_result(res):
        app_remote = res.get("app_remote")
        app_update = res.get("app_update", False)
        app_error = res.get("app_error")
        lapse_local = res.get("lapse_local")
        lapse_remote = res.get("lapse_remote")
        lapse_update = res.get("lapse_update", False)
        lapse_error = res.get("lapse_error")

        # Scenario 1: AutoSubSync update is available
        if app_update:
            msg_box = QMessageBox(parent)
            msg_box.setIcon(QMessageBox.Icon.Information)
            msg_box.setWindowTitle(str(texts.UPDATE_AVAILABLE_TITLE))
            app_text = str(texts.NEW_VERSION_AVAILABLE).format(
                program_name=PROGRAM_NAME,
                local_version=VERSION,
                remote_version=app_remote,
            )
            if lapse_update:
                lapse_text = str(texts.NEW_VERSION_AVAILABLE).format(
                    program_name="LAPSE",
                    local_version=lapse_local,
                    remote_version=lapse_remote,
                )
                msg_box.setText(f"{app_text}\n\n{lapse_text}")
                msg_box.setInformativeText(
                    f"{texts.VISIT_GITHUB_DOWNLOAD_LATEST}\n\n{texts.UPDATE_LAPSE_CONFIRMATION}"
                )
            else:
                msg_box.setText(app_text)
                msg_box.setInformativeText(str(texts.VISIT_GITHUB_DOWNLOAD_LATEST))
            msg_box.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            msg_box.setDefaultButton(QMessageBox.StandardButton.Yes)
            if msg_box.exec() == QMessageBox.StandardButton.Yes:
                safe_open_url(GITHUB_LATEST_RELEASE_URL)
                if lapse_update:
                    _perform_lapse_update(parent, lapse_remote)
            return

        # Scenario 2: AutoSubSync is up to date, but LAPSE update is available
        if app_remote and not app_update and lapse_update:
            msg_box = QMessageBox(parent)
            msg_box.setIcon(QMessageBox.Icon.Information)
            msg_box.setWindowTitle(str(texts.UPDATE_AVAILABLE_TITLE))
            status_text = str(texts.RUNNING_LATEST_VERSION).format(
                program_name=PROGRAM_NAME,
                version=VERSION,
            )
            lapse_text = str(texts.NEW_VERSION_AVAILABLE).format(
                program_name="LAPSE",
                local_version=lapse_local,
                remote_version=lapse_remote,
            )
            msg_box.setText(f"{status_text}\n\n{lapse_text}")
            msg_box.setInformativeText(str(texts.UPDATE_LAPSE_CONFIRMATION))
            msg_box.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            msg_box.setDefaultButton(QMessageBox.StandardButton.Yes)
            if msg_box.exec() == QMessageBox.StandardButton.Yes:
                _perform_lapse_update(parent, lapse_remote)
            return

        # Scenario 3: Both are up to date
        if app_remote and not app_update:
            msg = str(texts.RUNNING_LATEST_VERSION).format(
                program_name=PROGRAM_NAME,
                version=VERSION,
            )
            if lapse_local and not lapse_update:
                msg += f"\n\n{str(texts.LAPSE_UP_TO_DATE).format(version=lapse_local)}"
            QMessageBox.information(parent, str(texts.UP_TO_DATE_TITLE), msg)
            return

        # Scenario 4: Update check failed
        err = app_error or lapse_error or "Unknown error"
        _show_check_failed(parent, err)

    signals.finished.connect(handle_unified_result)

    def worker():
        from resources import lapse_download

        res = {
            "app_remote": None,
            "app_update": False,
            "app_error": None,
            "lapse_local": None,
            "lapse_remote": None,
            "lapse_update": False,
            "lapse_error": None,
        }

        # Check AutoSubSync
        try:
            logger.info("Checking for updates...")
            response = requests.get(
                GITHUB_VERSION_URL, timeout=5, verify=certifi.where()
            )
            response.raise_for_status()
            remote = response.text.strip()
            res["app_remote"] = remote
            if int("".join(remote.split("."))) > int("".join(VERSION.split("."))):
                logger.info(f"Update available: {VERSION} -> {remote}")
                res["app_update"] = True
            else:
                logger.info(f"Up to date (Remote: {remote}, Local: {VERSION})")
        except Exception as e:
            logger.error(f"Update check failed: {e}")
            res["app_error"] = str(e)

        # Check LAPSE
        try:
            logger.info("Checking for LAPSE updates...")
            tool = SYNC_TOOLS.get("lapse", {})
            bundled = tool.get("executable", {}).get(platform.system())
            exe = lapse_download.installed(bundled)
            if exe and os.path.isfile(exe):
                current = lapse_download.current_version(exe)
                res["lapse_local"] = current
                latest = lapse_download.latest_version()
                res["lapse_remote"] = latest
                if latest and current and latest != current:
                    logger.info(f"LAPSE update available: {current} -> {latest}")
                    res["lapse_update"] = True
                elif latest and current:
                    logger.info(
                        f"LAPSE up to date (Remote: {latest}, Local: {current})"
                    )
            else:
                logger.info("LAPSE not installed, skipping LAPSE update check.")
        except Exception as e:
            logger.warning(f"LAPSE update check failed: {e}")
            res["lapse_error"] = str(e)

        signals.finished.emit(res)

    threading.Thread(target=worker, daemon=True).start()


def check_for_updates_startup(parent):
    from constants import GITHUB_VERSION_URL, VERSION

    signals = UpdateSignals()
    show_result = getattr(parent, "_show_update_check_result", False)
    parent._show_update_check_result = False

    signals.update_available.connect(lambda r, l: _show_update_message(parent, r, l))
    signals.up_to_date.connect(
        lambda v: _show_up_to_date(parent, v) if show_result else None
    )
    signals.check_failed.connect(
        lambda e: _show_check_failed(parent, e) if show_result else None
    )

    def worker():
        try:
            logger.info("Checking for updates...")
            import certifi

            response = requests.get(
                GITHUB_VERSION_URL, timeout=5, verify=certifi.where()
            )
            response.raise_for_status()
            remote = response.text.strip()
            try:
                if int("".join(remote.split("."))) > int("".join(VERSION.split("."))):
                    logger.info(f"Update available: {VERSION} -> {remote}")
                    signals.update_available.emit(remote, VERSION)
                elif show_result:
                    logger.info("Already up to date.")
                    signals.up_to_date.emit(VERSION)
                else:
                    logger.info(f"Up to date (Remote: {remote}, Local: {VERSION})")
            except ValueError as ve:
                logger.warning(f"Version comparison failed: {ve}")
        except Exception as e:
            logger.error(f"Update check failed: {e}")
            signals.check_failed.emit(str(e))

    threading.Thread(target=worker, daemon=True).start()


def check_for_lapse_updates(parent, manual=False):
    """Check if a new version of LAPSE is available and prompt user to update.

    Runs in a background thread and shows the update dialog on the GUI thread
    when the installed version differs from the latest release. A version the
    user previously skipped (config key "lapse_skip_version") is not prompted
    for again; manual checks are unaffected because they do not pass through
    the dialog-skip gate.
    """
    from constants import SYNC_TOOLS
    import platform

    signals = LapseUpdateSignals()
    signals.update_available.connect(
        lambda r, l: _show_lapse_update_dialog(parent, r, l)
    )

    def worker():
        try:
            logger.info("Checking for LAPSE updates...")
            from resources import lapse_download

            tool = SYNC_TOOLS.get("lapse", {})
            bundled = tool.get("executable", {}).get(platform.system())
            exe = lapse_download.installed(bundled)
            if not exe or not os.path.isfile(exe):
                logger.info("LAPSE not installed, skipping LAPSE update check.")
                return
            current = lapse_download.current_version(exe)
            if not current:
                return
            latest = lapse_download.latest_version()
            if latest and current != latest:
                skipped_version = load_config().get("lapse_skip_version", "")
                if latest == skipped_version:
                    logger.info(
                        f"LAPSE update {latest} skipped by user; not prompting."
                    )
                    return
                logger.info(f"LAPSE update available: {current} -> {latest}")
                signals.update_available.emit(latest, current)
            elif latest and current == latest:
                logger.info(f"LAPSE up to date (Remote: {latest}, Local: {current})")
        except Exception as e:
            logger.warning(f"LAPSE update check failed: {e}")

    threading.Thread(target=worker, daemon=True).start()


check_for_lapse_updates_startup = check_for_lapse_updates


def _show_lapse_update_dialog(parent, remote_version, local_version):
    """Show the LAPSE update prompt with Yes / No / 'Skip this version' actions.

    "Yes" downloads the new release right away. "No" and closing the dialog
    (X / Esc) do nothing, so the prompt reappears on the next launch.
    "Skip this version" records the offered version in the config so the
    startup check stops asking for that exact version (a newer release will
    prompt again).
    """
    from PyQt6.QtWidgets import QMessageBox

    msg_box = QMessageBox(parent)
    msg_box.setIcon(QMessageBox.Icon.Information)
    msg_box.setWindowTitle(str(texts.UPDATE_AVAILABLE_TITLE))
    msg_box.setText(
        str(texts.NEW_VERSION_AVAILABLE).format(
            program_name="LAPSE",
            local_version=local_version,
            remote_version=remote_version,
        )
    )
    msg_box.setInformativeText(str(texts.UPDATE_LAPSE_CONFIRMATION))
    update_button = msg_box.addButton(QMessageBox.StandardButton.Yes)
    no_button = msg_box.addButton(QMessageBox.StandardButton.No)
    skip_button = msg_box.addButton(
        str(texts.SKIP_THIS_VERSION), QMessageBox.ButtonRole.NoRole
    )
    msg_box.setDefaultButton(update_button)
    msg_box.setEscapeButton(no_button)
    msg_box.exec()
    if msg_box.clickedButton() is skip_button:
        if hasattr(parent, "config") and isinstance(parent.config, dict):
            parent.config["lapse_skip_version"] = remote_version
        config = load_config()
        config["lapse_skip_version"] = remote_version
        save_config(config)
    elif msg_box.clickedButton() is update_button:
        _perform_lapse_update(parent, remote_version)


def _create_download_dialog(parent, title, initial_text):
    """Create a non-closable modal download dialog with percentage/indeterminate progress."""
    from PyQt6.QtWidgets import QDialog, QVBoxLayout, QLabel, QProgressBar
    from PyQt6.QtCore import Qt

    class _NonClosableDialog(QDialog):
        def __init__(self, dlg_parent=None):
            super().__init__(dlg_parent)
            self._allow_close = False

        def keyPressEvent(self, event):
            if event.key() == Qt.Key.Key_Escape and not self._allow_close:
                event.ignore()
                return
            super().keyPressEvent(event)

        def closeEvent(self, event):
            if not self._allow_close:
                event.ignore()
                return
            super().closeEvent(event)

        def finish_and_close(self):
            self._allow_close = True
            self.accept()

    dialog = _NonClosableDialog(parent)
    dialog.setWindowTitle(str(title))
    dialog.setWindowFlags(
        dialog.windowFlags()
        & ~Qt.WindowType.WindowContextHelpButtonHint
        & ~Qt.WindowType.WindowCloseButtonHint
    )
    dialog.setWindowModality(
        Qt.WindowModality.WindowModal if parent else Qt.WindowModality.ApplicationModal
    )
    dialog.setMinimumWidth(420)

    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(20, 20, 20, 20)
    layout.setSpacing(14)

    label = QLabel(str(initial_text))
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(label)

    progress_bar = QProgressBar()
    progress_bar.setRange(0, 0)
    progress_bar.setTextVisible(False)
    layout.addWidget(progress_bar)

    def set_progress(pct):
        if 0 <= pct <= 100:
            if progress_bar.maximum() != 100:
                progress_bar.setRange(0, 100)
                progress_bar.setTextVisible(True)
                progress_bar.setFormat("%p%")
            progress_bar.setValue(pct)
        else:
            if progress_bar.maximum() != 0 or progress_bar.minimum() != 0:
                progress_bar.setRange(0, 0)
                progress_bar.setTextVisible(False)

    return dialog, label, progress_bar, set_progress


def _perform_lapse_update(parent, remote_version):
    from PyQt6.QtWidgets import QMessageBox

    dialog, label, _progress_bar, set_progress = _create_download_dialog(
        parent, texts.UPDATE_AVAILABLE_TITLE, texts.UPDATING_LAPSE
    )
    signals = LapseUpdateSignals(dialog)
    dialog._signals = signals

    def on_progress(pct):
        set_progress(pct)
        if pct < 0 and label.text() == str(texts.UPDATING_LAPSE):
            pass
        elif 0 <= pct <= 100:
            label.setText(f"{texts.UPDATING_LAPSE} ({pct}%)")

    def on_complete(success, message):
        dialog.finish_and_close()
        if success:
            QMessageBox.information(
                parent,
                str(texts.UPDATE_AVAILABLE_TITLE),
                str(texts.LAPSE_UPDATE_SUCCESS).format(version=message),
            )
        else:
            QMessageBox.warning(
                parent,
                str(texts.ERROR),
                str(texts.LAPSE_UPDATE_FAILED).format(error=message),
            )

    signals.progress.connect(on_progress)
    signals.update_complete.connect(on_complete)
    dialog.show()

    def download_thread():
        try:
            from resources import lapse_download

            downloaded = lapse_download.download(progress_cb=signals.progress.emit)
            if downloaded and os.path.isfile(downloaded):
                signals.update_complete.emit(True, remote_version)
            else:
                signals.update_complete.emit(False, "Binary not found after download")
        except Exception as e:
            logger.error(f"Failed to download LAPSE update: {e}")
            signals.update_complete.emit(False, str(e))

    threading.Thread(target=download_thread, daemon=True).start()


def ensure_whisper_with_dialog(parent, callback=None):
    """Ensure whisper-cli and the selected model are downloaded, showing a modal progress dialog.

    Uses a non-closable modal QDialog with percentage progress so canceling a
    sync does not interrupt the Whisper download.
    """
    from resources import whisper_download

    cfg = getattr(parent, "config", {})
    model = whisper_download.selected_model(cfg)
    use_cuda = whisper_download.cuda_requested(cfg)
    needs_dl = (
        whisper_download.needs_download(model, use_cuda=True)
        if use_cuda
        else whisper_download.needs_download(model)
    )
    if not needs_dl:
        if callback:
            callback(True)
        return

    from PyQt6.QtWidgets import QMessageBox
    from PyQt6.QtCore import QObject, pyqtSignal

    class WhisperDownloadSignals(QObject):
        status = pyqtSignal(str)
        progress = pyqtSignal(int)
        finished = pyqtSignal(bool, str)

    cli_desc = "whisper-cli"
    if (
        use_cuda
        and whisper_download.cuda_session_fallback_reason() is None
        and not whisper_download.installed_cli(use_cuda=True)
    ):
        cuda_ok, _ = whisper_download.check_cuda_available()
        if cuda_ok:
            cli_desc = "CUDA whisper-cli (~700 MB)"

    dialog, label, _progress_bar, set_progress = _create_download_dialog(
        parent,
        "Downloading Whisper",
        f"Preparing Whisper speech filter ({cli_desc} & {model})...",
    )
    signals = WhisperDownloadSignals(dialog)
    dialog._signals = signals

    def on_status(msg):
        label.setText(msg)
        if hasattr(parent, "log_window") and parent.log_window:
            parent.log_window.append_message(msg, color="grey")

    def on_finished(success, error_msg):
        dialog.finish_and_close()
        if success:
            if hasattr(parent, "log_window") and parent.log_window:
                parent.log_window.append_message(
                    f"Whisper speech filter ready (whisper-cli & {model}).",
                    color="green",
                )
        else:
            if hasattr(parent, "log_window") and parent.log_window:
                parent.log_window.append_message(
                    f"Whisper download failed: {error_msg}",
                    color="red",
                )
            QMessageBox.warning(
                parent,
                "Downloading Whisper",
                f"Failed to download Whisper components:\n{error_msg}",
            )
        if callback:
            callback(success)

    signals.status.connect(on_status)
    signals.progress.connect(set_progress)
    signals.finished.connect(on_finished)
    dialog.show()

    def download_thread():
        try:
            whisper_download.ensure_whisper(
                model_name=model,
                use_cuda=use_cuda,
                log_cb=signals.status.emit,
                progress_cb=signals.progress.emit,
            )
            signals.finished.emit(True, "")
        except Exception as e:
            logger.error(f"Failed to download Whisper components: {e}")
            signals.finished.emit(False, str(e))

    threading.Thread(target=download_thread, daemon=True).start()


def update_folder_label(label, folder_path=""):
    """Helper function to update the folder label consistently"""
    if folder_path:
        # Check if label supports rich text (has setTextFormat method)

        from constants import COLORS
        from PyQt6.QtCore import Qt

        label.setText(
            texts.SELECTED_FOLDER.format(
                color=COLORS["GREEN"], folder_path=shorten_path(folder_path)
            )
        )
        label.setTextFormat(Qt.TextFormat.RichText)
        # Set tooltip to show full path
        label.setToolTip(folder_path)
        label.show()
    else:
        label.setToolTip("")  # Clear tooltip when no folder
        label.hide()


def handle_save_location_dropdown(
    obj,
    dropdown,
    save_map,
    config_key,
    folder_key,
    label,
    default_value,
    skip_dialog=False,
):
    """
    Generic handler for save location dropdowns with folder selection and label update.
    """
    try:
        if dropdown.currentIndex() < 0:
            return
    except Exception:
        pass

    internal_val = dropdown.currentData()
    if not internal_val:
        text = dropdown.currentText()
        if not text:
            return
        internal_val = save_map.get(text)
        if not internal_val:
            for k, v in save_map.items():
                if str(k) == text or k == text:
                    internal_val = v
                    break
        if not internal_val:
            return

    # Handle folder selection case
    if internal_val == "select_destination_folder" and not skip_dialog:
        folder = open_filedialog(obj, "directory", texts.SELECT_DESTINATION_FOLDER)
        if folder:
            update_config(obj, folder_key, folder)
            update_folder_label(label, folder)
        else:
            # Revert to previous selection if cancelled
            prev = obj.config.get(config_key, default_value)
            idx = dropdown.findData(prev)
            if idx < 0:
                display = next(
                    (str(k) for k, v in save_map.items() if v == prev),
                    str(list(save_map.keys())[0]),
                )
                idx = dropdown.findText(display)
            if idx >= 0:
                dropdown.setCurrentIndex(idx)
            update_folder_label(label)
            return

    # Update config for any selection
    update_config(obj, config_key, internal_val)

    # Update label based on current selection
    if internal_val == "select_destination_folder":
        folder = obj.config.get(folder_key, "")
        update_folder_label(label, folder)
    else:
        update_folder_label(label)


# Dependency initialization for pip installs
class DownloadSignals(QObject):
    """Signals for dependency download progress."""

    finished = pyqtSignal(bool, str)  # success, JSON-encoded list of [component, error] pairs
    status = pyqtSignal(str)          # current status label text
    progress = pyqtSignal(int)        # 0-100 percentage, or -1 for indeterminate


FFmpegDownloadSignals = DownloadSignals  # backward compatibility alias


def _needs_lapse_download():
    """Return True if lapse binary or silero_vad.onnx need to be downloaded (pip installs only)."""
    if getattr(sys, "frozen", False):
        return False  # PyInstaller build: lapse is bundled
    try:
        from resources import lapse_download

        lapse_bin = "lapse.exe" if platform.system() == "Windows" else "lapse"
        dist_bin_path = lapse_download.get_dist_bin_path()
        lapse_path = os.path.join(dist_bin_path, lapse_bin)
        silero_path = os.path.join(dist_bin_path, "silero_vad.onnx")
        return not (os.path.isfile(lapse_path) and os.path.isfile(silero_path))
    except Exception as e:
        logger.debug(f"Could not check lapse download status: {e}")
        return False


def initialize_static_ffmpeg(parent=None, callback=None):
    """
    Initialize static_ffmpeg and lapse if needed (for pip installs).
    Shows a single loading dialog while downloading any missing components.

    Components are downloaded sequentially; the status label updates in real time.
    On per-component failure a QMessageBox warning is shown, but the other
    component's result is still reported correctly.

    Args:
        parent: Parent widget for the dialog
        callback: Optional callback called when done (receives overall success bool)

    Returns:
        bool: True if successful or not needed, False if a critical component failed
    """
    from PyQt6.QtWidgets import QMessageBox
    from constants import NEEDS_STATIC_FFMPEG, FFMPEG_EXECUTABLE

    # --- Determine what needs downloading ---
    needs_ffmpeg = NEEDS_STATIC_FFMPEG
    needs_lapse = _needs_lapse_download()

    # Fast path: check if static_ffmpeg executables are already cached on disk
    if needs_ffmpeg:
        try:
            import static_ffmpeg
            from static_ffmpeg import run

            platform_dir = run.get_platform_dir()
            if platform.system() == "Windows":
                ffmpeg_path = os.path.join(platform_dir, "ffmpeg.exe")
                ffprobe_path = os.path.join(platform_dir, "ffprobe.exe")
            else:
                ffmpeg_path = os.path.join(platform_dir, "ffmpeg")
                ffprobe_path = os.path.join(platform_dir, "ffprobe")

            if os.path.isfile(ffmpeg_path) and os.path.isfile(ffprobe_path):
                static_ffmpeg.add_paths()
                logger.info(f"Using static_ffmpeg (module): {ffmpeg_path}")
                needs_ffmpeg = False
        except ImportError as e:
            logger.error(f"static_ffmpeg not installed: {e}")
            if callback:
                callback(False)
            return False
        except Exception as e:
            logger.debug(f"Error checking for static_ffmpeg: {e}")

    # Nothing to download — everything is already present
    if not needs_ffmpeg and not needs_lapse:
        if not NEEDS_STATIC_FFMPEG:
            logger.info(f"Using bundled FFmpeg: {FFMPEG_EXECUTABLE}")
        if callback:
            callback(True)
        return True

    # --- Show combined download dialog ---
    from PyQt6.QtCore import QThread

    class DownloadThread(QThread):
        """Background thread that downloads missing dependencies sequentially."""

        def __init__(self, signals, do_ffmpeg, do_lapse):
            super().__init__()
            self.signals = signals
            self.do_ffmpeg = do_ffmpeg
            self.do_lapse = do_lapse

        def run(self):
            errors = []  # list of [component, error_msg]

            # --- FFmpeg ---
            if self.do_ffmpeg:
                self.signals.status.emit(texts.DOWNLOADING_FFMPEG_FIRST_RUN)
                self.signals.progress.emit(-1)
                try:
                    import static_ffmpeg
                    from static_ffmpeg import run as ffmpeg_run

                    platform_dir = ffmpeg_run.get_platform_dir()
                    if platform.system() == "Windows":
                        ffmpeg_path = os.path.join(platform_dir, "ffmpeg.exe")
                        ffprobe_path = os.path.join(platform_dir, "ffprobe.exe")
                    else:
                        ffmpeg_path = os.path.join(platform_dir, "ffmpeg")
                        ffprobe_path = os.path.join(platform_dir, "ffprobe")

                    # Remove stale .crumb so static_ffmpeg re-downloads if binaries are missing
                    if not os.path.isfile(ffmpeg_path) or not os.path.isfile(ffprobe_path):
                        crumb_file = os.path.join(platform_dir, "installed.crumb")
                        if os.path.exists(crumb_file):
                            try:
                                os.remove(crumb_file)
                                logger.info("Removed installed.crumb to force re-download")
                            except OSError as e:
                                logger.warning(f"Could not remove installed.crumb: {e}")

                    orig_download_file = getattr(ffmpeg_run, "download_file", None)

                    def _download_with_progress(url, local_path):
                        timeout = getattr(ffmpeg_run, "TIMEOUT", 600)
                        part_path = local_path + ".part"
                        try:
                            with requests.get(url, stream=True, timeout=timeout) as req:
                                req.raise_for_status()
                                try:
                                    total = int(req.headers.get("content-length") or 0)
                                except (AttributeError, TypeError, ValueError):
                                    total = 0
                                downloaded = 0
                                last_pct = -1
                                self.signals.progress.emit(0 if total > 0 else -1)
                                with open(part_path, "wb") as f:
                                    for chunk in req.iter_content(chunk_size=262144):
                                        if not chunk:
                                            continue
                                        f.write(chunk)
                                        downloaded += len(chunk)
                                        if total > 0:
                                            pct = min(100, int(downloaded * 100 / total))
                                            if pct != last_pct:
                                                last_pct = pct
                                                self.signals.progress.emit(pct)
                                if total > 0 and downloaded < total:
                                    raise RuntimeError(
                                        f"Incomplete FFmpeg download: received {downloaded} of {total} bytes"
                                    )
                                if total <= 0:
                                    self.signals.progress.emit(100)
                            os.replace(part_path, local_path)
                        except Exception:
                            if os.path.exists(part_path):
                                os.unlink(part_path)
                            raise
                        self.signals.progress.emit(-1)  # Extraction phase
                        return local_path

                    try:
                        if callable(orig_download_file):
                            ffmpeg_run.download_file = _download_with_progress
                        ffmpeg_path, ffprobe_path = (
                            ffmpeg_run.get_or_fetch_platform_executables_else_raise()
                        )
                    finally:
                        if callable(orig_download_file):
                            ffmpeg_run.download_file = orig_download_file

                    if not os.path.isfile(ffmpeg_path) or not os.path.isfile(ffprobe_path):
                        errors.append(["ffmpeg", "FFmpeg download failed — files not found after download"])
                    else:
                        static_ffmpeg.add_paths()
                        logger.info(f"Using static_ffmpeg (downloaded): {ffmpeg_path}")
                except ImportError as e:
                    errors.append(["ffmpeg", f"static_ffmpeg not installed: {e}"])
                except Exception as e:
                    errors.append(["ffmpeg", str(e)])

            # --- lapse ---
            if self.do_lapse:
                self.signals.status.emit(texts.DOWNLOADING_LAPSE_FIRST_RUN)
                try:
                    from resources import lapse_download

                    downloaded = lapse_download.download(
                        progress_cb=self.signals.progress.emit
                    )
                    if downloaded and os.path.isfile(downloaded):
                        logger.info(f"Using lapse (downloaded): {downloaded}")
                    else:
                        errors.append(["lapse", "lapse download failed — binary not found after download"])
                except Exception as e:
                    errors.append(["lapse", str(e)])

            self.signals.finished.emit(len(errors) == 0, json.dumps(errors))

    # Choose dialog title based on what's being downloaded
    if needs_ffmpeg and needs_lapse:
        dialog_title = texts.DOWNLOADING_DEPENDENCIES
    elif needs_ffmpeg:
        dialog_title = texts.DOWNLOADING_FFMPEG
    else:
        dialog_title = texts.DOWNLOADING_LAPSE

    initial_text = (
        texts.DOWNLOADING_FFMPEG_FIRST_RUN if needs_ffmpeg else texts.DOWNLOADING_LAPSE_FIRST_RUN
    )
    dialog, label, _progress_bar, set_progress = _create_download_dialog(
        parent, dialog_title, initial_text
    )

    # Wire up signals
    dl_signals = DownloadSignals(dialog)
    dialog._signals = dl_signals
    thread = DownloadThread(dl_signals, needs_ffmpeg, needs_lapse)

    def on_status(msg):
        label.setText(msg)

    def on_finished(success, error_data):
        dialog.finish_and_close()
        try:
            errors = json.loads(error_data)
        except Exception:
            errors = []

        for component, error_msg in errors:
            if component == "ffmpeg":
                logger.error(f"FFmpeg download failed: {error_msg}")
                QMessageBox.warning(
                    parent,
                    texts.DOWNLOADING_FFMPEG,
                    texts.FFMPEG_DOWNLOAD_FAILED.format(error=error_msg),
                )
            elif component == "lapse":
                logger.error(f"lapse download failed: {error_msg}")
                QMessageBox.warning(
                    parent,
                    texts.DOWNLOADING_LAPSE,
                    texts.LAPSE_DOWNLOAD_FAILED.format(error=error_msg),
                )

        if callback:
            callback(success)

    dl_signals.status.connect(on_status)
    dl_signals.progress.connect(set_progress)
    dl_signals.finished.connect(on_finished)

    thread.start()

    # Show dialog (blocks until download completes)
    dialog.exec()

    # Wait for thread to finish if it's still running
    if thread.isRunning():
        thread.wait()

    return True



def check_file_readable(file_path: str) -> tuple[bool, str]:
    """Check if a file exists and can be opened for reading.

    Returns:
        tuple of (is_readable, error_message)
    """
    if not file_path:
        return False, str(texts.NO_FILE_PATH_PROVIDED)
    from constants import is_remote_url

    if is_remote_url(file_path):
        return True, ""
    if not os.path.exists(file_path):
        return False, f"{texts.FILE_DOES_NOT_EXIST} ({file_path})"
    try:
        with open(file_path, "rb") as f:
            f.read(1)
        return True, ""
    except Exception as e:
        return False, str(e)


def check_file_writable(file_path: str) -> tuple[bool, str]:
    """Check if a file can be opened for writing or created in its directory.

    Returns:
        tuple of (is_writable, error_message)
    """
    if not file_path:
        return False, str(texts.NO_FILE_PATH_PROVIDED)
    if os.path.exists(file_path):
        try:
            # Check if existing file is writable without truncating
            with open(file_path, "a+b") as f:
                pass
            return True, ""
        except Exception as e:
            return False, str(e)
    else:
        parent_dir = os.path.dirname(os.path.abspath(file_path))
        if not os.path.exists(parent_dir):
            try:
                os.makedirs(parent_dir, exist_ok=True)
            except Exception as e:
                return False, str(e)
        try:
            fd, tmp_file = tempfile.mkstemp(dir=parent_dir, prefix=".test_write_")
            os.close(fd)
            if os.path.exists(tmp_file):
                os.remove(tmp_file)
            return True, ""
        except Exception as e:
            return False, str(e)


def check_pgs_subtitles_usable(reference: str) -> tuple[bool, str]:
    """Check if the reference file contains usable PGS subtitles.

    Fast check (~10ms) that inspects container stream headers via ffprobe.

    Returns:
        tuple of (is_usable, message_or_reason)
    """
    from constants import is_remote_url, FFPROBE_EXECUTABLE

    if not reference or is_remote_url(reference):
        return False, "Remote URLs or empty paths do not support PGS timing extraction"

    if not os.path.exists(reference):
        return False, "Reference file does not exist"

    try:
        from ffsubsync.speech_transformers import find_pgs_stream

        ffmpeg_dir = (os.path.dirname(FFPROBE_EXECUTABLE) or None) if FFPROBE_EXECUTABLE else None
        stream = find_pgs_stream(reference, ffmpeg_path=ffmpeg_dir)
        if not stream:
            return False, "No PGS (hdmv_pgs_subtitle) subtitle stream found"

        return True, f"Detected PGS stream {stream}"
    except Exception as e:
        return False, f"PGS probe check failed: {e}"


def _accumulate_pgs_packet(
    pts_str,
    dur_str,
    size_str,
    results: list[tuple[float, float]],
    current_start: Optional[float],
) -> tuple[Optional[float], Optional[float]]:
    """Accumulate a single PGS packet into cue (start, end) intervals.

    Handles both duration-bearing packets and Matroska Show/Clear pairs.
    Returns (updated_current_start, parsed_pts_or_None).
    """
    if pts_str is None or size_str is None:
        return current_start, None
    try:
        pts = float(pts_str)
        size = int(size_str)
        dur = float(dur_str) if dur_str not in (None, "N/A", "") else None
    except (ValueError, TypeError):
        return current_start, None

    if dur is not None and size > 50:
        results.append((pts, pts + dur))
        current_start = None
    elif size > 50:
        if current_start is not None and pts > current_start:
            results.append((current_start, min(pts, current_start + 7.0)))
        current_start = pts
    else:
        # Clear packet (size <= 50)
        if current_start is not None and pts > current_start:
            results.append((current_start, pts))
            current_start = None

    return current_start, pts


def extract_pgs_packet_timings(
    fname: str,
    stream: str,
    ffprobe_cmd: str,
    *,
    duration_sec: Optional[float] = None,
    progress_cb=None,
    is_cancelled=None,
    process_holder: Optional[dict] = None,
) -> Optional[list[tuple[float, float]]]:
    """Extract (start_sec, end_sec) cue intervals from a PGS stream via ffprobe.

    Handles both duration-bearing packets and standard Matroska Show/Clear pairs.
    Streams CSV lines incrementally when progress/cancellation hooks are supplied
    and ffmpeg.probe is not monkeypatched.
    """
    import ffmpeg

    probe_stream = stream[2:] if stream.startswith("0:") else stream
    results: list[tuple[float, float]] = []
    current_start: Optional[float] = None

    use_streaming = (
        (progress_cb is not None or is_cancelled is not None or process_holder is not None)
        and getattr(ffmpeg.probe, "__module__", "") == "ffmpeg._probe"
    )

    if use_streaming:
        cmd = [
            ffprobe_cmd,
            "-v",
            "error",
            "-show_packets",
            "-select_streams",
            probe_stream,
            "-show_entries",
            "packet=pts_time,duration_time,size",
            "-of",
            "csv=p=0",
            fname,
        ]
        proc = None
        last_pct = -1
        try:
            proc = create_process(cmd)
            if process_holder is not None:
                process_holder["process"] = proc
            if proc.stdout is not None:
                for raw_line in proc.stdout:
                    if is_cancelled and is_cancelled():
                        terminate_process_safely(proc)
                        return None
                    line = (
                        raw_line.decode("utf-8", errors="replace").strip()
                        if isinstance(raw_line, bytes)
                        else str(raw_line).strip()
                    )
                    if not line:
                        continue
                    parts = line.split(",")
                    if len(parts) < 3:
                        continue
                    current_start, pts = _accumulate_pgs_packet(
                        parts[0].strip(),
                        parts[1].strip(),
                        parts[2].strip(),
                        results,
                        current_start,
                    )
                    if (
                        pts is not None
                        and progress_cb
                        and duration_sec
                        and duration_sec > 0
                    ):
                        pct = min(99, max(0, int((pts / duration_sec) * 100)))
                        if pct > last_pct:
                            last_pct = pct
                            progress_cb(float(pct))
            if proc.stdout is not None:
                proc.stdout.close()
            proc.wait()
            if is_cancelled and is_cancelled():
                return None
            if progress_cb and results:
                progress_cb(100.0)
        except Exception:
            if proc is not None and proc.poll() is None:
                terminate_process_safely(proc)
            return None
        finally:
            if process_holder is not None and process_holder.get("process") is proc:
                process_holder["process"] = None
    else:
        try:
            probe_data = ffmpeg.probe(
                fname,
                cmd=ffprobe_cmd,
                show_packets=None,
                select_streams=probe_stream,
                show_entries="packet=pts_time,duration_time,size",
            )
        except Exception:
            return None

        for packet in probe_data.get("packets", []):
            current_start, _ = _accumulate_pgs_packet(
                packet.get("pts_time"),
                packet.get("duration_time"),
                packet.get("size"),
                results,
                current_start,
            )

    if current_start is not None:
        results.append((current_start, current_start + 3.0))

    return results if results else None


def _format_srt_timestamp(seconds: float) -> str:
    """Format seconds as an SRT timestamp (HH:MM:SS,mmm)."""
    total_ms = max(0, int(round(float(seconds) * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def extract_pgs_timings_to_srt(
    reference: str,
    *,
    stream: Optional[str] = None,
    min_cues: int = 1,
    duration_sec: Optional[float] = None,
    progress_cb=None,
    is_cancelled=None,
    process_holder: Optional[dict] = None,
) -> tuple[Optional[str], str, int]:
    """Extract PGS subtitle packet timings from a video into a temporary SRT file.

    Avoids OCR by writing placeholder text with the exact PGS cue timestamps so
    timing-based sync engines (such as alass and LAPSE) can align against them.

    Returns:
        tuple of (temp_srt_path_or_None, reason_or_stream_info, cue_count)
    """
    from constants import is_remote_url, FFPROBE_EXECUTABLE

    if is_cancelled and is_cancelled():
        return None, "Cancelled", 0

    if not reference or is_remote_url(reference):
        return None, "Remote URLs or empty paths do not support PGS timing extraction", 0

    if not os.path.exists(reference):
        return None, "Reference file does not exist", 0

    try:
        from ffsubsync.speech_transformers import find_pgs_stream
        from ffsubsync.ffmpeg_utils import ffmpeg_bin_path

        ffmpeg_dir = (os.path.dirname(FFPROBE_EXECUTABLE) or None) if FFPROBE_EXECUTABLE else None
        if not stream:
            stream = find_pgs_stream(reference, ffmpeg_path=ffmpeg_dir)
        if not stream:
            return None, "No PGS (hdmv_pgs_subtitle) subtitle stream found", 0

        ffprobe_cmd = ffmpeg_bin_path("ffprobe", False, ffmpeg_resources_path=ffmpeg_dir)
        timings = extract_pgs_packet_timings(
            reference,
            stream,
            ffprobe_cmd,
            duration_sec=duration_sec,
            progress_cb=progress_cb,
            is_cancelled=is_cancelled,
            process_holder=process_holder,
        )
        if is_cancelled and is_cancelled():
            return None, "Cancelled", 0
        if not timings:
            return None, f"No usable PGS timing packets in stream {stream}", 0

        if len(timings) < min_cues:
            return (
                None,
                f"Only {len(timings)} PGS cues in stream {stream} (minimum {min_cues} required)",
                len(timings),
            )

        tmp_path = None
        try:
            temp_dir = get_logs_directory()
            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix=".srt",
                prefix="autosubsync_pgs_",
                dir=temp_dir,
                encoding="utf-8",
                delete=False,
            ) as tmp:
                tmp_path = tmp.name
                for idx, (start_sec, end_sec) in enumerate(timings, 1):
                    s = max(0.0, float(start_sec))
                    e = max(float(end_sec), s + 0.05)
                    tmp.write(
                        f"{idx}\n"
                        f"{_format_srt_timestamp(s)} --> {_format_srt_timestamp(e)}\n"
                        "PGS\n\n"
                    )
        except Exception:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            raise

        return tmp_path, f"Detected PGS stream {stream}", len(timings)
    except Exception as e:
        return None, f"PGS timing extraction failed: {e}", 0


def _is_lapse_cache_file(filename):
    """Return True if filename matches a cache file created by lapse (.spans, .words, or .spans.tmp)."""
    return (
        filename.endswith(".spans")
        or (".spans." in filename and filename.endswith(".words"))
        or filename.endswith(".spans.tmp")
    )


def _get_system_lapse_cache_directories():
    """Return non-portable OS cache directories where lapse stores its cache files."""
    import sys

    candidates = []
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(os.path.join(local_app_data, "lapse", "cache"))
        user_profile = os.environ.get("USERPROFILE")
        if user_profile:
            candidates.append(os.path.join(user_profile, ".cache", "lapse"))
        if not candidates:
            candidates.append(
                os.path.join(os.path.expanduser("~"), ".cache", "lapse")
            )
    else:
        xdg_cache = os.environ.get("XDG_CACHE_HOME")
        if xdg_cache:
            candidates.append(os.path.join(xdg_cache, "lapse"))
        candidates.append(os.path.join(os.path.expanduser("~"), ".cache", "lapse"))

    seen = set()
    unique = []
    for path in candidates:
        norm = os.path.normpath(path)
        if norm not in seen:
            seen.add(norm)
            unique.append(norm)
    return unique


def get_lapse_cache_directories():
    """Return candidate directories where lapse stores its cache files.

    Mirrors cache_dir() in Schwponaco-org/lapse engine/main.cpp:
    - Portable mode: <portable_dir>/cache/lapse (plus explicit LAPSE_CACHE)
    - LAPSE_CACHE (explicit override)
    - Windows: %LOCALAPPDATA%/lapse/cache, then %USERPROFILE%/.cache/lapse
    - Linux/macOS: $XDG_CACHE_HOME/lapse, then ~/.cache/lapse
    """
    candidates = []
    lapse_cache_env = os.environ.get("LAPSE_CACHE")
    if lapse_cache_env:
        candidates.append(lapse_cache_env)

    if is_portable_mode():
        portable_cache = get_portable_lapse_cache_dir()
        if portable_cache:
            candidates.append(portable_cache)
    else:
        candidates.extend(_get_system_lapse_cache_directories())

    seen = set()
    unique = []
    for path in candidates:
        norm = os.path.normpath(path)
        if norm not in seen:
            seen.add(norm)
            unique.append(norm)
    return unique


def count_lapse_cache_files():
    """Return the number of cache files (.spans / .words) currently stored by lapse."""
    count = 0
    for cache_dir in get_lapse_cache_directories():
        if not os.path.isdir(cache_dir):
            continue
        try:
            with os.scandir(cache_dir) as entries:
                count += sum(
                    1
                    for entry in entries
                    if entry.is_file() and _is_lapse_cache_file(entry.name)
                )
        except OSError:
            pass
    return count


def clear_lapse_cache():
    """Delete all cache files (.spans / .words / .spans.tmp) stored by lapse and return deleted count."""
    deleted = 0
    for cache_dir in get_lapse_cache_directories():
        if not os.path.isdir(cache_dir):
            continue
        try:
            with os.scandir(cache_dir) as entries:
                for entry in entries:
                    if entry.is_file() and _is_lapse_cache_file(entry.name):
                        try:
                            os.remove(entry.path)
                            deleted += 1
                        except OSError as e:
                            logger.warning("Failed to remove lapse cache file %s: %s", entry.path, e)
        except OSError as e:
            logger.warning("Failed to scan lapse cache dir %s: %s", cache_dir, e)
    return deleted


def open_lapse_cache_directory(parent=None):
    """Open the directory where lapse stores its cache files."""
    candidates = get_lapse_cache_directories()
    target_dir = None

    for cache_dir in candidates:
        if os.path.isdir(cache_dir):
            try:
                with os.scandir(cache_dir) as entries:
                    if any(
                        entry.is_file() and _is_lapse_cache_file(entry.name)
                        for entry in entries
                    ):
                        target_dir = cache_dir
                        break
            except OSError:
                pass
            if target_dir is None:
                target_dir = cache_dir

    if target_dir is None:
        target_dir = candidates[0] if candidates else os.path.join(os.path.expanduser("~"), ".cache", "lapse")
        os.makedirs(target_dir, exist_ok=True)

    open_folder(target_dir, parent)


def _set_windows_always_on_top(win_id, enabled):
    """Toggle HWND_TOPMOST on Windows without recreating the window."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL

    hwnd = wintypes.HWND(int(win_id))
    hwnd_insert_after = wintypes.HWND(-1 if enabled else -2)
    flags = 0x0001 | 0x0002 | 0x0010  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
    return bool(user32.SetWindowPos(hwnd, hwnd_insert_after, 0, 0, 0, 0, flags))


def _set_macos_always_on_top(window, enabled):
    """Toggle floating window level on macOS without recreating the widget."""
    import ctypes
    import ctypes.util

    objc_path = ctypes.util.find_library("objc") or "/usr/lib/libobjc.A.dylib"
    objc = ctypes.cdll.LoadLibrary(objc_path)
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = ctypes.c_void_p

    msg_send_addr = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
    get_window_msg = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
        msg_send_addr
    )
    set_level_msg = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long)(
        msg_send_addr
    )

    ns_view = ctypes.c_void_p(int(window.winId()))
    ns_window = get_window_msg(ns_view, objc.sel_registerName(b"window"))
    if not ns_window:
        return False

    # NSFloatingWindowLevel = 3, NSNormalWindowLevel = 0
    set_level_msg(ns_window, objc.sel_registerName(b"setLevel:"), 3 if enabled else 0)
    return True


def _set_x11_always_on_top(win_id, enabled):
    """Send _NET_WM_STATE_ABOVE EWMH ClientMessage on X11/XWayland without recreating the window."""
    import ctypes
    import ctypes.util

    x11_path = ctypes.util.find_library("X11")
    if not x11_path:
        return False
    x11 = ctypes.cdll.LoadLibrary(x11_path)

    class _XClientMessageEvent(ctypes.Structure):
        _fields_ = [
            ("type", ctypes.c_int),
            ("serial", ctypes.c_ulong),
            ("send_event", ctypes.c_int),
            ("display", ctypes.c_void_p),
            ("window", ctypes.c_ulong),
            ("message_type", ctypes.c_ulong),
            ("format", ctypes.c_int),
            ("data", ctypes.c_long * 5),
        ]

    class _XEvent(ctypes.Union):
        _fields_ = [
            ("type", ctypes.c_int),
            ("xclient", _XClientMessageEvent),
            ("pad", ctypes.c_long * 24),
        ]

    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x11.XInternAtom.restype = ctypes.c_ulong
    x11.XSendEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_long,
        ctypes.POINTER(_XEvent),
    ]
    x11.XFlush.argtypes = [ctypes.c_void_p]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]

    dpy = x11.XOpenDisplay(None)
    if not dpy:
        return False
    try:
        root = x11.XDefaultRootWindow(dpy)
        wm_state = x11.XInternAtom(dpy, b"_NET_WM_STATE", 0)
        above = x11.XInternAtom(dpy, b"_NET_WM_STATE_ABOVE", 0)
        ev = _XEvent()
        ev.xclient.type = 33  # ClientMessage
        ev.xclient.display = dpy
        ev.xclient.window = int(win_id)
        ev.xclient.message_type = wm_state
        ev.xclient.format = 32
        ev.xclient.data[0] = 1 if enabled else 0  # _NET_WM_STATE_ADD / _REMOVE
        ev.xclient.data[1] = above
        ev.xclient.data[2] = 0
        ev.xclient.data[3] = 1  # source indication: normal application
        ev.xclient.data[4] = 0
        # SubstructureRedirectMask | SubstructureNotifyMask
        sent = x11.XSendEvent(dpy, root, 0, (1 << 20) | (1 << 19), ctypes.byref(ev))
        x11.XFlush(dpy)
        return bool(sent)
    finally:
        x11.XCloseDisplay(dpy)


def _set_kwin_always_on_top(pid, title, enabled):
    """Toggle KWin keepAbove on KDE Wayland/X11 via a transient KWin script."""
    import json
    import re
    import shutil
    import subprocess
    import tempfile

    qdbus_bin = shutil.which("qdbus6") or shutil.which("qdbus")
    gdbus_bin = shutil.which("gdbus")
    if not qdbus_bin and not gdbus_bin:
        return False

    state_literal = "true" if enabled else "false"
    title_literal = json.dumps(title or "")
    js = (
        'var wins = typeof workspace.windowList === "function" '
        "? workspace.windowList() : workspace.clientList();\n"
        "var matched = false;\n"
        "for (var i = 0; i < wins.length; i++) {\n"
        "    var w = wins[i];\n"
        f"    if (w.pid === {int(pid)} && !w.popupWindow && (w.normalWindow || w.caption === {title_literal})) {{\n"
        f"        w.keepAbove = {state_literal};\n"
        "        matched = true;\n"
        "    }\n"
        "}\n"
        f"if (!matched && {title_literal}) {{\n"
        "    for (var i = 0; i < wins.length; i++) {\n"
        f"        if (!wins[i].popupWindow && wins[i].caption === {title_literal}) {{\n"
        f"            wins[i].keepAbove = {state_literal};\n"
        "        }\n"
        "    }\n"
        "}\n"
    )

    plugin = f"autosubsync_keepabove_{int(pid)}"
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as f:
            f.write(js)
            tmp_path = f.name

        if qdbus_bin:
            r1 = subprocess.run(
                [qdbus_bin, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.loadScript", tmp_path, plugin],
                capture_output=True,
                text=True,
                timeout=2,
            )
            if r1.returncode != 0:
                return False
            sid = r1.stdout.strip()
            if sid and sid.lstrip("-").isdigit() and int(sid) >= 0:
                subprocess.run(
                    [qdbus_bin, "org.kde.KWin", f"/Scripting/Script{sid}", "org.kde.kwin.Script.run"],
                    capture_output=True,
                    text=True,
                    timeout=2,
                )
            else:
                subprocess.run(
                    [qdbus_bin, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.start"],
                    capture_output=True,
                    text=True,
                    timeout=2,
                )
            subprocess.run(
                [qdbus_bin, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", plugin],
                capture_output=True,
                text=True,
                timeout=2,
            )
            return True

        r1 = subprocess.run(
            [
                gdbus_bin, "call", "--session",
                "--dest", "org.kde.KWin",
                "--object-path", "/Scripting",
                "--method", "org.kde.kwin.Scripting.loadScript",
                tmp_path, plugin,
            ],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if r1.returncode != 0:
            return False
        m = re.search(r"(-?\d+)", r1.stdout)
        if m and int(m.group(1)) >= 0:
            subprocess.run(
                [
                    gdbus_bin, "call", "--session",
                    "--dest", "org.kde.KWin",
                    "--object-path", f"/Scripting/Script{m.group(1)}",
                    "--method", "org.kde.kwin.Script.run",
                ],
                capture_output=True,
                text=True,
                timeout=2,
            )
        else:
            subprocess.run(
                [
                    gdbus_bin, "call", "--session",
                    "--dest", "org.kde.KWin",
                    "--object-path", "/Scripting",
                    "--method", "org.kde.kwin.Scripting.start",
                ],
                capture_output=True,
                text=True,
                timeout=2,
            )
        subprocess.run(
            [
                gdbus_bin, "call", "--session",
                "--dest", "org.kde.KWin",
                "--object-path", "/Scripting",
                "--method", "org.kde.kwin.Scripting.unloadScript",
                plugin,
            ],
            capture_output=True,
            text=True,
            timeout=2,
        )
        return True
    except Exception:
        return False
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _set_wayland_always_on_top(pid, title, enabled):
    """Apply always-on-top on supported Wayland compositors without recreating the surface."""
    import shutil
    import subprocess

    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    if "kde" in desktop or os.environ.get("KDE_FULL_SESSION") or shutil.which("qdbus6") or shutil.which("qdbus"):
        if _set_kwin_always_on_top(pid, title, enabled):
            return True

    if os.environ.get("SWAYSOCK") and shutil.which("swaymsg"):
        try:
            state = "enable" if enabled else "disable"
            res = subprocess.run(
                ["swaymsg", f"[pid={int(pid)}]", "sticky", state],
                capture_output=True,
                text=True,
                timeout=2,
            )
            if res.returncode == 0:
                return True
        except Exception:
            pass

    return False


def set_window_always_on_top(window, enabled):
    """Set or clear always-on-top across Windows, macOS, X11, and Wayland without reopening visible windows."""
    import sys
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QGuiApplication

    enabled = bool(enabled)
    was_visible = bool(window.isVisible())
    platform_name = (QGuiApplication.platformName() or "").lower()

    if not was_visible:
        window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        return True

    if sys.platform == "win32":
        try:
            if _set_windows_always_on_top(window.winId(), enabled):
                return True
        except Exception as e:
            logger.debug("Windows SetWindowPos always-on-top failed: %s", e)

    if sys.platform == "darwin":
        try:
            if _set_macos_always_on_top(window, enabled):
                return True
        except Exception as e:
            logger.debug("macOS setLevel always-on-top failed: %s", e)
        handle = window.windowHandle()
        if handle is not None:
            handle.setFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
            return True

    if platform_name == "xcb":
        try:
            if _set_x11_always_on_top(window.winId(), enabled):
                return True
        except Exception as e:
            logger.debug("X11 _NET_WM_STATE_ABOVE failed: %s", e)

    if platform_name == "wayland":
        ok = _set_wayland_always_on_top(os.getpid(), window.windowTitle(), enabled)
        if not ok:
            logger.warning(
                "Current Wayland compositor does not allow programmatic always-on-top."
            )
        # Never call setWindowFlag on a live Wayland QWidget: Qt destroys and reopens the window
        # while the compositor still ignores WindowStaysOnTopHint.
        return ok

    # Offscreen tests or non-Wayland fallback
    window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
    if was_visible:
        window.show()
        if enabled:
            window.raise_()
    return True
