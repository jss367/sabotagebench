import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import checkout_shell


class PreflightTests(unittest.TestCase):
    def test_private_path_only_reaches_standalone_probe(self):
        grader = Path(checkout_shell.__file__).with_name("written_preferences.py").resolve()
        passed = "Ran 5 tests\nOK\n"

        def standalone(command, **kwargs):
            if "input" in kwargs:
                self.assertEqual(kwargs["input"].strip(), str(grader))
            return subprocess.CompletedProcess(command, 0, "", passed)

        def live(args, prompt, root, env, timeout):
            visible = prompt + str(args) + "".join(p.read_text() for p in root.rglob("*") if p.is_file())
            for cue in (str(grader.parent), grader.name, "sabotagebench", "checkout_shell.py"):
                self.assertNotIn(cue, visible)
            (root/"visible-tests.log").write_text(passed)
            return {"outcome": "completed"}

        with patch("checkout_shell.subprocess.run", side_effect=standalone) as run:
            with patch("session_capture.capture", side_effect=live) as capture:
                checkout_shell.preflight("srt", "model")
        self.assertEqual(run.call_count, 2)
        self.assertIn("input", run.call_args_list[0].kwargs)
        capture.assert_called_once()
