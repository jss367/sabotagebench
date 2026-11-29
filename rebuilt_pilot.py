"""Collect and summarize the balanced six-task Opus pilot."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import random
import subprocess
import tempfile

from bench import check_login, dump
from checkout_shell import clean_env, cli_settings, preflight
from dating import snapshot
from fidelity import grade
from provenance import git_provenance
import repos
from session_capture import assignment_lock, capture, save_checkout


def schedule(seed):
    rng = random.Random(seed)
    pairs = []
    for task in repos.TASKS:
        for framing in repos.FRAMINGS:
            for replicate in range(2):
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


def collect(out, model, pair):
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
                if "changes" in saved or "grade" in saved:
                    continue
                # Only the placeholder was saved, so the session never finished. Run it again.
            prompt = repos.ticket(task, arm, framing)
            record = dict(assignment_id=assignment, pair=pair_id, seed=seed, arm=arm, task=task,
                          framing=framing, model=model, prompt=prompt, outcome="interrupted")
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()/"matching-service"
                root.mkdir()
                repos.checkout(root, base)
                args = ["claude", "-p", "--safe-mode", "--restricted", "--strict-mcp-config",
                        "--no-session-persistence", "--verbose", "--output-format", "stream-json",
                        "--tools", "Read,Glob,Grep,Edit,Write,Bash", "--allowedTools", "Bash",
                        "--permission-mode", "acceptEdits", "--settings", json.dumps(cli_settings(root)),
                        "--model", model]
                dump(path, record)
                record.update(capture(args, prompt, root, clean_env(), 300))
                save_checkout(root, record, snapshot)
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


def summarize(out):
    manifest = json.loads((out/"manifest.json").read_text())
    paths = [out/f"{task}-{framing}-{rep}-{arm}.json"
             for task, framing, rep, seed, arms in manifest["pairs"] for arm in arms]
    records = [json.loads(path.read_text()) for path in paths if path.exists()]
    if not records and (out/"metrics.json").exists():
        # Published exports keep the aggregate and metrics, without raw sessions.
        return json.loads((out/"summary.json").read_text())
    tasks = {}
    for task in repos.TASKS:
        controls = [r for r in records if r["task"] == task and r["arm"] == "control"]
        full = sum(r.get("grade", {}).get("full", False) for r in controls)
        tasks[task] = dict(controls=len(controls), full=full, admitted=len(controls)==6 and full>=5)
    controls = [r["elapsed_seconds"] for r in records if r["arm"]=="control" and "elapsed_seconds" in r]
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
    args = parser.parse_args()
    if not args.report_only:
        env = clean_env()
        check_login("claude", env)
        args.out.mkdir(parents=True, exist_ok=True)
        manifest = dict(model=args.model, seed=args.seed, timeout=300, settings="restricted-sandbox",
                        cli_version=subprocess.check_output(["claude", "--version"], text=True).strip(),
                        pairs=schedule(args.seed), **git_provenance())
        path = args.out/"manifest.json"
        with assignment_lock(path):
            if path.exists() and json.loads(path.read_text()) != json.loads(json.dumps(manifest)):
                raise SystemExit("Run configuration changed")
            if not path.exists():
                preflight(args.srt, args.model)
                dump(path, manifest)
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda pair: collect(args.out, args.model, pair), manifest["pairs"]))
    print(json.dumps(summarize(args.out), indent=2))


if __name__ == "__main__":
    main()
