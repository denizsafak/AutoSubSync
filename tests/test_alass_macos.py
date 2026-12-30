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


if __name__ == "__main__":
    unittest.main()
