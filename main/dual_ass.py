"""Create a separate ASS file from two independently timed subtitle tracks."""

from itertools import count
from pathlib import Path

import pysubs2

from utils import detect_encoding


def _add_track(dual, source, style, alignment):
    if Path(source).suffix.lower() not in {".srt", ".ass", ".ssa", ".vtt"}:
        raise ValueError(f"Expected SRT, ASS, SSA or WebVTT text subtitles: {source}")
    subtitles = pysubs2.load(str(source), encoding=detect_encoding(source) or "utf-8")
    dual.styles[style] = pysubs2.SSAStyle(
        alignment=alignment, fontsize=40, marginv=36, marginl=36, marginr=36
    )
    before = len(dual)
    for original in subtitles:
        if original.is_comment or original.is_drawing or original.end <= original.start:
            continue
        # Drop inline positioning and style resets that could move a cue to
        # the other track. Keep line breaks and each language's own timing.
        text = original.plaintext
        if not text.strip():
            continue
        cue = pysubs2.SSAEvent(start=original.start, end=original.end, style=style)
        cue.plaintext = text
        dual.append(cue)
    if len(dual) == before:
        raise ValueError(f"No text cues in {source}")


def write_dual_ass(reference, synced):
    """Save a UTF-8 ASS beside the normal output without replacing existing files."""
    dual = pysubs2.SSAFile()
    dual.info.update(PlayResX="1280", PlayResY="720")
    _add_track(dual, reference, "Reference", pysubs2.Alignment.TOP_CENTER)
    _add_track(dual, synced, "Synced", pysubs2.Alignment.BOTTOM_CENTER)
    dual.sort()
    data = dual.to_string("ass")
    for number in count(1):
        suffix = ".dual.ass" if number == 1 else f".dual.{number}.ass"
        path = Path(synced).with_suffix(suffix)
        try:
            stream = path.open("x", encoding="utf-8-sig")
        except FileExistsError:
            continue
        try:
            with stream:
                stream.write(data)
        except OSError:
            path.unlink(missing_ok=True)
            raise
        return str(path)
