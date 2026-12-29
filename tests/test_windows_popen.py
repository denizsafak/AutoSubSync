"""Regression tests for the Windows CLI wrappers (#77)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

MAIN = Path(__file__).resolve().parents[1] / "main"
sys.path.insert(0, str(MAIN))


@pytest.mark.parametrize("module", ["call_ffsubsync", "call_autosubsync"])
def test_import_keeps_popen_subclassable(module):
    # Test in a fresh interpreter so neither import order nor module caching
    # can mask a change to the process-wide subprocess module.
    code = f"""
import subprocess
original = subprocess.Popen
import {module}
class Child(subprocess.Popen):
    pass
assert subprocess.Popen is original
"""
    subprocess.run([sys.executable, "-c", code], cwd=MAIN, check=True)


def test_ffsubsync_can_subclass_popen_and_restores_it_on_error(monkeypatch):
    import call_ffsubsync

    original = subprocess.Popen

    def load():
        class Child(subprocess.Popen):
            pass

        assert issubclass(Child, original)
        if os.name != "nt":
            assert subprocess.Popen is original
        with Child([sys.executable, "-c", "print(42)"], stdout=subprocess.PIPE) as proc:
            assert proc.communicate()[0].strip() == b"42"
        raise RuntimeError("engine unavailable")

    monkeypatch.setattr(call_ffsubsync, "_load_ffsubsync", load)
    with pytest.raises(RuntimeError, match="engine unavailable"):
        call_ffsubsync.cli_entry([])
    assert subprocess.Popen is original


def test_windows_creation_flags(monkeypatch):
    import compat

    class Recorder:
        def __init__(self, *args, **kwargs):
            self.flags = args[13] if len(args) > 13 else kwargs["creationflags"]

    monkeypatch.setattr(compat.platform, "system", lambda: "Windows")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(subprocess, "Popen", Recorder)
    with compat.windowless_subprocesses():
        assert subprocess.Popen([]).flags == 0x08000000
        assert subprocess.Popen([], creationflags=0x200).flags == 0x08000200
        assert subprocess.Popen(*([None] * 13), 0x200).flags == 0x08000200
    assert subprocess.Popen is Recorder
