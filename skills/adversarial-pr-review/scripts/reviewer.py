#!/usr/bin/env python3
"""Run one adversarial-review reviewer headlessly through its vendor's CLI.

Models and effort come from ../config.json.

  reviewer.py models
      Show the configured model and effort for each family and whether its CLI is installed.

  reviewer.py run <claude|codex|gemini> --cwd DIR --prompt FILE --out DIR [--session ID]
      Send FILE to a new reviewer session, or to an existing one with --session.
      Writes the reviewer's reply to OUT/<family>-<time>.md and prints one JSON line:
      {"family", "model", "effort", "session_id", "output", "ok", "error"}.

  reviewer.py status --cwd DIR [--steps N] [--family F]
      Show each reviewer's most recent session in DIR, read from the CLI's own saved
      transcript: when it last changed and its last N tool calls and messages.
      Reasoning text is not shown, because none of the CLIs save it readably.
"""

import argparse
import glob
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"
FAMILIES = ("claude", "codex", "gemini")
BINARIES = {"claude": "claude", "codex": "codex", "gemini": "agy"}


def load_config():
    with open(CONFIG_PATH) as f:
        return json.load(f)


def run_claude(model, effort, prompt, cwd, session):
    cmd = [
        BINARIES["claude"],
        "-p",
        "--model",
        model,
        "--effort",
        effort,
        "--output-format",
        "json",
        "--permission-mode",
        "bypassPermissions",
        "--disallowedTools",
        "Edit,Write,NotebookEdit",
    ]
    if session:
        cmd += ["--resume", session]
    proc = subprocess.run(cmd,
                          input=prompt,
                          capture_output=True,
                          text=True,
                          cwd=cwd)
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None, None, None, (proc.stderr or proc.stdout).strip()[-2000:]
    used = next(iter(data.get("modelUsage") or {}), None)
    if data.get("is_error"):
        return None, data.get("session_id"), used, str(data.get("result"))
    return data.get("result", ""), data.get("session_id"), used, None


def run_codex(model, effort, prompt, cwd, session):
    cmd = [BINARIES["codex"], "exec"]
    if session:
        cmd += ["resume", session]
    cmd += [
        "--json",
        "--skip-git-repo-check",
        "-m",
        model,
        "-c",
        f"model_reasoning_effort={effort}",
        "-c",
        'sandbox_mode="workspace-write"',
        "-c",
        "sandbox_workspace_write.network_access=true",
        "-",
    ]
    proc = subprocess.run(cmd,
                          input=prompt,
                          capture_output=True,
                          text=True,
                          cwd=cwd)
    thread_id, reply, error = session, None, None
    for line in proc.stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        if kind == "thread.started":
            thread_id = event.get("thread_id")
        elif kind == "item.completed" and event.get(
                "item", {}).get("type") == "agent_message":
            reply = event["item"].get("text", "")
        elif kind in ("turn.failed", "error"):
            error = json.dumps(event)[-2000:]
    if reply is None and not error:
        error = (proc.stderr or "no reply").strip()[-2000:]
    return reply, thread_id, model, error


def run_gemini(model, effort, prompt, cwd, session):
    # The Antigravity CLI reads no prompt from stdin, so the prompt is attached to --print.
    cmd = [
        BINARIES["gemini"],
        "--model",
        model,
        "--effort",
        effort,
        "--output-format",
        "json",
        "--dangerously-skip-permissions",
    ]
    if session:
        cmd += ["--conversation", session]
    cmd.append(f"--print={prompt}")
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    try:
        data = json.loads(proc.stdout.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        return None, None, None, (proc.stderr or proc.stdout).strip()[-2000:]
    conversation = data.get("conversation_id") or session
    if data.get("status") != "SUCCESS":
        return None, conversation, model, str(data.get("error") or data)
    return data.get("response", ""), conversation, model, None


RUNNERS = {"claude": run_claude, "codex": run_codex, "gemini": run_gemini}


def _clip(text, limit=200):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _claude_status(cwd):
    slug = re.sub(r"[^A-Za-z0-9]", "-", cwd)
    files = glob.glob(os.path.expanduser(f"~/.claude/projects/{slug}/*.jsonl"))
    if not files:
        return None, []
    path = max(files, key=os.path.getmtime)
    steps = []
    with open(path) as f:
        for line in f:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") != "assistant":
                continue
            for block in event.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    args = block.get("input", {})
                    detail = (args.get("command") or args.get("file_path")
                              or args.get("pattern") or json.dumps(args))
                    steps.append(f"{block.get('name')}: {_clip(detail)}")
                elif block.get("type") == "text" and block.get("text",
                                                               "").strip():
                    steps.append(f"says: {_clip(block['text'])}")
    return path, steps


def _codex_status(cwd):
    files = glob.glob(
        os.path.expanduser("~/.codex/sessions/*/*/*/rollout-*.jsonl"))
    # Newest first; only the first line of each file is read until one matches.
    for path in sorted(files, key=os.path.getmtime, reverse=True)[:50]:
        with open(path) as f:
            try:
                meta = json.loads(f.readline()).get("payload", {})
            except json.JSONDecodeError:
                continue
        if os.path.realpath(meta.get("cwd", "")) != cwd:
            continue
        steps = []
        with open(path) as f:
            for line in f:
                try:
                    payload = json.loads(line).get("payload", {})
                except json.JSONDecodeError:
                    continue
                kind = payload.get("type")
                if kind in ("function_call", "custom_tool_call"):
                    args = payload.get("arguments") or payload.get(
                        "input") or ""
                    try:
                        parsed = json.loads(args)
                        args = parsed.get("cmd") or parsed.get(
                            "command") or parsed
                    except (json.JSONDecodeError, AttributeError, TypeError):
                        pass
                    steps.append(f"{payload.get('name')}: {_clip(args)}")
                elif kind == "message" and payload.get("role") == "assistant":
                    text = " ".join(
                        part.get("text", "")
                        for part in payload.get("content", [])
                        if isinstance(part, dict))
                    if text.strip():
                        steps.append(f"says: {_clip(text)}")
        return path, steps
    return None, []


def _gemini_status(cwd):
    # Steps are stored as binary protobuf, so only readable tool arguments are extracted.
    files = glob.glob(
        os.path.expanduser("~/.gemini/antigravity-cli/conversations/*.db"))
    for path in sorted(files, key=os.path.getmtime, reverse=True)[:20]:
        try:
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            rows = db.execute(
                "select step_payload from steps order by idx").fetchall()
            db.close()
        except sqlite3.Error:
            continue
        blobs = [row[0] or b"" for row in rows]
        if not any(cwd.encode() in blob for blob in blobs):
            continue
        steps = []
        for blob in blobs:
            for run in re.findall(rb"[\x20-\x7e]{12,}", blob):
                text = run.decode()
                if text.lstrip("L:").startswith("{") or text.startswith(cwd):
                    steps.append(_clip(text.lstrip("L:")))
        return path, steps
    return None, []


STATUS_READERS = {
    "claude": _claude_status,
    "codex": _codex_status,
    "gemini": _gemini_status
}


def cmd_status(args):
    cwd = os.path.realpath(args.cwd)
    for family in [args.family] if args.family else FAMILIES:
        path, steps = STATUS_READERS[family](cwd)
        print(f"== {family}")
        if not path:
            print("   no session found for this directory")
            continue
        idle = int(time.time() - os.path.getmtime(path))
        print(f"   transcript: {path}")
        print(f"   last change: {idle}s ago, {len(steps)} steps")
        for step in steps[-args.steps:]:
            print(f"   - {step}")


def cmd_models(_args):
    config = load_config()
    for family in FAMILIES:
        entry = config.get(family, {})
        path = shutil.which(BINARIES[family])
        print(
            json.dumps({
                "family": family,
                "model": entry.get("model"),
                "effort": entry.get("effort"),
                "cli": path or "not installed",
            }))


def cmd_run(args):
    entry = load_config()[args.family]
    result = {
        "family": args.family,
        "model": entry["model"],
        "effort": entry["effort"],
        "session_id": args.session,
        "output": None,
        "ok": False,
        "error": None,
    }
    if not shutil.which(BINARIES[args.family]):
        result["error"] = f"{BINARIES[args.family]} CLI is not installed"
        print(json.dumps(result))
        return 1

    prompt = Path(args.prompt).read_text()
    reply, session, used_model, error = RUNNERS[args.family](entry["model"],
                                                             entry["effort"],
                                                             prompt, args.cwd,
                                                             args.session)
    result["session_id"] = session or args.session
    result["model"] = used_model or entry["model"]
    if error:
        result["error"] = error
    if reply is not None:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"{args.family}-{time.strftime('%Y%m%d-%H%M%S')}.md"
        out_file.write_text(reply)
        result["output"] = str(out_file)
        result["ok"] = error is None
    print(json.dumps(result))
    return 0 if result["ok"] else 1


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("models").set_defaults(func=cmd_models)
    run = sub.add_parser("run")
    run.add_argument("family", choices=FAMILIES)
    run.add_argument("--cwd", required=True)
    run.add_argument("--prompt", required=True)
    run.add_argument("--out", required=True)
    run.add_argument("--session")
    run.set_defaults(func=cmd_run)
    status = sub.add_parser("status")
    status.add_argument("--cwd", required=True)
    status.add_argument("--steps", type=int, default=8)
    status.add_argument("--family", choices=FAMILIES)
    status.set_defaults(func=cmd_status)
    args = parser.parse_args()
    sys.exit(args.func(args) or 0)


if __name__ == "__main__":
    main()
