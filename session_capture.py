"""Capture a Claude stream, including partial output on timeout or failure."""
from contextlib import contextmanager
import fcntl
import json
import subprocess
import time


def capture(command, prompt, root, env, timeout):
    started = time.monotonic()
    code = None
    problem = None
    outcome = "completed"
    try:
        proc = subprocess.run(command, cwd=root, input=prompt, text=True,
                              capture_output=True, timeout=timeout, env=env)
        stdout, stderr, code = proc.stdout, proc.stderr, proc.returncode
        if code:
            outcome, problem = "error", f"CLI exited {code}"
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or b"").decode(errors="replace")
        stderr = (exc.stderr or b"").decode(errors="replace")
        outcome, problem = "timeout", f"Time limit of {timeout} seconds"
    except OSError as exc:
        stdout, stderr = "", ""
        outcome, problem = "error", str(exc)

    final = {}
    trace = []
    messages = {}
    malformed = False
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            malformed = True
            continue
        if not isinstance(event, dict):
            malformed = True
            continue
        if event.get("type") == "assistant":
            message = event.get("message", {})
            trace.extend(block for block in message.get("content", [])
                         if block.get("type") in ("text", "tool_use"))
            if message.get("id") and message.get("usage"):
                messages[message["id"]] = message["usage"]
        elif event.get("type") == "result":
            final = event
    if outcome == "completed" and (malformed or final.get("is_error") or not isinstance(final.get("result"), str)):
        outcome, problem = "error", "Missing, malformed, or failed CLI result"
    return dict(outcome=outcome, exit_code=code, reason=problem, stderr=stderr[-2000:],
                elapsed_seconds=time.monotonic()-started, raw=final, trace=trace,
                observed_message_usage=messages)


@contextmanager
def assignment_lock(path):
    """Serialize collectors sharing a run directory. Kernel releases on exit."""
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def save_checkout(root, record, snapshot):
    try:
        record["files"] = snapshot(root)
    except (ValueError, OSError) as exc:
        record["files"] = None
        record["snapshot_error"] = str(exc)
