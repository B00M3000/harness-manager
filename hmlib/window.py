"""hm window: the project's tmux workspace, opened on this terminal."""
import os
import re
import signal
import sys
import time
from pathlib import Path

from . import config, docker, plan, project, ui
from .errors import HmError

TOOLS = ("claude", "qwen", "agy")   # what guest/manager.py can run
LOCALTIME, ZONES = Path("/etc/localtime"), Path("/usr/share/zoneinfo")
ZONE = re.compile(r"([A-Za-z]{3,}|<[A-Za-z0-9+-]{3,}>)[+-]?[0-9][A-Za-z0-9<>+:.,/-]{0,60}")


def parser():
    ap = ui.Parser(
        prog="hm window", usage="hm window [PROJECT] [TOOL[@ACCOUNT]] [-n NAME]",
        description="Opens the project's windows here. They keep running when you leave (Ctrl+\\ then d) or the connection breaks.",
        examples=(("hm window app", "the windows, or the chooser"), ("hm window app claude@work", "a new window with a tool"), ("ssh -t HOST hm window app", "from another machine")))
    ap.add_argument("words", nargs="*", metavar="PROJECT, TOOL[@ACCOUNT]", help="without PROJECT: the one of this folder; with TOOL: a new window for it")
    ap.add_argument("-n", "--name", help="name of the new window, or of the open one to go to")
    return ap


def parse(argv):
    """(project or None for the current folder, tool or None, name or None)"""
    args = parser().parse_intermixed_args(argv)
    words = args.words
    if len(words) > 2:
        parser().error("give at most a project and a tool")
    # A project can be called "claude". Then the word means the project, as the tool can be started inside.
    tool = words.pop() if words and (len(words) == 2 or (config.is_tool(words[0]) and not config.is_project(words[0]))) else None
    if tool:
        name, _ = config.check_account(tool)
        if name not in TOOLS:
            raise HmError(f"hm window starts {', '.join(TOOLS)}. For {name}, open a shell in it, or use: hm run")
    if args.name is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._@-]{0,29}", args.name):
        raise HmError(f"Bad window name {args.name!r}: use letters, digits, spaces and . _ @ -, at most 30 characters.")
    return (words[0] if words else None), tool, args.name and args.name.strip()


def window(argv):
    name, tool, title = parse(argv)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise HmError("hm window needs a terminal. Over ssh, add -t: ssh -t HOST hm window PROJECT")
    p = project.find(name)
    folder = project.workdir(p)
    if project.ensure_running(p):   # the windows would hide that at once
        ui.line("Press Enter to open the windows")
    note, dead = _views(p)
    device = _device(note)
    gone = [word for old in dead for word in ("-x", _device(old))]
    cmd = ["/opt/hm/window", "-d", device, *gone, "-c", folder, *(["-n", title] if title else []), *([tool] if tool else [])]
    # In the project's main folder: tmux opens every later window there too.
    args = plan.exec_args(p, cmd, tty=True, cwd=p.code_dir, env={**plan.terminal_env(os.environ), **time_zone(os.environ)})
    # Docker does not tell a program inside that its terminal is gone (moby issue 9098). Without this
    # a lost phone would stay connected, and keep the windows as small as its screen.
    for s in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(s, _gone)
    code, left = 1, True
    try:
        code = docker.call(args)
    finally:
        if code != 0:
            leave = plan.exec_args(p, ["/opt/hm/window", "--leave", device], tty=False, cwd="/", interactive=False)
            left = docker.try_run(leave)[0] == 0
        for file in (*dead, *([note] if left else [])):
            file.unlink(missing_ok=True)
    if code > 128:   # it was ended from outside, so nothing has cleaned up this terminal
        _closed(p)
    return code


def _closed(p):
    """After a stop from somewhere else, such as from your phone."""
    ui.end_screen()
    for _ in range(6):   # its programs end a moment before the project itself has stopped
        code, state = docker.try_run(["container", "inspect", "-f", "{{.State.Running}}", p.container], timeout=5)
        if state.strip() != "true":
            break
        time.sleep(.5)
    if code == 0 and state.strip() == "false" or "no such" in state.lower():
        ui.note(f"The windows of {p.name} were closed because it stopped. To start it again: hm window {p.name}")


def time_zone(environ):
    """This machine's time zone for the clock, as a rule such as EST5EDT,M3.2.0,M11.1.0, which ends every file of
    a zone. Unlike a name it needs no list of zones in the project. Empty if there is none: then the project's counts."""
    name = environ.get("TZ", "").lstrip(":")
    try:
        rule = (ZONES / name if name else LOCALTIME).read_bytes().split(b"\n")[-2].decode("ascii")
    except (OSError, ValueError, IndexError):
        rule = name   # it can be a rule itself
    return {"TZ": rule} if ZONE.fullmatch(rule) else {}


def _started(pid):
    """When a process started: another one can get the same number later. None if there is no such process."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
            return f.read().rpartition(")")[2].split()[19]
    except (OSError, IndexError):
        return None


def _views(p):
    """(the note of this hm, the notes of those that ended without their clean-up). A note is an empty file
    PROJECT.PID-START. They are kept here, so nothing that a container says decides what is taken away."""
    folder = config.private_dir(config.paths().data_dir / "views")
    dead = [f for f in sorted(folder.glob(f"{p.name}.*-*"))
            if _started(_device(f).split("-")[1]) != _device(f).split("-")[2]]
    note = folder / f"{p.name}.{os.getpid()}-{_started(os.getpid())}"
    note.touch(mode=0o600)
    return note, dead


def _device(note):
    return "dev-" + note.name.rpartition(".")[2]


def _gone(number, frame):
    for s in (signal.SIGHUP, signal.SIGTERM):   # nothing may stop the clean-up that follows
        signal.signal(s, signal.SIG_IGN)
    sys.exit(128 + number)
