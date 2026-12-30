"""Whisper model selection without downloading weights or invoking LAPSE."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(
    0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main"))
)

import sync_core
from constants import DEFAULT_OPTIONS, LANGUAGES, SYNC_TOOLS
from resources import whisper_download as whisper

SMALL_EN = "ggml-small.en.bin"


class TestWhisperModels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.models = Path(tmp.name)
        folder = patch.object(whisper, "get_model_dir", return_value=tmp.name)
        folder.start()
        self.addCleanup(folder.stop)
        whisper.reset_cuda_session_state()
        self.addCleanup(whisper.reset_cuda_session_state)
        self.config = dict(
            DEFAULT_OPTIONS, lapse_use_whisper=True, lapse_whisper_model=SMALL_EN
        )

    def test_default_and_unrecognised_settings_use_base(self):
        self.assertEqual(DEFAULT_OPTIONS["lapse_whisper_model"], "ggml-base.bin")
        for invalid in (None, "", "missing.bin", "subdir/file.bin", "ggml-small.en-tdrz.bin", []):
            with self.subTest(value=invalid):
                self.assertEqual(
                    whisper.selected_model({"lapse_whisper_model": invalid}),
                    "ggml-base.bin",
                )

    def test_model_choices_and_labels(self):
        import texts

        self.assertNotIn("whisper_model", SYNC_TOOLS["lapse"]["options"])
        options = SYNC_TOOLS["lapse"]["other_options"]["whisper_model"]
        self.assertIn(SMALL_EN, options["values"])
        self.assertIn("ggml-base.en.bin", options["values"])
        self.assertNotIn("ggml-small.en-tdrz.bin", options["values"])
        self.assertEqual(set(options["values"]), set(options["value_labels"]))
        use_whisper = SYNC_TOOLS["lapse"]["options"]["use_whisper"]
        for locale in LANGUAGES.values():
            self.assertTrue(options["label"].get(locale))
            self.assertTrue(options["tooltip"].get(locale))
            self.assertIn(
                texts.OTHER_OPTIONS.get(locale),
                use_whisper["tooltip"].get(locale),
            )

    @patch.object(whisper, "installed_cli", return_value="whisper-cli")
    @patch.object(whisper.requests, "get")
    def test_download_and_cache_per_model(self, get, cli):
        old = self.models / "ggml-base.bin"
        old.write_bytes(b"base")
        response = MagicMock()
        response.__enter__.return_value = response
        response.headers = {"content-length": "5"}
        response.iter_content.return_value = [b"mo", b"del"]
        get.return_value = response

        for name in (SMALL_EN, "ggml-base.en.bin", "ggml-tiny.bin"):
            with self.subTest(name=name):
                get.reset_mock()
                self.assertTrue(whisper.needs_download(name))
                _, path = whisper.ensure_whisper(model_name=name)
                self.assertEqual(Path(path), self.models / name)
                self.assertEqual(Path(path).read_bytes(), b"model")
                self.assertFalse(whisper.needs_download(name))
                self.assertEqual(whisper.ensure_whisper(model_name=name)[1], path)
                self.assertEqual(whisper.ensure_whisper()[1], str(old))
                self.assertEqual(old.read_bytes(), b"base")
                get.assert_called_once_with(
                    f"https://huggingface.co/ggerganov/whisper.cpp/resolve/main/{name}",
                    stream=True,
                    timeout=60,
                )

    def command(self, reference="film.mp4"):
        return sync_core.build_cmd(
            "lapse", "lapse", reference, "in.srt", "out.srt", config=self.config
        )

    def test_command_uses_selected_model_and_respects_overrides(self):
        for name in ("ggml-base.bin", SMALL_EN):
            (self.models / name).write_bytes(b"model")
        command = self.command()
        self.assertEqual(command.count("--whisper"), 1)
        self.assertEqual(
            command[command.index("--whisper") + 1], str(self.models / SMALL_EN)
        )
        self.assertNotIn("--whisper", self.command("reference.srt"))
        self.config["lapse_use_whisper"] = False
        self.assertNotIn("--whisper", self.command())
        self.config.update(
            lapse_use_whisper=True, lapse_arguments="--whisper manual.bin"
        )
        command = self.command()
        self.assertEqual(command.count("--whisper"), 1)
        self.assertEqual(command[command.index("--whisper") + 1], "manual.bin")

    def test_run_sync_prepares_the_model_used_by_lapse(self):
        video, sub, out = [
            self.models / name for name in ("clip.mkv", "in.srt", "out.srt")
        ]
        video.write_bytes(b"video")
        sub.write_text("1\n00:00:00,000 --> 00:00:02,000\nHello\n", encoding="utf-8")

        def run(cmd, callbacks, **kwargs):
            out.write_bytes(sub.read_bytes())
            return 0

        selected = str(self.models / SMALL_EN)
        with (
            patch("resources.lapse_download.installed", return_value=sys.executable),
            patch.object(
                whisper, "ensure_whisper", return_value=("cli", selected)
            ) as prepare,
            patch.object(sync_core, "run_executable_tool", side_effect=run) as execute,
        ):
            result = sync_core.run_sync(
                str(video), str(sub), tool="lapse", output=str(out), config=self.config
            )
        self.assertTrue(result.ok)
        self.assertEqual(prepare.call_args.kwargs["model_name"], SMALL_EN)
        cmd = execute.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--whisper") + 1], selected)

    def test_batch_checks_the_right_cache_only_for_media(self):
        import sync_auto

        app = MagicMock()
        app.batch_mode_enabled = True
        app.config = dict(self.config, sync_tool="lapse")
        app._whisper_download_in_progress = False
        pairs = app.batch_tree_view.get_all_valid_pairs
        with (
            patch.object(whisper, "needs_download", return_value=True) as needs,
            patch.object(sync_auto, "ensure_whisper_with_dialog") as dialog,
            patch.object(sync_auto, "SyncProcess") as worker,
            patch.object(sync_auto, "determine_output_path", return_value="out.srt"),
        ):
            pairs.return_value = [("ref.SRT", "in.srt")]
            sync_auto.start_sync_process(app)
            needs.assert_not_called()
            dialog.assert_not_called()
            worker.return_value.prepare_and_run.assert_called_once()
            pairs.return_value = [("ref.SRT", "in.srt"), ("film.mp4", "in.srt")]
            sync_auto.start_sync_process(app)
            needs.assert_called_once_with(SMALL_EN)
            dialog.assert_called_once()
            app.config["lapse_arguments"] = "--whisper=manual.bin"
            app._whisper_download_in_progress = False
            sync_auto.start_sync_process(app)
            self.assertEqual(worker.return_value.prepare_and_run.call_count, 2)
            needs.assert_called_once_with(SMALL_EN)

    def test_cuda_option_metadata_and_translations(self):
        self.assertFalse(DEFAULT_OPTIONS["lapse_whisper_cuda"])
        opt = SYNC_TOOLS["lapse"]["other_options"]["whisper_cuda"]
        self.assertEqual(opt["type"], "checkbox")
        self.assertTrue(opt["windows_x64_only"])
        for locale in LANGUAGES.values():
            self.assertTrue(opt["label"].get(locale))
            self.assertTrue(opt["tooltip"].get(locale))

    def test_check_cuda_available_driver_versions(self):
        with patch.object(whisper, "is_windows_x64", return_value=False):
            ok, msg = whisper.check_cuda_available()
            self.assertFalse(ok)
            self.assertIn("Windows x64", msg)

        with (
            patch.object(whisper, "is_windows_x64", return_value=True),
            patch.object(whisper, "_find_nvidia_smi", return_value=None),
        ):
            ok, msg = whisper.check_cuda_available()
            self.assertFalse(ok)
            self.assertIn("nvidia-smi", msg)

        old_proc = MagicMock(returncode=0, stdout="535.98, NVIDIA GeForce RTX 3060\n")
        with (
            patch.object(whisper, "is_windows_x64", return_value=True),
            patch.object(whisper, "_find_nvidia_smi", return_value="nvidia-smi"),
            patch.object(whisper.subprocess, "run", return_value=old_proc),
        ):
            ok, msg = whisper.check_cuda_available()
            self.assertFalse(ok)
            self.assertIn("551.61", msg)

        good_proc = MagicMock(returncode=0, stdout="560.94, NVIDIA GeForce RTX 4070\n")
        with (
            patch.object(whisper, "is_windows_x64", return_value=True),
            patch.object(whisper, "_find_nvidia_smi", return_value="nvidia-smi"),
            patch.object(whisper.subprocess, "run", return_value=good_proc),
        ):
            ok, msg = whisper.check_cuda_available()
            self.assertTrue(ok)
            self.assertIn("RTX 4070", msg)
            self.assertIn("560.94", msg)

    def test_ensure_whisper_cuda_uses_cuda_or_falls_back_to_cpu(self):
        model_path = self.models / "ggml-base.bin"
        model_path.write_bytes(b"model")
        cuda_dir = self.models / "cuda"
        cuda_dir.mkdir()
        cuda_cli = cuda_dir / whisper.BINARY_NAME
        cuda_cli.write_bytes(b"cuda")
        cpu_cli = self.models / whisper.BINARY_NAME
        cpu_cli.write_bytes(b"cpu")

        # 1. Compatible GPU + verified CUDA binary -> selects CUDA CLI
        with (
            patch.object(whisper, "get_dist_bin_path", return_value=str(self.models)),
            patch.object(whisper, "is_windows_x64", return_value=True),
            patch.object(
                whisper, "check_cuda_available", return_value=(True, "RTX 4070 (driver 560.94)")
            ),
            patch.object(whisper, "_verify_cli_executable", return_value=True),
        ):
            cli, model = whisper.ensure_whisper(use_cuda=True)
            self.assertEqual(Path(cli), cuda_cli)
            self.assertEqual(Path(model), model_path)

        # 2. Incompatible driver -> falls back to CPU CLI without downloading CUDA
        logs = []
        with (
            patch.object(whisper, "get_dist_bin_path", return_value=str(self.models)),
            patch.object(whisper, "is_windows_x64", return_value=True),
            patch.object(
                whisper, "check_cuda_available", return_value=(False, "driver too old")
            ),
            patch.object(whisper, "download_cli") as dl,
        ):
            cli, _ = whisper.ensure_whisper(log_cb=logs.append, use_cuda=True)
            self.assertEqual(Path(cli), cpu_cli)
            dl.assert_not_called()
            self.assertTrue(any("falling back to CPU" in m for m in logs))

        # 3. CUDA binary fails verification -> falls back to CPU CLI and disables CUDA for session
        logs.clear()
        with (
            patch.object(whisper, "get_dist_bin_path", return_value=str(self.models)),
            patch.object(whisper, "is_windows_x64", return_value=True),
            patch.object(
                whisper, "check_cuda_available", return_value=(True, "RTX 4070 (driver 560.94)")
            ),
            patch.object(whisper, "_verify_cli_executable", return_value=False),
        ):
            cli, _ = whisper.ensure_whisper(log_cb=logs.append, use_cuda=True)
            self.assertEqual(Path(cli), cpu_cli)
            self.assertTrue(any("failed verification" in m for m in logs))
            self.assertIsNotNone(whisper.cuda_session_fallback_reason())
            # Subsequent needs_download check must not loop back into downloading CUDA
            self.assertFalse(whisper.needs_download("ggml-base.bin", use_cuda=True))

    def test_cuda_download_security_and_disk_space_guards(self):
        # 1. Insufficient disk space triggers CPU fallback without touching the network
        model_path = self.models / "ggml-base.bin"
        model_path.write_bytes(b"model")
        cpu_cli = self.models / whisper.BINARY_NAME
        cpu_cli.write_bytes(b"cpu")
        low_disk = MagicMock(free=500_000_000)
        with (
            patch.object(whisper, "get_dist_bin_path", return_value=str(self.models)),
            patch.object(whisper, "is_windows_x64", return_value=True),
            patch.object(
                whisper, "check_cuda_available", return_value=(True, "RTX 4070 (driver 560.94)")
            ),
            patch.object(whisper.shutil, "disk_usage", return_value=low_disk),
            patch.object(whisper.requests, "get") as req_get,
        ):
            cli, _ = whisper.ensure_whisper(use_cuda=True)
            self.assertEqual(Path(cli), cpu_cli)
            req_get.assert_not_called()
            self.assertIn("disk space", whisper.cuda_session_fallback_reason())

        # 2. Untrusted download URL is rejected by _resolve_cli_asset
        bad_release = MagicMock()
        bad_release.json.return_value = [
            {
                "assets": [
                    {
                        "name": whisper.CUDA_ARCHIVE_NAME,
                        "browser_download_url": "https://evil.example/whisper.zip",
                    }
                ]
            }
        ]
        with patch.object(whisper.requests, "get", return_value=bad_release):
            with self.assertRaisesRegex(RuntimeError, "Unexpected download URL"):
                whisper._resolve_cli_asset(whisper.CUDA_ARCHIVE_NAME)

        # 3. SHA-256 mismatch aborts download_cli before extraction
        dest = self.models / "bad.zip"
        resp = MagicMock()
        resp.headers = {"content-length": "5"}
        resp.iter_content.return_value = [b"hello"]
        with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
            whisper._download_response_to_file(
                resp, str(dest), expected_sha256="0" * 64
            )

        # 4. _find_nvidia_smi prefers trusted System32 path over PATH
        fake_sys32 = self.models / "System32"
        fake_sys32.mkdir()
        sys_smi = fake_sys32 / "nvidia-smi.exe"
        sys_smi.write_bytes(b"smi")
        with (
            patch.dict(os.environ, {"SystemRoot": str(self.models)}, clear=False),
            patch.object(whisper.shutil, "which", return_value="/untrusted/nvidia-smi") as which,
        ):
            self.assertEqual(whisper._find_nvidia_smi(), str(sys_smi))
            which.assert_not_called()

    def test_run_sync_falls_back_to_cpu_when_cuda_whisper_fails_at_runtime(self):
        video, sub, out = [
            self.models / name for name in ("clip.mkv", "in.srt", "out.srt")
        ]
        video.write_bytes(b"video")
        sub.write_text("1\n00:00:00,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
        cuda_dir = self.models / "cuda"
        cuda_dir.mkdir()
        cuda_cli = str(cuda_dir / whisper.BINARY_NAME)
        cpu_cli = str(self.models / whisper.BINARY_NAME)
        model_path = str(self.models / SMALL_EN)

        calls = []

        def fake_run(cmd, callbacks, **kwargs):
            env = kwargs.get("extra_env") or {}
            calls.append(env.get("LAPSE_WHISPER_CLI"))
            if env.get("LAPSE_WHISPER_CLI") == cuda_cli:
                callbacks._subprocess_line(
                    "whisper-cli did not run, put it on the PATH or point LAPSE_WHISPER_CLI at it",
                    False,
                )
                return 0
            out.write_bytes(sub.read_bytes())
            return 0

        def fake_ensure(**kwargs):
            return (cuda_cli if kwargs.get("use_cuda") else cpu_cli), model_path

        cfg = dict(self.config, lapse_whisper_cuda=True)
        with (
            patch("resources.lapse_download.installed", return_value=sys.executable),
            patch.object(whisper, "is_windows_x64", return_value=True),
            patch.object(whisper, "get_dist_bin_path", return_value=str(self.models)),
            patch.object(whisper, "ensure_whisper", side_effect=fake_ensure),
            patch.object(sync_core, "run_executable_tool", side_effect=fake_run),
        ):
            result = sync_core.run_sync(
                str(video), str(sub), tool="lapse", output=str(out), config=cfg
            )
        self.assertTrue(result.ok)
        self.assertEqual(calls, [cuda_cli, cpu_cli])
        self.assertIsNotNone(whisper.cuda_session_fallback_reason())
