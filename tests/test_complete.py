"""Tab completion: the words that hm suggests, and real Tab presses in bash, zsh and fish."""
import contextlib
import fcntl
import io
import os
import pty
import re
import select
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path
from unittest import mock

from hmlib import accounts, cli, commands, complete, config, gitcmd, initcmd, projects, run, setup, update, window

ROOT = Path(__file__).resolve().parent.parent
PARSERS = {"init": initcmd.parser, "git": gitcmd.parser, "setup": setup.parser, "account": accounts.parser, "window": window.parser}


def fill(home):
    """A home folder with three projects, accounts and saved logins."""
    with mock.patch.dict(os.environ, HOME=str(home)), contextlib.redirect_stderr(io.StringIO()):
        for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME"):
            os.environ.pop(name, None)
        for p in (config.Project("shop", f"{home}/ws/shop", "node:24-trixie", ports=[3000, "127.0.0.1:8080:80"]), config.Project("shelf", f"{home}/ws/shelf", "node:24-trixie"),
                  config.Project("odd-lib", "", "node:24-trixie", isolated=True)):
            if p.dir:
                os.makedirs(p.dir)
            config.save(p)
        for account in ("claude/default", "claude/work", "claude/$(touch x)", "qwen/router", "other/x"):
            (config.paths().data_dir / "accounts" / account).mkdir(parents=True)
        (config.paths().data_dir / "git").mkdir()
        (config.paths().data_dir / "git/github-me.json").write_text("{}")


class Words(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        fill(self.home)
        for patch in (mock.patch.dict(os.environ, {"HOME": str(self.home), "XDG_CONFIG_HOME": "", "XDG_DATA_HOME": ""}), mock.patch("subprocess.Popen", side_effect=AssertionError("started something"))):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.home)

    def tab(self, line):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(complete.main([line]), 0)
        self.assertEqual(err.getvalue(), "")
        return out.getvalue().split()

    def test_words(self):
        for line, wanted in (
                ("hm ", "init window run enter ls set stop rm git account setup update help"), ("hm s", "set stop setup"), ("hm --v", "--version"), ("hm", ""), ("", ""),
                ("hm sta", ""), ("hm u", "update"), ("hm nope ", ""), ("hm help w", "window"), ("hm help m", "migrate"), ("hm --version ", "--verbose"),
                ("hm stop ", "odd-lib shelf shop"), ("hm stop sh", "shelf shop"), ("hm stop shop ", ""), ("hm stop shop --", "--yes --help"), ("hm  ls   shop", "shop"),
                ("hm ls --", "--isolated --json --quiet --help"), ("hm run ", "odd-lib shelf shop"), ("hm run shop ", "claude qwen agy claude@work qwen@router"),
                ("hm run shop claude@", "claude@work"), ("hm run shop claude ", ""), ("hm run shop claude --", ""), ("hm run shop -- ", ""), ("hm run odd-lib ", "claude qwen agy"),
                ("hm run --new shop cl", "claude claude@work"), ("hm window shop q", "qwen qwen@router"), ("hm acp shop ag", "agy"), ("hm enter sho", "shop"),
                ("hm set shop ", "memory= port+= port-="), ("hm set shelf ", "memory= port+="), ("hm set shop memory=", "memory=4g memory=8g memory=16g memory=none"),
                ("hm set shop port-=", "port-=3000 port-=80"), ("hm set shop port-=3000 port-=8", "port-=80"),
                ("hm git shop ", "github gitea forgejo"), ("hm git shop --use ", "github-me"), ("hm git shop --us", "--use"), ("hm git shop --use github-me gi", "github gitea"), ("hm git shop github ", ""),
                ("hm init ", ":dirs"), ("hm init --image p", "python"), ("hm init --name ", ""), ("hm init --is", "--isolated"), ("hm init --isolated ", ""), ("hm build sho", "shop"),
                ("hm account ", "ls set unset rm export import"), ("hm account set claude@", "claude@work"), ("hm account set claude@work ANTHROPIC_M", "ANTHROPIC_MODEL"), ("hm account export ", ":files"),
                ("hm account ls --project ", "odd-lib"), ("hm account rm -p odd-lib qw", "qwen qwen@router"), ("hm account rm --y", "--yes"),
                ("hm setup ", "--check --undo --yes"), ("hm update t", "tools"), ("hm update tools g", "gh gt"), ("hm update --undo ", ""), ("hm update --ch", "--check"),
                ("hm up sho", "shop :dirs"), ("hm up ", "odd-lib shelf shop :dirs"), ("hm up shop ", "--no-docker"), ("hm up shop --", "--no-docker --help"), ("hm up --no-docker ", "odd-lib shelf shop :dirs"), ("hm auth shop git", "github gitea"), ("hm accounts sho", "shop")):
            with self.subTest(line):
                self.assertEqual(self.tab(line), wanted.split())

    def test_in_a_project(self):
        os.chdir(self.home / "ws/shop")
        self.assertEqual(self.tab("hm run c"), ["claude", "claude@work"])
        self.assertEqual(self.tab("hm set p"), ["port+=", "port-="])
        self.assertEqual(self.tab("hm git g"), ["github", "gitea"])
        self.assertEqual(self.tab("hm stop s"), ["shelf", "shop"])

    def test_projects_of_0_2(self):
        """Without asking Docker: the names come from their settings files."""
        for name in ("late", "shop", "tools", "Odd"):   # shop has moved, so its old file is not used any more
            config.write_private(config.paths().config_dir / f"{name}.env", f"PROJECT_DIR={self.home}/ws/{name}\n")
        shop = config.load("shop")
        shop.extra["from"] = "0.2"
        config.save(shop)
        for line, wanted in (("hm run la", "late"), ("hm run late c", "claude"), ("hm run late claude ", ""), ("hm enter ", "odd-lib shelf shop late tools"), ("hm ls l", "late"), ("hm window la", "late"),
                             ("hm acp late ", "claude qwen agy"), ("hm git late g", "github gitea"), ("hm up l", "late :dirs"), ("hm down l", "late"), ("hm config l", "late"), ("hm auth l", "late"),
                             ("hm set l", ""), ("hm stop l", ""), ("hm rm l", ""), ("hm update l", "late"), ("hm update s", ""), ("hm update t", "tools"), ("hm update --undo ", "shop")):
            with self.subTest(line):
                self.assertEqual(self.tab(line), wanted.split())
        (self.home / "ws/late").mkdir()
        os.chdir(self.home / "ws/late")
        self.assertEqual(self.tab("hm run c"), ["claude"])
        self.assertEqual(self.tab("hm git g"), ["github", "gitea"])

    def test_broken_files_say_nothing(self):
        folder = config.paths().config_dir / "projects"
        (folder / "bad.json").write_text("{")
        (folder / "a b;c.json").write_text("{}")
        self.assertEqual(self.tab("hm stop "), ["bad", "odd-lib", "shelf", "shop"])
        self.assertEqual(self.tab("hm run bad cl"), ["claude", "claude@work"])
        shutil.rmtree(self.home / ".config")
        shutil.rmtree(self.home / ".local")
        self.assertEqual(self.tab("hm stop "), [])

    def test_options_are_those_of_the_commands(self):
        """The list in complete.py cannot fall behind the commands."""
        for name in complete.OPTIONS:
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit), mock.patch.object(cli.docker, "join_group"):
                cli.main([name, "--help"])
            shown = set(re.findall(r"(?m)^  (?:-\w, )?(--[a-z-]+)", out.getvalue())) - {"--help"}
            if name == "account":
                shown = {"--project", "--yes"}
            self.assertEqual(set(complete.OPTIONS[name]), shown, name)
        self.assertEqual(set(complete.OPTIONS) - {"acp"}, set(commands.HELP))
        actions = next(a for a in accounts.parser()._actions if a.dest == "command" or a.choices)
        self.assertEqual(set(complete.ACCOUNT_COMMANDS), set(actions.choices))
        for name, options in complete.ACCOUNT_COMMANDS.items():
            has = {o for a in actions.choices[name]._actions for o in a.option_strings if o.startswith("--")}
            self.assertEqual({"--project", "--help", *options}, has, name)


SHELLS = {
    "bash": (["bash", "--norc", "--noprofile", "-i"], "source {root}/completion/hm.bash; PS1='READY> '"),
    "zsh": (["zsh", "-f", "-i"], "fpath=({root}/completion $fpath); autoload -Uz compinit; compinit -u -d {home}/dump; PROMPT='READY> '; zstyle ':completion:*' menu no; setopt no_auto_menu no_beep"),
    "fish": (["fish", "--no-config", "-i"], "source {root}/completion/hm.fish; function fish_prompt; echo -n 'READY> '; end; function fish_right_prompt; end; set -g fish_autosuggestion_enabled 0"),
}


class RealTab(unittest.TestCase):
    """Types part of a command, presses Tab, runs the line, and reads which words the program got."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        fill(self.home)
        (self.home / "bin").mkdir()
        (self.home / "folder").mkdir()
        hm = self.home / "bin/hm"      # answers the Tab key with the real program, and writes down everything else
        hm.write_text(f'#!/bin/bash\n[ "$1" = __complete ] && exec {shlex.quote(sys.executable)} -I -B {shlex.quote(str(ROOT / "hm"))} "$@"\nprintf "%s|" "$@" > "$HOME/got.new"; mv "$HOME/got.new" "$HOME/got"\n')
        hm.chmod(0o755)

    def start(self, shell):
        argv, setting = SHELLS[shell]
        if not shutil.which(argv[0]):
            if os.environ.get("CI"):
                self.fail(f"{shell} is not installed")
            self.skipTest(f"{shell} is not installed")
        self.main, side = pty.openpty()
        fcntl.ioctl(side, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 120, 0, 0))
        env = {"HOME": str(self.home), "PATH": f"{self.home}/bin:{os.environ['PATH']}", "TERM": "xterm", "LC_ALL": "C.UTF-8"}
        child = subprocess.Popen(argv, stdin=side, stdout=side, stderr=side, env=env, cwd=self.home, start_new_session=True,
                                 preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
        os.close(side)
        self.addCleanup(os.close, self.main)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        self.read(1.0)
        self.type(setting.format(root=shlex.quote(str(ROOT)), home=self.home) + "\r")
        self.read(1.5, "READY> ")

    def type(self, text):
        os.write(self.main, text.encode())

    def read(self, seconds, until=None):
        data, end = "", time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            if select.select([self.main], [], [], min(left, 0.1))[0]:
                new = os.read(self.main, 65536).decode(errors="replace")
                data += new
                if "\x1b[c" in new or "\x1b[0c" in new:   # fish asks what kind of terminal this is
                    self.type("\x1b[?1;2c")
                if "\x1b[6n" in new:
                    self.type("\x1b[1;1R")
            elif until and until in data:
                break
        return data

    def tab(self, text):
        got = self.home / "got"
        got.unlink(missing_ok=True)
        self.type(text)
        self.read(0.3)
        self.type("\t")
        self.read(0.7)
        self.type("\r")
        end = time.monotonic() + 5
        while not got.exists() and time.monotonic() < end:
            self.read(0.1)
        self.read(0.2)
        return got.read_text().split("|")[:-1] if got.exists() else None

    def check(self, shell):
        self.start(shell)
        for text, wanted in (("hm wind", ["window"]), ("hm stop sho", ["stop", "shop"]), ("hm run shop claude@w", ["run", "shop", "claude@work"]), ("hm run shop qwen@", ["run", "shop", "qwen@router"]),
                             ("hm set shop mem", ["set", "shop", "memory="]), ("hm set shop memory=n", ["set", "shop", "memory=none"]), ("hm set shop port-=3", ["set", "shop", "port-=3000"]),
                             ("hm git shop --us", ["git", "shop", "--use"]), ("hm git shop --use g", ["git", "shop", "--use", "github-me"]), ("hm init fol", ["init", "folder/"]),
                             ("hm up fol", ["up", "folder/"]), ("hm up sho", ["up", "shop"]), ("hm up shop --no", ["up", "shop", "--no-docker"]),
                             ("hm account export fol", ["account", "export", "folder/"])):
            with self.subTest(shell=shell, text=text):
                got = self.tab(text)
                self.assertEqual([w.rstrip("/") for w in got or []], [w.rstrip("/") for w in wanted])
        self.assertFalse((self.home / "x").exists())
        if shell == "bash":
            self.type("shopt -u hostcomplete; COMP_WORDBREAKS=' '\r")   # some people take @, : and = out
            self.read(0.5)
            for word, wanted in (("claude@w", "claude@work"), ("qwen@", "qwen@router")):
                self.assertEqual(self.tab(f"hm run shop {word}"), ["run", "shop", wanted])
        self.type("hm stop sh\t\t")      # two fit: both are shown
        shown = self.read(1.5)
        self.assertIn("shelf", shown)
        self.assertIn("shop", shown)

    def test_bash(self):
        self.check("bash")

    def test_zsh(self):
        self.check("zsh")

    def test_fish(self):
        self.check("fish")

    def test_quick(self):
        """Under 200 ms, also with 100 projects. In time of the processor: a busy test machine makes the clock useless."""
        folder = self.home / ".config/harness-manager/projects"
        for n in range(100):
            (folder / f"p{n}.json").write_text((folder / "shop.json").read_text())
        times = []
        for _ in range(5):
            start = os.times()
            done = subprocess.run([sys.executable, "-I", "-B", ROOT / "hm", "__complete", "hm account ls -p "], env={"HOME": str(self.home), "PATH": os.environ["PATH"]}, capture_output=True, text=True)
            end = os.times()
            times.append(end.children_user + end.children_system - start.children_user - start.children_system)
        self.assertEqual((done.stdout, done.stderr), ("odd-lib\n", ""))
        self.assertLess(min(times), 0.2, times)


if __name__ == "__main__":
    unittest.main()
