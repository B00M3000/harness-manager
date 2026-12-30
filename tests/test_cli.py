import contextlib
import errno
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from hmlib import cli, config, docker, gitauth, old, project, setup, versions
from hmlib.config import Project
from hmlib.errors import HmError
from tests.fake import HmTest, Replaced

HM = Path(__file__).resolve().parent.parent / "hm"


class CliTest(HmTest):
    def setUp(self):
        super().setUp()
        self.tools = self.stub("tools")
        self.tools.update.return_value = self.tools.versions.return_value = None
        for patch in (mock.patch.object(project, "APPARMOR_PROFILE", "/"), mock.patch.object(cli.docker, "join_group"), mock.patch.object(project.socket, "socket", mock.MagicMock()),
                      mock.patch.object(os, "getuid", return_value=1000)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.home)
        self.now = versions.number(versions.own())   # what hm ls shows
        self.p = self.project("app")
        self.iso = self.project("iso", isolated=True)

    def project(self, name, isolated=False):
        p = Project(name, "" if isolated else self.folder(f"ws/{name}"), "node:24-trixie", isolated=isolated)
        config.save(p)
        project.create(p)
        self.docker.calls.clear()
        return p

    def hm(self, *argv, code=0):
        """Runs hm; returns what it printed on stderr since the last call."""
        self.err.seek(0)
        self.err.truncate()
        self.out.seek(0)
        self.out.truncate()
        try:
            got = cli.main(list(argv))
        except SystemExit as e:   # argparse, after --help or a mistake
            got = None if code is None else e.code
        if code is not None:
            self.assertEqual(got, code, self.err.getvalue())
        return self.err.getvalue()

    def becomes(self, *argv):
        """The docker command that hm turns into."""
        with self.assertRaises(Replaced) as e:
            self.hm(*argv)
        return e.exception.args[0]


class Exec(CliTest):
    def test_run_without_a_terminal(self):
        self.assertEqual(self.becomes("run", "app", "claude@work", "-p", "--", "hi", "-h"),
                         ["exec", "-i", "-u", "dev", "-w", self.p.dir, "hm-app", "/opt/hm/launch", "claude@work", "-p", "--", "hi", "-h"])
        self.assertEqual(self.becomes("run", "--new", "app", "claude@x")[-3:], ["/opt/hm/launch", "--new", "claude@x"])

    def test_run_a_command(self):
        self.assertEqual(self.becomes("run", "app", "--", "npm", "test", "--", "-h"), ["exec", "-i", "-u", "dev", "-w", self.p.dir, "hm-app", "npm", "test", "--", "-h"])
        os.chdir(self.p.dir)
        self.assertEqual(self.becomes("run", "--", "claude")[-2:], ["hm-app", "claude"])
        self.assertEqual(self.becomes("run", "claude", "--", "hi")[-4:], ["/opt/hm/launch", "claude", "--", "hi"])   # the tool's own --
        for argv in (["run", "--"], ["run", "app", "--"], ["run", "--new", "app", "--", "ls"]):
            self.hm(*argv, code=1)
        self.assertIn("hm run app -- npm", self.hm("run", "app", "npm", "test", code=1))

    def test_run_with_a_terminal(self):
        self.terminal()
        os.environ["TERM"] = "xterm-ghostty"
        args = self.becomes("run", "app", "qwen")
        self.assertIn("-t", args)
        self.assertIn("TERM=xterm-256color", args)
        self.assertEqual(args[-2:], ["/opt/hm/launch", "qwen"])

    def test_acp_never_has_a_terminal_and_keeps_stdout_clean(self):
        self.terminal()
        project.stop(self.p)
        self.tools.ensure_tools.side_effect = lambda: print("fetching")
        self.docker.containers.clear()
        args = self.becomes("acp", "app", "claude")
        self.assertEqual(args, ["exec", "-i", "-u", "dev", "-w", self.p.dir, "hm-app", "/opt/hm/launch", "--acp", "claude"])
        self.assertEqual(self.out.getvalue(), "")
        self.assertIn("fetching", self.err.getvalue())

    def test_project_can_be_left_out_inside_its_folder(self):
        sub = self.folder("ws/app/a/b")
        os.chdir(sub)
        for argv in (["run", "claude", "--version"], ["acp", "claude"], ["enter"], ["enter", "--", "pwd"], ["run", "--", "pwd"], ["run", "app", "claude"]):
            with self.subTest(argv=argv):
                args = self.becomes(*argv)
                self.assertEqual(args[args.index("-w") + 1], sub)
                self.assertIn("hm-app", args)
        os.chdir(self.home)
        self.assertIn("not in a project", self.hm("enter", code=1))

    def test_a_project_named_like_a_tool(self):
        self.project("claude")
        self.assertIn("hm-claude", self.becomes("run", "claude", "qwen"))
        os.chdir(self.p.dir)
        self.assertIn("hm-app", self.becomes("run", "claude", "--version"))

    def test_isolated_never_uses_the_folder_outside(self):
        with mock.patch.object(os, "getcwd", return_value="/isolated/iso/sub"):
            args = self.becomes("enter", "iso")
            self.assertEqual(args[args.index("-w") + 1], "/isolated/iso")
            self.assertIn("not in a project", self.hm("enter", code=1))

    def test_a_folder_stands_for_its_project(self):
        """hm 0.2 took one, as in hm up . and hm enter ~/ws/app."""
        os.chdir(self.p.dir)
        for name in (".", "~/ws/app", self.p.dir, f"{self.p.dir}/"):
            self.assertEqual(self.becomes("enter", name)[-2:], ["hm-app", "bash"], name)
        self.assertEqual(self.becomes("run", ".", "claude")[-3:], ["hm-app", "/opt/hm/launch", "claude"])
        self.assertIn("is not in a project", self.hm("enter", "~/ws", code=1))
        os.mkdir("gone")   # but never a word that is a name: this could remove the wrong project
        self.assertIn("No project called 'gone'", self.hm("rm", "gone", "--yes", code=1))
        self.assertTrue(config.exists("app"))

    def test_enter(self):
        self.assertEqual(self.becomes("enter", "app")[-2:], ["hm-app", "bash"])
        for argv in (["app", "--", "ls", "-l"], ["app", "ls", "-l"]):   # both worked in 0.2.1
            self.assertEqual(self.becomes("enter", *argv)[-3:], ["hm-app", "ls", "-l"])
        self.assertEqual(self.becomes("shell", "app")[-1], "bash")

    def test_mistakes(self):
        self.assertIn("No project called 'nope'", self.hm("run", "nope", "claude", code=1))
        self.assertIn("Unknown tool 'bash'", self.hm("run", "app", "bash", code=1))
        self.assertIn("Bad account", self.hm("run", "app", "claude@../x", code=1))
        self.assertIn("which tool", self.hm("run", code=1))
        self.assertIn("which tool", self.hm("run", "app", code=1))
        self.assertEqual(self.docker.find("exec"), [])

    def test_a_folder_that_was_deleted(self):
        with mock.patch.object(os, "getcwd", side_effect=FileNotFoundError):
            self.assertIn(self.p.dir, self.becomes("enter", "app"))
            self.assertIn("not in a project", self.hm("enter", code=1))


class Asking(CliTest):
    def test_no_terminal_and_no_yes_changes_nothing(self):
        for argv in (["stop", "app"], ["rm", "app"], ["rm", "iso"], ["down", "app"]):
            with self.subTest(argv=argv):
                before = json.dumps([self.docker.containers, self.docker.volumes])
                self.assertIn("nothing was changed", self.hm(*argv, code=1))
                self.assertEqual(json.dumps([self.docker.containers, self.docker.volumes]), before)
                self.assertTrue(config.exists(argv[1]))

    def test_yes(self):
        self.hm("stop", "app", "--yes")
        self.assertEqual(self.docker.containers["hm-app"]["State"], "exited")
        self.assertIn("is not running", self.hm("stop", "app"))   # nothing to ask about
        os.chdir(self.p.dir)
        self.hm("rm", "--yes")
        self.assertNotIn("hm-app", self.docker.containers)
        self.assertTrue(os.path.isdir(self.p.dir))

    def test_says_what_is_lost(self):
        self.docker.on("exec bash -s", out="claude@work\n")
        text = self.hm("rm", "app", code=1)
        self.assertIn(f"{self.p.dir} and the shared accounts stay", text)
        self.assertIn("claude@work", text)
        self.assertIn("every database and image in its Docker", text)
        self.assertNotIn("old copy", text)
        self.assertIn("ITS CODE", self.hm("rm", "iso", code=1))

    def test_says_that_databases_run(self):
        """They are not a tool and not a shell, and people see them as running."""
        self.docker.on("exec hm-app docker ps", out="service db\nservice \x1b[2J\nservice web-1\n")
        for command in ("stop", "rm"):
            self.assertIn("Also running, in its Docker: db, web-1\n", self.hm(command, "app", code=1))

    def test_the_new_copy_of_a_moved_project(self):
        """hm rm removes the one that has the new databases, and people think of the old one."""
        self.p.extra["from"] = "0.2"
        config.save(self.p)
        text = self.hm("rm", "app", code=1)
        self.assertIn("This is the new app, with every database and login that you made since it moved. They are deleted.", text)
        self.assertIn("finds no old copy", text)
        with mock.patch.object(old, "sides", return_value={"hm-app": {"running": False}}):
            self.assertIn("They are deleted.\nThe old copy from hm 0.2 stays and does not have them.\n", self.hm("rm", "app", code=1))
            self.hm("ls", "app")
            self.assertIn("  Old copy  still in the old setup (hm 0.2), stopped\n", self.out.getvalue())
        self.hm("ls", "app")
        self.assertNotIn("Old copy", self.out.getvalue())

    def test_answer(self):
        self.terminal("n\n")
        self.assertIn("Nothing was changed", self.hm("stop", "app", code=1))
        self.terminal("y\n")
        self.hm("stop", "app")
        self.assertEqual(self.docker.containers["hm-app"]["State"], "exited")


class Projects(CliTest):
    def lines(self):
        return self.out.getvalue().splitlines()

    def test_ls(self):
        self.docker.containers["hm-iso"]["State"] = "exited"
        self.hm("ls")
        self.assertEqual(self.lines(), ["PROJECT  STATE              DOCKER   VERSION  FOLDER", f"app      running (3 hours)  ready    {self.now}    {self.p.dir}", "",
                                        "Isolated", "PROJECT  STATE              DOCKER   VERSION  FOLDER", f"iso      stopped            stopped  {self.now}    (inside)"])
        self.hm("ls", "--isolated")
        self.assertEqual(self.lines()[1:], [f"iso      stopped  stopped  {self.now}    (inside)"])
        self.hm("ls", "-q")
        self.assertEqual(self.lines(), ["app", "iso"])
        del self.docker.containers["hm-app"]
        self.hm("ls")
        self.assertRegex(self.out.getvalue(), r"app +stopped")
        project._unfinished(self.p).touch()
        self.hm("ls")
        self.assertRegex(self.out.getvalue(), r"app +unfinished")

    def test_ls_docker(self):
        self.docker.on("exec hm-app docker version", code=1)
        self.docker.containers["hm-iso"]["Status"] = "Up About an hour (healthy)"
        for status, wanted in (("Up 40 seconds", "starting"), ("Up Less than a second", "starting"), ("Up 2 days", "not answering")):
            self.docker.containers["hm-app"]["Status"] = status
            self.hm("ls")
            self.assertRegex(self.out.getvalue(), rf"app +running \({status[3:].lower()}\) +{wanted}  ")
        self.assertRegex(self.out.getvalue(), r"iso +running \(about an hour\) +ready  ")
        self.docker.runner = mock.Mock(side_effect=lambda argv, **kw: type(self.docker).runner(self.docker, argv, **kw) if "version" not in argv
                                       else (_ for _ in ()).throw(subprocess.TimeoutExpired(argv, kw["timeout"])))   # a project whose programs hang
        with mock.patch.object(docker, "runner", self.docker.runner):
            self.hm("ls", "app")
        self.assertIn("Docker    not answering", self.out.getvalue())
        self.p.docker = False
        config.save(self.p)
        self.hm("ls")
        self.assertRegex(self.out.getvalue(), r"app +running \(2 days\) +no  ")

    def test_ls_nothing(self):
        for p in (self.p, self.iso):
            config.delete(p.name)
        self.assertIn("No projects yet. Make one with: hm init", self.hm("ls"))
        self.assertEqual(self.lines(), [])
        self.hm("ls", "--json")
        self.assertEqual(json.loads(self.out.getvalue()), [])

    def test_ls_json(self):
        self.hm("ls", "--json")
        which = {"version": self.now, "build": versions.own(), "made_by": self.now, "needs": None, "security_fix": False}
        self.assertEqual(json.loads(self.out.getvalue()), [
            {"name": "app", "setup": "new", "state": "running", "isolated": False, "docker": True, "folder": self.p.dir, "running_for": "3 hours", "docker_state": "ready", **which},
            {"name": "iso", "setup": "new", "state": "running", "isolated": True, "docker": True, "folder": None, "running_for": "3 hours", "docker_state": "ready", **which}])

    def test_one_project_in_full(self):
        self.p.ports, self.p.packages, self.p.memory = [3000, "0.0.0.0:8080:80"], ["jq"], "8g"
        config.save(self.p)
        self.docker.on("exec hm-app sh -c", out="memory 3221225472 1073741824\naccount claude@work\naccount evil@x\naccount claude@$(id)\nservice db-1\nservice \x1b[2J\n")
        self.docker.on("exec hm-app bash -s", out="claude@work\nbash\n")
        self.hm("ls", "app")
        self.assertEqual(self.lines(), ["app", "  State     running (3 hours)", f"  Code      {self.p.dir}", f"  Version   {self.now}", "  Image     node:24-trixie plus jq", "  Docker    ready, running: db-1",
                                        "  Memory    8g at most, 2.0 GB in use", "  Ports     127.0.0.1:3000 -> 3000, 0.0.0.0:8080 -> 80", "  Accounts  claude@work",
                                        "  Running   claude@work, bash"])
        self.hm("ls", "app", "--json")
        facts = json.loads(self.out.getvalue())
        self.assertEqual((facts["accounts"], facts["sessions"], facts["services"], facts["memory_used"]), (["claude@work"], ["claude@work", "bash"], ["db-1"], 2 << 30))
        self.assertEqual(facts["ports"][1], {"address": "0.0.0.0", "port": 8080, "port_inside": 80})
        self.docker.containers["hm-app"]["State"] = "exited"
        self.docker.calls.clear()
        self.assertIn("starts by itself when you use it", self.hm("ls", "app"))
        with mock.patch.object(project, "other_folder", return_value="/x"):
            self.assertNotIn("still works in", self.hm("ls", "app"))   # not when it is stopped
            self.docker.containers["hm-app"]["State"] = "running"
            self.assertIn(f"app still works in /x, because the folder was moved or replaced while it ran. To use {self.p.dir}: hm stop app, then hm enter app", self.hm("ls", "app"))
        self.docker.containers["hm-app"]["State"] = "exited"
        self.docker.calls.clear()
        self.hm("ls", "app")
        self.assertNotIn("Accounts", self.out.getvalue())
        self.assertEqual(self.docker.find("exec") + self.docker.find("start"), [])   # looking starts nothing
        self.assertIn("No project called 'nope'", self.hm("ls", "nope", code=1))

    def test_set_ports(self):
        self.hm("set", "app", "port+=8080:3000", "port+=80")
        self.assertEqual(config.load("app").ports, ["8080:3000", 80])
        os.chdir(self.p.dir)
        self.hm("set", "port-=3000", "port-=80")
        self.assertEqual(config.load("app").ports, [])
        self.assertIn("also from other machines", self.hm("set", "port+=0.0.0.0:3000:3000"))
        self.hm("set", "port-=3000", "port+=3001:3000")   # another port here for the same one in the project
        self.assertEqual(config.load("app").ports, ["3001:3000"])
        self.hm("set")
        self.assertIn("hm set app port+=3002", self.lines()[-1])   # one that is still free

    def test_set_shows_what_can_be_set(self):
        self.hm("set", "app")
        self.assertEqual(self.lines(), ["SETTING  NOW   TO CHANGE IT", "memory   none  hm set app memory=8g", "port     none  hm set app port+=3000"])

    def test_set_memory(self):
        self.hm("set", "app", "memory=2g")
        self.assertEqual(config.load("app").memory, "2g")
        os.chdir(self.p.dir)
        self.hm("set", "memory=none")
        self.assertEqual(config.load("app").memory, "none")

    def test_set_checks_everything_first(self):
        self.p.ports = [3000]
        config.save(self.p)
        for words, why in ((["port+=x"], "Bad port"), (["memory=lots"], "Bad memory"), (["image=python"], "'image' of a project cannot change later"),
                           (["name=x"], "cannot change later"), (["docker=no"], "cannot change later"), (["packages+=jq"], "sudo apt-get install"),
                           (["colour=red"], "no setting 'colour'"), (["port=3000"], "not how to change 'port'"), (["memory+=1g"], "not how to change 'memory'"),
                           (["port+=8080:3000"], "already open"), (["port-=81"], "is not open"), (["port-=1:3000"], "is not open"),
                           (["memory"], "not how"), (["memory=1g", "memory=2g"], "twice"), (["port+=81", "port+=81"], "twice")):
            with self.subTest(words):
                self.assertIn(why, self.hm("set", "app", "memory=3g" if words[0][:6] != "memory" else "port+=90", *words, code=1))
        p = config.load("app")
        self.assertEqual((p.ports, p.memory, self.docker.find("update"), self.docker.find("run")), ([3000], "none", [], []))
        self.assertIn("No project", self.hm("set", "nope", "memory=1g", code=1))
        self.assertIn("Did you mean app?", self.hm("set", "ap", "memory=1g", code=1))

    def test_less_memory_than_it_uses_asks_first(self):
        self.docker.on("stats hm-app", out="4GiB / 16GiB\n")
        self.docker.on("exec bash -s", out="claude@work\n")
        text = self.hm("set", "app", "memory=512m", "port+=81", code=1)
        for part in ("uses 4.0 GB of memory now", "claude@work", "nothing was changed"):
            self.assertIn(part, text)
        self.assertEqual((self.docker.find("update"), config.load("app").memory, config.load("app").ports), ([], "none", []))
        self.hm("set", "app", "memory=8g")
        self.hm("set", "app", "memory=512m", "--yes")
        self.hm("set", "app", "memory=none")
        self.assertEqual(len(self.docker.find("update")), 3)
        self.docker.on("stats hm-app", code=1)
        self.assertIn("cannot see", self.hm("set", "app", "memory=8g", code=1))


class Others(CliTest):
    def test_nothing_from_a_project_controls_the_terminal(self):
        evil = "\x1b]52;c;aGk=\x07\x1b[3A\x1b[J"
        self.docker.on("exec hm-iso bash -s", out=f"claude@{evil}\n")
        text = self.hm("rm", "iso", code=1)
        self.assertIn("ITS CODE", text)
        self.docker.on("network inspect", err=f"odd {evil} answer", code=1)
        self.docker.containers.clear()
        text += self.hm("enter", "app", code=1)
        self.assertIn("odd", text)
        self.assertNotRegex(text, "[\x1b\x07]")

    def test_a_full_disk_or_a_file_of_root_is_no_python_error(self):
        for number, words in ((errno.ENOSPC, "There is no space left for /x/y. Free some space there first."), (errno.EACCES, "You have no access to /x/y."), (errno.ENOTDIR, "/x/y: ")):
            with mock.patch.object(cli, "call", side_effect=OSError(number, "why", "/x/y")):
                text = self.hm("ls", code=1)
            self.assertIn(words, text)
            self.assertIn("hm cannot go on. ", text)
        # Only what is hm's own is made yours. "sudo chown -R" of /usr/bin or /run would break the machine.
        for file, advice in ((str(config.settings_file("app")), True), (str(config.paths().data_dir / "accounts/claude/a"), True), ("/usr/bin/docker", False), ("/run/hm-docker.sock", False)):
            with mock.patch.object(cli, "call", side_effect=OSError(errno.EACCES, "why", file)):
                text = self.hm("ls", code=1)
            self.assertIn(f"You have no access to {file}.", text)
            self.assertEqual("sudo chown -R" in text, advice, text)
        with mock.patch.object(cli, "call", side_effect=OSError(errno.EINVAL, "a mistake in hm")), self.assertRaises(OSError):
            self.hm("ls")

    def test_users_see_projects_and_never_containers(self):
        """What hm prints in normal use names projects. Docker's names and messages are not for users."""
        seen = ""
        os.environ["HM_GIT_TOKEN"] = "tok"
        for argv, code in ((["ls"], 0), (["ls", "app"], 0), (["ls", "iso"], 0), (["ls", "--json"], 0), (["ls", "app", "--json"], 0), (["set", "app"], 0),
                           (["set", "app", "port+=3000", "memory=8g"], 0), (["set", "app", "port-=3000"], 0), (["ls", "nope"], 1), (["run", "nope", "claude"], 1),
                           (["git", "app", "github"], 0), (["account", "ls"], 0), (["setup", "--check"], None), (["stop", "app"], 1), (["stop", "app", "--yes"], 0),
                           (["ls", "app"], 0), (["stop", "app"], 0), (["up", "app"], 0), (["config", "app"], 0), (["accounts", "iso"], 0), (["init", self.p.dir, "--yes"], 1),
                           (["init", str(self.home / "ws/new"), "--yes"], 0), (["rm", "app", "--yes"], 0), (["rm", "iso", "--yes"], 0), (["--help"], 0)):
            with self.subTest(argv), mock.patch.object(os, "getuid", return_value=os.stat(HM).st_uid + 1), \
                    mock.patch.object(setup, "_sh", return_value=("", 1)):   # the rules are not there
                self.docker.on("exec hm-iso python3", out="[]")
                got = self.run_any(*argv)
                self.assertIn(got, (0, 1) if code is None else (code,), self.err.getvalue())
                seen += self.out.getvalue() + self.err.getvalue()
        with self.assertRaises(Replaced):
            self.hm("enter", "new")
        self.docker.containers.clear()
        with self.assertRaises(Replaced):   # makes it again
            self.hm("enter", "new")
        seen += self.err.getvalue()
        self.assertIn("makes it again", seen)
        self.assertNotRegex(seen, r"hm-(app|iso|new)|(?i:\bcontainer)|daemon|docker run")

    def run_any(self, *argv):
        for f in (self.out, self.err):
            f.seek(0)
            f.truncate()
        return cli.main(list(argv))

    def test_up_makes_no_project_in_another_one(self):
        self.assertIn("inside the project app", self.hm("up", self.folder("ws/app/sub"), code=1))
        self.assertIn("around the project app", self.hm("up", str(self.home / "ws"), code=1))
        self.assertFalse(config.exists("sub"))

    def test_other_modules_get_their_arguments(self):
        for command, module, function in (("setup", "setup", "setup"), ("init", "initcmd", "init"), ("window", "window", "window"),
                                          ("account", "accounts", "account"), ("update", "update", "update")):
            fake = self.stub(module)
            getattr(fake, function).return_value = 3
            self.hm(command, "a", "--yes", "--help", code=3)
            getattr(fake, function).assert_called_once_with(["a", "--yes", "--help"])

    def test_update_tools(self):
        self.tools.update.return_value = self.tools.versions.return_value = None
        self.hm("update", "tools", "gh", "qwen")
        self.tools.update.assert_called_with(["gh", "qwen"])
        self.hm("update", "tools")
        self.tools.update.assert_called_with([])
        self.tools.versions.assert_not_called()
        self.hm("--version", "--verbose")
        self.tools.versions.assert_called_once_with()
        self.assertIn("Docker 29.4.2", self.out.getvalue())

    def test_git(self):
        for name in ("get_config", "git_config"):
            patch = mock.patch.object(gitauth, name, return_value="")
            patch.start()
            self.addCleanup(patch.stop)
        auth = mock.patch.object(gitauth, "auth").start()
        self.addCleanup(mock.patch.stopall)
        os.environ["HM_GIT_TOKEN"] = "tok"
        config.write_private(config.paths().data_dir / "git/home.json", '{"kind": "gitea", "url": "https://g.example", "user": "u", "token": "t"}')
        for argv, expected in ((["github"], ("github", "https://github.com", None)), (["gitea", "https://g.example"], ("gitea", "https://g.example", None)),
                               (["forgejo", "https://f.example", "--save", "home"], ("forgejo", "https://f.example", "home")),
                               (["--use", "home"], (None, None, "home"))):
            self.hm("git", "app", *argv)
            auth.assert_called_with(self.p, *expected, token=None if argv[0] == "--use" else "tok")
        auth.reset_mock()
        self.hm("git", "app", "github", "--use", "home", code=1)
        self.hm("git", "app", "--save", "home", code=1)
        auth.assert_not_called()

    def test_no_test_reaches_sudo(self):
        with self.assertRaisesRegex(AssertionError, "on the machine itself"):
            setup._sh("hm-no-such-command")

    def test_help_of_down_and_build_is_also_about_old_projects(self):
        for command, words in (("down", ("does not ask, and removes its containers", "installed by hand are lost")), ("build", ("it builds their images",))):
            self.hm(command, "app", "--help", code=None)
            for text in words:
                self.assertIn(text, " ".join(self.out.getvalue().split()))
        self.hm("stop", "--help", code=None)
        self.assertNotIn("0.2", self.out.getvalue())

    def test_a_broken_module_does_not_break_the_others(self):
        with mock.patch.dict(sys.modules, {f"hmlib.{m}": None for m in ("setup", "initcmd", "window", "gitauth", "accounts", "move", "update")}):
            self.hm("ls")
            self.becomes("run", "app", "claude")

    def check(self, info=True, code=0, exists=True):
        """hm setup --check on a machine where the service, its firewall and everything else is good, unless changed here."""
        files = lambda f: exists and "unfinished" not in str(f)
        with mock.patch.object(os, "access", return_value=True), mock.patch.object(os.path, "exists", files), mock.patch.object(setup.os.path, "islink", return_value=True), \
                mock.patch.object(setup, "_sh", return_value=("hm's rules are there\n", 0)), mock.patch.object(setup, "_your_rules", return_value=[]), \
                mock.patch.object(setup, "_saved_net", return_value="10.213"), mock.patch.object(setup, "_others", return_value=[]), \
                mock.patch.object(setup, "_host_problem", return_value=""), mock.patch.object(setup, "_installed_docker", return_value=""):
            self.hm("setup", "--check", code=code)
        return self.out.getvalue()

    def test_check(self):
        self.docker.volumes["hm-tools"] = {}
        self.assertNotIn("PROBLEM", self.check())
        self.docker.info["SecurityOptions"].remove("name=userns")
        self.assertRegex(self.check(code=1), "PROBLEM .*userns-remap.*run: hm setup")

    def test_check_after_a_move(self):
        """Nothing is wrong when projects were not started yet."""
        self.docker.containers.clear()
        text = self.check()
        for words in ("note     shared tools", "note     project app: its next start takes"):
            self.assertIn(words, text)

    def test_root_is_refused(self):
        with mock.patch.object(os, "getuid", return_value=0):
            for argv in (["ls"], ["setup"], ["--version", "--verbose"]):
                self.assertIn("not with sudo", self.hm(*argv, code=1))
            self.hm("--version")

    def test_version(self):
        self.hm("--version")
        self.assertRegex(self.out.getvalue(), r"^hm \d+\.\d+\.\d+\n$")
        self.hm("version")   # as in 0.2
        self.assertRegex(self.out.getvalue(), r"^\d+\.\d+\.\d+\n$")

    def test_help(self):
        for argv in (["help"], ["--help"], ["-h"]):
            self.hm(*argv)
            self.assertEqual(re.findall(r"(?m)^  ([a-z]+)  ", self.out.getvalue()), "init window run enter ls set stop rm git account setup update".split())
        self.hm("ls", "--help", code=None)
        for name in cli.FUNCTIONS:
            for argv in ([name, "--help"], ["help", name]):
                with self.subTest(argv=argv):
                    self.hm(*argv, code=None)
                    self.assertRegex(self.out.getvalue(), r"(?m)^Usage\n  hm [a-z]+")
        self.assertEqual(self.docker.calls, [])
        with mock.patch.object(cli, "ROOT", self.home):
            (self.home / "docs").mkdir()
            (self.home / "docs/migrating.md").write_text("# Moving\n")
            self.hm("help", "migrate")
        self.assertEqual(self.out.getvalue(), "# Moving\n")

    def test_no_such_command(self):
        for name in ("start", "restart", "port", "memory", "tools", "doctor", "versions", "nope"):   # the first seven were never released
            self.assertIn(f"no command '{name}'", self.hm(name, code=2))
        self.assertIn("Did you mean: hm window", self.hm("windw", code=2))
        self.assertIn("--bad. See: hm ls --help", self.hm("ls", "--bad", code=None))

    def test_the_script(self):
        done = subprocess.run([sys.executable, "-I", HM, "--version"], capture_output=True, text=True, cwd="/")
        self.assertRegex(done.stdout, r"^hm \d+\.\d+\.\d+\n$", done.stderr)
        done = subprocess.run([sys.executable, "-I", HM], capture_output=True, text=True, cwd="/")
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("Usage\n  hm COMMAND", done.stderr)


class OldCommands(CliTest):
    """up, down and the others from 0.2 also work for new projects. For old projects see test_old.py."""

    def test_up(self):
        project.stop(self.p)
        for name in ("app", self.p.dir):
            self.docker.containers["hm-app"]["State"] = "exited"
            self.hm("up", name)
            self.assertEqual(self.docker.containers["hm-app"]["State"], "running")
        folder = self.folder("ws/New App")
        self.hm("up", folder, "--no-docker")
        p = config.load("new-app")
        self.assertEqual((p.dir, p.docker, p.image), (folder, False, config.PRESETS["node"]))
        self.assertEqual(self.docker.containers["hm-new-app"]["State"], "running")
        self.assertIn("already a project", self.hm("up", self.folder("other/app"), code=1))
        self.assertIn("No project or folder", self.hm("up", "nope", code=1))
        self.assertIn("home", self.hm("up", str(self.home), code=1))

    def test_up_before_hm_setup(self):
        """Nothing is left of the project: hm ls, stop and rm would ask a Docker for it that is not there."""
        folder = self.folder("ws/fresh")
        for answer in ({"code": 1}, {"out": '{"SecurityOptions": ["name=seccomp"]}'}):
            with self.subTest(answer):
                self.docker.on("info", **answer)
                self.assertIn("Run: hm setup", self.hm("up", folder, code=1).replace("run: hm setup", "Run: hm setup"))
                self.assertFalse(config.settings_file("fresh").exists())

    def test_down_build_accounts_config(self):
        self.hm("down", "app", "--yes")
        self.assertEqual(self.docker.containers["hm-app"]["State"], "exited")
        self.hm("build", "app")
        self.tools.update.assert_called_once_with([])
        for account in ("claude/one", "claude/two"):
            config.private_dir(config.paths().data_dir / "accounts" / account)
        self.hm("accounts", "app")
        self.assertEqual(self.out.getvalue(), "claude@one\nclaude@two\n")   # exactly as in 0.2
        self.docker.on("exec hm-iso python3", out='[["claude", "own", true, []]]')
        self.hm("accounts", "iso")
        self.assertEqual(self.out.getvalue(), "claude@own\n")
        self.hm("config", "app")
        self.assertEqual(json.loads(self.out.getvalue())["dir"], self.p.dir)

    def test_they_name_the_new_command_only_on_a_terminal(self):
        os.environ["HM_GIT_TOKEN"] = "tok"
        commands = ((["up", "app"], "hm window"), (["down", "app", "--yes"], "hm stop"), (["build"], "hm update tools"), (["auth", "app", "github"], "hm git"),
                    (["accounts", "app"], "hm account ls"), (["config", "app"], "hm ls PROJECT"), (["version"], "hm --version"), (["shell", "app"], "hm enter"),
                    (["enter", "app", "--", "ls"], "hm run app -- COMMAND"))
        for on_terminal in (False, True):
            self.err.isatty = lambda: on_terminal
            os.environ["NO_COLOR"] = "1"
            for argv, new in commands:
                with self.subTest(argv, on_terminal=on_terminal), mock.patch.object(gitauth, "auth"):
                    out = ""
                    with contextlib.suppress(Replaced):
                        out = self.hm(*argv)
                    said = " ".join((out or self.err.getvalue()).split())
                    self.assertEqual("is now: " + new in said, on_terminal, said)
                    self.assertNotIn("is now", self.out.getvalue())
            with contextlib.suppress(Replaced):
                self.hm("acp", "app", "claude")
            self.assertEqual(self.err.getvalue(), "")


class DockerCommand(HmTest):
    def test_errors_do_not_repeat_arguments_or_input(self):
        self.docker.on("exec", err="it broke\n", code=1)
        with self.assertRaises(HmError) as e:
            docker.run(["exec", "-i", "hm-p", "login", "someone"], input="secret-token\n", quiet=True)
        self.assertEqual(str(e.exception), "Something went wrong in Docker: it broke")
        self.assertEqual(self.docker.inputs, [b"secret-token\n"])
        self.assertEqual(docker.run(["exec", "x"], check=False), "")
        self.assertEqual(docker.try_run(["exec", "x"]), (1, "it broke\n"))

    def test_not_installed(self):
        with mock.patch.object(docker, "runner", side_effect=FileNotFoundError), self.assertRaisesRegex(HmError, "hm setup"):
            docker.run(["ps"])
        with mock.patch.object(docker, "execvp", side_effect=FileNotFoundError), self.assertRaisesRegex(HmError, "hm setup"):
            docker.replace(["ps"])

    def join(self, groups, members, sg=b"me docker\n"):
        """The program that hm restarts itself with, or None."""
        with mock.patch.dict(os.environ), mock.patch.object(docker.os, "getuid", return_value=1000), \
                mock.patch.object(docker.os, "getegid", return_value=1000), mock.patch.object(docker.os, "getgroups", return_value=groups), \
                mock.patch.object(docker.pwd, "getpwuid", return_value=SimpleNamespace(pw_name="me")), \
                mock.patch.object(docker.grp, "getgrgid", return_value=SimpleNamespace(gr_name="me")), \
                mock.patch.object(docker.grp, "getgrnam", return_value=SimpleNamespace(gr_gid=999, gr_mem=members)), \
                mock.patch.object(docker.subprocess, "run", return_value=SimpleNamespace(stdout=sg)), \
                mock.patch.object(docker.os, "execvp") as execvp:
            os.environ.pop("HM_REGROUPED")
            execvp.side_effect = Replaced
            try:
                docker.join_group(["/usr/bin/hm", "run", "a b", "$(id)"])
            except Replaced:
                pass
            return execvp.call_args and execvp.call_args.args[1]

    def test_join_group(self):
        self.assertIsNone(self.join([1000, 999], ["me"]))    # has it already
        self.assertIsNone(self.join([1000], ["other"]))      # never gets it
        args = self.join([1000], ["me"])
        self.assertEqual(args[:3], ["sg", "docker", "-c"])
        inner = subprocess.run(["sh", "-c", args[3].replace("exec sg me -c", "printf %s")], capture_output=True, text=True).stdout
        self.assertEqual(inner, "exec /usr/bin/hm run 'a b' '$(id)'")   # nothing is expanded on the way
        args = self.join([1000], ["me"], sg=b"me\n")         # Debian 13's sg loses the group
        self.assertEqual((args[0], args[-4:]), ("sudo", ["/usr/bin/hm", "run", "a b", "$(id)"]))
        self.assertNotIn("=1", " ".join(args))
