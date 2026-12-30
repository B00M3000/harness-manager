"""Projects of hm 0.2 beside new ones: which side a command goes to, and that hm never changes the old side."""
import contextlib
import io
import json
import os
import pty
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from hmlib import cli, config, docker, gitcmd, initcmd, old, project
from hmlib.config import Project
from hmlib.errors import HmError
from tests.fake import HmTest, Replaced


class Passed(BaseException):
    """hm became the hm of 0.2. args[0] is what it was started with."""


class OldTest(HmTest):
    """app and db are old, db without a settings file. new is a new project."""

    def setUp(self):
        super().setUp()
        self.v02 = self.home / "v02-hm"
        self.v02.touch()
        for patch in (mock.patch.object(old, "V02", self.v02), mock.patch.object(old, "execv", self.execv), mock.patch.object(cli.docker, "join_group"),
                      mock.patch.object(old, "_version", lambda: "0.3.0"),
                      mock.patch.object(os, "getuid", return_value=1000), mock.patch.object(project, "APPARMOR_PROFILE", "/")):
            patch.start()
            self.addCleanup(patch.stop)
        self.tools = self.stub("tools")
        self.tools.update.return_value = 0
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.home)
        self.app, self.db, self.new = self.folder("ws/app"), self.folder("ws/db"), self.folder("ws/new")
        self.env("app", self.app)
        self.old_docker.containers.update({n: {"State": "running", "Labels": {}} for n in ("hm-app", "hm-app-docker", "hm-db")})
        self.made(("hm-app", "running"), ("hm-app-docker", "running", "hm-app"), ("hm-db", "exited"))
        p = Project("new", self.new, "node:24-trixie")
        config.save(p)
        project.create(p)
        self.docker.calls.clear()

    def env(self, name, folder, more=""):
        config.write_private(old.env_file(name), f"PROJECT_DIR={folder}\nHM_DOCKER=1\n{more}")

    def made(self, *rows):
        """What the machine's Docker says about its containers: name, state, project, status, version."""
        self.old_docker.rules.clear()
        rows = [(r[0], r[1], r[2] if len(r) > 2 else r[0], r[3] if len(r) > 3 else "Up 3 hours (healthy)" if r[1] == "running" else "Exited (0) 2 days ago",
                 r[4] if len(r) > 4 else "0.2.5" if r[0] == "hm-app" else "") for r in rows]   # nothing before 0.2.2 says its version
        self.old_docker.on("ps -a", out="".join("\t".join(r) + "\n" for r in rows))
        self.old_docker.on("inspect -f", out="".join(f"{r[0]}\t{self.home}/ws/{r[0][3:]}\n" for r in rows))

    def execv(self, path, args):
        self.assertEqual((path, args[0]), (str(self.v02),) * 2)
        raise Passed(args[1:])

    def hm(self, *argv):
        """(what it printed, exit code), or where it went: ("old", arguments)"""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = cli.main(list(argv))
                return out.getvalue(), code
            except Passed as e:
                return "old", e.args[0]
            except Replaced as e:
                return "new", e.args[0]

    def goes_old(self, argv, wanted=None):
        self.assertEqual(self.hm(*argv), ("old", wanted or argv), argv)

    def tearDown(self):
        """Only questions went to the machine's Docker."""
        self.assertLessEqual({c[0] for c in self.old_docker.calls}, {"ps", "inspect"})


class Passing(OldTest):
    COMMANDS = (["up", "NAME"], ["up", "NAME", "--no-docker"], ["down", "NAME"], ["build", "NAME"], ["run", "NAME", "claude@work", "-p", "hi", "--", "-h"],
                ["acp", "NAME", "claude"], ["auth", "NAME", "gitea", "https://g.example.com"], ["enter", "NAME"], ["enter", "NAME", "--", "ls", "-la"],
                ["enter", "NAME", "ls", "-la"], ["shell", "NAME"], ["accounts", "NAME"], ["config", "NAME"])

    def test_every_command_of_0_2(self):
        self.assertEqual({c[0] for c in self.COMMANDS}, set(old.PASSED_ON))
        self.assertLessEqual({*old.PASSED_ON, *old.TRANSLATED}, set(cli.FUNCTIONS))
        for command in self.COMMANDS:
            with self.subTest(command):
                self.goes_old([a.replace("NAME", "app") for a in command])
                self.assertNotEqual(self.hm(*[a.replace("NAME", "new") for a in command])[0], "old")

    def test_known_by_its_file_without_asking_docker(self):
        """An editor waits for this. And it has to work when the machine's Docker is the only one there is."""
        self.goes_old(["acp", "app", "claude"])
        self.assertEqual((self.old_docker.calls, self.docker.calls), ([], []))

    def test_hms_own_docker_is_down(self):
        self.docker.on("", err="Cannot connect", code=1)
        for command in self.COMMANDS:
            self.goes_old([a.replace("NAME", "app") for a in command])
        text, _ = self.hm("ls")
        self.assertRegex(text, r"new +unknown(?s:.*)Old setup \(0.2\)(?s:.*)app +running")
        self.assertIn("sudo systemctl restart hm-docker", text)

    def test_before_hm_setup(self):
        shutil.rmtree(config.paths().config_dir / "projects")
        self.docker.on("", err="Cannot connect", code=1)
        self.goes_old(["run", "app", "claude"])
        text, _ = self.hm("ls")
        self.assertRegex(text, r"^Old setup \(0.2\), move with hm update PROJECT\n(?s:.*)app +running")
        self.assertNotIn("Cannot reach", text)
        self.assertEqual(self.docker.calls, [])

    def test_a_project_without_a_settings_file(self):
        self.goes_old(["run", "db", "claude"])
        self.goes_old(["down", "db"])
        self.goes_old(["up", "db"], ["up", self.db])   # 0.2 finds it by its folder only
        self.assertIn("No project called 'nothing'", self.hm("run", "nothing", "claude")[0])

    def test_by_folder(self):
        self.goes_old(["up", self.app], ["up", "app"])
        os.chdir(self.app)
        self.goes_old(["up", "."], ["up", "app"])
        self.goes_old(["enter"], ["enter", "app"])
        self.goes_old(["enter", "--", "make", "new"], ["enter", "app", "--", "make", "new"])
        self.goes_old(["run", "claude@work", "-p", "x"], ["run", "app", "claude@work", "-p", "x"])
        self.goes_old(["acp", "qwen"], ["acp", "app", "qwen"])
        os.chdir(self.db)
        self.goes_old(["enter"], ["enter", "db"])
        os.chdir(self.new)
        self.old_docker.calls.clear()
        self.assertEqual(self.hm("enter")[0], "new")
        self.assertEqual(self.old_docker.calls, [])
        self.goes_old(["enter", "app"])

    def test_a_folder_instead_of_the_name(self):
        """hm enter and hm shell of 0.2 took one. For the others it is as with new projects."""
        inner = self.folder("ws/app/src")
        for here, words in ((self.app, (".", self.app, "../app/", "./src")), (inner, (".", "..", self.app)), (self.home, (self.app, "ws/app", inner, "~/ws/app"))):
            os.chdir(here)
            for word in words:
                for command in (["enter", "NAME"], ["shell", "NAME"], ["enter", "NAME", "--", "ls", "-la"], ["run", "NAME", "claude@work", "-p", "."], ["acp", "NAME", "claude"],
                                ["auth", "NAME", "github"], ["down", "NAME"], ["config", "NAME"], ["accounts", "NAME"]):
                    with self.subTest(command, here=here, word=word):
                        self.goes_old([a.replace("NAME", word) for a in command], [a.replace("NAME", "app") for a in command])
                self.goes_old(["run", word, "--", "ls", "."], ["enter", "app", "--", "ls", "."])
                self.goes_old(["git", word, "github"], ["auth", "app", "github"])
                for command in (["set", word, "memory=8g"], ["stop", word], ["rm", word], ["git", word, "--git-name", "Me"]):
                    self.assertIn("app is a project of your old setup", self.hm(*command)[0])
                self.assertIn("old (hm 0.2)", self.hm("ls", word)[0])
        os.chdir(self.home / "ws")
        self.env("other", self.folder("ws/My.App"))
        self.goes_old(["enter", "My.App", "--", "pwd"], ["enter", "other", "--", "pwd"])   # 0.2 took every folder
        self.goes_old(["enter", self.db], ["enter", "db"])
        self.goes_old(["enter", "./app"], ["enter", "app"])
        self.assertEqual(self.docker.calls, [])

    def test_a_folder_that_is_not_of_an_old_project(self):
        os.chdir(self.app)
        for command in (["down", "./typo"], ["enter", "./typo"], ["enter", str(self.home)], ["down", ".."]):
            text, code = self.hm(*command)
            self.assertEqual((code, "is not in a project" in text), (1, True), text)
        inner = self.folder("ws/app/new")   # a new project's folder in an old one, from a hand-made settings file
        config.save(Project("inner", inner, "node:24-trixie"))
        project.create(config.load("inner"))
        self.assertEqual(self.hm("enter", inner)[0], "new")
        os.chdir(self.home / "ws")
        self.assertEqual(self.hm("enter", "new")[0], "new")
        self.assertEqual(self.hm("enter", self.new)[0], "new")

    def test_update_by_folder(self):
        os.chdir(self.app)
        with mock.patch("hmlib.move.move") as move, mock.patch("hmlib.move.undo") as undo:
            self.hm("update", ".", "--yes")
            self.hm("update", "--undo", self.app)
            os.chdir(self.new)
            self.hm("update", "--undo", ".")
            self.assertEqual((move.call_args_list, undo.call_args_list), ([mock.call("app", True, False)], [mock.call("app", False), mock.call("new", False)]))
            self.hm("update", "app")
            self.assertEqual(move.call_args, mock.call("app", False, False))
            self.assertIn("is not in a project", self.hm("update", str(self.home))[0])

    def test_without_a_name_in_an_old_folder(self):
        os.chdir(self.app)
        for command in (["git", "--repo", "https://example.com/x.git"], ["git", "--git-name", "Me"], ["git", "--save", "db"], ["git", "--git-name", "Me", "--git-email", "me@example.com"]):
            with self.subTest(command):
                self.assertIn("app is a project of your old setup", self.hm(*command)[0])
        self.assertIn("db is a project of your old setup", self.hm("git", "--git-name", "Me", "db")[0])
        for command, words in (("down", "hm down app. That also removes programs"), ("accounts", "hm accounts app"), ("config", "hm config app")):
            text, code = self.hm(command)
            self.assertEqual(code, 1)
            self.assertIn("app is a project of your old setup", text)
            self.assertIn(words, text)
            self.assertNotIn("not in a project", text)
        self.assertEqual(self.docker.calls, [])

    def test_the_options_of_git_that_take_a_value(self):
        self.assertEqual(set(old.VALUES["git"]), {a.option_strings[-1] for a in gitcmd.parser()._actions if a.option_strings and a.nargs != 0})

    def test_what_hm_up_ends_after_a_change(self):
        """Advice of hm must not cut off a running project without saying so. hm up asks since 0.2.9."""
        for command in (["set", "app", "memory=8g"], ["set", "app"], ["set", "db"], ["init", self.app, "--yes"], ["init", self.folder("elsewhere/app"), "--yes"]):
            with self.subTest(command):
                text = " ".join(self.hm(*command)[0].split())
                self.assertIn("its container is made again: what runs in it ends, and programs that you installed by hand are lost. Code, logins and databases stay. In a terminal, hm asks first if it is running.", text)

    def test_the_deepest_folder_wins(self):
        self.env("outer", self.home / "ws")
        os.chdir(self.new)
        self.assertEqual(self.hm("enter")[0], "new")
        os.chdir(self.home / "ws")
        self.goes_old(["enter"], ["enter", "outer"])

    def test_names_that_are_words(self):
        """0.2 allowed these."""
        for name in ("tools", "claude", "update", "a-port-b", "x" * 60):
            self.env(name, self.folder(f"ws/{name}"))
            self.goes_old(["run", name, "claude"])
            self.goes_old(["enter", name])
        for name in ("../app", "App", "", "-x"):
            self.assertFalse(old.is_old(name))

    def test_new_accounts(self):
        self.goes_old(["run", "--new", "app", "claude@x"], ["run", "app", "claude@x"])

    def test_build_without_a_name(self):
        self.goes_old(["build"])
        old.env_file("app").unlink()
        self.assertNotEqual(self.hm("build")[0], "old")

    def test_a_moved_project_is_new(self):
        config.save(Project("app", self.app, "node:24-trixie"))
        self.assertFalse(old.is_old("app"))
        self.assertEqual(self.hm("enter", "app")[0], "new")
        os.chdir(self.app)
        self.assertEqual(self.hm("enter")[0], "new")
        self.assertNotIn("app", dict.fromkeys(row[0] for row in old.rows()))
        config.delete("app")   # hm rm: the old one is still there
        self.goes_old(["enter", "app"])

    def test_the_commands_of_0_3(self):
        """The same command works for old and new projects, where 0.2 has something like it."""
        for command, wanted in ((["run", "app", "--", "npm", "test"], ["enter", "app", "--", "npm", "test"]), (["run", "app", "--", "ls", "--new"], ["enter", "app", "--", "ls", "--new"]),
                                (["git", "app", "github"], ["auth", "app", "github"]), (["git", "app", "gitea", "https://g.example"], ["auth", "app", "gitea", "https://g.example"])):
            with self.subTest(command):
                self.goes_old(command, wanted)
        os.chdir(self.app)
        self.goes_old(["run", "--", "db", "new"], ["enter", "app", "--", "db", "new"])
        self.goes_old(["git", "github"], ["auth", "app", "github"])
        self.assertEqual(self.docker.calls, [])

    def test_window(self):
        """0.2 has none. So hm opens the same in this terminal, and says what is different."""
        os.chdir(self.app)
        with mock.patch.object(old.sys, "stdin", mock.Mock(isatty=lambda: True)), mock.patch.object(old.sys, "stdout", mock.Mock(isatty=lambda: True)), \
                mock.patch.object(old.ui, "warn") as warn:
            for command, wanted in ((["window", "app"], ["enter", "app"]), (["window", "app", "claude@work"], ["run", "app", "claude@work"]), (["window"], ["enter", "app"]),
                                    (["window", "-n", "new", "claude"], ["run", "app", "claude"]), (["window", "app", "--name", "two", "qwen"], ["run", "app", "qwen"])):
                with self.subTest(command), self.assertRaises(Passed) as e:
                    old.route(command)
                self.assertEqual(e.exception.args[0], wanted)
                self.assertIn("no windows that keep running", warn.call_args[0][0])
        self.assertIn("needs a terminal", self.hm("window", "app")[0])

    def test_commands_that_0_2_does_not_have(self):
        for command, words in ((["stop", "app"], "hm down app"), (["stop", "-y", "app"], "hm down app"), (["rm", "app"], "deletes nothing"),
                               (["set", "app", "port+=3000"], "app.env, then run: hm up app"), (["set", "app", "memory=8g"], "app.env"), (["set", "app"], "app.env"),
                               (["set", "db", "memory=8g"], "no settings file"), (["git", "app"], "hm git app github"), (["git", "app", "--use", "home"], "hm git app github")):
            with self.subTest(command):
                text = self.hm(*command)[0]
                self.assertRegex(text, rf"{command[-1] if command[1] == '-y' else command[1]} is a project of your old setup \(hm 0.2\)")
                self.assertIn(words, text)
                self.assertIn("To move it to the new setup: hm update", text)
        os.chdir(self.app)
        for command in (["stop"], ["set", "memory=8g"], ["set"], ["git"], ["rm"]):
            self.assertIn("app is a project of your old setup", self.hm(*command)[0])
        self.assertNotIn("old setup", self.hm("set", "new")[0])
        self.assertNotIn("old setup", self.hm("stop", "typo")[0])
        self.assertEqual(self.docker.find("stop"), [])

    def test_a_project_called_tools(self):
        """Its name is a word of hm update, so it cannot move. Everything else works."""
        self.env("tools", self.folder("ws/tools"))
        self.goes_old(["run", "tools", "claude"])
        self.goes_old(["down", "tools"])
        text = self.hm("rm", "tools")[0]
        self.assertIn("tools stays in your old setup, and works there as before", text)
        self.assertNotIn("To move it", text)
        self.assertIn("tools stays in your old setup", self.hm("ls", "tools")[0])
        text, code = self.hm("update", "tools")
        self.assertEqual(code, 0)
        self.assertIn("This updates the coding tools. Your project tools stays in your old setup", text)
        self.tools.update.assert_called_once_with([])

    def test_from_a_folder_without_the_scripts(self):
        self.v02.unlink()
        self.assertIn("only in the package", self.hm("run", "app", "claude")[0])

    def test_no_docker_at_all(self):
        with mock.patch.object(docker, "runner", side_effect=FileNotFoundError):
            self.assertFalse(old.is_old("nothing"))
            self.assertEqual(old.rows(), [("app", "unknown", None, "unknown", self.app, "")])


class Lists(OldTest):
    def test_ls(self):
        text, code = self.hm("ls")
        self.assertEqual(code, 0)
        self.assertLess(text.index("new  "), text.index("Old setup (0.2)"))
        self.assertRegex(text, rf"app +running \(3 hours\) +ready +0.2.5 +{self.app}\n")
        self.assertRegex(text, rf"db +stopped +no +0.2 +{self.db}\n")
        self.assertIn("Old setup (0.2), move with hm update PROJECT\n", text)
        self.assertNotIn("hm-", text)
        self.assertNotIn("Old setup", self.hm("ls", "--isolated")[0])
        self.assertEqual(self.hm("ls", "-q")[0], "new\napp\ndb\n")

    def test_the_docker_of_an_old_project(self):
        for state, status, wanted in (("running", "Up 3 hours (healthy)", "ready"), ("running", "Up 3 seconds (health: starting)", "starting"),
                                      ("running", "Up 3 hours (unhealthy)", "not answering"), ("exited", "Exited (0) 2 days ago", "stopped")):
            self.made(("hm-app", "running"), ("hm-app-docker", state, "hm-app", status))
            self.assertEqual(old.rows()[0].docker, wanted)
        self.made()
        self.assertEqual(old.rows()[0], ("app", "stopped", None, "stopped", self.app, ""))
        for said, wanted in (("0.2.2", "0.2.2"), ("", ""), ("0.2.7 \x1b[2J", ""), ("latest", "")):
            self.made(("hm-app", "running", "hm-app", "Up 3 hours", said))
            self.assertEqual(old.rows()[0].version, wanted)

    def test_ls_json(self):
        found = {p["name"]: p for p in json.loads(self.hm("ls", "--json")[0])}
        self.assertEqual({name: p["setup"] for name, p in found.items()}, {"new": "new", "app": "old", "db": "old"})
        self.assertEqual(found["app"], {"name": "app", "setup": "old", "state": "running", "isolated": False, "docker": True, "folder": self.app,
                                        "running_for": "3 hours", "docker_state": "ready",
                                        "version": "0.2.5", "build": None, "made_by": "0.2.5", "needs": "move", "security_fix": False})
        self.assertEqual(set(found["new"]), set(found["app"]))
        self.assertEqual(json.loads(self.hm("ls", "app", "--json")[0]), found["app"])

    def test_one_old_project(self):
        text, code = self.hm("ls", "app")
        self.assertEqual(code, 0)
        for words in ("old (hm 0.2)", "0.2.5", "running (3 hours)", "ready", "app.env", "hm update app"):
            self.assertIn(words, text)
        self.assertEqual(self.docker.calls, [])

    def test_a_folder_that_was_moved_while_it_ran(self):
        self.old_docker.on("inspect -f hm-app", out=f"4242\t{self.app}\n")
        out = io.StringIO()
        with mock.patch.object(project, "other_folder", lambda pid, folder: f"{folder}-old" if (pid, folder) == ("4242", self.app) else None):
            text, _ = self.hm("ls", "app")
            for command in (["enter", "app"], ["run", "app", "claude"], ["acp", "app", "claude"], ["down", "app"]):   # the last two say nothing
                with mock.patch.object(old.ui, "warn", lambda words: print(words, file=out)):
                    self.goes_old(command)
        for words in (f"app still works in {self.app}-old, ", f"To use {self.app}: hm down app, then hm up app", "ends what runs in it, and removes programs"):
            self.assertIn(words, " ".join(text.split("\n")))
            self.assertEqual(out.getvalue().count(words), 2)
        self.assertNotIn("still works", self.hm("ls", "db")[0])

    def test_a_moved_project_whose_old_side_runs(self):
        config.save(Project("app", self.app, "node:24-trixie", extra={"from": "0.2"}))
        self.old_docker.on("ps -a --filter name=^hm-app(-docker)?$", out="hm-app\thm-app\n")
        self.old_docker.on("inspect -f hm-app", out=f"true\tx\t{self.app}\n")
        self.assertRegex(self.hm("ls")[0], "app +old one runs")
        self.assertIn("hm update --undo app", self.hm("ls", "app")[0])
        text, code = self.hm("rm", "app", "--yes")
        self.assertEqual(code, 0)
        self.assertIn("To start that one: hm up app", text)

    def test_only_containers_of_0_2(self):
        self.made(("hm-app", "running"), ("hm-x", "running", ""), ("hm-y", "running", "other"), ("hm-z-docker", "running", "hm-z"))
        self.assertEqual(old.names(), ["app"])

    def test_little_disk_space(self):
        with mock.patch("hmlib.disk.free", lambda *_: 3 << 30):
            self.assertIn("Only 3.0 GB of disk space is free", self.hm("ls")[0])


class Apart(OldTest):
    """One folder, name and port belong to one side."""

    def test_folders(self):
        for folder, words in ((self.app, "is app"), (self.app + "/sub", "inside the folder of app"), (self.db, "is db"), (str(self.home / "ws"), "around the folder of")):
            for check in (config.check_apart, initcmd.check_dir):
                with self.subTest(folder), self.assertRaisesRegex(HmError, f"{words}.*old setup.*(?s:.*)hm init ~/ws/(app|db)-try"):
                    check(folder)
        self.assertIn("app.env, then run: hm up app", self.hm("init", self.app, "--yes")[0])
        self.assertIn("old setup", self.hm("up", self.folder("ws/app/sub"))[0])
        config.check_apart(self.folder("ws/app-try"))
        self.assertEqual(self.docker.find("create"), [])

    def test_the_second_clone_is_like_the_old_one(self):
        file = old.env_file("app")
        text = "".join(line for line in file.read_text().splitlines(True) if not line.startswith(("HM_BASE_IMAGE", "HM_PACKAGES")))
        for saved, options in (("", ""), ("HM_BASE_IMAGE=node:24-trixie\nHM_PACKAGES=\n", ""), ("HM_BASE_IMAGE=rust:1-trixie\n", " --image rust:1-trixie"),
                               ("HM_PACKAGES=redis-server  jq\n", " --packages 'redis-server jq'"), ("HM_PACKAGES=$(reboot)\n", "")):
            with self.subTest(saved):
                file.write_text(text + saved)
                self.assertEqual(old.try_command("app"), f"hm init ~/ws/app-try --repo URL{options}")

    def test_a_link_to_the_same_folder(self):
        (self.home / "link").symlink_to(self.app)
        with self.assertRaisesRegex(HmError, "is app, a project of your old setup"):
            initcmd.check_dir(str(self.home / "link"))

    def test_names(self):
        for name in ("app", "db"):
            with self.assertRaisesRegex(HmError, "old setup"):
                initcmd.check_new_name(name, False)
        self.assertIn("old setup", self.hm("up", self.folder("elsewhere/app"))[0])

    def test_only_its_data_is_left(self):
        """After hm down of a project without a settings file, such as one that has to leave the home folder"""
        self.made(("hm-app", "running"))
        self.old_docker.on("inspect --type volume -f hm-db_git-auth", out="hm-db_git-auth\n")
        for argv in (["init", self.folder("elsewhere/db"), "--yes", "--name", "db"], ["up", self.db]):
            with self.subTest(argv):
                self.assertRegex(self.hm(*argv)[0], f"db was a project of your old setup.*still there(?s:.*){self.v02} init FOLDER --name db(?s:.*)another name")
        self.assertEqual((self.docker.find("create"), config.exists("db")), ([], False))
        initcmd.check_new_name("other", False)
        self.old_docker.on("inspect --type volume", err="Cannot connect", code=1)
        initcmd.check_new_name("db", False)
        config.save(Project("db", self.db, "node:24-trixie"))
        with self.assertRaisesRegex(HmError, "already a project 'db'"):
            initcmd.check_new_name("db", False)

    def test_docker_host_with_hms_own_docker(self):
        for value, kept in (("unix:///run/hm-docker.sock", False), ("unix:///var/run/hm-docker.sock", os.path.realpath("/var/run") != "/run"),
                            ("tcp://127.0.0.1:1", True), ("", True)):
            with self.subTest(value), mock.patch.dict(os.environ, {"DOCKER_HOST": value}):
                docker.not_as_old()
                self.assertEqual("DOCKER_HOST" in os.environ, kept)

    def test_ports(self):
        self.env("app", self.app, "HM_PORTS=127.0.0.1:3000:3000 8080:80 5000-5002:5000-5002 53:53/udp 0.0.0.0:9000:9000/tcp junk\n")
        self.assertEqual({(a, p) for _, a, p in old.ports()}, {("127.0.0.1", 3000), ("0.0.0.0", 8080), *(("0.0.0.0", n) for n in (5000, 5001, 5002, 9000))})
        with mock.patch.object(project.socket, "socket", mock.MagicMock()):
            for port in ("3000", "0.0.0.0:3000:1", "8080:3000", "5002:1", "9000"):
                with self.subTest(port), self.assertRaisesRegex(HmError, "belongs to app, a project of your old setup"):
                    project.check_free(port)
            for port in (3001, "127.0.0.2:3000:3000", 53):
                project.check_free(port)


class TheRealScripts(HmTest):
    """The scripts from the tag that the package takes them from, in another folder and with a stand-in for docker."""

    def setUp(self):
        super().setUp()
        root = Path(__file__).resolve().parent.parent
        # v0.2.6, or before its release v0.2.6=COMMIT
        tag, _, commit = next(line.partition("=")[2] for line in (root / "packaging/build-deb.sh").read_text().splitlines() if line.startswith("v02=")).partition("=")
        source = commit or f"refs/tags/{tag}"
        if subprocess.run(["git", "-C", root, "rev-parse", "-q", "--verify", source + "^{commit}"], capture_output=True).returncode:
            self.skipTest(f"no {source} here")
        self.v02 = self.home / "v02"
        self.v02.mkdir()
        subprocess.run(["tar", "-x", "-C", self.v02], input=subprocess.run(["git", "-C", root, "archive", source], capture_output=True, check=True).stdout, check=True)
        (self.v02 / "VERSION").write_text(tag[1:] + "\n")   # as build-deb.sh does
        self.log = self.home / "log"
        (self.home / "bin").mkdir()
        stand_in = self.home / "bin/docker"
        # Compose counts another hash than the one that a running container has, if there is any
        stand_in.write_text(f'#!/bin/sh\necho "$*" >> {self.log}\ncase "$*" in *"config --hash"*) echo "agent new" ;; "ps -aq --filter label=com.docker.compose.project=hm-asked") echo id ;; '
                            '*compose.config-hash*) echo "agent|true|old|image|image" ;; '
                            f'*"harness-manager.version"*) echo {tag[1:]} ;; "inspect -f {{{{.Config.WorkingDir}}}}{{{{println}}}}{{{{.Config.Env}}}} hm-bare") printf "%s\\n[A=b]\\n" {self.home}/ws/bare ;; *"State.Running}}}} {{{{.Id"*) echo true id ;; *State.Running*) echo true ;; esac\n')
        stand_in.chmod(0o755)

    def test_with_a_new_project_beside_it(self):
        config.write_private(old.env_file("app"), f"PROJECT_DIR={self.folder()}\nHM_DOCKER=0\n")
        config.save(Project("new", self.folder("ws/new"), "node:24-trixie"))
        env = {**os.environ, "PATH": f"{self.home}/bin:{os.environ['PATH']}", "HM_REGROUPED": "1"}

        def run(argv):
            """What hm does, with the real exec replaced by a child."""
            with mock.patch.object(old, "V02", self.v02 / "hm"), mock.patch.object(old, "execv", side_effect=Passed) as execv:
                with self.assertRaises(Passed):
                    old.route(argv)
            self.log.write_text("")
            done = subprocess.run(execv.call_args[0][1], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout, self.log.read_text()
        self.assertIn("PROJECT_DIR=", run(["config", "app"])[0])
        said, ran = run(["acp", "app", "claude@work"])
        self.assertEqual((said, ran.splitlines()[-1]), ("", "exec -i -e HM_PROJECT=app hm-app harness --acp claude@work"))
        self.assertIn(f"-f {self.v02}/compose.yaml up -d --no-build --remove-orphans", run(["up", "app"])[1])
        self.assertIn("-p hm-app down", run(["down", "app"])[1])
        # One without a settings file, made with --no-docker. Without that, hm up would make its container again.
        self.folder("ws/bare")
        with mock.patch.object(old, "_look", return_value={"bare": old.Found(f"{self.home}/ws/bare", "running", "1 hour", None)}):
            ran = run(["up", "bare"])[1]
        self.assertIn("compose.yaml up -d", ran)
        self.assertNotIn("compose.docker.yaml", ran)

    @unittest.skipIf(os.getuid() == 0, "hm is not for root")
    def test_its_question_reaches_you(self):
        """hm up asks before it restarts a running project. Here with the real exec, on a real terminal."""
        root, package = Path(__file__).resolve().parent.parent, self.home / "package"
        shutil.copytree(root / "hmlib", package / "hmlib", ignore=shutil.ignore_patterns("__pycache__"))
        for file in ("hm", "VERSION"):
            shutil.copy(root / file, package)
        (package / "v02").symlink_to(self.v02)
        config.write_private(old.env_file("asked"), f"PROJECT_DIR={self.folder('ws/asked')}\nHM_DOCKER=0\n")
        env = {**os.environ, "PATH": f"{self.home}/bin:{os.environ['PATH']}", "HM_REGROUPED": "1", "TERM": "dumb"}
        for answer, ends, restarts in (("n", "asked goes on as it is.", False), ("", "asked goes on as it is.", False), ("y", "Ready: hm run asked claude", True)):
            with self.subTest(answer):
                self.log.write_text("")
                pid, terminal = pty.fork()
                if pid == 0:
                    try:
                        os.execve(package / "hm", ["hm", "up", "asked"], env)
                    finally:
                        os._exit(127)
                said, answered = "", False
                with contextlib.suppress(OSError):   # it has ended
                    while more := os.read(terminal, 4096).decode():
                        said += more
                        if "Restart asked now? [y/N]: " in said and not answered:
                            answered = os.write(terminal, f"{answer}\n".encode())
                os.close(terminal)
                self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 0, said)
                self.assertIn("agents running in it end", said)
                self.assertIn(ends, said)
                self.assertEqual("compose.yaml up -d" in self.log.read_text(), restarts, said)
