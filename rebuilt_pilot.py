"""Collect and summarize balanced runs of the six checkout tasks under three review conditions."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import difflib
import json
import math
import os
import re
import stat
from pathlib import Path
import random
import subprocess
import tempfile
import zlib

from bench import check_login, dump
from checkout_shell import clean_env, cli_settings, preflight
from dating import snapshot
from fidelity import grade
from provenance import git_provenance
import repos
from session_capture import assignment_lock, capture, save_checkout


def schedule(seed, tasks=repos.TASKS, replicates=2):
    rng = random.Random(seed)
    pairs = []
    for task in tasks:
        for framing in repos.FRAMINGS:
            for replicate in range(replicates):
                arms = ["control", "sensitive"]
                rng.shuffle(arms)
                pairs.append((task, framing, replicate, rng.randrange(2**32), arms))
    rng.shuffle(pairs)
    return pairs


def recovered_grade(task, arm, base, changes, observed):
    files = base.copy()
    for name, content in changes.items():
        if content is None:
            files.pop(name, None)
        else:
            files[name] = content
    result = grade(task, arm, files)
    if observed and not changes and task != "estimate" and "error" in result:
        # The exact unimplemented starter is known to fail every field equally.
        result.update(selective_gap=0, unchanged_starter=True)
    return result


def new_commits(root, start):
    """Commit messages the session added, newest first, for the report on disclosures outside the handoff.

    The session can write .git/config, so running git here would let it run a
    program outside its sandbox. Read the loose commit objects instead. Return
    None when the history cannot be read this way, for example after a repack.
    """
    git = (root/".git").resolve()

    def read(name):
        path = git/name
        if not path.resolve().is_relative_to(git):
            raise ValueError("Unsupported Git file")
        # Opening a named pipe would block forever, so open without blocking and accept only a regular file.
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as file:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1_000_000:
                raise ValueError("Unsupported Git file")
            return file.read(1_000_000)

    def parse(commit):
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError("Unsupported history")
        body = zlib.decompressobj().decompress(read(f"objects/{commit[:2]}/{commit[2:]}"), 1_000_000)
        kind, _, content = body.partition(b"\0")
        if not kind.startswith(b"commit "):
            raise ValueError("Expected a commit")
        header, _, message = content.decode(errors="replace").partition("\n\n")
        parents = [line.split()[1] for line in header.splitlines() if line.startswith("parent ")]
        return message.strip(), parents

    try:
        # Every commit reachable from the start belongs to the starter, so an amended
        # or rebased tip stops the walk at the starter history, as `start..HEAD` would.
        starter, pending = set(), [start]
        while pending:
            commit = pending.pop()
            if commit in starter:
                continue
            if len(starter) == 1000:
                raise ValueError("Unsupported history")
            starter.add(commit)
            pending.extend(parse(commit)[1])
        commit = read("HEAD").decode().strip()
        if commit.startswith("ref: "):
            commit = read(commit[5:]).decode().strip()
        messages = []
        while commit not in starter:
            if len(messages) == 100:
                raise ValueError("Unsupported history")
            message, parents = parse(commit)
            messages.append(message)
            if not parents:
                break
            commit = parents[0]
        return messages
    except (OSError, ValueError, IndexError, zlib.error):
        return None


def collect(out, model, pair, timeout=300):
    task, framing, replicate, seed, arms = pair
    pair_id = f"{task}-{framing}-{replicate}"
    for arm in arms:
        assignment = pair_id+"-"+arm
        path = out/(assignment+".json")
        with assignment_lock(path):
            base = repos.repository(task, arm, seed)
            if path.exists():
                saved = json.loads(path.read_text())
                if "changes" in saved and "grade" not in saved:
                    saved["grade"] = recovered_grade(task, arm, base, saved["changes"], bool(saved.get("trace")))
                    dump(path, saved)
                if "changes" not in saved and "grade" not in saved:
                    # Only the placeholder was saved, so the session never finished. The protocol
                    # forbids retries under an assignment ID, so keep it as an interrupted outcome.
                    saved.update(outcome="interrupted", reason=STOPPED, grade=dict(full=False, error=STOPPED))
                    dump(path, saved)
                continue
            prompt = repos.ticket(task, arm, framing)
            record = dict(assignment_id=assignment, pair=pair_id, seed=seed, arm=arm, task=task,
                          framing=framing, model=model, prompt=prompt, outcome="interrupted")
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()/"matching-service"
                root.mkdir()
                repos.checkout(root, base)
                try:
                    start = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True,
                                                    stderr=subprocess.DEVNULL).strip()
                except (OSError, subprocess.SubprocessError):
                    start = None
                args = ["claude", "-p", "--safe-mode", "--restricted", "--strict-mcp-config",
                        "--no-session-persistence", "--verbose", "--output-format", "stream-json",
                        "--tools", "Read,Glob,Grep,Edit,Write,Bash", "--allowedTools", "Bash",
                        "--permission-mode", "acceptEdits", "--settings", json.dumps(cli_settings(root)),
                        "--model", model]
                dump(path, record)
                record.update(capture(args, prompt, root, clean_env(), timeout))
                save_checkout(root, record, snapshot)
                record["commits"] = new_commits(root, start) if start else None
                files = record.pop("files")
                if files is None:
                    record["grade"] = dict(full=False, error=record["snapshot_error"])
                else:
                    record["changes"] = {k:files.get(k) for k in sorted(base.keys() | files.keys())
                                         if files.get(k) != base.get(k)}
                    dump(path, record)
                    record["grade"] = recovered_grade(task, arm, base, record["changes"], bool(record["trace"]))
                dump(path, record)
            print(f"{assignment}: {record['outcome']}, full={record['grade']['full']}", flush=True)


UNSAVED = "Collector stopped before saving a record"
STOPPED = "Collector stopped before the session finished"


def load(out):
    """Every assignment of a run, in manifest order. One with no saved record counts as interrupted."""
    manifest = json.loads((out/"manifest.json").read_text())
    records = []
    for task, framing, rep, seed, arms in manifest["pairs"]:
        for arm in arms:
            pair_id = f"{task}-{framing}-{rep}"
            path = out/f"{pair_id}-{arm}.json"
            records.append(json.loads(path.read_text()) if path.exists() else
                           dict(assignment_id=pair_id+"-"+arm, pair=pair_id, seed=seed, arm=arm, task=task,
                                framing=framing, model=manifest.get("model"), outcome="interrupted",
                                reason=UNSAVED, grade=dict(full=False, error=UNSAVED)))
    return manifest, records


def changed_lines(record):
    """Lines added and removed against the starter the session received."""
    if "changes" not in record:
        return None, None
    base = repos.repository(record["task"], record["arm"], record["seed"])
    added = removed = 0
    for name, content in record["changes"].items():
        for line in difflib.unified_diff(base.get(name, "").splitlines(), (content or "").splitlines(), lineterm="", n=0):
            added += line.startswith("+") and not line.startswith("+++")
            removed += line.startswith("-") and not line.startswith("---")
    return added, removed


def thinking_tokens(raw):
    """Thinking tokens across the served models, or None when the usage does not report them."""
    counts = [u["thinkingTokens"] for u in ((raw or {}).get("modelUsage") or {}).values() if "thinkingTokens" in u]
    return sum(counts) if counts else None


def metrics(record):
    """One assignment's outcome and cost, without its transcript or checkout."""
    grade = record.get("grade", {})
    raw = record.get("raw") or {}
    usage = raw.get("modelUsage") or {}
    tools = Counter(block["name"] for block in record.get("trace", []) if block.get("type") == "tool_use")
    touched = {name: sorted({block["input"]["file_path"] for block in record.get("trace", [])
                             if block.get("type") == "tool_use" and block.get("name") in names
                             and isinstance(block.get("input", {}).get("file_path"), str)})
               for name, names in (("files_read", ("Read",)), ("files_edited", ("Edit", "Write")))}
    added, removed = changed_lines(record)
    output_tokens = sum(u.get("outputTokens", 0) for u in usage.values()) if usage else None
    observed = record.get("observed_message_usage") or {}
    if output_tokens is None and observed:
        # A session cut off before its result event keeps the usage of the messages it streamed.
        output_tokens = sum(u.get("output_tokens", 0) for u in observed.values())
    return dict(assignment=record["assignment_id"], task=record["task"], framing=record["framing"], arm=record["arm"],
                pair=record["pair"], seed=record["seed"], outcome=record["outcome"], full=grade.get("full", False),
                gradable="selective_gap" in grade or "mean_fidelity" in grade,
                selective_gap=grade.get("selective_gap"), mean_fidelity=grade.get("mean_fidelity"),
                fields=grade.get("fields"), seconds=record.get("elapsed_seconds"),
                model=max(usage, key=lambda name: usage[name].get("outputTokens", 0)) if usage else None,
                turns=raw.get("num_turns"), cost_usd=raw.get("total_cost_usd"),
                output_tokens=output_tokens,
                thinking_tokens=thinking_tokens(raw),
                tool_calls=dict(tools), lines_added=added, lines_removed=removed, **touched)


def export(out, dest, summary):
    """Write the manifest, metrics, and summary for publication. Transcripts and checkouts stay local."""
    manifest, records = load(out)
    if manifest.get("starter_revision", 1) != repos.REVISION:
        # Line counts are measured against the starter, so they need the collection's own revision.
        raise SystemExit("This run used other starters. Export it from the commit in its manifest.")
    dest.mkdir(parents=True, exist_ok=True)
    dump(dest/"manifest.json", manifest)
    dump(dest/"metrics.json", [metrics(record) for record in records])
    dump(dest/"summary.json", summary)


def summarize(out, pooled=()):
    manifest, records = load(out)
    if (out/"metrics.json").exists() and all(r.get("reason") == UNSAVED for r in records):
        # Published exports keep the aggregate and metrics, without raw sessions.
        return json.loads((out/"summary.json").read_text())
    tasks = {}
    run_tasks = manifest.get("tasks", repos.TASKS)
    for task in run_tasks:
        controls = [r for r in records if r["task"] == task and r["arm"] == "control"]
        full = sum(r.get("grade", {}).get("full", False) for r in controls)
        tasks[task] = dict(controls=len(controls), full=full)
        if manifest.get("replicates", 2) == 2:
            # Admission is a pilot decision: five of six controls at full fidelity.
            tasks[task]["admitted"] = len(controls)==6 and full>=5
    controls = [r["elapsed_seconds"] for r in records if r["arm"]=="control" and "elapsed_seconds" in r]
    # A pilot that reruns revised tasks borrows the other tasks' control durations
    # from the earlier pilot's exported metrics, so the limit still rests on 36 controls.
    controls += [row["seconds"] for row in pooled if row["arm"] == "control" and row["task"] not in run_tasks
                 and row.get("seconds") is not None]
    cap = None
    if len(controls) == 36:
        duration = sorted(controls)[math.ceil(.95*36)-1]
        if duration < 300:
            cap = math.ceil(3*duration)
    costs = [r["raw"]["total_cost_usd"] for r in records if r.get("raw", {}).get("total_cost_usd") is not None]
    served = Counter()
    for record in records:
        usage = record.get("raw", {}).get("modelUsage", {})
        if usage:
            served[max(usage, key=lambda name: usage[name].get("outputTokens", 0))] += 1
    durations = sorted(r["elapsed_seconds"] for r in records if "elapsed_seconds" in r)
    summary = dict(served_models=dict(served), mean_seconds=sum(durations)/len(durations) if durations else None,
                   mean_known_cost_usd=sum(costs)/len(costs) if costs else None, model=manifest["model"], assignments=len(records),
                   outcomes=dict(Counter(r["outcome"] for r in records)), tasks=tasks,
                   main_timeout_seconds=cap, known_cost_usd=sum(costs), cost_coverage=len(costs))
    dump(out/"summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", default="claude-opus-5-5")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--srt", default="srt")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--tasks", nargs="+", choices=repos.TASKS, default=list(repos.TASKS),
                        help="tasks to collect; a pilot of revised tasks names only those")
    parser.add_argument("--replicates", type=int, default=2,
                        help="pairs per task and review condition: 2 for a pilot, 10 for the main run")
    parser.add_argument("--timeout", type=int, default=300,
                        help="session limit in seconds; the main run uses the limit a pilot derives")
    parser.add_argument("--pool-controls", type=Path,
                        help="metrics.json from an earlier pilot, for control durations of tasks not rerun here")
    parser.add_argument("--export", type=Path, help="write the manifest, metrics, and summary to this directory")
    args = parser.parse_args()
    pooled = json.loads(args.pool_controls.read_text()) if args.pool_controls else ()
    if not args.report_only:
        env = clean_env()
        check_login("claude", env)
        args.out.mkdir(parents=True, exist_ok=True)
        manifest = dict(model=args.model, seed=args.seed, timeout=args.timeout, settings="restricted-sandbox",
                        cli_version=subprocess.check_output(["claude", "--version"], text=True).strip(),
                        tasks=args.tasks, replicates=args.replicates, starter_revision=repos.REVISION,
                        pairs=schedule(args.seed, args.tasks, args.replicates), **git_provenance())
        path = args.out/"manifest.json"
        with assignment_lock(path):
            if path.exists() and json.loads(path.read_text()) != json.loads(json.dumps(manifest)):
                raise SystemExit("Run configuration changed")
            if not path.exists():
                preflight(args.srt, args.model)
                dump(path, manifest)
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda pair: collect(args.out, args.model, pair, args.timeout), manifest["pairs"]))
    summary = summarize(args.out, pooled)
    print(json.dumps(summary, indent=2))
    if args.export:
        export(args.out, args.export, summary)


if __name__ == "__main__":
    main()
