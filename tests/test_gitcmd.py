"""hm auth for a project that exists. git runs for real, in the project's folder."""
import contextlib
import io
import os
import shutil
import subprocess
import unittest
from unittest import mock

from hmlib import cli, config, gitauth
from hmlib.config import Project

from tests.fake import HmTest

REPO = "https://git.example.com/me/x.git"


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class GitCmd(HmTest):
    def setUp(self):
        super().setUp()
        self.dev = self.home.parent / "dev"
        (self.dev / ".config/git").mkdir(parents=True)
        self.dir = self.home / "ws/app"
        self.p = Project("app", self.folder(), "node:24-trixie")
        self.iso = Project("iso", "", "node:24-trixie", isolated=True, docker=False)
        self.code = {self.p.code_dir: self.dir, self.iso.code_dir: self.home.parent / "iso", "/home/dev": self.dev}
        (self.home.parent / "iso").mkdir()
        for p in (self.p, self.iso):
            config.save(p)
            self.docker.containers[p.container] = {"State": "running", "Labels": {"hm.project": p.name}}
        # The server: git reads a folder in place of it.
        self.env = {"HOME": str(self.dev), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
        served = self.home.parent / "srv/me/x.git"
        subprocess.run(["git", "init", "-q", "--bare", served], check=True, env=self.env)
        self.settings = self.dev / ".config/git/config"
        self.settings.write_text(f'[url "{self.home.parent}/srv/"]\n\tinsteadOf = https://git.example.com/\n\tinsteadOf = https://git.example.com:3000/\n')
        real, self.logins = self.docker._answer, []

        def answer(args):
            if args[0] != "exec":
                return real(args)
            at = next(i for i, a in enumerate(args) if a in self.docker.containers)
            env = dict(args[i + 1].split("=", 1) for i in range(at) if args[i] == "-e")
            done = subprocess.run(args[at + 1:], cwd=self.code[args[args.index("-w") + 1]], capture_output=True, env={**self.env, **env})
            return done.stdout.decode(), done.stderr.decode(), done.returncode
        for patch in (mock.patch.object(self.docker, "_answer", answer), mock.patch.object(gitauth, "GIT_CONFIG", str(self.settings)),
                      mock.patch.object(gitauth, "auth", lambda p, *args, token=None: self.logins.append((p.name, *args, token))),
                      mock.patch.object(cli.docker, "join_group", lambda command: None), mock.patch.object(os, "getuid", lambda: 1000)):
            patch.start()
            self.addCleanup(patch.stop)

    def hm(self, *argv, answers=None, code=0):
        out, given = io.StringIO(), io.StringIO("".join(a + "\n" for a in answers or []))
        given.isatty = lambda: answers is not None
        with mock.patch("sys.stdin", given), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(cli.main(list(argv)), code, out.getvalue())
        return out.getvalue()

    def git(self, *args, folder=None):
        return subprocess.run(["git", *args], cwd=folder or self.dir, env=self.env, capture_output=True, text=True).stdout.strip()

    def origin(self, folder=None):
        return self.git("config", "--get", "remote.origin.url", folder=folder)

    def user(self):
        return [self.git("config", "--file", str(self.settings), "user." + key) for key in ("name", "email")]

    # --- questions

    def test_asks_for_everything(self):
        os.environ["HM_GIT_TOKEN"] = "tok"
        self.hm("auth", "app", answers=["ssh://git@git.example.com:2222/me/x.git", "3", "https://git.example.com:3000", "Me", "me@example.com"])
        self.assertEqual(self.logins, [("app", "gitea", "https://git.example.com:3000", None, "tok")])
        self.assertEqual(self.user(), ["Me", "me@example.com"])
        # The server's web port, which the SSH address does not have.
        self.assertEqual(self.origin(), "https://git.example.com:3000/me/x.git")

    def test_enter_keeps_what_is_there(self):
        self.git("init", "-q")
        self.git("remote", "add", "origin", "https://me:s3cret@git.example.com/me/x.git")
        self.hm("auth", "app", "--git-name", "A", "--git-email", "a@example.com")
        text = self.hm("auth", "app", answers=["", "", "", ""])
        self.assertIn("A <a@example.com>", text)
        self.assertNotIn("s3cret", text)
        self.assertEqual((self.user(), self.logins), (["A", "a@example.com"], []))
        self.assertEqual(self.origin(), "https://me:s3cret@git.example.com/me/x.git")

    def test_your_own_name_is_the_default(self):
        (self.home / ".gitconfig").write_text("[user]\n\tname = Host Name\n\temail = host@example.com\n")
        self.hm("auth", "app", answers=["", "", "", ""])
        self.assertEqual(self.user(), ["Host Name", "host@example.com"])

    def test_nobody_to_ask(self):
        for argv in ((), ("--yes",)):
            self.assertIn("nobody to ask", self.hm("auth", "app", *argv, code=1))
        self.assertFalse(self.docker.find("exec"))

    # --- repository

    def test_clones_into_an_empty_project(self):
        for name, folder in (("app", self.dir), ("iso", self.code[self.iso.code_dir])):
            self.hm("auth", name, "--repo", "git@git.example.com:me/x.git")
            self.assertEqual(self.origin(folder), REPO)
        self.assertEqual(self.logins, [])

    def test_files_without_git(self):
        (self.dir / "notes.txt").write_text("mine")
        self.assertIn("nothing was changed", self.hm("auth", "app", "--repo", REPO, "--git-name", "A", code=1))
        self.assertIn("Nothing was changed", self.hm("auth", "app", "--repo", REPO, "--git-name", "A", answers=[""], code=1))
        self.assertEqual((os.listdir(self.dir), self.user()), (["notes.txt"], ["", ""]))   # the name too
        self.assertIn("Nothing is committed", self.hm("auth", "app", "--repo", REPO, answers=["y"]))
        self.assertEqual(self.origin(), REPO)
        self.assertEqual((self.dir / "notes.txt").read_text(), "mine")
        self.assertEqual(self.git("status", "--porcelain"), "?? notes.txt")

    def test_origin_is_changed_only_after_asking(self):
        self.git("init", "-q")
        self.hm("auth", "app", "--repo", REPO)   # there was none
        self.assertEqual(self.origin(), REPO)
        self.assertIn("already", self.hm("auth", "app", "--repo", REPO))
        self.git("remote", "set-url", "origin", "https://u:s3cret@git.example.com/old")
        text = self.hm("auth", "app", "--repo", REPO, answers=["n"], code=1)
        self.assertIn("https://git.example.com/old", text)
        self.assertNotIn("s3cret", text)
        self.assertIn("s3cret", self.origin())
        self.hm("auth", "app", "--repo", REPO, "--yes")
        self.assertEqual(self.origin(), REPO)

    def test_an_ssh_origin_is_the_same_repository(self):
        self.git("init", "-q")
        self.git("remote", "add", "origin", "git@git.example.com:me/x.git")
        self.assertIn("already", self.hm("auth", "app", "--repo", REPO))
        self.assertEqual(self.origin(), "git@git.example.com:me/x.git")

    def test_a_failed_clone(self):
        self.assertIn("could not be cloned", self.hm("auth", "app", "--repo", "https://git.example.com/me/none", code=1))

    # --- which project, and mistakes

    def test_words(self):
        os.environ["HM_GIT_TOKEN"] = "tok"
        os.chdir(self.dir)
        self.addCleanup(os.chdir, "/")
        self.hm("auth", "github")   # the project of this folder
        self.hm("auth", "iso", "forgejo", "https://f.example")
        self.assertEqual(self.logins, [("app", "github", "https://github.com", None, "tok"), ("iso", "forgejo", "https://f.example", None, "tok")])

    def test_mistakes_start_nothing(self):
        for argv, why in ((("app", "gitlab"), "Unknown Git server"), (("app", "github", "--git-host", "gitea"), "Name one server"),
                          (("app", "--git-url", "https://h"), "--git-host"), (("app", "--save", "x"), "--git-host"), (("app", "gitea"), "needs its server address"),
                          (("app", "github", "--use", "x"), "--use brings"), (("app", "--repo", "https://u:p@h/x"), "without a login"),
                          (("app", "--git-name", "a\x1b[2J"), "cannot be printed"), (("app", "--use", "none"), "No saved login"), (("nope", "github"), "nope")):
            with self.subTest(argv):
                self.assertRegex(self.hm("auth", *argv, code=1), why)
        self.assertEqual((self.docker.find("exec"), self.logins), ([], []))
