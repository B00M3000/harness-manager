import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from hmlib import cli, config, docker, gitauth, migrations, project
from hmlib.config import Project
from hmlib.errors import HmError
from tests.fake import HmTest, Replaced

HM = Path(__file__).resolve().parent.parent / "hm"


class CliTest(HmTest):
    def setUp(self):
        super().setUp()
        self.tools = self.stub("tools")
        for patch in (mock.patch.object(project, "APPARMOR_PROFILE", "/"), mock.patch.object(cli.docker, "join_group"),
                      mock.patch.object(os, "getuid", return_value=1000)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.home)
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
        self.assertEqual(cli.main(list(argv)), code, self.err.getvalue())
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
        for argv in (["run", "claude", "--version"], ["acp", "claude"], ["enter"], ["enter", "--", "pwd"], ["run", "app", "claude"]):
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
        for argv in (["stop", "app"], ["restart", "app"], ["rm", "app"], ["rm", "iso"], ["down", "app"]):
            with self.subTest(argv=argv):
                before = json.dumps([self.docker.containers, self.docker.volumes])
                self.assertIn("nothing was changed", self.hm(*argv, code=1))
                self.assertEqual(json.dumps([self.docker.containers, self.docker.volumes]), before)
                self.assertTrue(config.exists(argv[1]))

    def test_yes(self):
        self.hm("stop", "app", "--yes")
        self.assertEqual(self.docker.containers["hm-app"]["State"], "exited")
        self.hm("restart", "app", "-y")
        self.assertEqual(self.docker.containers["hm-app"]["State"], "running")
        self.hm("rm", "app", "--yes")
        self.assertNotIn("hm-app", self.docker.containers)
        self.assertTrue(os.path.isdir(self.p.dir))

    def test_says_what_is_lost(self):
        self.docker.on("exec bash -s", out="claude@work\n")
        text = self.hm("rm", "app", code=1)
        self.assertIn(f"{self.p.dir} and the shared accounts stay", text)
        self.assertIn("claude@work", text)
        self.assertIn("ITS CODE", self.hm("rm", "iso", code=1))

    def test_answer(self):
        self.terminal("n\n")
        self.assertIn("Nothing was changed", self.hm("stop", "app", code=1))
        self.terminal("y\n")
        self.hm("stop", "app")
        self.assertEqual(self.docker.containers["hm-app"]["State"], "exited")


class Others(CliTest):
    def test_ls(self):
        self.p.ports = [3000]
        config.save(self.p)
        self.docker.containers["hm-iso"]["State"] = "exited"
        self.hm("ls")
        normal, isolated = self.out.getvalue().split("\nIsolated\n")
        self.assertRegex(normal, r"app +running +3000 +" + self.p.dir)
        self.assertNotIn("iso ", normal)
        self.assertRegex(isolated, r"iso +exited +- +in a Docker volume")
        self.hm("ls", "--isolated")
        self.assertNotIn("app", self.out.getvalue())
        self.assertIn("iso", self.out.getvalue())
        del self.docker.containers["hm-app"]
        self.hm("ls")
        self.assertRegex(self.out.getvalue(), r"app +no container")

    def test_port(self):
        self.hm("port", "app", "add", "8080:3000")
        self.hm("port", "app")
        self.assertEqual(self.out.getvalue(), "127.0.0.1:8080 -> 3000\n")
        os.chdir(self.p.dir)
        self.hm("port", "rm", "3000")
        self.assertIn("No ports", self.hm("port"))
        for bad in (["port", "app", "x"], ["port", "app", "open", "1"], ["port", "app", "add", "1", "2"], ["port", "app", "add", "x"]):
            self.hm(*bad, code=1)

    def test_memory(self):
        self.hm("memory", "app", "2g")
        self.hm("memory", "app")
        self.assertEqual(self.out.getvalue(), "2g\n")
        os.chdir(self.p.dir)
        self.hm("memory", "none")
        self.hm("memory")
        self.assertEqual(self.out.getvalue(), "none\n")
        self.assertIn("No project", self.hm("memory", "nope", code=1))
        self.assertIn("Bad memory", self.hm("memory", "app", "lots", code=1))

    def test_less_memory_than_it_uses_asks_first(self):
        self.docker.on("stats hm-app", out="4GiB / 16GiB\n")
        self.docker.on("exec bash -s", out="claude@work\n")
        text = self.hm("memory", "app", "512m", code=1)
        for part in ("uses 4.0 GB of memory now", "claude@work", "nothing was changed"):
            self.assertIn(part, text)
        self.assertEqual((self.docker.find("update"), config.load("app").memory), ([], "none"))
        self.hm("memory", "app", "8g")
        self.hm("memory", "app", "512m", "--yes")
        self.hm("memory", "app", "none")
        self.assertEqual(len(self.docker.find("update")), 3)
        self.docker.on("stats hm-app", code=1)
        self.assertIn("cannot see", self.hm("memory", "app", "8g", code=1))

    def test_nothing_from_a_project_controls_the_terminal(self):
        evil = "\x1b]52;c;aGk=\x07\x1b[3A\x1b[J"
        self.docker.on("exec hm-iso bash -s", out=f"claude@{evil}\n")
        text = self.hm("rm", "iso", code=1)
        self.assertIn("ITS CODE", text)
        self.docker.on("network inspect", err=f"odd {evil} answer", code=1)
        self.docker.containers.clear()
        text += self.hm("start", "app", code=1)
        self.assertIn("odd", text)
        self.assertNotRegex(text, "[\x1b\x07]")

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
        self.tools.update.return_value = self.tools.versions.return_value = None
        self.hm("tools", "update", "gh", "qwen")
        self.tools.update.assert_called_with(["gh", "qwen"])
        self.hm("tools", "update")
        self.tools.update.assert_called_with([])
        self.tools.versions.assert_not_called()
        for argv in (["tools"], ["versions"]):
            self.hm(*argv)
            self.tools.versions.assert_called_once_with()
            self.tools.versions.reset_mock()

    def test_auth(self):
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
            self.hm("auth", "app", *argv)
            auth.assert_called_with(self.p, *expected, token=None if argv[0] == "--use" else "tok")
        auth.reset_mock()
        self.hm("auth", "app", "github", "--use", "home", code=1)
        self.hm("auth", "app", "--save", "home", code=1)
        auth.assert_not_called()

    def test_a_broken_module_does_not_break_the_others(self):
        with mock.patch.dict(sys.modules, {f"hmlib.{m}": None for m in ("setup", "initcmd", "window", "gitauth", "accounts", "move", "update")}):
            self.hm("ls")
            self.becomes("run", "app", "claude")

    def test_doctor(self):
        self.docker.volumes["hm-tools"] = {}
        with mock.patch.object(os, "access", return_value=True), mock.patch.object(os.path, "exists", return_value=True):
            self.hm("doctor")
            self.assertNotIn("PROBLEM", self.out.getvalue())
            self.docker.info["SecurityOptions"].remove("name=userns")
            self.hm("doctor", code=1)
        self.assertRegex(self.out.getvalue(), "PROBLEM .*userns-remap.*hm setup")

    def test_doctor_after_a_move(self):
        """Nothing is wrong when projects have no container yet, but settings that hm does not use are."""
        self.docker.containers.clear()
        with mock.patch.object(os, "access", return_value=True), mock.patch.object(os.path, "exists", return_value=True):
            self.hm("doctor")
            for text in ("note     shared tools", "note     project app has no container yet: hm start app"):
                self.assertIn(text, self.out.getvalue())
            with mock.patch.object(migrations, "strays", return_value=["x"]), mock.patch.object(migrations, "stray_names", return_value="late"):
                self.hm("doctor", code=1)
        self.assertRegex(self.out.getvalue(), "PROBLEM .*not used: late.*hm update")

    def test_root_is_refused(self):
        with mock.patch.object(os, "getuid", return_value=0):
            self.assertIn("not with sudo", self.hm("ls", code=1))
            self.hm("version")

    def test_version(self):
        self.hm("version")
        self.assertRegex(self.out.getvalue(), r"^\d+\.\d+\.\d+\n$")

    def test_help(self):
        for argv in (["help"], ["help", "port"], ["run", "--help"], ["enter", "-h"], ["tools", "--help"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as e:
                self.hm(*argv)
            self.assertEqual(e.exception.code, 0)
            self.assertIn("usage: hm", self.out.getvalue())
        with mock.patch.object(cli, "ROOT", self.home):
            (self.home / "docs").mkdir()
            (self.home / "docs/migrating.md").write_text("# Moving\n")
            self.hm("help", "migrate")
        self.assertEqual(self.out.getvalue(), "# Moving\n")

    def test_the_script(self):
        done = subprocess.run([sys.executable, "-I", HM, "version"], capture_output=True, text=True, cwd="/")
        self.assertRegex(done.stdout, r"^\d+\.\d+\.\d+\n$", done.stderr)
        done = subprocess.run([sys.executable, "-I", HM], capture_output=True, text=True, cwd="/")
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("usage: hm", done.stderr)


class FromOldVersion(CliTest):
    def test_projects_that_were_not_moved(self):
        for p in (self.p, self.iso):
            config.delete(p.name)
        old = config.private_dir(config.paths().config_dir) / "x.env"
        old.write_text("PROJECT_DIR=/x\n")
        for argv in (["ls"], ["init", "--yes"], ["run", "x", "claude"], ["acp", "x", "claude"], ["up", "x"], ["stop", "x", "--yes"]):
            self.assertIn("hm update", self.hm(*argv, code=1))
            self.assertEqual(self.out.getvalue(), "")
        for command in ("setup", "update"):
            getattr(self.stub(command), command).return_value = 0
            self.hm(command)
        self.hm("version")
        self.assertTrue(old.exists())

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

    def test_down_build_accounts_config(self):
        self.hm("down", "app", "--yes")
        self.assertEqual(self.docker.containers["hm-app"]["State"], "exited")
        self.tools.update.return_value = None
        self.hm("build", "app")
        self.tools.update.assert_called_once_with([])
        accounts = self.stub("accounts")
        accounts.account.return_value = 0
        self.hm("accounts", "app")
        accounts.account.assert_called_with(["ls"])
        self.hm("accounts", "iso")
        accounts.account.assert_called_with(["ls", "-p", "iso"])
        self.hm("config", "app")
        self.assertEqual(json.loads(self.out.getvalue())["dir"], self.p.dir)


class DockerCommand(HmTest):
    def test_errors_do_not_repeat_arguments_or_input(self):
        self.docker.on("exec", err="it broke\n", code=1)
        with self.assertRaises(HmError) as e:
            docker.run(["exec", "-i", "hm-p", "login", "someone"], input="secret-token\n", quiet=True)
        self.assertEqual(str(e.exception), "docker exec failed: it broke")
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
