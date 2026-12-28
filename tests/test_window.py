"""hm window: the host side with a fake Docker, and guest/window with real tmux and several devices."""
import base64
import fcntl
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import termios
import time
import unittest
from unittest import mock

from hmlib import config, docker, window
from hmlib.errors import HmError
from tests.fake import HmTest
from tests.test_manager import GUEST, TMUX, Device, Workspace, wait


class HostTest(HmTest):
    def setUp(self):
        super().setUp()
        self.dir = self.folder()
        config.save(config.Project("app", self.dir, "node:24-trixie"))
        self.docker.containers["hm-app"] = {"State": "running", "Labels": {"hm.project": "app"}, "Args": []}
        for stream in ("stdin", "stdout"):
            patch = mock.patch(f"sys.{stream}.isatty", return_value=True, create=True)
            patch.start()
            self.addCleanup(patch.stop)
        for s in (signal.SIGHUP, signal.SIGTERM):
            self.addCleanup(signal.signal, s, signal.getsignal(s))
        os.environ["TERM"] = "xterm-kitty"
        self.addCleanup(os.chdir, os.getcwd())

    def exec(self):
        """The docker exec that opens the window: (options, command in the container without the device's name)."""
        call = next(c for c in self.docker.find("exec") if "/opt/hm/window" in c)
        at = call.index("hm-app")
        self.assertEqual(call[at + 1:at + 3], ["/opt/hm/window", "-d"])
        self.assertRegex(call[at + 3], rf"^dev-{os.getpid()}-[0-9]+$")
        return call[:at], call[at + 4:]

    def test_opens_the_project(self):
        self.assertEqual(window.window(["app"]), 0)
        options, command = self.exec()
        self.assertEqual(command, ["-c", self.dir])
        self.assertEqual(options[:6], ["exec", "-i", "-t", "--detach-keys", "ctrl-^,ctrl-^", "-u"])
        self.assertIn("TERM=xterm-256color", options)   # the project does not know xterm-kitty
        self.assertEqual(len(self.docker.find("exec")), 1)   # a clean end needs no clean-up

    def test_project_folder_tool_and_name(self):
        os.makedirs(f"{self.dir}/src")
        os.chdir(f"{self.dir}/src")
        window.window(["claude@work", "-n", "main agent"])
        options, command = self.exec()
        self.assertEqual(command, ["-c", f"{self.dir}/src", "-n", "main agent", "claude@work"])
        self.assertEqual(options[options.index("-w") + 1], self.dir)   # later windows open in the main folder

    def test_words(self):
        for argv, expected in (([], (None, None, None)), (["app"], ("app", None, None)), (["qwen"], (None, "qwen", None)),
                               (["app", "agy@x"], ("app", "agy@x", None)), (["app", "-n", "x", "claude"], ("app", "claude", "x"))):
            self.assertEqual(window.parse(argv), expected)
        config.save(config.Project("claude", self.folder("ws/claude"), "node:24-trixie"))
        self.assertEqual(window.parse(["claude"]), ("claude", None, None))
        self.assertEqual(window.parse(["claude", "claude"]), ("claude", "claude", None))

    def test_refuses_what_it_does_not_know(self):
        for argv in (["app", "vim"], ["app", "gh"], ["app", "claude@#(x)"], ["app", "claude@--new"], ["app", "-n", "#(x)"],
                     ["app", "-n", "-x"], ["app", "-n", "a:b"], ["nope"]):
            with self.assertRaises((HmError, SystemExit), msg=argv), mock.patch("sys.stderr"):
                window.window(argv)
        self.assertEqual(self.docker.find("exec"), [])

    def test_needs_a_terminal(self):
        with mock.patch("sys.stdin.isatty", return_value=False, create=True), self.assertRaisesRegex(HmError, "needs a terminal"):
            window.window(["app"])
        self.assertEqual(self.docker.calls, [])

    def test_starts_a_stopped_project_first(self):
        self.docker.containers["hm-app"]["State"] = "exited"
        window.window(["app"])
        calls = [c[0] for c in self.docker.calls]
        self.assertLess(calls.index("start"), calls.index("exec"))

    def test_a_lost_connection_is_cleaned_up(self):
        """Docker leaves the program in the container running, so hm has to end it."""
        def lost(argv, **kw):
            if "-t" in argv:
                os.kill(os.getpid(), signal.SIGHUP)
                time.sleep(5)
            return self.docker.runner(argv, **kw)
        with mock.patch.object(docker, "runner", lost), self.assertRaises(SystemExit) as end:
            window.window(["app"])
        self.assertEqual(end.exception.code, 128 + signal.SIGHUP)
        leave = self.docker.find("exec")[-1]
        self.assertEqual(leave[leave.index("hm-app") + 1:-1], ["/opt/hm/window", "--leave"])
        self.assertNotIn("-t", leave)
        self.assertEqual(self.notes(), [])

    def notes(self):
        return sorted(f.name for f in (config.paths().data_dir / "views").iterdir())

    def test_a_view_whose_hm_was_killed_goes_with_the_next_start(self):
        views = config.private_dir(config.paths().data_dir / "views")
        other = subprocess.Popen(["sleep", "60"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        alive = f"app.{other.pid}-{window._started(other.pid)}"
        for name in (alive, f"app.{other.pid}-1", "app.99999999-5", "app2.99999999-5"):   # the second: a reused number
            (views / name).touch()
        window.window(["app"])
        _, command = self.exec()
        self.assertEqual(command, ["-x", f"dev-{other.pid}-1", "-x", "dev-99999999-5", "-c", self.dir])
        self.assertEqual(self.notes(), [alive, "app2.99999999-5"])

    def test_a_view_that_could_not_be_removed_is_tried_again(self):
        self.docker.on("exec hm-app /opt/hm/window", code=1)
        window.window(["app"])
        self.assertEqual([n.split("-")[0] for n in self.notes()], [f"app.{os.getpid()}"])


class FormatTest(unittest.TestCase):
    def test_every_name_from_outside_is_quoted(self):
        """In a tmux format, "#(" in a name runs a command."""
        text = "\n".join(line for line in (GUEST / "tmux.conf").read_text().splitlines() if not line.startswith("#"))
        used = re.findall(r"#\{((?:[^{}#]*[:;=/])?)(@?[a-z_]+)\}", text)
        self.assertIn(("q:", "@hm_id"), used)
        harmless = {"client_width", "client_prefix", "automatic-rename", "@hm_label"}   # @hm_label quotes what is in it
        for how, name in used:
            self.assertTrue(name in harmless or how.startswith(("q:", "q/h")), f"{how}{name} is not quoted")
        commands = re.findall(r"#\(([^)]*)\)", text)
        self.assertEqual(commands, ["${HM_GUEST}/usage-bar #{client_width} #{q:@hm_id}"])


class Terminal:
    """A plain terminal, for what the second tmux of Device hides: the bytes that reach it."""

    def __init__(self, ws, *command, columns=80, rows=24):
        self.raw = b""
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))
                os.chdir(ws.code)
                os.execve(command[0], command, ws.env)
            finally:
                os._exit(127)

    def read(self):
        try:
            while select.select([self.fd], [], [], 0)[0]:
                self.raw += os.read(self.fd, 65536)
        except OSError:   # it ended
            pass
        return self.raw

    def see(self, pattern):
        return wait(lambda: re.search(pattern, self.read()), lambda: f"{pattern} in {self.raw[-2000:]}")

    def send(self, data):
        os.write(self.fd, data)

    def close(self):
        os.close(self.fd)
        os.waitpid(self.pid, 0)


@unittest.skipUnless(TMUX, "tmux is not installed")
class DevicesTest(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()
        self.addCleanup(self.ws.close)

    def device(self, *args, **kw):
        d = Device(self.ws, *args, **kw)
        d.see("x Close")
        return d

    def sessions(self):
        return sorted(self.ws.inside("list-sessions", "-F", "#{session_name} #{session_attached}").splitlines())

    def windows(self):
        return self.ws.inside("list-windows", "-t", "=main:", "-F", "#{window_name}").splitlines()

    def size(self, index=0):
        return self.ws.inside("display-message", "-p", "-t", f"=main:{index}", "#{window_width}x#{window_height}")

    def test_two_devices_of_different_sizes(self):
        laptop, phone = self.device(columns=120, rows=40), self.device(columns=40, rows=20)
        wait(lambda: self.size() == "40x18", "both on one window: the small one decides")   # two rows are the bar
        laptop.press("C-\\", "c")
        laptop.see("1 choose")
        wait(lambda: self.size(1) == "120x38", "the laptop's own window in full size")
        self.assertEqual(self.size(0), "40x18")
        phone.press("C-\\", "1")
        wait(lambda: self.size(1) == "40x18", "both on the second window")
        phone.drop()
        wait(lambda: self.size(1) == "120x38", "full size again")

    def test_a_dropped_device_ends_nothing(self):
        self.ws.account("claude@work")
        a, b = self.device(), self.device()
        a.press("c")
        b.see("RUNNING")
        self.assertEqual(self.sessions(), [f"{a.name} 1", f"{b.name} 1", "main 0"])
        a.drop()
        wait(lambda: self.sessions() == [f"{b.name} 1", "main 0"], "its session to go")
        b.press("C-\\", "d")
        wait(lambda: self.sessions() == ["main 0"], "the last device to leave")
        c = Device(self.ws)
        c.see("RUNNING")
        c.type("size")
        c.see("22 80")

    def test_leave_removes_a_device_that_docker_left_behind(self):
        a, b = self.device(columns=40, rows=12), self.device(columns=100, rows=30)
        self.assertEqual(self.size(), "40x10")
        for _ in range(2):   # and does no harm when it is gone already
            done = subprocess.run([self.ws.guest / "window", "--leave", a.name], env=self.ws.env, capture_output=True, timeout=10)
            self.assertEqual((done.returncode, done.stderr), (0, b""))
        wait(lambda: self.sessions() == [f"{b.name} 1", "main 0"], "the device to go")
        wait(lambda: self.size() == "100x28", "full size")

    def test_a_forgotten_phone_does_not_keep_the_windows_small(self):
        self.ws.outside("set-environment", "-g", "HM_IDLE", "3 2")   # instead of 5 minutes and 1 minute
        laptop, phone = self.device(columns=120, rows=40), self.device(columns=40, rows=20)
        self.ws.inside("set-option", "-g", "status-interval", "1")
        self.assertEqual(self.size(), "40x18")

        def typing(size):
            laptop.press("Down")
            return self.size() == size
        wait(lambda: typing("120x38"), "the laptop's size")
        self.assertEqual(len(self.sessions()), 3)   # the phone is still there
        phone.press("Down")
        wait(lambda: typing("40x18"), "the phone to count again")

    def test_old_views_are_removed_at_the_start(self):
        a, b = self.device(columns=40, rows=12), self.device()
        c = self.device("-x", a.name, "-x", "never-there")
        wait(lambda: self.sessions() == sorted([f"{b.name} 1", f"{c.name} 1", "main 0"]), "the old one to go")

    def test_copying_reaches_the_terminal(self):
        """Without TMUX in its environment a tool copies with OSC 52. tmux has to pass that on."""
        self.ws.account("claude@work")
        laptop = Terminal(self.ws, str(self.ws.guest / "window"), "-d", "laptop", "claude@work")
        self.addCleanup(laptop.close)
        laptop.see(rb"RUNNING")
        laptop.send(b"copy aGVsbG8=\r")
        laptop.see(rb"\x1b\]52;[a-z]*;aGVsbG8=")

    def test_inside_the_owners_own_tmux(self):
        d = self.device()
        owner = Terminal(self.ws, TMUX, "-L", "outside", "attach-session", "-t", d.name)
        self.addCleanup(owner.close)
        owner.see(rb"Start")
        count = lambda run, target: len(run("list-windows", "-t", target).splitlines())
        owner.send(b"\x1cc")   # Ctrl-\ c
        wait(lambda: count(self.ws.inside, "=main:") == 2, "a window in hm")
        self.assertEqual(count(self.ws.outside, d.name), 1)
        owner.send(b"\x02c")   # Ctrl-b c
        wait(lambda: count(self.ws.outside, d.name) == 2, "a window in the owner's tmux")
        self.assertEqual(count(self.ws.inside, "=main:"), 2)

    def use_the_mouse(self, terminal):
        """On two panes side by side, with lines of text in the left one."""
        def mouse(*events):
            for event in events:   # BUTTON;COLUMN;ROW, then M for pressed and m for released
                terminal.send(b"\x1b[<" + event)
                time.sleep(.1)
        ask = lambda what: self.ws.inside("display-message", "-p", "-t", "=main:", what)
        terminal.see(rb"Start")
        terminal.send(b"s")
        wait(lambda: ask("#{@hm_name}") == "shell", "a shell")
        terminal.send(b"seq -f selectme%04g 300\r")
        terminal.see(rb"selectme0300")
        terminal.send(b"\x1c|")
        wait(lambda: ask("#{pane_index}") == "1", "a split")
        mouse(b"0;10;10M", b"0;10;10m")
        wait(lambda: ask("#{pane_index}") == "0", "the left pane after a click")
        mouse(b"0;80;10M", b"0;80;10m")
        wait(lambda: ask("#{pane_index}") == "1", "the right pane after a click")
        mouse(b"64;10;10M", b"64;10;10M")
        left = lambda what: self.ws.inside("display-message", "-p", "-t", "=main:0.0", what)
        wait(lambda: int(left("#{scroll_position}") or 0) > 0, "the left pane to scroll back")
        terminal.read()
        terminal.raw = b""
        mouse(b"0;3;12M", b"32;6;12M", b"32;9;12M", b"0;9;12m")
        copied = terminal.see(rb"\x1b\]52;[a-z]*;([A-Za-z0-9+/=]+)")[1]
        self.assertRegex(base64.b64decode(copied), rb"^lectme")

    def test_mouse(self):
        laptop = Terminal(self.ws, str(self.ws.guest / "window"), "-d", "laptop", columns=100, rows=30)
        self.addCleanup(laptop.close)
        self.use_the_mouse(laptop)

    def test_mouse_inside_the_owners_own_tmux(self):
        """Also when the mouse is off there. For copying, that tmux needs set-clipboard on."""
        d = self.device(columns=100, rows=30)
        self.ws.outside("set-option", "-g", "mouse", "off")
        self.ws.outside("set-option", "-s", "set-clipboard", "on")
        owner = Terminal(self.ws, TMUX, "-L", "outside", "attach-session", "-t", d.name, columns=100, rows=30)
        self.addCleanup(owner.close)
        self.use_the_mouse(owner)

    def test_disconnect_other_devices(self):
        a, b = self.device(), self.device()
        b.press("C-\\", "x")
        b.see("The other devices are disconnected.")
        wait(lambda: self.sessions() == [f"{b.name} 1", "main 0"], f"{a.name} to go")

    def test_tool_and_name_on_the_command_line(self):
        self.ws.account("claude@work")
        (self.ws.code / "sub").mkdir()
        a = Device(self.ws, "-n", "main agent", "claude@work")   # the first window is the tool itself
        a.see("RUNNING claude@work", "0 main agent")
        self.assertEqual(self.windows(), ["main agent"])
        b = Device(self.ws, "-c", str(self.ws.code / "sub"), "claude")
        b.see("1 claude@work", "RUNNING")
        self.assertEqual([row[1] for row in self.ws.launched()], [str(self.ws.code), str(self.ws.code / "sub")])
        c = Device(self.ws, "-n", "main agent", "claude@work")   # goes to the open one
        c.see("RUNNING")
        where = self.ws.inside("list-clients", "-F", "#{session_name} #{window_index}").splitlines()
        self.assertEqual(sorted(where), sorted([f"{a.name} 0", f"{b.name} 1", f"{c.name} 0"]))
        self.assertEqual(len(self.ws.launched()), 2)

    def test_a_mistyped_account_is_not_made(self):
        self.ws.account("claude@work")
        d = Device(self.ws, "claude@wrok")
        d.see("There is no claude@wrok yet", "There is: work", "Create it? [y/N]:")
        d.press("Enter")
        d.see("x Close")
        self.assertEqual(self.ws.launched(), [])

    def test_two_devices_at_the_same_moment(self):
        first = [Device(self.ws) for _ in range(4)]
        for d in first:
            d.see("x Close")
        self.assertEqual(self.sessions(), sorted([*(f"{d.name} 1" for d in first), "main 0"]))
        self.assertEqual(len(self.windows()), 1)

    def test_only_one_key_is_taken(self):
        self.device()
        keys = [line.split()[3] for line in self.ws.inside("list-keys", "-T", "root").splitlines() if line.split()[1] == "-T"]
        self.assertTrue(keys)
        self.assertEqual([k for k in keys if not k.startswith(("Mouse", "Wheel", "DoubleClick", "TripleClick", "SecondClick", "M-Mouse", "C-Mouse"))], [])
        self.assertEqual(self.ws.inside("show-options", "-gv", "prefix"), "C-\\")

    def test_settings(self):
        self.device()
        for option, value in (("window-size", "smallest"), ("mouse", "on"), ("history-limit", "50000"), ("destroy-unattached", "off")):
            self.assertEqual(self.ws.inside("show-options", "-gv", option), value)
        for option, value in (("escape-time", "10"), ("set-clipboard", "on"), ("extended-keys", "on"), ("focus-events", "on")):
            self.assertEqual(self.ws.inside("show-options", "-sgv", option), value)
        self.assertEqual(self.ws.inside("show-options", "-sv", "terminal-features[91]"), "*:clipboard")
        before = self.ws.inside("show-options", "-s")
        self.device()   # reads the file again
        self.assertEqual(self.ws.inside("show-options", "-s"), before)

    def test_the_window_list_can_be_clicked(self):
        d = self.device()
        d.press("C-\\", "c")
        screen = d.see("0 choose", "1 choose").splitlines()
        row = max(i for i, line in enumerate(screen, 1) if "0 choose" in line)   # not the list in the chooser
        column = screen[row - 1].index("0 choose") + 1
        for end in "Mm":   # press and release of the left button
            self.ws.outside("send-keys", "-t", d.name, "-l", f"\x1b[<0;{column};{row}{end}")
        wait(lambda: self.ws.inside("list-clients", "-F", "#{window_index}") == "0", "the first window")

    def test_menu_of_a_window(self):
        d = self.device()
        d.press("C-\\", "c")
        d.see("0 choose", "1 choose")
        where = lambda: self.ws.inside("list-clients", "-F", "#{window_index}")

        def right_click(name):
            screen = d.see(name).splitlines()
            row = max(i for i, line in enumerate(screen, 1) if name in line)
            for end in "Mm":
                self.ws.outside("send-keys", "-t", d.name, "-l", f"\x1b[<2;{screen[row - 1].index(name) + 1};{row}{end}")
        right_click("0 choose")
        d.see("New window", "Rename", "Close")
        self.assertEqual(where(), "0")
        d.press("n")
        d.see("New name:")
        d.type("it's \"x\" ; $(id)")
        d.see('0 it\'s "x" ; $(id)')
        right_click("0 it")
        d.see("Close")
        d.press("x")
        d.see("Close this window")
        self.assertEqual(len(self.windows()), 2)   # it asks first
        d.press("y")
        wait(lambda: self.windows() == ["choose"], "the window to go")

    def test_nothing_bound_can_crash_tmux(self):
        self.device()
        keys = self.ws.inside("list-keys")
        self.assertIn("MouseUp3Status", keys)
        for bad in ("respawn-window", "kill-window -a"):
            self.assertNotIn(bad, keys)
        self.assertFalse([k for k in keys.splitlines() if "display-menu" in k and re.search(r"root\s+(M-)?MouseDown3", k)])

    def test_the_bar_shows_usage(self):
        now = int(time.time())
        folder = self.ws.accounts / "claude/work"
        folder.mkdir(parents=True)
        folder.joinpath(".hm-usage.json").write_text(json.dumps({"limits": {"5h": {"used": 81, "resets": now + 7500}}, "seen": now}))
        self.ws.record("w1", usage={"model": "Opus 5.5", "context": 43})
        d = self.device(columns=100)
        self.ws.inside("set-option", "-p", "-t", "=main:", "@hm_id", "w1")
        line = d.see("claude@work  Opus 5.5  ctx 43%  5h 81% (2h0").splitlines()[-1]
        self.assertTrue(line.startswith("claude@work"))

    def test_without_tmux_it_says_what_to_do(self):
        tools = self.ws.root / "bin"
        tools.mkdir()
        for name in ("dirname", "readlink"):
            (tools / name).symlink_to(shutil.which(name))
        done = subprocess.run(["/bin/sh", str(self.ws.guest / "window")], env={"PATH": str(tools)}, capture_output=True, text=True, timeout=10)
        self.assertEqual(done.returncode, 1)
        self.assertIn("sudo apt-get install tmux", done.stderr)


if __name__ == "__main__":
    unittest.main()
