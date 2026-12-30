import os
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(
    0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main"))
)

import constants
import sync_core


class TestMacOSBundledAlass(unittest.TestCase):
    def test_bundled_macos_alass_binaries_exist_and_are_executable(self):
        alass_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "main", "resources", "alass-bin")
        )
        for name in ("alass-macos-arm64", "alass-macos-amd64"):
            path = os.path.join(alass_dir, name)
            self.assertTrue(os.path.isfile(path), f"Missing {path}")
            self.assertGreater(os.path.getsize(path), 0)
            if os.name != "nt":
                self.assertTrue(os.access(path, os.X_OK), f"Not executable: {path}")

    def test_macos_alass_executable_selects_matching_arch(self):
        with patch.object(constants.platform, "machine", return_value="arm64"):
            exe = constants._get_macos_alass_executable()
            self.assertTrue(exe.endswith("alass-macos-arm64"))
            self.assertTrue(os.path.isfile(exe))

        with patch.object(constants.platform, "machine", return_value="x86_64"):
            exe = constants._get_macos_alass_executable()
            self.assertTrue(exe.endswith("alass-macos-amd64"))
            self.assertTrue(os.path.isfile(exe))

    def test_macos_alass_executable_falls_back_to_path_when_missing(self):
        with (
            patch.object(constants.platform, "machine", return_value="arm64"),
            patch.object(constants, "get_resource_path", return_value="/nonexistent/alass-macos-arm64"),
        ):
            self.assertEqual(constants._get_macos_alass_executable(), "alass-cli")

    def test_run_sync_adds_execute_permission_for_bundled_alass(self):
        if os.name == "nt":
            self.skipTest("POSIX permissions only")
        with tempfile.TemporaryDirectory() as tmp:
            fake_alass = os.path.join(tmp, "alass-macos-arm64")
            with open(fake_alass, "wb") as f:
                f.write(b"#!/bin/sh\n")
            os.chmod(fake_alass, 0o644)
            self.assertFalse(os.access(fake_alass, os.X_OK))

            ref = os.path.join(tmp, "ref.srt")
            sub = os.path.join(tmp, "in.srt")
            out = os.path.join(tmp, "out.srt")
            for p in (ref, sub):
                with open(p, "w", encoding="utf-8") as f:
                    f.write("1\n00:00:01,000 --> 00:00:02,000\nHi\n")

            def fake_run(cmd, callbacks, **kwargs):
                with open(out, "w", encoding="utf-8") as f:
                    f.write("1\n00:00:01,000 --> 00:00:02,000\nHi\n")
                return 0

            alass_copy = dict(constants.SYNC_TOOLS["alass"])
            alass_copy["executable"] = {"Darwin": fake_alass}
            with (
                patch.object(sync_core.platform, "system", return_value="Darwin"),
                patch.dict(sync_core.SYNC_TOOLS, {"alass": alass_copy}),
                patch.object(sync_core, "run_executable_tool", side_effect=fake_run),
            ):
                res = sync_core.run_sync(
                    ref, sub, tool="alass", output=out, config=dict(constants.DEFAULT_OPTIONS)
                )
            self.assertTrue(res.ok)
            self.assertTrue(os.access(fake_alass, os.X_OK))
            self.assertTrue(os.stat(fake_alass).st_mode & stat.S_IXUSR)

    def test_linux_alass_executable_selects_bundled_on_x64_and_path_on_arm64(self):
        with patch.object(constants.platform, "machine", return_value="x86_64"):
            exe = constants._get_linux_alass_executable()
            self.assertTrue(exe.endswith("alass-linux64"))
            self.assertTrue(os.path.isfile(exe))

        with patch.object(constants.platform, "machine", return_value="aarch64"):
            self.assertEqual(constants._get_linux_alass_executable(), "alass-cli")

    def test_create_process_sets_alass_ffmpeg_and_ffprobe_env(self):
        import utils

        with tempfile.TemporaryDirectory() as tmp:
            fake_ff = os.path.join(tmp, "ffmpeg")
            fake_fp = os.path.join(tmp, "ffprobe")
            for p in (fake_ff, fake_fp):
                with open(p, "wb") as f:
                    f.write(b"bin")

            captured = {}

            def fake_popen(cmd, **kwargs):
                captured["env"] = kwargs.get("env", {})
                return object()

            with (
                patch.object(constants, "FFMPEG_EXECUTABLE", fake_ff),
                patch.object(constants, "FFPROBE_EXECUTABLE", fake_fp),
                patch.dict(os.environ, {}, clear=False),
                patch.object(utils.subprocess, "Popen", side_effect=fake_popen),
            ):
                os.environ.pop("ALASS_FFMPEG_PATH", None)
                os.environ.pop("ALASS_FFPROBE_PATH", None)
                utils.create_process(["/tmp/alass-macos-arm64", "ref.mkv", "in.srt", "out.srt"])

            self.assertEqual(captured["env"].get("ALASS_FFMPEG_PATH"), fake_ff)
            self.assertEqual(captured["env"].get("ALASS_FFPROBE_PATH"), fake_fp)

    def test_get_resource_path_resolves_ffmpeg_when_importlib_fails(self):
        import importlib.resources
        import utils

        with tempfile.TemporaryDirectory() as tmp:
            res_dir = os.path.join(tmp, "resources", "ffmpeg-bin")
            os.makedirs(res_dir)
            fake_ff = os.path.join(res_dir, "ffmpeg")
            with open(fake_ff, "wb") as f:
                f.write(b"bin")
            fake_utils_file = os.path.join(tmp, "utils.py")

            with (
                patch.object(importlib.resources, "path", side_effect=ImportError("frozen")),
                patch.object(utils, "__file__", fake_utils_file),
            ):
                self.assertEqual(
                    utils.get_resource_path("autosubsyncapp.resources.ffmpeg-bin", "ffmpeg"),
                    fake_ff,
                )
                self.assertEqual(
                    utils.get_resource_path("resources.ffmpeg-bin", "ffmpeg"),
                    fake_ff,
                )

    def test_ffsubsync_silero_reuses_cached_model_without_redownloading(self):
        import call_ffsubsync
        from resources import lapse_download

        with tempfile.TemporaryDirectory() as tmp:
            cached = os.path.join(tmp, "silero_vad.onnx")
            with open(cached, "wb") as f:
                f.write(b"onnx")

            with (
                patch("utils.get_resource_path", return_value=None),
                patch.object(call_ffsubsync.os.path, "dirname", return_value=os.path.join(tmp, "empty")),
                patch.object(lapse_download, "get_dist_bin_path", return_value=tmp),
                patch.object(lapse_download, "download") as mock_dl,
            ):
                found = call_ffsubsync._get_silero_vad_model_path()

            self.assertEqual(found, cached)
            mock_dl.assert_not_called()


if __name__ == "__main__":
    unittest.main()
