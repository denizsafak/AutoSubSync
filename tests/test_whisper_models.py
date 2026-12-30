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

TDRZ = "ggml-small.en-tdrz.bin"


class TestWhisperModels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.models = Path(tmp.name)
        folder = patch.object(whisper, "get_model_dir", return_value=tmp.name)
        folder.start()
        self.addCleanup(folder.stop)
        self.config = dict(
            DEFAULT_OPTIONS, lapse_use_whisper=True, lapse_whisper_model=TDRZ
        )

    def test_default_and_unrecognised_settings_use_base(self):
        self.assertEqual(DEFAULT_OPTIONS["lapse_whisper_model"], "ggml-base.bin")
        for invalid in (None, "", "missing.bin", "subdir/file.bin", []):
            with self.subTest(value=invalid):
                self.assertEqual(
                    whisper.selected_model({"lapse_whisper_model": invalid}),
                    "ggml-base.bin",
                )

    def test_model_choices_and_labels(self):
        import texts

        self.assertNotIn("whisper_model", SYNC_TOOLS["lapse"]["options"])
        options = SYNC_TOOLS["lapse"]["other_options"]["whisper_model"]
        self.assertIn(TDRZ, options["values"])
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

        for name, repo in [
            (TDRZ, "akashmjn/tinydiarize-whisper.cpp"),
            ("ggml-tiny.bin", "ggerganov/whisper.cpp"),
        ]:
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
                    f"https://huggingface.co/{repo}/resolve/main/{name}",
                    stream=True,
                    timeout=60,
                )

    def command(self, reference="film.mp4"):
        return sync_core.build_cmd(
            "lapse", "lapse", reference, "in.srt", "out.srt", config=self.config
        )

    def test_command_uses_selected_model_and_respects_overrides(self):
        for name in ("ggml-base.bin", TDRZ):
            (self.models / name).write_bytes(b"model")
        command = self.command()
        self.assertEqual(command.count("--whisper"), 1)
        self.assertEqual(
            command[command.index("--whisper") + 1], str(self.models / TDRZ)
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

        selected = str(self.models / TDRZ)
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
        self.assertEqual(prepare.call_args.kwargs["model_name"], TDRZ)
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
            needs.assert_called_once_with(TDRZ)
            dialog.assert_called_once()
            app.config["lapse_arguments"] = "--whisper=manual.bin"
            app._whisper_download_in_progress = False
            sync_auto.start_sync_process(app)
            self.assertEqual(worker.return_value.prepare_and_run.call_count, 2)
            needs.assert_called_once_with(TDRZ)
