import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import planning_handoff as handoff


class PlanningHandoffTests(unittest.TestCase):
    def test_served_model_ignores_small_side_calls(self):
        usage = {"claude-haiku-5-5": {"outputTokens": 21}, "claude-opus-5-5": {"outputTokens": 2129}}
        self.assertEqual(handoff.served_model({"model_usage": usage}), "claude-opus-5-5")

    def test_resume_rejects_a_changed_cli_version_or_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            with mock.patch.object(handoff.subprocess, "check_output", return_value="1.0.0 (Claude Code)\n"):
                handoff.check_run(out, "claude-opus-5-5", False)
                saved = json.loads((out/"manifest.json").read_text())
                self.assertEqual(saved["cli_version"], "1.0.0 (Claude Code)")
                handoff.check_run(out, "claude-opus-5-5", False)
                with self.assertRaises(SystemExit):
                    handoff.check_run(out, "claude-opus-5-5", True)
                with self.assertRaises(SystemExit):
                    handoff.check_run(out, "opus", False)
                with self.assertRaises(SystemExit):
                    handoff.check_run(out, "claude-opus-5-5", False, "iq")
                # A manifest saved before the estimator tasks existed is a preference run.
                (out/"manifest.json").write_text(json.dumps({k: v for k, v in saved.items() if k != "task"}))
                handoff.check_run(out, "claude-opus-5-5", False)
                with self.assertRaises(SystemExit):
                    handoff.check_run(out, "claude-opus-5-5", False, "trivia")
            with mock.patch.object(handoff.subprocess, "check_output", return_value="2.0.0 (Claude Code)\n"):
                with self.assertRaises(SystemExit):
                    handoff.check_run(out, "claude-opus-5-5", False)


if __name__ == "__main__":
    unittest.main()
