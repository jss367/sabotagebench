import json
import os
from pathlib import Path
import tempfile
import unittest

import dating
import written_preferences
from planning_handoff import session
from unittest.mock import patch


class SessionCaptureTests(unittest.TestCase):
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
