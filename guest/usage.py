#!/usr/bin/python3 -Es
"""The status line command of Claude, Qwen and Antigravity: usage.py [TOOL]. With "session" after it: Claude's SessionStart hook.
The tool runs it with its numbers as JSON on stdin. It saves them for bar, the lines at the
bottom of hm window, and then runs the status line command of the owner, if there is one."""
import json
import math
import os
import re
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

STATE = Path(os.environ.get("HM_STATE", "/home/dev/.hm"))
# The folder of the account that is in use: launch sets it for the tool, so it is set here too.
FOLDER = {"claude": "CLAUDE_CONFIG_DIR", "qwen": "QWEN_HOME", "agy": "HOME"}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")   # an account, a session ID, a window ID


# --- shared with bar and manager.py

def safe(text, limit=40):
    """Only harmless characters. In a tmux format "#(" runs a command, and an escape
    sequence could do anything to the terminal. A tool, a file or an agent chose this text."""
    return re.sub(r"[^A-Za-z0-9 ._@:/+()%-]", "", text)[:limit].strip() if isinstance(text, str) else ""


def is_name(text):
    return isinstance(text, str) and bool(NAME.fullmatch(text))


def label(tool, account):
    return tool if account == "default" else f"{tool}@{account}"


def read_json(path):
    """The object in a file; {} when it is missing or broken. Never waits, even if it is a pipe."""
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC), encoding="utf-8") as f:
            data = json.loads(f.read(1 << 20))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError, RecursionError):
        return {}


def write_json(path, data):
    """In one step, so nobody ever reads half a file. mkstemp makes it 0600."""
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".hm-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(temp, path)
    except BaseException:
        os.unlink(temp)
        raise


def number(value):
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
    return value if ok else None


def duration(seconds):
    minutes = int(max(seconds, 0)) // 60
    if minutes < 60:
        return f"{minutes}m"
    return f"{minutes // 60}h{minutes % 60:02}m" if minutes < 1440 else f"{minutes // 1440}d{minutes % 1440 // 60}h"


def limits_now(usage, now):
    """[(name, percent, seconds until it starts again or None)] of an account. Percent is None when it has started
    again since: the old number says nothing then."""
    rows, limits = [], usage.get("limits")
    for name, limit in limits.items() if isinstance(limits, dict) else ():
        used, name = number(limit.get("used")) if isinstance(limit, dict) else None, safe(name, 20)
        if used is not None and name:
            end = number(limit.get("resets"))
            over = end is not None and end <= now
            rows.append((name, None if over else used, end - now if end and not over else None))
    return rows


def cost_now(usage, limits):
    """"~$1.23" for the conversation that usage is about, or "" when a limit of its account counts instead."""
    cost = number(usage.get("cost"))
    return f"~${cost:.2f}" if cost and all(used is None for _, used, _ in limits) else ""


# --- reading what a tool sent

def part(data, *keys):
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data


def limits_of(tool, data, now):
    found = {}
    if tool == "claude":
        for name, key in (("5h", "five_hour"), ("7d", "seven_day")):
            used = number(part(data, "rate_limits", key, "used_percentage"))
            if used is not None:
                found[name] = {"used": used, "resets": number(part(data, "rate_limits", key, "resets_at"))}
    elif tool == "agy" and isinstance(data.get("quota"), dict):
        for name, bucket in list(data["quota"].items())[:4]:
            left = number(part(bucket, "remaining_fraction"))
            if left is None or left > 1 or part(bucket, "disabled") or not safe(name, 20):
                continue
            seconds, end = number(part(bucket, "reset_in_seconds")), None
            if seconds is not None:
                end = now + seconds
            elif isinstance(part(bucket, "reset_time"), str):
                try:
                    end = datetime.fromisoformat(bucket["reset_time"].replace("Z", "+00:00")).timestamp()
                except ValueError:
                    pass
            found[safe(name, 20)] = {"used": (1 - left) * 100, "resets": end}
    return found


def numbers(tool, data):
    cost = part(data, "cost", "total_cost_usd" if tool == "claude" else "total_usd")
    return {"model": safe(part(data, "model", "display_name"), 24),
            "context": number(part(data, "context_window", "used_percentage")), "cost": number(cost)}


def save_account(tool, folder, data, session, now):
    """Several windows can use one account, and an idle one keeps sending its old numbers.
    So only what changed since the last time counts as news. Returns whether there was any."""
    file = folder / ".hm-usage.json"
    old = read_json(file)
    new, limits = numbers(tool, data), limits_of(tool, data, now)
    print_of = [{k: v["used"] for k, v in limits.items()}, new["cost"], part(data, "cost", "total_api_duration_ms"),
                part(data, "context_window", "total_input_tokens")]
    seen_by = old.get("sessions") if isinstance(old.get("sessions"), dict) else {}
    if seen_by.get(session) == print_of:
        return False
    seen_by.pop(session, None)
    known = old.get("limits") if isinstance(old.get("limits"), dict) else {}
    write_json(file, {**new, "limits": {**known, **limits},
                      "seen": now if limits or not known else number(old.get("seen")) or 0,
                      "sessions": {**dict(list(seen_by.items())[-19:]), session: print_of}})
    return True


def save_window(window, tool, account, data, session, now):
    """For the bar of this window, and so that Continue finds the conversation again:
    /clear starts one with another ID, and Antigravity chooses its ID itself."""
    file = STATE / "windows" / f"{window}.json"
    record = read_json(file)
    if (record.get("tool"), record.get("account")) != (tool, account):
        return   # started by the tool in this window, with another account
    transcript = data.get("transcript_path")
    write_json(file.with_suffix(".usage"), {
        **numbers(tool, data), "tool": tool, "account": account, "seen": now,
        "title": safe(data.get("session_name") or data.get("conversation_title"), 60),
        "transcript": transcript if isinstance(transcript, str) else None})
    if session and record.get("session") != session and file.exists():
        write_json(file, {**record, "session": session})


def save_session(tool, data):
    """At once after /clear or /resume, and not only with the next status line. "startup" is no news: the chooser
    chose that ID. A Claude that an agent runs in this window has no HM_WINDOW: launch takes it away."""
    window, session = os.environ.get("HM_WINDOW", ""), data.get("session_id")
    if data.get("source") == "startup" or not is_name(window) or not is_name(session):
        return
    file = STATE / "windows" / f"{window}.json"
    record, account = read_json(file), Path(os.environ.get(FOLDER[tool]) or "/").name
    if (record.get("tool"), record.get("account")) != (tool, account):
        return
    write_json(file, {**record, "session": session})
    transcript = data.get("transcript_path")
    write_json(file.with_suffix(".usage"), {**read_json(file.with_suffix(".usage")),
                                            "transcript": transcript if isinstance(transcript, str) else None})


def save(tool, data):
    folder = Path(os.environ.get(FOLDER[tool]) or "/")
    if folder.parent.name != tool or not is_name(folder.name) or not folder.is_dir():
        return   # not one of hm's accounts
    session = data.get("session_id") or data.get("conversation_id")
    session = session if is_name(session) else ""
    now = int(time.time())
    if save_account(tool, folder, data, session, now):
        used = STATE / "used" / f"{tool}@{folder.name}"   # when this project last used it. launch notes every start
        used.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        used.touch(mode=0o600)
    window = os.environ.get("HM_WINDOW", "")
    if is_name(window):
        save_window(window, tool, folder.name, data, session, now)


# --- what the tool shows

def owners_command(tool, data):
    """The status line that the owner set up. hm's own replaces it, so it has to be run from here."""
    folder = os.environ.get(FOLDER[tool]) or "/"
    files = [Path(folder, "settings.json")]
    if tool == "agy":
        files = [Path(folder, ".gemini/antigravity-cli/settings.json")]
    elif tool == "claude" and isinstance(part(data, "workspace", "project_dir"), str):
        # Claude's own order. It runs no status line at all in a folder that is not trusted yet.
        project = Path(data["workspace"]["project_dir"], ".claude")
        files = [project / "settings.local.json", project / "settings.json", *files]
    for file in files:
        line = read_json(file).get("statusLine")
        if isinstance(line, dict) and isinstance(line.get("command"), str) and line["command"].strip():
            return line["command"] if line.get("enabled", True) else None
    return None


def main():
    tool = sys.argv[1] if len(sys.argv) > 1 else "claude"
    raw = sys.stdin.buffer.read()
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        data = None
    if tool not in FOLDER or not isinstance(data, dict):
        return
    hook = sys.argv[2:] == ["session"]
    try:
        (save_session if hook else save)(tool, data)
    except OSError as e:   # a full disk must not take the owner's status line away
        print(f"hm: cannot save usage: {e}", file=sys.stderr)
    if hook:
        return   # what a hook prints goes to the model
    # Qwen lets the owner's own command win by itself.
    command = None if tool == "qwen" or os.environ.get("HM_STATUS") else owners_command(tool, data)
    if command:
        os.environ["HM_STATUS"] = "1"   # in case that command is this one
        with tempfile.TemporaryFile() as f:
            f.write(raw)
            f.flush()
            f.seek(0)
            os.dup2(f.fileno(), 0)
        # Becomes the command, so the tool can stop it when it takes too long.
        os.execv("/bin/sh", ["sh", "-c", command])
    if tool == "claude" and not os.environ.get("HM_WINDOW"):   # hm window shows it at the bottom
        account = Path(os.environ.get("CLAUDE_CONFIG_DIR") or "default")
        name, usage = account.name if is_name(account.name) else "default", numbers(tool, data)
        full, limits = usage["context"], limits_now(read_json(account / ".hm-usage.json"), time.time())
        line = " | ".join(filter(None, [
            label(tool, name), usage["model"], "" if full is None else f"ctx {full:.0f}%",
            *(f"{name} ?" if used is None else f"{name} {used:.0f}%" + (f" ({duration(left)})" if left else "") for name, used, left in limits),
            cost_now(usage, limits)]))
        columns = os.environ.get("COLUMNS", "")
        print(line[:max(int(columns) - 4, 20) if columns.isdigit() else 200])


if __name__ == "__main__":
    main()
