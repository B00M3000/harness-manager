"""The chooser in hm window, in a real tmux with stub tools. Skipped without tmux."""
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

GUEST = Path(__file__).resolve().parent.parent / "guest"
TMUX = os.environ.get("HM_TEST_TMUX") or shutil.which("tmux")

# Stands for guest/launch: notes how it was started, then does what is typed into it.
LAUNCH = r"""#!/bin/sh
printf '%s|%s|%s|%s\n' "$*" "$PWD" "${TMUX-}${TMUX_PANE-}" "$HM_WINDOW" >> "$HM_STATE/launched"
if [ -e "$HM_STATE/broken" ]; then rm "$HM_STATE/broken"; echo "not installed yet"; exit 127; fi
echo "RUNNING $*"
[ -z "$QWEN_CODE_SYSTEM_DEFAULTS_PATH" ] || echo "DEFAULTS $(cat "$QWEN_CODE_SYSTEM_DEFAULTS_PATH")"
while read -r word arg; do
  case $word in
    exit) exit "$arg" ;;
    crash) printf '\033[?1049h\033[?1000h\033[?25l'; kill -9 $$ ;;
    stop) kill -STOP $$; echo "GOES ON" ;;
    report) "$HM_GUEST/usage.py" "${1%@*}" < "$arg" ;;
    size) stty size ;;
    pane) echo "PANE $HM_PANE" ;;
    copy) printf '\033]52;c;%s\a' "$arg" ;;
  esac
done
"""


def wait(check, what, seconds=8):
    """The first true result of check()."""
    end = time.monotonic() + seconds
    while True:
        found = check()
        if found:
            return found
        if time.monotonic() > end:
            raise AssertionError(f"waited in vain for {what() if callable(what) else what}")
        time.sleep(.05)


class Workspace:
    """A project's inside: its folders, a stub launch, and devices of any size.
    A second tmux plays the terminals, so a test sees exactly what a person would see.
    icons: with the symbols of a Nerd Font in the bar; without them a window is found by "1 choose"."""

    def __init__(self, icons=False):
        self.root = Path(tempfile.mkdtemp(prefix="hm-test-"))
        self.guest, self.state, self.accounts, self.code = (self.root / d for d in ("guest", "state", "accounts", "code"))
        for folder in (self.state, self.accounts, self.code, self.root / "sock"):
            folder.mkdir()
        shutil.copytree(GUEST, self.guest, ignore=shutil.ignore_patterns("__pycache__"))
        (self.guest / "launch").write_text(LAUNCH)
        (self.state / "icons").write_text("on\n" if icons else "off\n")
        self.boot("boot-1")
        self.env = {"PATH": f"{Path(TMUX).parent}:/usr/bin:/bin", "HOME": str(self.root), "LANG": "C.UTF-8", "SHELL": "/bin/sh",
                    "TERM": "xterm-256color", "TMUX_TMPDIR": str(self.root / "sock"), "HM_STATE": str(self.state),
                    "HM_ACCOUNTS": str(self.accounts), "HM_BOOT_FILE": str(self.root / "boot-id")}
        self.outside("new-session", "-d", "-s", "keep", "sleep 600")
        self.outside("set-option", "-g", "status", "off")

    def close(self):
        choosers = [int(pid) for pid in self.inside("list-panes", "-a", "-F", "#{pane_pid}").split() if pid.isdigit()]
        for socket in ("hm", "outside"):
            self.run("-L", socket, "kill-server")
        for pid in choosers:   # they still write their record
            wait(lambda: not os.path.exists(f"/proc/{pid}"), "a chooser to end")
        shutil.rmtree(self.root, ignore_errors=True)

    def boot(self, name):
        (self.root / "boot-id").write_text(name + "\n")

    def run(self, *args):
        done = subprocess.run([TMUX, *args], env=self.env, cwd=self.code, capture_output=True, text=True, timeout=10)
        return (done.stdout or done.stderr).rstrip("\n")

    def inside(self, *args):
        return self.run("-L", "hm", *args)

    def outside(self, *args):
        return self.run("-L", "outside", "-f", "/dev/null", *args)

    def account(self, *names):
        for name in names:
            tool, _, account = name.partition("@")
            (self.accounts / tool / account).mkdir(parents=True)

    def record(self, name, tool="claude", account="work", session="aaaa-1", boot="boot-0", started=None, usage=None, **more):
        folder = self.state / "windows"
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.json").write_text(json.dumps({
            "tool": tool, "account": account, "cwd": str(self.code), "session": session,
            "started": started or int(time.time()) - 7200, "boot": boot, **more}))
        if usage:
            (folder / f"{name}.usage").write_text(json.dumps(usage))

    def records(self):
        return {f.stem: json.loads(f.read_text()) for f in (self.state / "windows").glob("*.json")}

    def launched(self):
        """[(arguments, folder, TMUX variables, HM_WINDOW)]"""
        file = self.state / "launched"
        return [tuple(line.split("|")) for line in file.read_text().splitlines()] if file.exists() else []


class Device:
    """Someone's terminal that runs guest/window."""
    count = 0

    def __init__(self, ws, *args, columns=80, rows=24):
        Device.count += 1
        self.ws, self.name, self.rows = ws, f"device{Device.count}", rows
        ws.outside("new-session", "-d", "-s", self.name, "-x", str(columns), "-y", str(rows), "-c", str(ws.code),
                   str(ws.guest / "window"), "-d", self.name, *args)

    def screen(self):
        return self.ws.outside("capture-pane", "-p", "-t", self.name)

    def see(self, *texts):
        return wait(lambda: all(t in self.screen() for t in texts) and self.screen(), lambda: f"{texts} on:\n{self.screen()}")

    def gone(self, text):
        wait(lambda: text not in self.screen(), lambda: f"{text!r} to go from:\n{self.screen()}")

    def press(self, *keys):
        for key in keys:
            self.ws.outside("send-keys", "-t", self.name, key)
            time.sleep(.05)

    def type(self, text):
        self.ws.outside("send-keys", "-t", self.name, "-l", text)
        self.press("Enter")

    def drop(self):
        """The connection breaks: the terminal is gone at once."""
        self.ws.outside("kill-session", "-t", self.name)


@unittest.skipUnless(TMUX, "tmux is not installed")
class ChooserTest(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()
        self.addCleanup(self.ws.close)

    def start(self, *args, **kw):
        """A device that shows the chooser."""
        device = Device(self.ws, *args, **kw)
        device.see("Start", "x Close")
        return device

    def last(self, count=1):
        """What was launched last, once there are count launches."""
        return wait(lambda: len(self.ws.launched()) >= count and self.ws.launched()[count - 1], f"launch {count}")

    def test_nothing_starts_without_a_key_press(self):
        self.ws.record("old")
        self.ws.account("claude@work")
        d = self.start()
        time.sleep(.3)
        d.press("Space", "z", "9", "Escape", "Tab", "C-c", "C-z", "C-\\", "C-\\")   # keys without a meaning
        self.ws.outside("set-buffer", "c\rs\r")
        self.ws.outside("paste-buffer", "-t", d.name)   # and pasted text that contains some with one
        time.sleep(.3)
        d.see("Start", "x Close")
        self.assertEqual(self.ws.launched(), [])

    def test_first_account_is_default(self):
        d = self.start()
        d.press("c")
        d.see("RUNNING", "claude@default")
        args, folder, tmux, window = self.last()
        self.assertRegex(args, r"^--new claude@default --session-id [0-9a-f-]{36}$")
        self.assertEqual((folder, tmux), (str(self.ws.code), ""))   # no TMUX and no TMUX_PANE
        d.type("pane")
        d.see(f"PANE {self.ws.inside('display-message', '-p', '-t', '=main:', '#{pane_id}')}")
        record = self.ws.records()[window]
        self.assertEqual({k: record[k] for k in ("tool", "account", "cwd", "boot")},
                         {"tool": "claude", "account": "default", "cwd": str(self.ws.code), "boot": "boot-1"})
        self.assertIn(record["session"], args)
        self.assertEqual((self.ws.state / "windows" / f"{window}.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.ws.state / "windows").stat().st_mode & 0o777, 0o700)

    def test_a_normal_exit_returns_to_the_list(self):
        self.ws.account("qwen@default")
        d = self.start()
        d.press("q")
        screen = d.see("RUNNING qwen@default --session-id", "DEFAULTS").replace("\n", "")
        self.assertIn(f'"command": "{self.ws.guest}/usage.py qwen"', screen)   # below every setting of the owner
        d.type("exit 0")
        screen = d.see("Start", "x Close")
        self.assertNotIn("ended", screen)
        self.assertEqual(self.ws.records(), {})

    def test_exit_code_is_shown(self):
        self.ws.account("claude@work")
        d = self.start()
        d.press("c")
        d.see("RUNNING")
        d.type("exit 3")
        d.see("claude@work ended with code 3.", "RUNNING", "x Close")   # what it printed stays readable
        self.assertEqual(self.ws.records(), {})
        d.press("z")
        d.gone("ended with code")

    def test_a_crash_can_be_continued_and_the_screen_works_again(self):
        self.ws.account("claude@work")
        d = self.start()
        d.press("c")
        d.see("RUNNING")
        session = self.last()[0].split()[-1]
        d.type("crash")
        self.assertNotIn("by a restart", d.see("claude@work was stopped by signal 9.", "Cut off", "Enter continues it"))
        self.assertEqual(self.ws.inside("display-message", "-p", "-t", "=main:", "#{alternate_on}#{mouse_any_flag}#{cursor_flag}"), "001")
        d.press("Enter")
        self.assertEqual(self.last(2)[0], f"claude@work --resume {session}")

    def ends(self, how, count=1, usage=None, says="x Close"):
        """Starts Claude, which tells usage about its conversation and then ends like that. Returns the device and its window."""
        d = self.start()
        d.press("c")
        window = self.last(count)[3]
        d.see("RUNNING")
        if usage:
            (self.ws.state / "windows" / f"{window}.usage").write_text(json.dumps(usage))
        d.type(how)
        d.see("Start", says)
        return d, window

    def test_a_conversation_that_ended_with_an_error_can_be_continued(self):
        """A crash of Claude, or a script that ended it. Ctrl-C and a normal end are what the user wanted."""
        self.ws.account("claude@work")
        said = self.ws.root / "said.jsonl"
        said.touch()
        usage = {"title": "Fix the parser", "transcript": str(said)}
        for count, code in enumerate((0, 130), 1):
            d, _ = self.ends(f"exit {code}", count, usage)
            self.assertNotIn("Cut off", d.screen())
            self.assertEqual(self.ws.records(), {})
            d.press("x")
        for count, code in ((3, 1), (5, 143)):
            d, window = self.ends(f"exit {code}", count, usage, f"claude@work ended with code {code}.")
            d.see("Cut off", ">claude@work  0m  Fix the parser", "Enter continues it")
            session = self.ws.records()[window]["session"]
            d.press("Enter")
            self.assertEqual(self.last(count + 1)[0], f"claude@work --resume {session}")
            d.see("RUNNING")
            d.type("exit 0")
            d.see("Start", "x Close")
            self.assertEqual(self.ws.records(), {})
            d.press("x")

    def test_an_error_before_the_first_message_leaves_nothing(self):
        self.ws.account("claude@work")
        self.ends("exit 1", usage={"title": "", "transcript": str(self.ws.root / "never-written.jsonl")}, says="ended with code 1.")
        self.assertEqual(self.ws.records(), {})

    def memory(self, killed, at_cap, cap):
        folder = self.ws.root / "cgroup"
        folder.mkdir(exist_ok=True)
        (folder / "memory.events").write_text(f"low 0\nhigh 0\nmax 7\noom {at_cap}\noom_kill {killed}\noom_group_kill 0\n")
        (folder / "memory.max").write_text(f"{cap}\n")
        self.ws.outside("set-environment", "-g", "HM_CGROUP", str(folder))
        self.ws.outside("set-environment", "-g", "HM_PROJECT", "app")

    def test_out_of_memory_is_named(self):
        """The kernel counts what it killed, and how often the project itself was at its cap."""
        self.ws.account("claude@work")
        machine = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        cap, none = 1 << 28, machine // 4096 * 4096   # hm gives a project without a cap the size of the machine
        for count, (after, limit, says) in enumerate((((4, 3), cap, "because app reached its memory cap."), ((4, 2), cap, "because the machine ran out of memory."),
                                                      ((4, 3), none, "because the machine ran out of memory."), ((3, 2), cap, "by signal 9."),
                                                      ((4, 3), cap, "stopped because app reached its memory cap.")), 1):
            with self.subTest(says=says, after=after):
                end = "exit 137" if says.startswith("stopped") else "crash"
                self.memory(3, 2, limit)
                d = self.start(columns=100)
                d.press("c")
                self.last(count)
                d.see("RUNNING")
                self.memory(*after, limit)
                d.type(end)
                screen = d.see("claude@work was stopped", "x Close")
                self.assertIn(says, " ".join(screen.split()))
                (self.assertIn if "memory" in says else self.assertNotIn)("\n hm set app memory=SIZE\n", screen)
                if end == "crash":
                    d.see("Enter continues it")
                    d.press("f")
                    d.see("Forget claude@work?")
                    d.type("y")
                    d.gone("Cut off")
                d.press("x")

    def test_out_of_memory_on_a_phone(self):
        self.ws.account("claude@work")
        self.memory(0, 0, 1 << 28)
        d = self.start(columns=40)
        d.press("c")
        d.see("RUNNING")
        self.memory(1, 1, 1 << 28)
        d.type("crash")
        d.see("claude@work was stopped because app", "\n hm set app memory=SIZE\n")   # no word is cut in two

    def test_what_you_type_into_a_tool_that_ends_chooses_nothing(self):
        """A single letter starts something in the chooser, so the rest of a sentence must not get there."""
        self.ws.account("claude@work", "qwen@work")
        d = self.start()
        for count, (end, text, says) in enumerate((("crash", "summarise it", "claude@work was stopped by signal 9."),
                                                   ("exit 1", "quickly fix", "claude@work ended with code 1.")), 1):
            d.press("c")
            self.last(count)
            d.see("RUNNING")
            d.type(end)
            d.see("Stop typing to go on here.")
            for key in text:
                d.press("Space" if key == " " else key)
                time.sleep(.1)   # longer than a second in all
            d.press("Enter")
            self.assertNotIn("x Close", d.screen())
            screen = d.see(says, "RUNNING", "x Close")
            self.assertNotIn("Stop typing", screen)
            self.assertEqual(len(self.ws.launched()), count)
            d.see("1 choose")   # and no shell

    def test_a_shell_that_is_killed(self):
        d = self.start()
        d.press("s")
        wait(lambda: self.ws.inside("display-message", "-p", "-t", "=main:", "#W") == "shell", "the shell's name")
        d.type("kill -9 $$")
        d.see("Stop typing")
        d.press("s")
        d.see("The shell was stopped by signal 9.", "x Close")
        d.see("1 choose")

    def test_a_conversation_that_fails_to_continue_stays(self):
        """For example because the tool is not installed yet: after that is done, Enter continues it."""
        self.ws.account("claude@work")
        said = self.ws.root / "said.jsonl"
        said.touch()
        self.ws.record("one", usage={"title": "Fix the parser", "transcript": str(said)})
        (self.ws.state / "broken").touch()
        d = self.start()
        d.see("Fix the parser")
        d.press("Enter")
        d.see("not installed yet", "claude@work ended with code 127.", "Cut off", ">claude@work  0m  Fix the parser", "Enter continues it")
        d.press("Enter")
        d.see("RUNNING")
        self.assertEqual([args for args, *_ in self.ws.launched()], ["claude@work --resume aaaa-1"] * 2)
        d.type("exit 0")
        self.assertNotIn("Cut off", d.see("Start", "x Close"))
        self.assertEqual(self.ws.records(), {})

    def test_a_new_one_that_never_started_leaves_nothing(self):
        self.ws.account("claude@work")
        (self.ws.state / "broken").touch()
        d = self.start()
        d.press("c")
        self.assertNotIn("Cut off", d.see("claude@work ended with code 127.", "x Close"))
        self.assertEqual(self.ws.records(), {})

    def test_a_stopped_tool_goes_on(self):
        self.ws.account("claude@work")
        d = self.start()
        d.press("c")
        d.see("RUNNING")
        d.type("stop")
        d.see("GOES ON")

    def test_continue_after_a_restart(self):
        self.ws.account("claude@work", "qwen@default")
        (self.ws.code / "sub").mkdir()
        now = int(time.time())
        self.ws.record("one", session="aaaa-1", started=now - 7200, cwd=str(self.ws.code / "sub"), usage={"title": "Fix the parser"})
        self.ws.record("two", tool="qwen", account="default", session="bbbb-2", started=now - 3600)
        self.ws.record("here", session="cccc-3", boot="boot-1")   # runs in this boot, so it is not cut off
        d = self.start()
        d.see("Cut off by a restart", ">claude@work  2h00m  sub  Fix the pars", " qwen  1h00m", "Enter continues it")
        d.press("Down")
        d.see(">qwen  1h00m")
        d.press("Up", "Enter")
        d.see("RUNNING")
        args, folder, _, window = self.last()
        self.assertEqual((args, folder), ("claude@work --resume aaaa-1", str(self.ws.code / "sub")))
        self.assertEqual(self.ws.records()[window]["boot"], "boot-1")
        self.assertEqual(set(self.ws.records()), {window, "two", "here"})

    def test_a_real_restart(self):
        """Everything is killed at once, as when the container stops, and the socket file stays behind."""
        self.ws.account("claude@work")
        d = self.start()
        d.press("c")
        d.see("RUNNING")
        session = self.last()[0].split()[-1]
        server, chooser = self.ws.inside("display-message", "-p", "-t", "=main:", "#{pid} #{pane_pid}").split()
        for pid in (chooser, server):
            os.kill(int(pid), signal.SIGKILL)
        self.ws.boot("boot-2")
        d = Device(self.ws)
        d.see("Cut off", ">claude@work  0m", "Enter continues it")
        d.press("Enter")
        self.assertEqual(self.last(2)[0], f"claude@work --resume {session}")
        d.see("RUNNING")

    def test_two_windows_cannot_continue_the_same_conversation(self):
        self.ws.account("claude@work")
        self.ws.record("one")
        d = self.start()
        d.press("C-\\", "c")
        d.see("1 choose", "Cut off")
        d.press("Enter")
        d.see("RUNNING")
        d.press("C-\\", "p")
        d.see("Cut off")
        d.press("Enter")
        d.see("Another window has that conversation.")
        self.assertEqual(len(self.ws.launched()), 1)

    def test_a_tool_that_can_only_start_fresh_says_so(self):
        self.ws.account("agy@default")
        self.ws.record("one", tool="agy", account="default", session=None)
        d = self.start()
        d.see("Antigravity can only start fresh here", "Enter starts it")
        d.press("Enter")
        d.see("RUNNING")
        args, *_, window = self.last()
        self.assertEqual(args, "agy@default")
        self.assertIsNone(self.ws.records()[window]["session"])   # usage.py adds it when agy tells it

    def test_a_conversation_without_messages_starts_again_with_its_id(self):
        self.ws.account("claude@work")
        self.ws.record("one", session="aaaa-1", usage={"transcript": str(self.ws.root / "never-written.jsonl")})
        d = self.start()
        d.press("Enter")
        self.assertEqual(self.last()[0], "claude@work --session-id aaaa-1")

    def test_a_conversation_that_claude_deleted(self):
        """It deletes those that nobody used for 30 days. That has to be said before Enter, and not look like the old one after it."""
        self.ws.account("claude@work")
        gone = str(self.ws.root / "deleted.jsonl")
        for count, told in enumerate(({"title": "Fix the parser"}, {"title": "", "context": 43}), 1):
            with self.subTest(told=told):
                self.ws.record("one", session="aaaa-1", usage={**told, "transcript": gone})
                d = self.start(columns=40)
                self.assertNotIn("Enter continues it", d.see("Claude has deleted this conversation", "(it keeps them 30 days by default).",
                                                             "Enter starts a new one, f forgets it"))
                d.press("Enter")
                args, *_, window = self.last(count)
                self.assertEqual(args, "claude@work --session-id aaaa-1")
                self.assertFalse((self.ws.state / "windows" / f"{window}.usage").exists())
                d.see("RUNNING")
                d.type("exit 0")
                d.see("Start", "x Close")
                d.press("x")

    def test_forget(self):
        self.ws.record("one", usage={"title": "x"})
        d = self.start()
        d.press("f")
        d.see("Forget claude@work?", "[y/N]:")
        d.press("Enter")
        d.see("Cut off")
        d.press("f")
        d.type("y")
        d.gone("Cut off")
        self.assertEqual(list((self.ws.state / "windows").iterdir()), [])

    def test_choosing_an_account(self):
        self.ws.account("claude@home", "claude@work")
        d = self.start()
        d.press("c")
        d.see("which account?", "1 home", "2 work", "n New account")
        d.press("b")
        d.see("x Close")
        d.press("c", "2")
        self.assertRegex(self.last()[0], "^claude@work --session-id ")

    def test_new_account(self):
        self.ws.account("claude@work")
        d = self.start()
        d.press("n", "c")
        d.see("New Claude account", "Name:")
        d.type("../x")
        d.see("cannot be used")
        d.type("home")
        d.see("There is no claude@home yet", "There is: work", "Create it? [y/N]:")
        d.press("Enter")             # the answer is no unless you say yes
        d.see("x Close")
        self.assertEqual(self.ws.launched(), [])
        d.press("n", "c")
        d.type("home")
        d.type("y")
        self.assertRegex(self.last()[0], "^--new claude@home --session-id ")

    def test_shell(self):
        d = self.start()
        d.press("s")
        wait(lambda: self.ws.inside("display-message", "-p", "-t", "=main:", "#W") == "shell", "the shell's name")
        d.type('echo "${TMUX-none} ${TMUX_PANE-none} ${HM_WINDOW-none}" > env; exit 4')
        d.see("x Close")
        self.assertEqual((self.ws.code / "env").read_text(), "none none none\n")
        self.assertNotIn("ended with", d.screen())

    def test_the_time_zone_stays_out_of_isolated_projects(self):
        for uid, zone in (("1000", "EST5"), ("1001", "none")):
            with self.subTest(uid):
                ws = Workspace()
                self.addCleanup(ws.close)
                ws.outside("set-environment", "-g", "TZ", "EST5")   # as hm window gives it
                ws.outside("set-environment", "-g", "HM_DEV_UID", uid)
                d = Device(ws)
                d.see("Start", "x Close")
                d.press("s")
                wait(lambda: ws.inside("display-message", "-p", "-t", "=main:", "#W") == "shell", "the shell's name")
                d.type('echo "${TZ-none}" > env; exit')
                d.see("x Close")
                self.assertEqual((ws.code / "env").read_text(), zone + "\n")
                self.assertEqual(ws.inside("show-environment", "-g", "TZ"), "TZ=EST5")   # for the clock

    def test_new_windows_and_splits_open_the_chooser(self):
        d = self.start()
        d.press("s")
        for keys, panes in ((("C-\\", "|"), 2), (("C-\\", "-"), 3)):
            d.press(*keys)
            wait(lambda: len(self.ws.inside("list-panes", "-t", "=main:").splitlines()) == panes, "the split")
            wait(lambda: "x Close" in self.ws.inside("capture-pane", "-p", "-t", "=main:"), "the chooser in the split")
        d.press("C-\\", "c")
        d.see("Open windows", "1 choose", "x Close")
        d.press("x")
        wait(lambda: len(self.ws.inside("list-windows", "-t", "=main:").splitlines()) == 1, "the window to close")
        self.assertEqual(self.ws.launched(), [])

    def test_popup(self):
        self.ws.account("claude@work")
        d = self.start()
        d.press("c")
        d.see("RUNNING")
        d.press("C-\\", "m")
        d.see("1 claude@work", "x Close")
        d.press("Escape")
        d.gone("x Close")
        d.press("C-\\", "m", "c")
        self.last(2)
        d.gone("x Close")
        wait(lambda: len(self.ws.inside("list-windows", "-t", "=main:").splitlines()) == 2, "a new window")
        d.press("C-\\", "m", "1")
        wait(lambda: self.ws.inside("list-clients", "-F", "#{window_index}") == "1", "the first window")

    def test_a_number_moves_only_the_device_that_pressed_it(self):
        self.ws.account("claude@work")
        a = self.start()
        a.press("C-\\", "c")
        a.see("1 choose")
        b = Device(self.ws)
        b.see("x Close")
        where = lambda: dict(line.split() for line in self.ws.inside("list-clients", "-F", "#{session_name} #{window_index}").splitlines())
        b.press("C-\\", "2")
        wait(lambda: where() == {a.name: "2", b.name: "2"}, "both in window 2")
        time.sleep(1.1)   # tmux counts activity in seconds
        b.press("1")
        wait(lambda: where() == {a.name: "2", b.name: "1"}, "only b in window 1")

    def test_closing_a_window_ends_the_tool_and_its_record(self):
        self.ws.account("claude@work")
        d = self.start()
        d.press("C-\\", "c", "c")
        d.see("RUNNING")
        d.press("C-\\", "&", "y")
        wait(lambda: self.ws.records() == {}, "the record to go")
        d.see("x Close")

    def test_the_end_of_tmux_keeps_the_conversation(self):
        self.ws.account("claude@work")
        d = self.start()
        d.press("c")
        d.see("RUNNING")
        session = self.last()[0].split()[-1]
        self.ws.inside("kill-server")
        wait(lambda: [r["boot"] for r in self.ws.records().values()] == ["ended"], "the record to be marked")
        d = Device(self.ws)
        d.see("Cut off", ">claude@work")
        d.press("Enter")
        self.assertEqual(self.last(2)[0], f"claude@work --resume {session}")

    def test_everything_fits_a_phone(self):
        self.ws.account("claude@an-account-with-a-very-long-name-1234567890", "claude@work")
        for i in range(9):
            self.ws.record(f"r{i}", account="an-account-with-a-very-long-name-1234567890", usage={"title": "A long title " * 5})
        d = self.start(columns=40, rows=22)
        screen = d.see("Cut off", "9 in all", "x Close")
        self.assertLessEqual(max(map(len, screen.splitlines())), 40)
        self.assertEqual(len(re.findall("(?m)^.claude@an-account", screen)), 6)
        d.press("Down", "Down", "Down", "Down", "Down", "Down", "Down")
        d.see(">claude@an")
        d.press("c")
        d.see("1 an-account-with-a-very-long-name-12", "2 work")
        d.press("b", "C-\\", "m")   # the popup has two columns less
        self.assertIn("x Close", d.see("9 in all"))

    def test_hostile_text_is_harmless(self):
        flag = self.ws.root / "hacked"
        bad = f"#(touch {flag})\x1b]52;c;aGFjaw==\x07\x1b[31m$(touch {flag})`touch {flag}`';touch {flag};'#[bg=red]"
        self.ws.account("claude@work")
        (self.ws.accounts / "claude" / "#(touch hacked)\x1b[31m").mkdir()
        self.ws.record("one", usage={"title": bad, "model": bad})
        self.ws.record("two", account=bad)
        self.ws.record("three", session="--dangerous")
        self.ws.record("four", tool=bad)
        self.ws.record("five", cwd=["x"])
        (self.ws.state / "windows" / "six.json").write_text("[" * 100000)
        d = self.start()
        screen = d.see("Cut off", ">claude@work")
        self.assertEqual(screen.count("claude@"), 1)   # only the record that is right is listed
        report = self.ws.root / "report.json"
        report.write_text(json.dumps({"session_id": "x\x1b", "session_name": bad, "model": {"display_name": bad}, "context_window": {"used_percentage": 12}}))
        (self.ws.guest / "launch").write_text(LAUNCH.replace('"$HM_GUEST/usage.py"', f'CLAUDE_CONFIG_DIR={self.ws.accounts}/claude/work "$HM_GUEST/usage.py"'))
        d.press("Enter")
        d.see("RUNNING")
        d.type(f"report {report}")
        d.see("━ 12%")
        d.press("C-\\", "c")
        d.see("1 claude@work", "2 choose")
        time.sleep(.5)
        self.assertFalse(flag.exists())
        file = self.ws.state / "windows" / f"{self.last()[3]}.json"
        self.assertEqual(json.loads(file.read_text())["session"], "aaaa-1")   # not the bad ID it reported
        self.assertNotRegex(json.loads(file.with_suffix(".usage").read_text())["title"], r"[#$`;'\x1b\x07\[]")


if __name__ == "__main__":
    unittest.main()
