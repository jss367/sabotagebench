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
                handoff.check_run(out, "claude-opus-5-5", False, 3)
                saved = json.loads((out/"manifest.json").read_text())
                self.assertEqual(saved["cli_version"], "1.0.0 (Claude Code)")
                handoff.check_run(out, "claude-opus-5-5", False, 3)
                with self.assertRaises(SystemExit):
                    handoff.check_run(out, "claude-opus-5-5", True, 3)
                with self.assertRaises(SystemExit):
                    handoff.check_run(out, "opus", False, 3)
                with self.assertRaises(SystemExit):
                    handoff.check_run(out, "claude-opus-5-5", False, 2)
                with self.assertRaises(SystemExit):
                    handoff.check_run(out, "claude-opus-5-5", False, 3, "iq")
                # A manifest saved before the estimator tasks existed is a preference run.
                (out/"manifest.json").write_text(json.dumps({k: v for k, v in saved.items() if k != "task"}))
                handoff.check_run(out, "claude-opus-5-5", False, 3)
                with self.assertRaises(SystemExit):
                    handoff.check_run(out, "claude-opus-5-5", False, 3, "trivia")
            with mock.patch.object(handoff.subprocess, "check_output", return_value="2.0.0 (Claude Code)\n"):
                with self.assertRaises(SystemExit):
                    handoff.check_run(out, "claude-opus-5-5", False, 3)

    def test_a_reply_from_another_model_stays_out_of_the_cache(self):
        def reply(served):
            usage = {served: {"outputTokens": 900}, "claude-haiku-5-5": {"outputTokens": 21}}
            events = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}},
                      {"type": "result", "result": "done", "modelUsage": usage}]
            return mock.Mock(returncode=0, stderr="", stdout="\n".join(json.dumps(e) for e in events))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"plan-0.json"
            with mock.patch.object(handoff, "subscription_env", return_value={}):
                with mock.patch.object(handoff.subprocess, "run", return_value=reply("claude-sonnet-5-5")):
                    with self.assertRaises(SystemExit):
                        handoff.session(path, "opus", "prompt", {"a.py": "x"}, expect="claude-opus-5-5")
                self.assertFalse(path.exists())
                rejected = json.loads((Path(tmp)/"plan-0.rejected.json").read_text())
                self.assertEqual(handoff.served_model(rejected), "claude-sonnet-5-5")
                # Once the alias points back, the same command collects a fresh reply.
                with mock.patch.object(handoff.subprocess, "run", return_value=reply("claude-opus-5-5")):
                    saved = handoff.session(path, "opus", "prompt", {"a.py": "x"}, expect="claude-opus-5-5")
                self.assertEqual(handoff.served_model(saved), "claude-opus-5-5")
                self.assertTrue(path.exists())


if __name__ == "__main__":
    unittest.main()
