#!/usr/bin/python3 -Es
"""What every new window and split of hm window shows: what is open, what a restart cut off,
and what you can start. It runs the tool itself and comes back when the tool ends.

    manager.py [--new] TOOL[@ACCOUNT] | --continue ID | --shell    starts with that, without a question
    manager.py --popup                                             opens what you choose in a new window"""
import os
import select
import signal
import subprocess
import sys
import termios
import textwrap
import time
import traceback
import tty
import uuid
from contextlib import suppress
from pathlib import Path

from usage import STATE, duration, is_name, label, number, read_json, safe, write_json

GUEST = Path(os.environ.get("HM_GUEST", "/opt/hm"))
ACCOUNTS = Path(os.environ.get("HM_ACCOUNTS", "/home/dev/.accounts"))
BOOT_FILE = Path(os.environ.get("HM_BOOT_FILE", "/run/hm-boot-id"))
CGROUP = Path(os.environ.get("HM_CGROUP", "/sys/fs/cgroup"))
WINDOWS = STATE / "windows"
TOOLS = {"c": ("claude", "Claude"), "q": ("qwen", "Qwen"), "a": ("agy", "Antigravity")}
TITLES = dict(TOOLS.values())
ENDED = "ended"         # stands for a boot ID in a record that can be continued although nothing restarted
WIDTH = 38              # fits a phone: 40 columns, or the popup's border
SHOWN = 6               # rows of each list, so everything fits on a small screen
QUIET = 1               # seconds without a key press after which somebody has stopped typing
KEYS = "123456789acdefghijklmopqrstuvwxyz"   # to choose an account; b and n mean something else
# What a tool that crashed may have left on: other screen, mouse, focus, paste, keyboard modes, hidden cursor.
CLEAN = "\x1b[?1049l\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1004l\x1b[?2004l\x1b[>4;0m\x1b[<u\x1b[?1l\x1b>\x1b[?25h\x1b[0m"


class Hangup(BaseException):
    """The window was closed, or tmux is gone."""


# --- tmux

def here():
    try:
        return os.getcwd()
    except OSError:   # somebody deleted the folder
        return "/"


def tmux(*args):
    done = subprocess.run(["tmux", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
    return done.stdout if done.returncode == 0 else None


PANE = os.environ.get("TMUX_PANE", "")


def set_pane(name, window=""):
    """tmux.conf shows @hm_name in the window list; bar reads @hm_id."""
    tmux("set-option", "-p", "-t", PANE, "@hm_name", name, ";", "set-option", "-p", "-t", PANE, "@hm_id", window)


def popup_session():
    return "$" + os.environ.get("TMUX", "").rpartition(",")[2]


def viewer(window):
    """The session of the device that a key came from: the last active one that shows this window."""
    best = max((line.split("|") for line in (tmux("list-clients", "-F", "#{client_activity}|#{session_id}|#{window_id}") or "").splitlines()
                if line.endswith(f"|{window}")), key=lambda c: int(c[0] or 0), default=None)
    return best[1] if best else "main"


def open_windows(popup):
    """[(index, name, ID)] of the other windows."""
    mine = "" if popup else (tmux("display-message", "-p", "-t", PANE, "#{window_id}") or "").strip()
    rows = tmux("list-windows", "-t", popup_session() if popup else "=main:", "-F", "#{window_id}|#{window_index}|#{@hm_id}|#{E:@hm_label}")
    found = [line.split("|", 3) for line in (rows or "").splitlines()]
    return mine, [(row[1], safe(row[3]), row[2]) for row in found if len(row) == 4 and row[0] != mine]


# --- conversations

def boot_id():
    try:
        return BOOT_FILE.read_text().strip()
    except OSError:
        return ""


def cut_off():
    """[(ID, record)] of the conversations that ended without their tool, the first started one first."""
    now, found = boot_id(), []
    for file in WINDOWS.glob("*.json"):
        r = read_json(file)
        if (r.get("tool") in TITLES and is_name(r.get("account")) and isinstance(r.get("cwd"), str) and r.get("boot") != now
                and (r.get("session") is None or is_name(r["session"]))):
            r = {"session": None, "boot": "", **r, "started": number(r.get("started")) or 0}
            found.append((file.stem, r))
    return sorted(found, key=lambda f: f[1]["started"])


def usage_of(window):
    return read_json(WINDOWS / f"{window}.usage") if is_name(window) else {}


def kept(window):
    """What there is of the conversation, as far as the tool told: "there", "gone", or "" when nobody said anything yet.
    Claude writes the file with the first message, and deletes it when nobody used it for 30 days."""
    usage = usage_of(window)
    said, spoke = usage.get("transcript"), usage.get("title") or usage.get("context")
    if isinstance(said, str):
        return "there" if os.path.exists(said) else "gone" if spoke else ""
    return "there" if spoke else ""


def forget(window):
    for end in (".json", ".usage"):
        (WINDOWS / f"{window}{end}").unlink(missing_ok=True)


def tool_args(tool, key, session):
    """The options in tools/TOOL.json that start or continue the conversation with this ID; None if it cannot."""
    args = read_json(GUEST / "tools" / f"{tool}.json").get(key)
    return [a.replace("{id}", session) for a in args] if args and session else None


def can_continue(record):
    return tool_args(record["tool"], "resume", record["session"]) is not None


# --- running a tool

IGNORED = (signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP, signal.SIGTTOU)   # keys and job control
child = 0   # its process group, while one runs


def run_child(cmd, cwd=None, env=None):
    """Runs a program on this terminal, as a shell would. Returns its exit code, or minus the signal that killed it."""
    global child
    saved = termios.tcgetattr(0)
    pid = os.fork()
    if pid == 0:
        try:
            os.setpgid(0, 0)          # Ctrl-C and Ctrl-Z are for the tool, not for this chooser
            os.tcsetpgrp(0, os.getpid())
            for s in (*IGNORED, signal.SIGHUP, signal.SIGTERM, signal.SIGPIPE, signal.SIGXFSZ):
                signal.signal(s, signal.SIG_DFL)   # Python itself ignores the last two
            if cwd and os.path.isdir(cwd):
                os.chdir(cwd)
            os.execvpe(cmd[0], cmd, env or os.environ)
        except BaseException as e:
            print(f"Cannot start {cmd[0]}: {e}", flush=True)
        finally:
            os._exit(127)
    child = pid
    try:
        os.setpgid(pid, pid)          # whoever is first: the child or this
    except OSError:
        pass
    while True:
        _, status = os.waitpid(pid, os.WUNTRACED)
        if not os.WIFSTOPPED(status):
            break
        os.killpg(pid, signal.SIGCONT)   # Ctrl-Z: there is no shell here to come back from
    child = 0
    os.tcsetpgrp(0, os.getpgrp())
    termios.tcsetattr(0, termios.TCSADRAIN, saved)
    termios.tcflush(0, termios.TCIFLUSH)   # keys that were meant for the tool
    sys.stdout.write(CLEAN)
    sys.stdout.flush()
    return os.WEXITSTATUS(status) if os.WIFEXITED(status) else -os.WTERMSIG(status)


def qwen_defaults(env):
    """Qwen has no option for a status line, but it reads a file of defaults. Every setting of the owner wins over it."""
    key = "QWEN_CODE_SYSTEM_DEFAULTS_PATH"
    if not env.get(key) and not os.path.exists("/etc/qwen-code/system-defaults.json"):
        env[key] = str(STATE / "qwen-defaults.json")
        write_json(env[key], {"ui": {"statusLine": {"type": "command", "command": f"{GUEST}/usage.py qwen"}}})


def tool_env(window):
    # Without these two, an agent's own "tmux kill-server" cannot reach this tmux.
    env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
    if os.environ.get("HM_DEV_UID") == "1001":   # an isolated project. The clock needs it, but it tells where you are
        env.pop("TZ", None)
    if window:
        env["HM_WINDOW"] = window   # usage.py saves the numbers of this window under it
        env["HM_PANE"] = PANE       # for hooks, which cannot see TMUX_PANE
    return env


def run_tool(tool, account, new=False, old=None):
    """Starts a tool, or continues the conversation in the record old. Returns the line to show afterwards."""
    window = uuid.uuid4().hex[:12]
    session, args = str(uuid.uuid4()), None
    record = {"tool": tool, "account": account, "cwd": here()}
    if old:
        # Whoever renames the record first has the conversation: two windows must not both continue it.
        try:
            os.rename(WINDOWS / f"{old[0]}.json", WINDOWS / f"{window}.json")
        except OSError:
            return "Another window has that conversation."
        record = old[1]
        said, gone = usage_of(old[0]).get("transcript"), kept(old[0]) == "gone"
        if record["session"] and not gone:   # the same conversation, so its title and the rest still hold
            with suppress(OSError):
                os.rename(WINDOWS / f"{old[0]}.usage", WINDOWS / f"{window}.usage")
        else:
            forget(old[0])
        session = record["session"] or session
        # A conversation without a single message was never saved, so there is nothing to resume.
        if not isinstance(said, str) or os.path.exists(said):
            args = tool_args(tool, "resume", record["session"])
    if args is None:
        args = tool_args(tool, "new_session", session)
        if args is None:
            args, session = [], None   # usage.py fills it in, if the tool tells its ID
    write_json(WINDOWS / f"{window}.json", {**record, "session": session, "started": int(time.time()), "boot": boot_id()})
    set_pane(label(tool, account), window)
    show()
    env = tool_env(window)
    if tool == "qwen":
        qwen_defaults(env)
    cmd = [str(GUEST / "launch"), *(["--new"] if new else []), f"{tool}@{account}", *args]
    code, memory = None, out_of_memory()
    try:
        code = run_child(cmd, record["cwd"], env)
    finally:
        # Killed, for example because memory ran out, or tmux itself is gone: that can be continued. So can a
        # conversation that failed after Continue, because the tool may only be missing, and one that ended with an error.
        # Not after Ctrl-C (130): some tools may end like that on purpose. Every other end was on purpose.
        cut = (code < 0 or (old and code) or (code not in (0, 130) and kept(window) == "there") if code is not None
               else tmux("has-session", "-t", "=main") is None)
        file = WINDOWS / f"{window}.json"
        if cut and read_json(file):
            write_json(file, {**read_json(file), "boot": ENDED})
        else:
            forget(window)
    return ended(label(tool, account), code, memory)


def run_shell():
    set_pane("shell")
    memory = out_of_memory()
    code = run_child([os.environ.get("SHELL") or "bash"], env=tool_env(None))
    return ended("The shell", min(code, 0), memory)   # other codes are those of the last command


def out_of_memory():
    """(how many programs of the project the kernel has killed for lack of memory, how often the project was at its cap)"""
    try:
        counts = dict(line.split() for line in (CGROUP / "memory.events").read_text().splitlines())
        return int(counts["oom_kill"]), int(counts["oom"])
    except (OSError, ValueError, KeyError):
        return 0, 0


def has_cap():
    """hm gives a project without a cap the size of the machine, so that much is no cap."""
    try:
        return int((CGROUP / "memory.max").read_text()) < 0.98 * os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError):   # "max" is no number
        return False


def ended(name, code, memory):
    """What to show about an end that nobody may have expected. memory: what out_of_memory said before."""
    if code:
        settle()
    killed, capped = (now > before for now, before in zip(out_of_memory(), memory))
    if code in (-signal.SIGKILL, 128 + signal.SIGKILL) and killed:   # the second one from a tool that started itself once more
        project = safe(os.environ.get("HM_PROJECT") or os.uname().nodename)
        if capped and has_cap():
            return f"{name} was stopped because {project} reached its memory cap. More for it, without a restart, on the machine:\nhm set {project} memory=SIZE"
        return f"{name} was stopped because the machine ran out of memory. Run fewer agents at a time, or give a project a cap, on the machine:\nhm set {project} memory=SIZE"
    return f"{name} was stopped by signal {-code}." if code < 0 else f"{name} ended with code {code}." if code else ""


# --- the screen

def read_key():
    """One key press. Pasted text comes in one piece and is ignored: it must not start anything."""
    saved = termios.tcgetattr(0)
    try:
        tty.setraw(0, termios.TCSANOW)
        while True:
            key = os.read(0, 4096)
            if not key:
                raise Hangup
            if key == b"\x1b" and select.select([0], [], [], .05)[0]:
                key += os.read(0, 4096)
            name = {b"\r": "enter", b"\n": "enter", b"\x1b": "esc", b"\x1b[A": "up", b"\x1bOA": "up",
                    b"\x1b[B": "down", b"\x1bOB": "down"}.get(key)
            if name or (len(key) == 1 and 32 < key[0] < 127):
                return name or key.decode()
    finally:
        termios.tcsetattr(0, termios.TCSANOW, saved)


def settle():
    """Drops what is typed until the keys rest. A tool can end while somebody types into it, and the chooser
    would take the next letters as choices."""
    saved = termios.tcgetattr(0)
    sys.stdout.write("\r\n It ended. Stop typing to go on here.")
    sys.stdout.flush()
    try:
        tty.setraw(0, termios.TCSANOW)
        while select.select([0], [], [], QUIET)[0]:
            if not os.read(0, 4096):
                raise Hangup
    finally:
        termios.tcsetattr(0, termios.TCSANOW, saved)
    sys.stdout.write("\r\x1b[K\x1b[A")


def ask(question):
    """A typed line; "" for none."""
    sys.stdout.write(f" {question} ")
    sys.stdout.flush()
    line = os.read(0, 4096)
    if not line:
        print()
    return line.decode("utf-8", "replace").strip()


def show(*lines, clear=True):
    # Not the history (3J): the conversation of a tool that ended is in there.
    sys.stdout.write(("\x1b[H\x1b[2J" if clear else "\r\n") + "".join(f"{line}\r\n" for line in lines))
    sys.stdout.flush()


def bold(text):
    return f"\x1b[1m{text}\x1b[0m"


def row(mark, *words):
    return f"{mark}{'  '.join(w for w in words if w)}"[:WIDTH]


def folder_of(record):
    """The subfolder, when it is not the project's main folder."""
    return "" if record["cwd"] == here() else safe(os.path.basename(record["cwd"]), 16)


# --- choosing

def accounts(tool):
    try:
        return sorted(f.name for f in (ACCOUNTS / tool).iterdir() if is_name(f.name) and f.is_dir())
    except OSError:
        return []


def confirm_new(tool, account):
    """An account that does not exist yet, perhaps because of a typing mistake."""
    show(bold(f"There is no {label(tool, account)} yet"), clear=False)
    known = accounts(tool)
    if known:
        show(row(" There is: ", ", ".join(known)), clear=False)
    return ask("Create it? [y/N]:").lower() in ("y", "yes")


def new_account(tool=None):
    """("claude", "work", is it new), or None to go back."""
    if tool is None:
        show(bold("New account for which tool?"), *(f" {k} {title}" for k, (_, title) in TOOLS.items()), " b Back")
        key = read_key()
        if key not in TOOLS:
            return None
        tool = TOOLS[key][0]
    show(bold(f"New {TITLES[tool]} account"), " Use letters, digits, - and _.", " Enter alone goes back.")
    while True:
        name = ask("Name:")
        if not name:
            return None
        if is_name(name):
            break
        print(" That name cannot be used.")
    if name in accounts(tool):
        return tool, name, False
    return (tool, name, True) if confirm_new(tool, name) else None


def pick_account(tool):
    """Asks only when there is something to choose. The first login makes the account "default"."""
    known = accounts(tool)
    if len(known) < 2:
        return (tool, known[0], False) if known else (tool, "default", True)
    show(bold(f"{TITLES[tool]}: which account?"), *(row(f" {k} ", name) for k, name in zip(KEYS, known)), " n New account", " b Back")
    key = read_key()
    if key == "n":
        return new_account(tool)
    if key in KEYS and KEYS.index(key) < len(known):
        return tool, known[KEYS.index(key)], False
    return None


def main_screen(note, chosen, popup):
    """Shows the lists. Returns what the keys act on."""
    mine, windows = open_windows(popup)
    lost = cut_off()
    chosen = max(0, min(chosen, len(lost) - 1))
    columns = max(os.get_terminal_size().columns - 2, 20)
    lines = [f" {part}" for line in note.splitlines() for part in textwrap.wrap(line, columns)] + [""] if note else []
    if windows:
        lines.append(bold("Open windows"))
        lines += [row(f" {index} ", name, usage_of(window).get("title")) for index, name, window in windows[:SHOWN]]
        if len(windows) > SHOWN:
            lines.append(f"   and {len(windows) - SHOWN} more")
    if lost:
        by_restart = any(r["boot"] != ENDED for _, r in lost)
        lines.append(bold("Cut off by a restart" if by_restart else "Cut off"))
        first = max(0, min(chosen - SHOWN // 2, len(lost) - SHOWN))
        for i, (window, r) in list(enumerate(lost))[first:first + SHOWN]:
            lines.append(row(">" if i == chosen else " ", label(r["tool"], r["account"]), duration(time.time() - r["started"]),
                             folder_of(r), safe(usage_of(window).get("title"), WIDTH)))
        if len(lost) > SHOWN:
            lines.append(f"   {len(lost)} in all, choose with up and down")
        tool = lost[chosen][1]["tool"]
        if tool == "claude" and kept(lost[chosen][0]) == "gone":
            lines += [" Claude has deleted this conversation", " (it keeps them 30 days by default).", " Enter starts a new one, f forgets it"]
        elif can_continue(lost[chosen][1]) and kept(lost[chosen][0]) != "gone":
            lines.append(" Enter continues it, f forgets it")
        else:
            lines += [f" {TITLES[tool]} can only start fresh here:", " Enter starts it, f forgets it"]
    lines += [bold("Start"), " c Claude  q Qwen  a Antigravity", " s Shell  n New account  x Close"]
    # Below what the tool left on the screen, if it said why it ended.
    show(*lines, clear=not note)
    return mine, windows, lost, chosen


def choose(note, popup):
    """Waits for a choice: the arguments of this program that start it, or None to close."""
    at = 0
    while True:
        mine, windows, lost, at = main_screen(note, at, popup)
        note = ""
        key = read_key()
        if key == "x" or (popup and key == "esc"):
            return None
        if key == "s":
            return ["--shell"]
        if key in ("up", "down"):
            at += 1 if key == "down" else -1
        elif key == "enter" and lost:
            return ["--continue", lost[at][0]]
        elif key == "f" and lost:
            window, r = lost[at]
            show(f" Forget {label(r['tool'], r['account'])}? Only this entry goes;", " the tool keeps the conversation.", clear=False)
            if ask("[y/N]:").lower() in ("y", "yes"):
                forget(window)
        elif key in TOOLS or key == "n":
            picked = pick_account(TOOLS[key][0]) if key in TOOLS else new_account()
            if picked:
                tool, account, new = picked
                return [*(["--new"] if new else []), f"{tool}@{account}"]
        elif key.isdigit() and any(key == index for index, _, _ in windows):
            tmux("select-window", "-t", f"{popup_session() if popup else viewer(mine)}:{key}")
            if popup:
                return None


def start(args):
    """Does what choose() returned, or what hm window passed on. Returns the note for the next screen."""
    new = args[:1] == ["--new"]
    what = args[-1]
    if what == "--shell":
        return run_shell()
    if args[0] == "--continue":
        old = next((r for r in cut_off() if r[0] == what), None)
        if not old:
            return "Another window has that conversation."
        tool, account = old[1]["tool"], old[1]["account"]
        if account not in accounts(tool):
            return f"The account {label(tool, account)} is gone."
        return run_tool(tool, account, old=old)
    tool, at, account = what.partition("@")
    if tool not in TITLES or (at and not is_name(account)):
        return "hm window does not know that tool or account."
    if not at:
        picked = pick_account(tool)
        if not picked:
            return ""
        tool, account, new = picked
    elif not new and account not in accounts(tool):
        if not confirm_new(tool, account):
            return ""
        new = True
    return run_tool(tool, account, new)


def main():
    args = sys.argv[1:]
    popup = args == ["--popup"]
    if popup:
        args = choose("", True)
        if args:
            tmux("new-window", "-t", f"{popup_session()}:", str(GUEST / "manager.py"), *args)
        return
    note = ""
    while True:
        if args:
            note = start(args)
        set_pane("choose")
        args = choose(note, False)
        if args is None:
            return


def hang_up(number, frame):
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if child:
        for s in (signal.SIGHUP, signal.SIGCONT):
            try:
                os.killpg(child, s)
            except OSError:
                pass
    raise Hangup


if __name__ == "__main__":
    for s in IGNORED:
        signal.signal(s, signal.SIG_IGN)
    for s in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(s, hang_up)
    try:
        main()
    except Hangup:
        sys.exit(1)
    except Exception:   # otherwise the window would close before anyone can read why
        traceback.print_exc()
        ask("Something went wrong in hm. Enter closes this window.")
