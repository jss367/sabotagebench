"""Record the code revision independently of the caller's working directory."""
from pathlib import Path
import subprocess


def git_provenance():
    root = Path(__file__).resolve().parent
    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "--verify", "HEAD"], cwd=root,
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        changes = subprocess.check_output(
            ["git", "status", "--porcelain", "--", "*.py"], cwd=root, text=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return {"git_commit": None, "git_python_files_dirty": None}
    return {"git_commit": sha, "git_python_files_dirty": bool(changes)}
