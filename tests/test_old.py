"""Projects of hm 0.2 beside new ones: which side a command goes to, and that hm never changes the old side."""
import contextlib
import io
import os
import shutil
import subprocess
from pathlib import Path
from unittest import mock

from hmlib import cli, config, docker, initcmd, old, project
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
        self.stub("tools")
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
        """What the machine's Docker says about its containers."""
        self.old_docker.rules.clear()
        rows = [(r[0], r[1], r[2] if len(r) > 2 else r[0]) for r in rows]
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
        self.assertIn("No projects yet", text)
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

    def test_commands_that_0_2_does_not_have(self):
        for command, words in ((["stop", "app"], "hm down app"), (["stop", "-y", "app"], "hm down app"), (["start", "app"], "hm up app"),
                               (["restart", "app", "--yes"], "hm down app, then hm up app"), (["rm", "app"], "deletes nothing"),
                               (["port", "app", "add", "3000"], "app.env, then run: hm up app"), (["memory", "app", "8g"], "app.env"),
                               (["memory", "db", "8g"], "no settings file"), (["window", "app", "claude"], "hm run app claude")):
            with self.subTest(command):
                text = self.hm(*command)[0]
                self.assertRegex(text, rf"{command[-1] if command[1] == '-y' else command[1]} is a project of your old setup \(hm 0.2\)")
                self.assertIn(words, text)
        os.chdir(self.app)
        for command in (["stop"], ["window"], ["window", "claude"], ["port", "rm", "3000"], ["memory"]):
            self.assertIn("app is a project of your old setup", self.hm(*command)[0])
        self.assertIn("new", self.hm("port", "new")[0])
        self.assertNotIn("old setup", self.hm("stop", "typo")[0])
        self.assertEqual(self.docker.find("stop"), [])

    def test_from_a_folder_without_the_scripts(self):
        self.v02.unlink()
        self.assertIn("only in the package", self.hm("run", "app", "claude")[0])

    def test_no_docker_at_all(self):
        with mock.patch.object(docker, "runner", side_effect=FileNotFoundError):
            self.assertFalse(old.is_old("nothing"))
            self.assertEqual(old.rows(), [("app", "unknown", "-", self.app)])


class Lists(OldTest):
    def test_ls(self):
        self.env("app", self.app, "HM_PORTS=127.0.0.1:3000:3000 8080:80\n")
        text, _ = self.hm("ls")
        self.assertLess(text.index("new  "), text.index("Old setup (0.2)"))
        self.assertRegex(text, rf"app +running +127.0.0.1:3000:3000 8080:80 +{self.app}\n")
        self.assertRegex(text, rf"db +exited +- +{self.db}\n")
        self.assertNotIn("hm-", text)
        self.assertNotIn("Old setup", self.hm("ls", "--isolated")[0])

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

    def test_a_link_to_the_same_folder(self):
        (self.home / "link").symlink_to(self.app)
        with self.assertRaisesRegex(HmError, "is app, a project of your old setup"):
            initcmd.check_dir(str(self.home / "link"))

    def test_names(self):
        for name in ("app", "db"):
            with self.assertRaisesRegex(HmError, "old setup"):
                initcmd.check_new_name(name, False)
        self.assertIn("old setup", self.hm("up", self.folder("elsewhere/app"))[0])

    def test_docker_host_with_hms_own_docker(self):
        for value, kept in (("unix:///run/hm-docker.sock", False), ("unix:///var/run/hm-docker.sock", os.path.realpath("/var/run") != "/run"),
                            ("tcp://127.0.0.1:1", True), ("", True)):
            with self.subTest(value), mock.patch.dict(os.environ, {"DOCKER_HOST": value}):
                docker.not_as_old()
                self.assertEqual("DOCKER_HOST" in os.environ, kept)

    def test_ports(self):
        self.env("app", self.app, "HM_PORTS=127.0.0.1:3000:3000 8080:80 5000-5002:5000-5002 53:53/udp 0.0.0.0:9000:9000/tcp junk\n")
        self.assertEqual({(a, p) for _, a, p in old.ports()}, {("127.0.0.1", 3000), ("0.0.0.0", 8080), *(("0.0.0.0", n) for n in (5000, 5001, 5002, 9000))})
        with mock.patch.object(initcmd.socket, "socket", mock.MagicMock()):
            for port in ("3000", "0.0.0.0:3000:1", "8080:3000", "5002:1", "9000"):
                with self.subTest(port), self.assertRaisesRegex(HmError, "belongs to app, a project of your old setup"):
                    initcmd.check_free(port)
            for port in (3001, "127.0.0.2:3000:3000", 53):
                initcmd.check_free(port)


class TheRealScripts(HmTest):
    """The scripts from the tag that the package takes them from, in another folder and with a stand-in for docker."""

    def setUp(self):
        super().setUp()
        root = Path(__file__).resolve().parent.parent
        tag = next(line.partition("=")[2] for line in (root / "packaging/build-deb.sh").read_text().splitlines() if line.startswith("v02="))
        if subprocess.run(["git", "-C", root, "rev-parse", "-q", "--verify", f"refs/tags/{tag}"], capture_output=True).returncode:
            self.skipTest(f"no tag {tag} here")
        self.v02 = self.home / "v02"
        self.v02.mkdir()
        subprocess.run(["tar", "-x", "-C", self.v02], input=subprocess.run(["git", "-C", root, "archive", tag], capture_output=True, check=True).stdout, check=True)
        self.log = self.home / "log"
        (self.home / "bin").mkdir()
        stand_in = self.home / "bin/docker"
        stand_in.write_text(f'#!/bin/sh\necho "$*" >> {self.log}\ncase "$*" in *"harness-manager.version"*) echo {tag[1:]} ;; *State.Running*) echo true ;; esac\n')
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
        self.assertEqual((said, ran.splitlines()[-1]), ("", "exec -i hm-app harness --acp claude@work"))
        self.assertIn(f"-f {self.v02}/compose.yaml up -d --no-build --remove-orphans", run(["up", "app"])[1])
        self.assertIn("-p hm-app down", run(["down", "app"])[1])
