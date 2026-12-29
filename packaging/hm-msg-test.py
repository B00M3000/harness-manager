#!/usr/bin/env python3
"""Tests hm-msg with made-up sessions. Needs no Docker, no login and no Claude Code. Standard library only.
hm-msg-image-test.sh does it with the real Claude Code."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HM_MSG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hm-msg")
t = tempfile.mkdtemp()
socks = t + "/cc-socks"
os.mkdir(socks)
running = []
# A made-up session: it listens where Claude Code would. "other" listens at the address of another process.
SESSION = """
import os, socket, sys, threading
def answer():
    while True:
        s.accept()[0].close()
s = socket.socket(socket.AF_UNIX)
s.bind(f"{sys.argv[1]}/{sys.argv[2] if sys.argv[2:] else os.getpid()}.sock")
s.listen(5)
threading.Thread(target=answer, daemon=True).start()
print(flush=True)
sys.stdin.read()
"""


def session(account, *args, name=None, record=None, **env):
    """Returns its address. record changes what its file says, None as record means that there is no file."""
    folder = f"{t}/accounts/{account}"
    os.makedirs(folder + "/sessions", exist_ok=True)
    p = subprocess.Popen([sys.executable, "-c", SESSION, socks, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         cwd=folder, env={**os.environ, "CLAUDE_CONFIG_DIR": folder, **env})
    running.append(p)
    p.stdout.readline()
    path = f"{socks}/{args[0] if args else p.pid}.sock"
    if name is not None:
        with open(f"/proc/{p.pid}/stat", encoding="utf-8") as f:
            started = f.read().rpartition(")")[2].split()[19]
        with open(f"{folder}/sessions/{p.pid}.json", "w", encoding="utf-8") as f:
            json.dump({"pid": p.pid, "procStart": started, "pidDomain": "linux:x:" + os.readlink("/proc/self/ns/pid"),
                       "messagingSocketPath": path, "name": name, "status": "idle", **(record or {})}, f)
    return "uds:" + path


def hm_msg(*args, code=0, **env):
    env = {**{k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "HM_"))}, **env}
    p = subprocess.run([HM_MSG, *args], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    out = p.stdout.decode()
    assert p.returncode == code, f"hm-msg {args} gave {p.returncode}: {out}"
    return out


def row(address, out):
    found = [line for line in out.splitlines() if address + "  " in line]
    assert len(found) <= 1, out
    return found[0].split("  ")[0] if found else None


try:
    bob, twin = session("work", name="bob"), session("default", name="bob")
    out = hm_msg("ls")
    assert row(bob, out) == row(twin, out) == "bob", out
    assert f"work     idle    {bob}  {t}/accounts/work" in out, out

    # The file is about another process: another container, an earlier process with this ID, another socket.
    for wrong in ({"pidDomain": "linux:x:pid:[1]"}, {"procStart": "1"}, {"messagingSocketPath": "/tmp/x"}, {"pidDomain": None}):
        address = session("work", name="eve", record=wrong)
        assert row(address, hm_msg("ls")) == "(name unknown)", (wrong, hm_msg("ls"))
    nameless = session("work")
    assert row(nameless, hm_msg("ls")) == "(name unknown)"

    # Not a session: somebody else at the address, a link, a socket that nobody listens on.
    other = session("work", "1")
    os.symlink(bob[4:], socks + "/2.sock")
    dead = session("work", name="dead")
    running[-1].stdin.close()
    running.pop().wait()
    out = hm_msg("ls")
    for address in (other, f"uds:{socks}/2.sock", dead):
        assert address not in out, out

    # Names are data.
    address = session("work", name="a\x1b[31m\nuds:/fake   \u202e\u2028" + "x" * 200)
    out = hm_msg("ls")
    assert row(address, out) == ("a?[31m?uds:/fake ??" + "x" * 200)[:77] + "...", ascii(out)

    # Workers of acpx: not listed, and they get no list.
    worker = session("work", name="worker", HM_WORKER="1")
    assert worker not in hm_msg("ls")
    assert "not available" in hm_msg("ls", code=1, HM_WORKER="1")

    # From a session: without itself. Where it cannot even see itself, it says so.
    out = hm_msg("ls", CLAUDE_CODE_MESSAGING_SOCKET=bob[4:])
    assert bob not in out and row(twin, out) == "bob" and "SendMessage" in out, out
    assert "sandbox" in hm_msg("ls", code=1, CLAUDE_CODE_MESSAGING_SOCKET="/tmp/x")
    assert "usage" in hm_msg(code=1) and "usage" in hm_msg("send", "bob", "x", code=1)
finally:
    for p in running:
        p.stdin.close()
        p.wait()
    shutil.rmtree(t)
print("hm-msg test passed")
