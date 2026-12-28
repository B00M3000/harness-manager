"""Whole stories through the real command line, with every module real and only Docker (and sudo) played.
The other tests look at one module; this one finds the places where two do not fit."""
import contextlib
import io
import json
import os
import re
import stat
from pathlib import Path
from unittest import mock

from hmlib import cli, config, initcmd, migrations, project, window

from tests import test_setup
from tests.fake import HmTest, Replaced

GUEST = Path(__file__).resolve().parent.parent / "guest"
TOKEN = "tok-123_secret"


class Story:
    """What both classes use."""

    def prepare(self):
        for patch in (mock.patch.object(project, "APPARMOR_PROFILE", "/"), mock.patch.object(cli.docker, "join_group"),
                      mock.patch.object(os, "getuid", return_value=1000), mock.patch.object(project.socket, "socket", mock.MagicMock())):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.home)

    def hm(self, *argv, code=0):
        """Runs hm and returns (stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(cli.main(list(argv)), code, out.getvalue() + err.getvalue())
        finally:
            self.said = out.getvalue() + err.getvalue()
        return out.getvalue(), err.getvalue()

    def becomes(self, *argv):
        with self.assertRaises(Replaced) as e:
            self.hm(*argv)
        return e.exception.args[0]

    def inside(self, call):
        """The command in the project, without the options of docker exec."""
        return call[next(i for i, a in enumerate(call) if a in self.docker.containers) + 1:]


class Flow(Story, HmTest):
    def setUp(self):
        super().setUp()
        self.prepare()
        self.dir = self.home / "ws/app"

    def init(self, *more):
        os.environ["HM_GIT_TOKEN"] = TOKEN
        self.docker.on("git-login login", out="someone\n")
        self.hm("init", str(self.dir), "--yes", "--repo", "git@git.example.com:me/app.git", "--git-host", "gitea", "--git-url",
                "https://git.example.com:3000", "--git-name", "A", "--git-email", "a@example.com", "--packages", "redis-server",
                "--memory", "8g", "--ports", "3000", *more)

    def test_a_project_from_beginning_to_end(self):
        self.init()
        calls = self.docker.calls
        # The tools first, then the container, its setup, Git, and the clone.
        create = self.docker.find("create", "--name", "hm-app")[0]
        order = [next(i for i, c in enumerate(calls) if set(words) <= set(c)) for words in (
            ["/opt/hm/update-tools.sh"], ["create", "hm-app"], ["start", "hm-app"], ["/opt/hm/setup.sh"], ["user.email", "a@example.com"],
            ["/opt/hm/git-login", "login"], ["clone"])]
        self.assertEqual(order, sorted(order))
        self.assertEqual(calls[order[-1]][-1:-3:-1], [".", "https://git.example.com:3000/me/app.git"])
        self.assertIn("HM_PACKAGES=redis-server", calls[order[3]])
        self.assertIn(f"{self.dir}:{self.dir}", create)
        self.assertIn("hm-app-port-3000", self.docker.containers)

        out, _ = self.hm("ls")
        self.assertRegex(out, rf"app +running \(3 hours\) +ready +{re.escape(str(self.dir))}")
        run = self.becomes("run", "app", "claude@work", "-p", "hi")
        self.assertEqual(self.inside(run), ["/opt/hm/launch", "claude@work", "-p", "hi"])
        os.chdir(self.dir)
        self.assertEqual(self.inside(self.becomes("acp", "qwen")), ["/opt/hm/launch", "--acp", "qwen"])
        self.assertNotIn("-t", self.becomes("acp", "qwen"))
        self.assertEqual(self.inside(self.becomes("run", "--", "make", "test")), ["make", "test"])
        os.chdir(self.home)

        self.hm("set", "app", "port+=8080:80")
        self.assertIn("127.0.0.1:3000 -> 3000, 127.0.0.1:8080 -> 80\n", self.hm("ls", "app")[0])
        self.hm("set", "app", "port-=3000")
        self.assertEqual([c for c in self.docker.containers if "port" in c], ["hm-app-port-80"])
        self.hm("set", "app", "memory=4g")
        self.assertIn(str(4 << 30), self.docker.find("update")[-1])
        self.assertEqual(json.loads(self.hm("ls", "app", "--json")[0])["memory"], "4g")

        self.assertIn("nothing was changed", self.hm("stop", "app", code=1)[1])
        self.assertEqual(self.docker.containers["hm-app"]["State"], "running")
        self.hm("stop", "app", "--yes")
        self.assertEqual({c["State"] for c in self.docker.containers.values()}, {"exited"})
        setups = len([c for c in calls if "/opt/hm/setup.sh" in c])
        self.becomes("run", "app", "claude")   # starts it again
        self.assertEqual({c["State"] for c in self.docker.containers.values()}, {"running"})
        self.assertEqual(len([c for c in calls if "/opt/hm/setup.sh" in c]), setups)

        (self.dir / "work.txt").write_text("mine")
        self.assertIn("nothing was changed", self.hm("rm", "app", code=1)[1])
        self.hm("rm", "app", "--yes")
        self.assertEqual((self.docker.containers, self.docker.networks, set(self.docker.volumes) - {"hm-tools"}), ({}, {}, set()))
        self.assertEqual((self.dir / "work.txt").read_text(), "mine")
        self.assertIn("No projects yet", self.hm("ls")[1])

    def test_the_token_stays_out_of_sight(self):
        self.init("--save", "work")
        self.assertIn(f"{TOKEN}\n".encode(), self.docker.inputs)
        self.assertNotIn(TOKEN, json.dumps(self.docker.calls) + self.said)
        file = config.paths().data_dir / "git/work.json"
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)

    def test_every_file_that_is_started_in_a_project_exists(self):
        """What the host starts has to be in guest/, and to be executable."""
        self.init()
        self.becomes("run", "app", "claude")
        self.window("app")
        config.private_dir(config.paths().data_dir / "moving").joinpath("app.tar").write_bytes(b"x")
        self.docker.containers.clear()
        self.becomes("enter", "app")
        started = {a for c in self.docker.calls if c[0] == "exec" for a in c if a.startswith("/opt/hm/")}
        started |= {a for c in self.docker.calls if "--entrypoint" in c for a in [c[c.index("--entrypoint") + 1]] if a.startswith("/opt/hm/")}
        self.assertLessEqual({"/opt/hm/setup.sh", "/opt/hm/launch", "/opt/hm/window", "/opt/hm/git-login", "/opt/hm/boot.sh"}, started)
        for file in started:
            self.assertTrue(os.access(GUEST / file.removeprefix("/opt/hm/"), os.X_OK), file)
        for call in self.docker.calls:   # read by another program
            for file in (a for a in call if re.fullmatch(r"/opt/hm/[\w./-]+", a)):
                self.assertTrue((GUEST / file.removeprefix("/opt/hm/")).exists(), file)

    def window(self, *argv):
        out = io.StringIO()
        out.isatty = lambda: True
        with mock.patch("sys.stdin.isatty", return_value=True, create=True), mock.patch.object(window.signal, "signal"), \
                contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["window", *argv]), 0)
        return next(c for c in reversed(self.docker.calls) if "/opt/hm/window" in c)

    def test_window(self):
        self.init()
        self.hm("stop", "app", "--yes")
        call = self.window("app", "claude@work", "-n", "main agent")
        self.assertEqual(self.docker.containers["hm-app"]["State"], "running")
        self.assertIn("-t", call)
        self.assertEqual(self.inside(call)[3:], ["-c", str(self.dir), "-n", "main agent", "claude@work"])
        self.assertIn("needs a terminal", self.hm("window", "app", code=1)[1])

    def test_a_pruned_container(self):
        """docker system prune removes stopped containers and unused networks. The volumes stay."""
        self.init()
        self.docker.containers.clear()
        self.docker.networks.clear()
        self.docker.on("cat /home/dev/.hm/packages", out="ripgrep\nadded-later\n")
        volumes, at = dict(self.docker.volumes), len(self.docker.calls)
        self.assertRegex(self.hm("ls")[0], "app +stopped")
        with self.assertRaises(Replaced):
            self.hm("run", "app", "claude")
        new = self.docker.calls[at:]
        self.assertEqual(self.docker.volumes, volumes)
        self.assertIn("hm-app", self.docker.networks)
        create = next(c for c in new if c[:3] == ["create", "--name", "hm-app"])
        for volume in ("hm-app-home:/home/dev", "hm-app-docker:/var/lib/docker"):
            self.assertIn(volume, create)
        setup = next(c for c in new if "/opt/hm/setup.sh" in c)
        self.assertIn("HM_PACKAGES=redis-server ripgrep added-later", setup)
        self.assertIn("hm-app-port-3000", self.docker.containers)
        self.assertFalse([c for c in new if "clone" in c])

    def test_isolated(self):
        self.hm("init", "--isolated", "--yes", "--name", "lib", "--memory", "2g")
        create = self.docker.find("create", "--name", "hm-lib")[0]
        mounts = [b for a, b in zip(create, create[1:]) if a == "-v"]
        self.assertEqual([m for m in mounts if m.startswith("/")], [f"{config.paths().guest_dir}:/opt/hm:ro"])
        for bad in ("--privileged", "--userns=host", "ALL", "host"):
            self.assertNotIn(bad, create)
        self.assertRegex(self.hm("ls", "--isolated")[0], "lib +running")
        self.assertIn("ITS CODE", self.hm("rm", "lib", code=1)[1])


class Moved(Story, test_setup.FromOldToNew):
    """From 0.2.4 to this version, and back."""

    test_there_and_back_and_there = test_docker_does_not_start_with_the_new_settings = test_a_copy_fails = None   # these are in test_setup

    def setUp(self):
        super().setUp()
        self.prepare()

    def test_update_use_undo(self):
        for command in (["ls"], ["run", "app", "claude"], ["init", "--yes"]):
            self.assertIn("hm update", self.hm(*command, code=1)[1])
        self.assertIn("nothing was changed", self.hm("update", "--finish", "0.2.4", code=1)[1])
        self.assertTrue((self.conf / "app.env").exists())
        self.hm("update", "--finish", "0.2.4", "--yes")
        self.assertEqual((migrations.layout(), migrations.pending()), (3, []))

        out, _ = self.hm("ls")
        for name in ("app", "web", "plain"):
            self.assertRegex(out, rf"{name} +stopped")
        self.assertIn("project app: its next start takes", self.hm("setup", "--check", code=self.check_code())[0])
        self.assertEqual(self.inside(self.becomes("run", "app", "claude@work")), ["/opt/hm/launch", "claude@work"])
        self.assertNotIn("is gone", self.said)
        self.assertFalse((self.data / "moving/app.tar").exists())
        self.assertIn(["timeout", "30", "/opt/hm/git-login", "sync"], [self.inside(c) for c in self.docker.find("exec")])
        create = self.docker.find("create", "--name", "hm-app")[0]
        self.assertIn(f"{self.data}/accounts:/home/dev/.accounts", create)
        self.assertTrue((self.data / "accounts/claude/work/.credentials.json").exists())
        # The commands of 0.2 still work.
        self.hm("up", "app")
        self.hm("down", "app", "--yes")
        self.assertEqual(self.docker.containers["hm-app"]["State"], "exited")

        self.assertIn("nothing was changed", self.hm("update", "--undo", code=1)[1])
        self.hm("update", "--undo", "--yes")
        self.assertEqual(migrations.layout(), 2)
        self.assertTrue((self.conf / "app.env").exists())
        self.assertIn("hm-accounts", self.docker.volumes)
        self.assertIn("hm update", self.hm("ls", code=1)[1])
        self.hm("update", "--finish", "0.2.4", "--yes")
        self.assertIn("hm-app", self.docker.containers)
        self.assertRegex(self.hm("ls")[0], "app +stopped")

    def check_code(self):
        """The machine that runs the tests may not have /dev/net/tun."""
        return 0 if all(os.path.exists(d) for d in ("/dev/net/tun", "/dev/fuse")) else 1
