#!/usr/bin/env python3
"""Runs inside a project's container, for hm-msg-image-test.sh: real Claude Code sessions, as a person starts them
in a terminal, with the made-up model of acpx-model.py. Standard library only.

  hm-msg-session.py start NAME ACCOUNT PID [OPTION...]   a session, which gets that process ID (0: any)
  hm-msg-session.py say NAME TEXT                        types TEXT into it
  hm-msg-session.py saw ACCOUNT REGEX                    waits until that account's model was sent such a text
  hm-msg-session.py never REGEX                          fails if any model was"""
import fcntl
import json
import os
import pty
import re
import select
import struct
import sys
import termios
import time

LOG = "/tmp/hm-msg-model.log"


def start(name, account, wanted, *options):
    folder = f"/home/dev/.accounts/claude/{account}"
    os.makedirs(folder, exist_ok=True)
    with open(folder + "/settings.json", "w", encoding="utf-8") as f:   # tool search off: this model does not search
        json.dump({"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:18766", "ANTHROPIC_AUTH_TOKEN": account, "ENABLE_TOOL_SEARCH": "false",
                           "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                           "BASH_DEFAULT_TIMEOUT_MS": "1500000", "BASH_MAX_TIMEOUT_MS": "1500000"}, "skipDangerousModePermissionPrompt": True}, f)
    try:
        with open(folder + "/.claude.json", encoding="utf-8") as f:
            known = json.load(f)
    except FileNotFoundError:
        known = {}
    known.update(hasCompletedOnboarding=True, theme="dark", bypassPermissionsModeAccepted=True)   # what it asks a person at first
    # A session of this account in the other project writes its own copy over this file. So that one has to have all folders too.
    for trusted in os.environ.get("HM_TEST_FOLDERS", os.getcwd()).split(":"):
        known.setdefault("projects", {}).setdefault(trusted, {}).update(hasTrustDialogAccepted=True, hasCompletedProjectOnboarding=True)
    with open(f"{folder}/.claude.json.{name}", "w", encoding="utf-8") as f:
        json.dump(known, f)
    os.replace(f"{folder}/.claude.json.{name}", folder + "/.claude.json")
    before = 0
    while before < int(wanted) - 1:   # process IDs count up
        before = os.fork()
        if not before:
            os._exit(0)
        os.waitpid(before, 0)
    pid, screen = pty.fork()
    if not pid:
        os.execvp("harness", ["harness", f"claude@{account}", "--name", name, "I am " + name, *options])
    if int(wanted) not in (0, pid):
        sys.exit(f"{name} got the process ID {pid}, not {wanted}")
    fcntl.ioctl(screen, termios.TIOCSWINSZ, struct.pack("4H", 50, 150, 0, 0))
    os.mkfifo(f"/tmp/{name}.keys")
    keys = os.open(f"/tmp/{name}.keys", os.O_RDWR)
    with open(f"/tmp/{name}.screen", "wb", buffering=0) as seen:
        while True:
            for ready in select.select([screen, keys], [], [])[0]:
                try:
                    data = os.read(ready, 65536)
                except OSError:   # it ended
                    return
                seen.write(data) if ready == screen else os.write(screen, data)


def say(name, text):
    for part in (text, "\r"):
        with open(f"/tmp/{name}.keys", "w", encoding="utf-8") as f:
            f.write(part)
        time.sleep(1)


def sent(account, pattern):
    def texts(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, (list, dict)):
            for v in value.values() if isinstance(value, dict) else value:
                yield from texts(v)
    with open(LOG, encoding="utf-8") as f:
        for line in f:
            if not line.endswith("\n"):
                break   # being written
            request = json.loads(line)
            if account in (None, request["key"]) and any(re.search(pattern, x) for x in texts(request["body"].get("messages"))):
                return True
    return False


def saw(account, pattern):
    for _ in range(80):
        if sent(account, pattern):
            return
        time.sleep(0.5)
    sys.exit(f"the model of {account} never got: {pattern}")


def never(pattern):
    if sent(None, pattern):
        sys.exit(f"a model got: {pattern}")


{"start": start, "say": say, "saw": saw, "never": never}[sys.argv[1]](*sys.argv[2:])
