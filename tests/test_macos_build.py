"""The macOS runner version must not silently raise the Intel app's target."""

import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def _install(monkeypatch, system, machine, use_uv=True):
    # build.py adjusts cwd and sys.path and shares its name with a PyPI package.
    root = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(root)
    monkeypatch.setattr(sys, "path", [str(root), *sys.path])
    spec = importlib.util.spec_from_file_location("assy_build", root / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    calls = []

    def run(cmd, *, text, env=None):
        calls.append((cmd, env))
        return SimpleNamespace(returncode=0)

    build.USE_UV = use_uv
    build.UV_PATH = "uv"
    build.IS_MACOS = system == "Darwin"
    build.IS_WINDOWS = system == "Windows"
    build.platform = SimpleNamespace(machine=lambda: machine)
    build.subprocess = SimpleNamespace(run=run)
    build.get_venv_python = lambda: "python"
    build.install_requirements()
    return calls


def test_intel_release_selects_ventura_wheels(monkeypatch):
    monkeypatch.delenv("MACOSX_DEPLOYMENT_TARGET", raising=False)
    calls = _install(monkeypatch, "Darwin", "x86_64")
    for args, env in calls:
        assert args[args.index("--python-platform") + 1] == "x86_64-apple-darwin"
        assert env["MACOSX_DEPLOYMENT_TARGET"] == "13.4"
    assert "MACOSX_DEPLOYMENT_TARGET" not in os.environ
    (requirements, _), (soundfile, _) = calls
    assert ".[dev]" in requirements
    binary = {requirements[i + 1] for i, arg in enumerate(requirements) if arg == "--only-binary"}
    assert binary == {"PyQt6", "numpy"}
    assert "--force-reinstall" in soundfile


def test_explicit_deployment_target_is_respected(monkeypatch):
    monkeypatch.setenv("MACOSX_DEPLOYMENT_TARGET", "14.4")
    for _, env in _install(monkeypatch, "Darwin", "amd64"):
        assert env["MACOSX_DEPLOYMENT_TARGET"] == "14.4"


@pytest.mark.parametrize("system,machine,use_uv", [
    ("Darwin", "arm64", True), ("Linux", "x86_64", True),
    ("Windows", "AMD64", True), ("Darwin", "x86_64", False),
])
def test_other_installs_keep_native_resolution(monkeypatch, system, machine, use_uv):
    for args, env in _install(monkeypatch, system, machine, use_uv):
        assert "--python-platform" not in args
        assert "--only-binary" not in args
        assert env is None
