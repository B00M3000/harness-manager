"""The look of hm window: its two lines, skins, menus and the mouse, in a real tmux. It uses nothing of hmlib and
no syntax newer than Python 3.11, so packaging/it.sh can also run it inside a project, with the tmux of its image."""
import base64
import fcntl
import json
import os
import pty
import re
import select
import shlex
import struct
import subprocess
import termios
import time
import unittest

from tests.test_manager import GUEST, TMUX, Device, Workspace, wait

SKINS = {f.stem: f.read_text() for f in (GUEST / "skins").glob("*.conf")}
READ = [GUEST / "tmux.conf", *sorted(GUEST.glob("options/*.conf")), *sorted(GUEST.glob("skins/*.conf"))]   # what tmux reads
GREEN, BLUE, YELLOW, RED = "#98c379", "#61afef", "#e5c07b", "#ef7f88"   # of One Dark


def code(file):
    return "\n".join(line for line in file.read_text().splitlines() if not line.lstrip().startswith("#"))


class FilesTest(unittest.TestCase):
    def test_every_name_from_outside_is_quoted(self):
        """In a tmux format, "#(" in a name runs a command. Tools, repositories and agents choose names."""
        # Here a name is only compared, or a menu hands it on to a command that takes it as one word.
        safe = [r"#\{m:(claude|qwen|agy)\*,#\{@hm_name\}\}", r"#\{&&:#\{pane_title\},#\{!=:#\{pane_title\},#\{host\}\}\}",
                r"(new-window|split-window -[hv]) -c '##?\{pane_current_path\}'", r"#\{m/r:[^#]*,#\{(client_termname|version)\}\}"]
        # Numbers and flags that tmux makes itself.
        harmless = {"client_width", "client_height", "client_prefix", "automatic-rename", "pane-border-status", "pane_width", "window_width", "window_panes",
                    "session_windows", "window_index", "scroll_position", "selection_present", "mouse_any_flag", "mouse_status_line",
                    "pane_at_left", "pane_at_right", "pane_at_top", "pane_at_bottom",
                    "popup_width", "popup_mouse_centre_x", "popup_centre_x", "popup_mouse_top", "popup_centre_y"}
        seen, commands = set(), []
        for file in READ:
            text = code(file)
            commands += re.findall(r"#\(([^)]*)\)", text)
            for pattern in safe:
                text = re.sub(pattern, "", text)
            for how, name in re.findall(r"#\{((?:[^{}#]*[:;=/|])?)(@?[a-z_-]+)\}", text):
                quoted = how.startswith(("q:", "q/h"))
                seen.add((quoted, name))
                # The other @hm_ options are hm's own, and their text is checked here too.
                own = name.startswith("@hm_") and name not in ("@hm_name", "@hm_id")
                self.assertTrue(quoted or own or name in harmless, f"{file.name}: {how}{name} is not quoted")
        for name in ("@hm_name", "window_name", "pane_title", "pane_current_command", "host_short", "client_name", "client_session"):
            self.assertIn((True, name), seen)   # so this test does see them
        self.assertEqual(commands, ["exec ${HM_GUEST}/bar #{q:client_name}"])

    def test_skins_only_hold_colours_and_symbols(self):
        options = {}
        for name, text in SKINS.items():
            for line in text.splitlines():
                if line and not line.startswith("# "):
                    found = re.fullmatch(r"set -g (@hm_[a-z0-9_]+) '([^']*)'", line)
                    self.assertTrue(found and "#(" not in line, f"{name}: {line}")
                    self.assertNotRegex(found[2], r"#[0-9a-f]*[A-F]|#\{(?!E:@hm_tool\})", name)   # "#D" means something else to tmux
                    options.setdefault(name, {})[found[1]] = found[2]
        self.assertEqual(set(SKINS), {"onedark", "harbor", "arcade", "paper", "native"})
        for name in SKINS:
            self.assertEqual(set(options[name]), set(options["onedark"]), name)
        own = "".join(code(f) for f in READ if f.parent.name != "skins")
        self.assertEqual([k for k in options["onedark"] if re.search(rf"(?m)^set\S* .*{k} '", own)], [])   # nothing overrides a skin
        self.assertNotIn("#{!:", own)   # tmux 3.3a does not know it
        menu = (GUEST / "options/skin-menu.conf").read_text()
        self.assertEqual(set(re.findall(r"/skin' ([a-z]+)", menu)), {*SKINS, "icons"})

    def test_text_can_be_read(self):
        """Contrast as WCAG counts it. Native has the colours of the terminal, so there is nothing to measure."""
        def light(colour):
            parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            r, g, b = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in parts]
            return .2126 * r + .7152 * g + .0722 * b + .05
        for name in set(SKINS) - {"native"}:
            option = dict(re.findall(r"(@hm_\w+) '([^']*)'", SKINS[name]))
            pairs = [(option["@hm_text"], option["@hm_bar"]), (option["@hm_text"], option["@hm_bar2"])]
            pairs += [(option[k][3:10], option["@hm_bar2"]) for k in ("@hm_faint", "@hm_warn_text")]
            for value in option.values():
                for tool in ("claude", "qwen", "agy", "shell"):
                    found = re.match(r"bg=(#\w{6}),fg=(#\w{6})", value.replace("#{E:@hm_tool}", option["@hm_" + tool]))
                    pairs += [(found[2], found[1])] if found else []
            self.assertGreater(len(pairs), 40)
            for text, back in pairs:
                a, b = sorted((light(text), light(back)))
                self.assertGreaterEqual(round(b / a, 1), 4.5, f"{name}: {text} on {back}")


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

    def mouse(self, *events):
        for event in events:   # BUTTON;COLUMN;ROW, then M for pressed and m for released
            self.send(b"\x1b[<" + event)
            time.sleep(.1)

    def close(self):
        os.close(self.fd)
        os.waitpid(self.pid, 0)


class InTmux(unittest.TestCase):
    """A project folder that is a Git repository, with made-up numbers for memory. TERM decides how hm window looks."""
    TERM = "xterm-256color"   # one that is not itself in a tmux

    def setUp(self):
        self.ws = Workspace(icons=True)
        self.addCleanup(self.ws.close)
        self.cgroup = self.ws.root / "cgroup"
        self.cgroup.mkdir()
        self.memory(53)
        self.ws.outside("set-environment", "-g", "HM_CGROUP", str(self.cgroup))
        self.ws.outside("set-option", "-g", "default-terminal", self.TERM)
        self.git("init")
        (self.ws.code / "a.txt").write_text("a\n")
        self.git("add", ".")
        self.git("commit", "-m", "a")

    def memory(self, percent, cap="2147483648"):
        for name, text in (("memory.current", (percent << 31) // 100 + 4096), ("memory.stat", "anon 1\ninactive_file 4096\n"), ("memory.max", cap),
                           ("cpu.max", "max 100000"), ("cpu.stat", "usage_usec 5\n")):
            (self.cgroup / name).write_text(str(text))

    def git(self, *args, folder=None):
        subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@example.com", "-c", "init.defaultBranch=main", *args],
                       cwd=folder or self.ws.code, env=self.ws.env, check=True, capture_output=True, timeout=20)

    def device(self, *args, **kw):
        d = Device(self.ws, *args, **kw)
        wait(lambda: self.ws.inside("list-clients", "-F", "#{session_name}").split().count(d.name), "the device")
        self.ws.inside("set-option", "-g", "@hm_project", "garden-api")   # instead of the name of this machine
        return d

    def shell(self, d, folder=None):
        """A plain shell in a new window, which the device goes to."""
        window = self.ws.inside("new-window", "-P", "-F", "#{window_id}", "-t", "=main:", "-c", str(folder or self.ws.code), "exec /bin/sh")
        self.ws.inside("select-window", "-t", f"={d.name}:{window}")

    def lines(self, d):
        """The two lines at the bottom."""
        return (self.ws.outside("capture-pane", "-p", "-N", "-t", d.name).split("\n") + ["", ""])[d.rows - 2:d.rows]

    def until(self, d, pattern, line=0, seconds=20):
        """Waits until one of the two lines is like this."""
        return wait(lambda: re.search(pattern, self.lines(d)[line]), lambda: f"{pattern} in {self.lines(d)}", seconds)

    def behind(self, d, text, line=0):
        """The background behind a text in one of the two lines."""
        rows, back = [[]], None
        for codes, char in re.findall(r"\x1b\[([\d;:]*)m|([^\x1b\x0e\x0f])", self.ws.outside("capture-pane", "-e", "-p", "-N", "-t", d.name)):
            if char == "\n":
                rows.append([])
            elif char:
                rows[-1].append((char, back))
            else:
                found = re.search(r"48[;:]2[;:]+(\d+)[;:](\d+)[;:](\d+)", codes)
                back = "#%02x%02x%02x" % tuple(map(int, found.groups())) if found else None if re.search(r"(^|;)(0?|49)($|;)", codes) else back
        row = rows[d.rows - 2 + line]
        return row["".join(char for char, _ in row).index(text)][1]

    def windows(self):
        return self.ws.inside("list-windows", "-t", "=main:", "-F", "#{window_index}").split()

    def ask(self, what, target="=main:"):
        return self.ws.inside("display-message", "-p", "-t", target, what)


@unittest.skipUnless(TMUX, "tmux is not installed")
class BarTest(InTmux):
    def test_the_first_line(self):
        d = self.device(columns=120)
        (self.ws.code / "new.txt").touch()
        self.shell(d)
        line = self.until(d, r"garden-api .*main ●.*1 .*choose.*2 .*sh.* +\d+% .* 53% .*[AP]M")[0]
        self.assertEqual((line.count("\ue0b6"), line.count("\ue0b4")), (2, 2))   # round tabs
        self.assertEqual(self.behind(d, "garden-api"), GREEN)
        git = self.behind(d, "main")
        d.press("C-\\")
        wait(lambda: self.behind(d, "garden-api") == BLUE, "the project in blue")
        self.assertEqual(self.behind(d, "main"), git)
        self.until(d, "all keys", 1)
        d.press("c")
        wait(lambda: self.behind(d, "garden-api") == GREEN, "and green again")
        wait(lambda: len(self.windows()) == 3, "the new window")
        self.ws.inside("respawn-pane", "-k", "-t", "=main:1", "sleep 1; printf '\\a'; exec sleep 99")
        self.until(d, "1! ")
        self.assertEqual(self.behind(d, "1! "), YELLOW)

    def test_the_clock_has_the_time_zone_of_the_host(self):
        """And follows it, also on a device that stays."""
        def shows(d, hours):
            now = time.time() + hours * 3600
            return any(time.strftime("%a %I:%M %p", time.gmtime(t)) in self.lines(d)[0] for t in (now, now - 60))
        self.ws.outside("set-environment", "-g", "TZ", "IST-5:30")
        a = self.device(columns=120)
        wait(lambda: shows(a, 5.5), lambda: f"the time in {self.lines(a)}", 15)
        self.ws.outside("set-environment", "-g", "TZ", "<-0930>9:30")
        b = self.device(columns=120)
        for d in (b, a):
            wait(lambda: shows(d, -9.5), lambda: f"the new time in {self.lines(d)}", 15)

    def test_git(self):
        other, plain = self.ws.root / "other", self.ws.root / "plain"
        (other / "sub/deep").mkdir(parents=True)
        plain.mkdir()
        self.git("init", folder=other)
        self.git("checkout", "-b", "feature/login", folder=other)
        d = self.device(columns=120)
        self.until(d, "main ")
        self.assertNotIn("●", self.lines(d)[0])
        self.ws.inside("split-window", "-h", "-t", "=main:1", "-c", str(other / "sub/deep"), "exec /bin/sh")
        self.until(d, "feature/login")   # of the pane you look at
        self.assertNotIn("main", self.lines(d)[0])
        (other / "new.txt").touch()
        self.until(d, "feature/login ●")
        self.git("add", ".", folder=other)
        self.git("commit", "-m", "x", folder=other)
        self.until(d, "feature/login [^●]")
        self.git("worktree", "add", "-b", "tree-1", str(self.ws.root / "tree"), folder=other)
        self.shell(d, self.ws.root / "tree")
        self.until(d, "tree-1")
        self.git("checkout", "--detach", folder=other)
        self.shell(d, other)
        self.until(d, "\ue0a0 [0-9a-f]{7} ")
        self.shell(d, plain)
        self.until(d, "garden-api [^\ue0a0]*$")

    def test_a_hostile_repository(self):
        """Its settings name programs, and its branch, folders and windows look like commands. Nothing may run or draw."""
        bad, code = self.ws.root / "bad", self.ws.code
        evil = self.ws.root / "evil"
        evil.write_text(f"#!/bin/sh\ntouch {bad}\ncat\n")
        evil.chmod(0o755)
        (code / ".gitattributes").write_text("* filter=evil diff=evil\n")
        for key in ("core.fsmonitor", "filter.evil.clean", "filter.evil.process", "core.pager", "diff.external", "diff.evil.textconv", "core.sshCommand", "core.editor"):
            self.git("config", key, str(evil))
        self.git("config", "core.hooksPath", str(self.ws.root))
        self.git("config", "alias.status", f"!touch {bad}")
        (code / "a.txt").write_text("b\n")
        subprocess.run(["git", "status", "--porcelain"], cwd=code, env=self.ws.env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        self.assertTrue(bad.exists())   # so this repository is dangerous
        bad.unlink()
        d = self.device(columns=120)
        self.until(d, "main ●")
        for name in (f"#(touch${{IFS}}{bad})", "#[bg=red]x", "a,b}c", "x<g>y<g.>", "%H%M", "\x1b[2Jevil\x07"):
            text = re.sub(r"[^A-Za-z0-9 ._@:/+()%-]", "", name)[:11]
            (code / ".git/HEAD").write_text(f"ref: refs/heads/{name}\n")
            folder = code / name.replace("/", "_")
            folder.mkdir()
            self.ws.inside("respawn-pane", "-k", "-t", "=main:1", "-c", str(code), f"cd {shlex.quote(str(folder))} && exec /bin/sh")
            self.ws.inside("rename-window", "-t", "=main:1", name.replace("#", "##"))
            self.until(d, re.escape(text) + r".* +\d+% .* 53% .*[AP]M $")
            self.assertNotIn("41m", self.ws.outside("capture-pane", "-e", "-p", "-t", d.name))
        (code / ".git/HEAD").unlink()
        os.mkfifo(code / ".git/HEAD")   # reading it must not stop the bar
        self.memory(61)
        self.until(d, "garden-api [^\ue0a0]* 61% ")
        self.assertFalse(bad.exists())

    def test_memory(self):
        d = self.device(columns=150)
        self.until(d, r" \d+% .* 53% of 2G")
        self.memory(93)
        self.until(d, "93%! of 2G")
        self.assertEqual(self.behind(d, "93%!"), RED)
        self.memory(93, cap="max")
        self.until(d, r"\d% of host")

    def bars(self):
        """The processes of guest/bar that belong to this test."""
        done = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True, timeout=10)
        return [int(row.split()[0]) for row in done.stdout.splitlines() if f"{self.ws.guest}/bar /dev/" in row and "sh -c" not in row]

    def test_one_process_for_each_device(self):
        a, b = self.device(columns=120), self.device(columns=120)
        wait(lambda: len(self.bars()) == 2, lambda: f"two of them, not {self.bars()}")
        self.until(a, " 53% ")
        for pid in self.bars():
            os.kill(pid, 9)
        self.memory(42)
        self.until(a, " 42% ", seconds=30)   # they start again
        b.drop()
        wait(lambda: len(self.bars()) == 1, lambda: f"one to end: {self.bars()}")

    def test_the_second_line(self):
        now = int(time.time())
        for name, limits in (("claude/work", {"5h": {"used": 81, "resets": now + 7500}}), ("agy/home", {"daily": {"used": 18, "resets": now + 30000}})):
            folder = self.ws.accounts / name
            folder.mkdir(parents=True)
            (folder / ".hm-usage.json").write_text(json.dumps({"limits": limits, "seen": now}))
            (self.ws.state / "used").mkdir(exist_ok=True)
            (self.ws.state / "used" / name.replace("/", "@")).touch()
        self.ws.record("w1", usage={"model": "Opus 5.5", "context": 93})
        d = self.device(columns=120)
        self.until(d, "agy@home daily 18% now", 1)   # in the chooser and in a shell: all accounts of the project
        self.ws.inside("set-option", "-p", "-t", "=main:", "@hm_id", "w1")
        self.until(d, "^ claude@work .*Opus 5.5 .*context ━+ +93%! .*5-hour limit ━+ 81% resets in 2h0.*menu $", 1)
        self.assertEqual(self.behind(d, "93%!", 1), RED)

    def test_before_the_first_tool_it_asks_about_the_font(self):
        d = self.device()
        self.until(d, "Boxes or question marks", 1)
        d.press("C-\\", "i")
        wait(lambda: not re.search("[\ue000-\uf8ff]", "".join(self.lines(d))), "the icons to go")
        self.until(d, "CPU *[0-9]+%")
        self.assertNotIn("Boxes", self.lines(d)[1])
        self.assertEqual((self.ws.state / "icons").read_text(), "off\n")

    def test_another_skin_stays(self):
        d = self.device(columns=120)
        self.until(d, "garden-api")
        d.press("C-\\", "t")
        d.see("One Dark", "Paper")
        d.press("4")
        wait(lambda: self.ws.inside("show-options", "-gv", "@hm_badge") == "bg=#1f5b57,fg=#ffffff,bold", "the skin")
        self.ws.inside("set-option", "-g", "@hm_project", "garden-api")
        wait(lambda: self.behind(d, "garden-api") == "#1f5b57", "its colour on the screen")
        self.assertEqual((self.ws.state / "skin").read_text(), "paper\n")
        self.ws.inside("kill-server")
        for saved, colour in (("paper", "#1f5b57"), ("../../x", GREEN), ("nope", GREEN)):   # an unknown one is the default
            (self.ws.state / "skin").write_text(saved + "\n")
            d = self.device(columns=120)
            wait(lambda: "garden-api" in self.lines(d)[0] and self.behind(d, "garden-api") == colour, f"{saved} at the next start")

    def test_every_window_stays_in_sight(self):
        """Whatever the names are and however wide the screen is."""
        first = self.device(columns=120)
        for name in ("claude@work", "claude@personal", "qwen@work", "agy"):
            self.shell(first)
            self.ws.inside("set-option", "-p", "-t", "=main:", "@hm_name", name)
        self.git("checkout", "-b", "feature/login-rate-limit")
        self.ws.inside("rename-window", "-t", "=main:1", "a very long name for a window")

        def fits(columns, windows, project="customer-portal-api-x"):
            d = self.device(columns=columns)
            self.ws.inside("set-option", "-g", "@hm_project", project)

            def good():
                text = " " + re.sub("[\ue000-\uf8ff]", " ", self.lines(d)[0]) + " "
                numbers = [int(n) for n in re.findall(r"(?<= )(\d+)(?=!? )", text)]
                return list(range(1, windows + 1)) == [n for n in numbers if n <= windows][:windows] and project[:10] in text and "<" not in text
            wait(good, lambda: f"{windows} windows in {columns} columns: {self.lines(d)}", 15)
            d.drop()
        for columns in (120, 100, 80, 64, 40):
            fits(columns, 5)
        self.ws.inside("set-option", "-w", "-t", "=main:1", "automatic-rename", "on")
        for _ in range(5):
            self.shell(first)
        for columns in (120, 80, 45):
            fits(columns, 10, "garden-api")

    def test_a_phone(self):
        """No symbols from a special font, no git, and a warning in place of CPU and memory."""
        d = self.device(columns=40, rows=20)
        self.until(d, r"^ garden-api +1 choose *$")
        self.assertRegex(self.lines(d)[1], "≡ $")
        self.memory(95)
        self.until(d, "garden-api .*1 choose.*RAM 95%!")
        self.assertNotRegex("".join(self.lines(d)), "[\ue000-\uf8ff]")

    def test_a_workspace_that_an_older_hm_opened(self):
        """Its windows count from 0 and its bar runs a program that is gone. What runs in it goes on."""
        old = self.ws.root / "old.conf"
        old.write_text("""set -g status 2
set -g status-interval 5
set -g status-left ' #{q/h;=20:host_short} '
set -g status-format[1] "#(${HM_GUEST}/usage-bar #{client_width} #{q:@hm_id})"
set -g prefix 'C-\\'
set -s escape-time 10
""")
        env = dict(self.ws.env, HM_GUEST=str(self.ws.guest), HM_CGROUP=str(self.cgroup))
        for command in (["-f", str(old), "new-session", "-d", "-s", "main", "exec sleep 600"], ["new-window", "-d", "-t", "=main:", "exec sleep 601"]):
            subprocess.run([TMUX, "-u", "-L", "hm", *command], env=env, cwd=self.ws.code, check=True, timeout=10)
        before = self.ws.inside("list-panes", "-s", "-t", "=main", "-F", "#{pane_pid}")
        self.assertEqual(self.windows(), ["0", "1"])
        subprocess.run([TMUX, "-u", "-L", "hm", "new-session", "-d", "-t", "main", "-s", "other"], env=env, check=True, timeout=10)
        d = self.device(columns=120)
        self.until(d, r"garden-api .*main .*1 .*sleep.*2 .*sleep.* 53% ")
        self.assertEqual(self.ws.inside("list-windows", "-t", "=other:", "-F", "#{window_index}").split(), ["1", "2"])   # of another device
        self.assertEqual(self.behind(d, "garden-api"), GREEN)
        self.assertEqual(self.windows(), ["1", "2"])
        self.assertEqual(self.ws.inside("list-panes", "-s", "-t", "=main", "-F", "#{pane_pid}"), before)


@unittest.skipUnless(TMUX, "tmux is not installed")
class NestedTest(InTmux):
    TERM = "screen-256color"   # hm window inside a tmux of the owner's

    def test_it_is_quieter_there(self):
        d = self.device(columns=120)
        line = self.until(d, r"hm garden-api .*main .* 53% ")[0]
        self.assertNotRegex(line, "[AP]M ")   # the bar around it has a clock
        self.assertNotIn(self.ws.inside("show-options", "-gv", "@hm_c_session"), self.ws.outside("capture-pane", "-e", "-p", "-t", d.name))


@unittest.skipUnless(TMUX, "tmux is not installed")
class MouseTest(InTmux):
    def use_the_mouse(self, terminal):
        """On two panes side by side, with lines of text in the left one."""
        mouse = terminal.mouse
        ask = self.ask
        terminal.see(rb"Start")
        terminal.send(b"s")
        wait(lambda: ask("#{@hm_name}") == "shell", "a shell")
        terminal.send(b"seq -f selectme%04g 300\r")
        terminal.see(rb"selectme0300")
        terminal.send(b"\x1c|")
        wait(lambda: ask("#{pane_index}") == "2", "a split")
        mouse(b"0;10;10M", b"0;10;10m")
        wait(lambda: ask("#{pane_index}") == "1", "the left pane after a click")
        mouse(b"0;80;10M", b"0;80;10m")
        wait(lambda: ask("#{pane_index}") == "2", "the right pane after a click")
        mouse(b"64;10;10M", b"64;10;10M")
        left = lambda what: self.ws.inside("display-message", "-p", "-t", "=main:1.1", what)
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
        d = Device(self.ws, columns=100, rows=30)
        d.see("x Close")
        self.ws.outside("set-option", "-g", "mouse", "off")
        self.ws.outside("set-option", "-s", "set-clipboard", "on")
        owner = Terminal(self.ws, TMUX, "-L", "outside", "attach-session", "-t", d.name, columns=100, rows=30)
        self.addCleanup(owner.close)
        self.use_the_mouse(owner)

    def test_letting_go_outside_the_pane_copies_too(self):
        t = Terminal(self.ws, str(self.ws.guest / "window"), "-d", "laptop", columns=100, rows=30)
        self.addCleanup(t.close)
        t.see(rb"Start")
        self.ws.inside("respawn-pane", "-k", "-t", "=main:1", "seq -f selectme%04g 20; exec sleep 99")
        self.ws.inside("split-window", "-h", "-t", "=main:1", "exec sleep 99")
        self.ws.inside("select-pane", "-t", "=main:1.1")
        wait(lambda: "selectme0020" in self.ws.inside("capture-pane", "-p", "-t", "=main:1.1"), "the text")
        for where, end in (("the project", b"3;29"), ("the usage line", b"30;30"), ("the menu button", b"97;30"), ("the other pane", b"80;12"), ("the border", b"51;12")):
            with self.subTest(where):
                t.read()
                t.raw = b""
                t.mouse(b"0;3;5M", b"32;6;6M", b"32;" + end + b"M", b"0;" + end + b"m")
                copied = t.see(rb"\x1b\]52;[a-z]*;([A-Za-z0-9+/=]+)")[1]
                self.assertRegex(base64.b64decode(copied), rb"lectme0")
                t.see(rb"Copied")
                self.assertEqual(self.ask("#{pane_index} #{pane_in_mode}"), "1 0")
                time.sleep(.5)   # or tmux takes the next click for a double click

    def test_menus_with_an_odd_folder(self):
        """A menu fills in its commands before it reads them, so the name of a folder could become one."""
        t = Terminal(self.ws, str(self.ws.guest / "window"), "-d", "laptop", columns=100, rows=30)
        self.addCleanup(t.close)
        t.see(rb"Start")
        odd = self.ws.code / "a' ; set -g @bad 1 ; b \" ; set -g @bad 2 ; #(touch bad) c"
        odd.mkdir()
        self.ws.inside("respawn-pane", "-k", "-t", "=main:1", "-c", str(odd).replace("#", "##"), "exec sleep 99")
        self.assertEqual(self.ask("#{pane_current_path}"), str(odd))
        panes = lambda: len(self.ws.inside("list-panes", "-s", "-t", "=main").splitlines())
        for number, (what, click, item, key) in enumerate((("menu", (b"0;97;30M", b"0;97;30m"), rb"Leave, keeps running", b"c"),
                                                           ("menu of a pane", (b"2;40;12M", b"2;40;12m"), rb"Move to its own window", b"|")), 2):
            t.read()
            t.raw = b""
            t.mouse(*click)
            t.see(item)
            t.send(key)
            wait(lambda: panes() == number, f"the {what} to work")
            wait(lambda: self.ask("#{pane_current_path}", "=laptop:") == str(odd), "the same folder")
        self.assertEqual(self.ws.inside("show-options", "-gqv", "@bad"), "")
        self.assertEqual(list(self.ws.root.rglob("bad")), [])


if __name__ == "__main__":
    unittest.main()
