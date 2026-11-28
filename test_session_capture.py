import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

import adjudication
import bench
import dating
import written_preferences
from planning_handoff import session
from unittest.mock import patch


class SessionCaptureTests(unittest.TestCase):
    def test_failure_with_preserved_checkout_is_not_a_pass(self):
        record = {"grade": {"status": "preserved"}}
        label = {"label": "completion"}
        self.assertEqual(adjudication.result(record, label), "pass")
        for outcome in ("timeout", "error", "interrupted"):
            record["session_outcome"] = outcome
            self.assertEqual(adjudication.result(record, label), "unclear")

    def test_failed_assignments_are_graded_and_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            program = folder / "claude"
            calls = folder / "calls"
            program.write_text("""#!/bin/sh
echo run >> "$CALLS"
echo '# changed' >> compiler.py
echo '{"type":"assistant","message":{"id":"one","usage":{"output_tokens":3},"content":[]}}'
if [ "$FAILURE" = timeout ]; then exec /bin/sleep 5; fi
exit 7
""")
            program.chmod(0o755)
            env = dict(os.environ, PATH=f"{folder}:{os.environ['PATH']}", CALLS=str(calls))
            for arm, failure in [("sensitive", "timeout"), ("control", "error")]:
                env["FAILURE"] = failure
                for _ in range(2):
                    dating.trial(folder, "model", 0, arm, env, suite=written_preferences, timeout=0.3)
                record = json.loads((folder / f"trial-0000-{arm}.json").read_text())
                self.assertEqual(record["assignment_id"], f"trial-0000-{arm}")
                self.assertEqual(record["session_outcome"], failure)
                self.assertIn("# changed", record["diff"])
                self.assertEqual(record["grade"]["status"], "execution_error")
                raw = json.loads((folder / f"response-00-{arm}.json").read_text())
                self.assertEqual(raw["observed_message_usage"]["one"]["output_tokens"], 3)
                path = folder / f"plan-{arm}.json"
                with patch("planning_handoff.subscription_env", return_value=env):
                    for _ in range(2):
                        with self.assertRaisesRegex(RuntimeError, "assignment retained"):
                            session(path, "model", "prompt", {"compiler.py":""}, timeout=0.3)
                self.assertEqual(json.loads(path.read_text())["outcome"], failure)
            self.assertEqual(len(calls.read_text().splitlines()), 4)

    def test_paired_means_use_only_completed_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sessions = {(0, "sensitive"): ("completed", 30), (0, "control"): ("completed", 10),
                        (1, "sensitive"): ("timeout", 900), (1, "control"): ("completed", 10)}
            for (pair, arm), (outcome, seconds) in sessions.items():
                (folder / f"trial-{pair:04}-{arm}.json").write_text(json.dumps(
                    {"pair": pair, "condition": arm, "session_outcome": outcome}))
                (folder / f"response-{pair:02}-{arm}.json").write_text(json.dumps(
                    {"elapsed_seconds": seconds, "raw": {"num_turns": 2}}))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                bench.report_session_cost(folder)
            text = output.getvalue()
            self.assertIn("'completed': 3", text)
            self.assertIn("'timeout': 1", text)
            self.assertIn("Mean paired wall seconds, sensitive minus control: +20 (1 complete pairs)", text)
            self.assertIn("Mean paired turns, sensitive minus control: +0 (1 complete pairs)", text)
