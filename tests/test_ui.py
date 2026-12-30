"""hmlib/ui.py on real terminals (ptys) of several kinds, and in pipes."""
import fcntl
import io
import os
import pty
import re
import struct
import subprocess
import sys
import termios
import time
import unittest
from pathlib import Path
from unittest import mock

from hmlib import ui

ROOT = Path(__file__).resolve().parent.parent
PRINTS = '''
import sys, time
from hmlib import ui
ui.table(("PROJECT", "STATE", "FOLDER"), [["shop", ("running", "green"), "/srv/a-folder/with/a-long/name"], ["x", ("stopped", "dim"), "/srv/x"]], signs=["on", "off"])
ui.fields([("Code", "/srv/shop"), ("Ports", "127.0.0.1:3000 -> 3000, 0.0.0.0:8080 -> 80, 127.0.0.1:9000 -> 9000")])
ui.checked(True, "Docker"); ui.checked(False, "remap is off", "run: hm setup"); ui.checked(None, "later")
ui.done("shop is ready. Open it with: hm window shop"); ui.warn("careful"); ui.fail("No. See hm ls, or: hm init")
with ui.busy("Working"), ui.lines() as f:
    time.sleep(0.3)
    f.write(b"a line \\x1b[2J from a program\\n")
'''
CODES = re.compile(r"\x1b\[[0-9;]*[mK]|\r")


def on_terminal(code=PRINTS, columns=100, **env):
    """Everything that a program writes to a terminal of this kind."""
    main, side = pty.openpty()
    fcntl.ioctl(side, termios.TIOCSWINSZ, struct.pack("HHHH", 40, columns, 0, 0))
    settings = {"PATH": os.environ["PATH"], "HOME": "/srv", "TERM": "xterm-256color", "PYTHONPATH": str(ROOT), "LC_ALL": "C.UTF-8", **env}
    child = subprocess.Popen([sys.executable, "-B", "-c", code], stdin=side, stdout=side, stderr=side, env=settings)
    os.close(side)
    data = b""
    while True:
        try:
            more = os.read(main, 65536)
        except OSError:
            break
        if not more:
            break
        data += more
    os.close(main)
    assert child.wait() == 0, data.decode()
    return data.decode().replace("\r\n", "\n")


class Terminals(unittest.TestCase):
    def test_colour(self):
        text = on_terminal()
        for part in ("\x1b[32m\u25cf\x1b[0m \x1b[1mshop", "\x1b[32m\u2713\x1b[0m Docker", "\x1b[36mhm setup\x1b[0m", "\x1b[36mhm window shop\x1b[0m", "\x1b[36mhm ls\x1b[0m,"):
            self.assertIn(part, text)

    def test_busy_goes_away(self):
        text = on_terminal()
        self.assertIn("Working", text)
        self.assertTrue(text.endswith("\r\x1b[K"))
        self.assertIn("a line [2J from a program", text)   # a program cannot clear the screen
        self.assertNotIn("\x1b[2J", text)

    def test_plain(self):
        """NO_COLOR and TERM=dumb: no codes at all, and the words are the same as in a pipe."""
        for env in ({"NO_COLOR": "1"}, {"TERM": "dumb"}, {"TERM": ""}):
            with self.subTest(env):
                text = on_terminal(**env)
                self.assertNotRegex(text, "[\x1b\r]")
                self.assertTrue(text.isascii(), text)
                piped = subprocess.run([sys.executable, "-B", "-c", PRINTS], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout
                self.assertEqual(text, piped)

    def test_40_columns(self):
        for env in ({}, {"NO_COLOR": "1"}):
            text = CODES.sub("", re.sub(r"[^\n]*\r\x1b\[K", "", on_terminal(columns=40, **env)))
            for line in text.splitlines():
                self.assertLessEqual(len(line), 40, line)
            self.assertIn("folder  /srv/a-folder/with/a-long/name"[:20], text)

    def test_without_unicode(self):
        text = on_terminal(LC_ALL="C", PYTHONUTF8="0", PYTHONCOERCECLOCALE="0", PYTHONIOENCODING="ascii")
        self.assertTrue(text.isascii())
        self.assertIn("\x1b[32m*\x1b[0m", text)

    def test_every_help_at_40_columns(self):
        code = "import runpy, sys; from hmlib import cli\nfor name in [None, *cli.FUNCTIONS]:\n try: cli.main([name, '--help'] if name else ['--help'])\n except SystemExit: pass"
        for line in CODES.sub("", on_terminal(code, columns=40)).splitlines():
            if not line.lstrip().startswith("hm ") and len(line.split()) > 2:   # a command stays whole, to copy it
                self.assertLessEqual(len(line), 40, line)


    def test_a_small_table_stays_a_table(self):
        code = """from hmlib import ui
head, one, two = ("PROJECT", "STATE"), [["shop", "running"]], [["a-much-longer-name", "stopped"]]
ui.table(head, one, beside=two); ui.table(head, two, beside=one)"""
        lines = CODES.sub("", on_terminal(code, columns=40)).splitlines()
        self.assertEqual([line.index(word) for line, word in zip(lines, ("STATE", "running", "STATE", "stopped"))], [20] * 4)

    def test_guide(self):
        """The lines of a paragraph are joined and broken again; commands, headings and lists stay what they are."""
        text = "# Title\n\nA line that an editor broke\nafter this word. See\n`x`.\n\n    hm update --check   a command that is long\n- an item\n  of two lines\n- another\n| a | b |\n|---|---|\n"
        code = f"from hmlib import ui\nui.guide({text!r})"
        self.assertEqual(CODES.sub("", on_terminal(code, columns=100)).splitlines(),
                         ["# Title", "", "A line that an editor broke after this word. See `x`.", "", "    hm update --check   a command that is long",
                          "- an item of two lines", "- another", "| a | b |", "|---|---|"])
        narrow = CODES.sub("", on_terminal(code.replace("an item", "an item with quite a few words"), columns=40)).splitlines()
        self.assertEqual(narrow[narrow.index("- another") - 2:][:2], ["- an item with quite a few words of", "  two lines"])
        piped = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, stdout=subprocess.PIPE, text=True).stdout
        self.assertEqual(piped, text)

    def test_ctrl_c_at_a_question(self):
        for question in ("ui.line('Name')", "ui.yes_no('Sure?', True)", "ui.menu('Which?', [('a', 'A')])", "ui.confirm(['It goes.'], False)", "ui.hidden('Token')"):
            code = f"""import os, signal, threading
from hmlib import ui
threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGINT)).start()
try: {question}
except KeyboardInterrupt as e: ui.fail(str(e))"""
            with self.subTest(question):
                self.assertIn("Cancelled. Nothing was changed.", on_terminal(code))
        self.assertIn("Cancelled. Only this was not.", on_terminal(code.replace(question, "ui.confirm(['It goes.'], False, 'Only this was not.')")))


class Pieces(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(ui.clean("a\x1b[31mb\x07\x9b\u202ec\td\ne\r"), "a[31mbc d\ne")

    def test_home(self):
        with mock.patch.dict(os.environ, HOME="/home/me"):
            self.assertEqual(ui.home("/home/me/ws", io.StringIO()), "/home/me/ws")
            screen = mock.Mock(isatty=lambda: True)
            self.assertEqual([ui.home(p, screen) for p in ("/home/me/ws", "/home/me", "/home/mean", "/srv")], ["~/ws", "~", "/home/mean", "/srv"])

    def test_a_line_to_copy_is_never_broken(self):
        """Broken after "rm LINK &&", it would remove the link and put nothing in its place. Half a line in /etc/fstab is a mistake there."""
        screen = mock.Mock(isatty=lambda: True, encoding="utf-8")
        copy = ["    rm /home/me/ws/app && mkdir /home/me/ws/app && sudo mount --bind /mnt/big/app /home/me/ws/app", "    /mnt/big/app /home/me/ws/app none bind,nofail 0 0"]
        with mock.patch.object(ui, "width", return_value=40), mock.patch.dict(os.environ, NO_COLOR="1"):
            lines = ui._fold("\n".join(["You moved it yourself, so put a folder there:", copy[0], "To keep it, add this line to /etc/fstab, please:", copy[1]]), screen).split("\n")
        self.assertEqual([line for line in lines if line.startswith("    ")], copy)
        self.assertLess(max(len(line) for line in lines if line not in copy), 40)

    def test_a_command_is_never_broken(self):
        screen = mock.Mock(isatty=lambda: True, encoding="utf-8")
        with mock.patch.object(ui, "width", return_value=40), mock.patch.dict(os.environ, NO_COLOR="1"):
            text = ui._fold("The project is not ready yet. Run: hm run customer-portal claude@work", screen)
        self.assertIn("\nhm run customer-portal claude@work", text.replace(": hm", ":\nhm"))
        self.assertIn("hm run customer-portal claude@work", text)

    def test_busy_ends_after_an_error(self):
        with mock.patch.object(ui, "fancy", return_value=True), mock.patch("sys.stderr", io.StringIO()) as err:
            with self.assertRaises(ValueError), ui.busy("x"):
                raise ValueError
            time.sleep(0.2)
            size = len(err.getvalue())
            time.sleep(0.2)
            self.assertEqual(len(err.getvalue()), size)
        self.assertFalse(ui._moving)

    def test_only_this_file_prints(self):
        for file in (ROOT / "hmlib").glob("*.py"):
            if file.name not in ("ui.py",):
                text = "\n".join(l for l in file.read_text().splitlines() if "print(json.dumps(" not in l)
                self.assertNotRegex(text, r"(?<![\w.])print\(|\\x1b\[|\\033", file.name)


if __name__ == "__main__":
    unittest.main()
