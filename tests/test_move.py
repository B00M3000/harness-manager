"""hm update PROJECT and --undo PROJECT. In the machine's Docker here, volumes are real folders and tar is the real
tar. Every call is one step, and each step is cut off once, fails once, and gets a Ctrl-C once."""
import contextlib
import io
import json
import os
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from unittest import mock

from hmlib import accounts, cli, config, disk, docker, move, old, project, setup, versions
from hmlib.config import Project
from hmlib.errors import HmError
from tests.fake import FakeDocker, HmTest

LOGIN = '{"claudeAiOauth":{"accessToken":"SECRET-a","refreshToken":"SECRET-r"}}'
GIT_CONFIG = '[credential "https://github.com"]\n\thelper = !/opt/hm/bin/gh auth git-credential\n[user]\n\tname = Someone\n'
SIGN_IN_FILES = ("claude/default/.credentials.json", "claude/default/.credentials.json.lock", "claude/work/.credentials.json", "qwen/default/oauth_creds.json", "qwen/default/subscription_credentials.json",
                 "qwen/default/mcp-oauth-tokens-v2.json", "agy/default/.gemini/oauth_creds.json", "agy/default/.gemini/antigravity-cli/antigravity-oauth-token")


class Killed(BaseException):
    """hm dies here, without any cleanup."""


class Passed(BaseException):
    """hm became the hm of 0.2."""


class Machine:
    """The machine's own Docker, with projects of hm 0.2 in it. A volume is a folder below root."""

    def __init__(self, root):
        self.root, self.containers, self.calls = Path(root), {}, []
        self.answers = self.private_docker = True
        self.starts_once = False   # Docker 28.0.4 on Ubuntu: a private Docker that was stopped does not start again
        self.tops, self.while_copying = {}, lambda: None
        self.volumes_in_docker = "pgdata\n" + "0" * 64 + "\n\x1b[2Jevil\n"
        self.images = True   # those of the projects
        self.leftover = []   # labels of containers that docker run made and did not start

    def project(self, name, folder, running=True, sidecar=True):
        for container in (f"hm-{name}", f"hm-{name}-docker")[:1 + sidecar]:
            self.containers[container] = {"running": running, "owner": f"hm-{name}", "folder": folder, "sidecar": sidecar}

    def volume(self, name, files):
        for path, text in files.items():
            file = self.root / name / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)
            file.chmod(0o600)
        return self.root / name

    def runner(self, argv, input=None, stdin=None, stdout=None, stderr=None, **_):
        assert argv[0] == "docker", argv
        self.calls.append(argv[1:])
        out, err, code = self.answer(argv[1:]) if self.answers else ("", "Cannot connect to the Docker daemon", 1)
        out = out if isinstance(out, bytes) else out.encode()
        if hasattr(stdout, "write"):
            stdout.write(out)
        return subprocess.CompletedProcess(argv, code, out, err.encode())

    def answer(self, args):
        verb, last = args[0], args[-1]
        if verb == "ps" and "status=created" in args:
            return "".join(f"abc{i}\n" for i, label in enumerate(self.leftover) if f"label={label}" in args), "", 0
        if verb == "ps":
            wanted = args[args.index("--filter") + 1].removeprefix("name=")
            fields = args[-1].count("\\t") + args[-1].count("\t") + 1
            rows = [(n, "running" if c["running"] else "exited", c["owner"], "Up 3 hours (healthy)" if c["running"] else "Exited (0) 2 days ago", "0.2.5") if fields == 5 else (n, c["owner"]) for n, c in self.containers.items()]
            return "".join("\t".join(r) + "\n" for r in rows if wanted == "^hm-" or r[0] in (wanted[1:].split("(")[0], wanted[1:].split("(")[0] + "-docker")), "", 0
        if verb == "inspect":
            c = self.containers
            if "Config.Env" in args[2]:
                return f"[PATH=/bin{' DOCKER_HOST=tcp://docker:2376' if c[last]['sidecar'] else ''}]", "", 0
            if "RestartCount" in args[2]:
                return "0" if self.private_docker else "9", "", 0
            if "State.Running" in args[2]:
                return f"{str(c[last]['running']).lower()}\tsha256:{last}\t{c[last]['folder']}\n", "", 0
            return "".join(f"{n}\t{c[n]['folder']}\n" for n in args[3:]), "", 0
        if verb in ("start", "stop"):
            if verb == "stop" and self.starts_once and last.endswith("-docker") and self.containers[last]["running"]:
                self.private_docker = False
            self.containers[last]["running"] = verb == "start"
            return "", "", 0
        if verb == "rm" and last.startswith("abc"):
            assert args == ["rm", last]
            del self.leftover[int(last[3:])]
            return "", "", 0
        if verb == "rm":
            assert last.endswith("-docker") and args == ["rm", last] and not self.containers[last]["running"], args
            del self.containers[last]
            return "", "", 0
        if verb == "compose":   # only ever for the private Docker of one project
            assert args[-5:] == ["up", "-d", "--no-build", "--no-deps", "docker"], args
            self.containers["hm-app-docker"] = {**self.containers["hm-app"], "running": True}
            self.private_docker = True
            return "", "", 0
        if verb == "top":
            return "PID COMMAND\n1 sleep infinity\n" + self.tops.get(args[1], ""), "", 0
        if verb == "exec":
            good = self.private_docker and all(self.containers[c]["running"] for c in (args[1], args[1] + "-docker"))
            return (self.volumes_in_docker if args[-2:] == ["ls", "-q"] else ""), "", 0 if good else 1
        if args[:2] == ["volume", "inspect"]:
            return ("", "", 0) if (self.root / last).is_dir() else ("[]", f"Error response from daemon: get {last}: no such volume", 1)
        if args[:2] == ["image", "inspect"]:
            assert re.fullmatch("harness-manager:(latest|[0-9a-f]{12})", last), last
            return ("sha256:1\n", "", 0) if self.images else ("", f"Error response from daemon: No such image: {last}", 1)
        if args[:2] == ["image", "ls"]:
            return "abc123\n", "", 0
        if verb == "run":
            for a, b in (("--network", "none"), ("--log-driver", "none"), ("--cap-drop", "ALL")):
                assert args[args.index(a) + 1] == b
            assert args[args.index("--label") + 1] == f"{move.LOOKS}=app"
            volume = args[args.index("-v") + 1].removesuffix(":/from:ro")
            assert (self.root / volume).is_dir(), "docker run would make an empty volume"
            done = subprocess.run(["sh", *args[args.index("-c"):]], cwd=self.root / volume, capture_output=True)
            if "tar" in args[args.index("-c") + 1]:
                self.while_copying()
            return done.stdout, done.stderr.decode(), done.returncode
        raise AssertionError(args)


class MoveTest(HmTest):
    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.machine = Machine(self.temp / "volumes")
        self.real_rename, self.real_write, self.real_clean = config.rename, config.write_private, accounts.clean_stages
        self.steps, self.at, self.how, self.dead = [], None, None, False
        self.v02_calls, self.compose_env = [], None
        (self.home / "profile").touch()
        for patch in (mock.patch.object(docker, "runner", self.docker_runner), mock.patch.object(config, "rename", self.step_of(config.rename)),
                      mock.patch.object(config, "write_private", self.step_of(config.write_private)),
                      mock.patch.object(accounts, "clean_stages", lambda *a: None if self.dead else self.real_clean(*a)),
                      mock.patch.object(project, "APPARMOR_PROFILE", str(self.home / "profile")), mock.patch.object(old, "execv", side_effect=Passed),
                      mock.patch.object(old, "V02", self.home / "profile"), mock.patch.object(old, "_version", lambda: "0.3.0"),
                      mock.patch.object(move, "runner", self.v02), mock.patch.object(move.time, "sleep"), mock.patch.object(move, "WAIT", 0),
                      mock.patch.object(move, "_firewall", lambda: ""), mock.patch.object(setup, "ENABLED", str(self.home / "enabled")),
                      mock.patch.object(move, "tools"), mock.patch.object(cli.docker, "join_group"), mock.patch.object(os, "getuid", wraps=os.getuid)):
            patch.start()
            self.addCleanup(patch.stop)
        self.stub("tools")
        (self.home / "enabled").symlink_to("/unit")
        self.conf, self.data = config.paths()[:2]
        self.accounts = self.data / "accounts"
        self.app = self.typical()

    # --- the machine

    def typical(self):
        """app with everything, and db next to it, which must not notice anything."""
        app = self.folder("ws/app")
        self.env("app", app, HM_PORTS="127.0.0.1:3000:3000 8080:80", HM_PACKAGES="redis-server", HM_MEM="8g", DOCKER_MEM="4g")
        self.env("db", self.folder("ws/db"))
        self.machine.project("app", app)
        self.machine.project("db", self.folder("ws/db"))
        root = self.machine.volume("hm-accounts", {
            **{file: LOGIN for file in SIGN_IN_FILES},
            "claude/default/settings.json": '{"old": 1}', "claude/default/projects/-ws-oauth-token/1.jsonl": "one\ntwo\n",
            "claude/default/history.jsonl": "old\n", "qwen/default/.env": "KEY=k\n", "agy/default/.gemini/antigravity-cli/conversations/a": "a",
            "agy/default/.cache/big": "x", "other/thing": "x"})
        (root / "claude/default/latest").symlink_to("/home/dev/.accounts/claude/default/1.txt")
        self.machine.volume("hm-app_git-auth", {"git/config": GIT_CONFIG, "git/credentials": "https://me:SECRET-t@git.example.com\n"})
        self.machine.volume("hm-app_docker-data", {"volumes/pgdata": "rows"})
        return app

    def env(self, name, folder, **values):
        self.conf.mkdir(parents=True, exist_ok=True)
        (self.conf / f"{name}.env").write_text("".join(f"{k}={v}\n" for k, v in {"PROJECT_DIR": folder, "HM_DOCKER": "1", **values}.items()))

    def docker_runner(self, argv, **kw):
        new = tuple(argv[:3]) == docker.HM
        self.step(" ".join(map(str, argv[3 if new else 1:])))
        if self.fail_now():
            return subprocess.CompletedProcess(argv, 1, b"", b"it is broken")
        if argv[1:2] == ["compose"]:
            self.compose_env = {k: v for k, v in kw["env"].items() if k in ("PROJECT_NAME", "PROJECT_DIR", "HM_MEM_LIMIT", "DOCKER_MEM_LIMIT")}
        done = self.docker.runner(argv, **kw) if new else self.machine.runner(argv, **kw)
        self.assertFalse(self.new_runs() and self.old_runs(), f"both sides run after {argv}")
        self.assertTrue(all(self.machine.containers[c]["running"] for c in ("hm-db", "hm-db-docker")), argv)
        return done

    def v02(self, argv, **_):
        """What hm 0.2 does. up leaves containers alone that are there, and makes the others."""
        self.assertEqual(argv[0], str(old.V02))
        self.v02_calls.append(argv[1:])
        if argv[1] == "down":
            for name in ("hm-app", "hm-app-docker"):
                self.machine.containers.pop(name, None)
        elif "hm-app-docker" in self.machine.containers and not self.machine.private_docker:
            return subprocess.CompletedProcess(argv, 1)   # "is unhealthy"
        else:
            self.machine.project("app", self.app)
            self.machine.private_docker = True
        return subprocess.CompletedProcess(argv, 0)

    def old_runs(self):
        return [c for c in ("hm-app", "hm-app-docker") if self.machine.containers.get(c, {}).get("running")]

    def new_runs(self):
        return self.docker.containers.get("hm-app", {}).get("State") == "running"

    # --- steps

    def step(self, what):
        if self.dead:
            raise Killed
        self.steps.append(what)
        if len(self.steps) - 1 == self.at:
            if self.how == "kill":
                self.dead = True
                raise Killed
            if self.how == "interrupt":
                raise KeyboardInterrupt

    def fail_now(self):
        return self.how == "fail" and len(self.steps) - 1 == self.at

    def step_of(self, real):
        def call(*args):
            self.step(f"{real.__name__} {args[-1] if real.__name__ == 'rename' else args[0]}")
            if self.fail_now():
                raise OSError(28, "No space left on device")
            return real(*args)
        return call

    def cut(self, how, at, run):
        """Runs something with a kill, an error or a Ctrl-C at one step. Returns the exception, if any."""
        self.steps, self.at, self.how, self.dead = [], at, how, False
        try:
            self.hm(run)
        except (Killed, KeyboardInterrupt, HmError) as e:
            return e
        finally:
            self.at, self.dead = None, False
        return None

    def hm(self, run):
        self.said = io.StringIO()
        with contextlib.redirect_stdout(self.said), contextlib.redirect_stderr(self.said):
            return run()

    def move(self, **kw):
        self.hm(lambda: move.move("app", yes=True, **kw))
        return self.said.getvalue()

    def undo(self):
        self.hm(lambda: move.undo("app", yes=True))
        return self.said.getvalue()

    def again(self, setup_first=lambda: None):
        """The same machine as at first."""
        for folder in (self.conf, self.data, self.machine.root):
            shutil.rmtree(folder, ignore_errors=True)
        self.machine.containers.clear()
        self.machine.private_docker = True
        self.docker.__init__()
        self.docker.old = self.old_docker
        self.typical()
        setup_first()

    def tree(self, folder):
        return {str(f.relative_to(folder)): "-> " + os.readlink(f) if f.is_symlink() else f.read_text() for f in sorted(Path(folder).rglob("*")) if f.is_symlink() or f.is_file()}

    def assert_moved(self):
        self.assertTrue(config.exists("app"))
        self.assertTrue(self.new_runs())
        self.assertEqual(self.old_runs(), [])
        self.assertEqual(list((self.data / "moving").iterdir()), [])
        self.assertEqual(list(self.data.glob(".import-*")), [])
        tree = self.tree(self.accounts)
        self.assertFalse(set(tree) & set(SIGN_IN_FILES))
        self.assertNotIn("SECRET", str(tree))
        self.assertEqual(tree["claude/default/projects/-ws-oauth-token/1.jsonl"], "one\ntwo\n")

    def assert_old(self, running=("hm-app", "hm-app-docker")):
        self.assertFalse(config.exists("app"))
        self.assertFalse(self.new_runs())
        self.assertEqual(self.old_runs(), list(running))
        self.assertTrue(self.machine.private_docker or not running)
        self.assertFalse(old.cut_off("app").exists())
        self.assertFalse(move._git_tar("app").exists())
        self.assertEqual(list(self.data.glob(".import-*")), [])


class Moves(MoveTest):
    def test_all_of_it(self):
        volumes, env = self.tree(self.machine.root), self.tree(self.conf)
        text = self.move()
        self.assert_moved()
        p = config.load("app")
        self.assertEqual((p.dir, p.image, p.docker, p.memory, p.ports, p.packages, p.extra),
                         (self.app, "node:24-trixie", True, "12g", [3000, "0.0.0.0:8080:80"], ["redis-server"], {"from": "0.2"}))
        self.assertEqual((p.made_by, p.version), (versions.own(),) * 2)
        self.assertEqual(self.tree(self.accounts), {
            "claude/default/settings.json": '{"old": 1}', "claude/default/projects/-ws-oauth-token/1.jsonl": "one\ntwo\n", "claude/default/history.jsonl": "old\n",
            "claude/default/latest": "-> /home/dev/.accounts/claude/default/1.txt", "qwen/default/.env": "KEY=k\n", "agy/default/.gemini/antigravity-cli/conversations/a": "a"})
        self.assertEqual((self.accounts / "claude/work").stat().st_mode & 0o777, 0o700)
        # Nothing of the old side is gone or changed.
        self.assertEqual(self.tree(self.machine.root), volumes)
        self.assertLessEqual(env.items(), self.tree(self.conf).items())
        self.assertLessEqual({c[0] for c in self.machine.calls}, {"ps", "inspect", "top", "exec", "volume", "stop", "run"})
        self.assertNotIn("rm", [c[0] for c in self.machine.calls])
        self.assertEqual([c for c in self.machine.calls if c[0] == "stop"], [["stop", "-t", "60", "hm-app"], ["stop", "-t", "60", "hm-app-docker"]])
        self.assertRegex(text, r"Sign in once more, in the new setup: hm run app agy, hm run app claude, hm run app claude@work\n")
        self.assertIn("It has these volumes: pgdata.", text)
        self.assertIn("hm help migrate, step 3", text)
        self.assertIn("Its private Docker is empty. The old one had: pgdata. Before the app runs, start only the database and import your export: "
                      "hm help migrate, step 4.", text)
        self.assertNotIn("SECRET", text + str(self.machine.calls) + str(self.docker.calls))
        self.assertNotIn("\x1b", text)

    def test_the_new_docker_is_empty(self):
        """It is said when there was something, or when hm could not look, and only at the first move."""
        self.machine.volumes_in_docker = ""
        self.assertNotIn("is empty", self.move())
        self.undo()
        self.machine.volumes_in_docker = "pgdata\n"
        self.assertNotIn("is empty", self.move())

    def test_the_new_docker_is_empty_and_the_old_one_was_stopped(self):
        for container in ("hm-app", "hm-app-docker"):
            self.machine.containers[container]["running"] = False
        self.assertIn("Its private Docker is empty. Did the old one have databases? Then, before the app runs, start only the database", self.move())

    def test_the_new_one_has_no_docker(self):
        self.env("app", self.app, HM_DOCKER="0")
        self.assertNotIn("is empty", self.move())

    def test_git_logins(self):
        self.move()
        tar = next(i for c, i in zip(self.docker.calls, self.docker.inputs) if i and "tar -xf" in c[-1])
        with tarfile.open(fileobj=io.BytesIO(tar)) as t:
            files = {os.path.normpath(m.name): t.extractfile(m).read().decode() for m in t if m.isreg()}
        self.assertEqual(files, {"git/config": GIT_CONFIG.replace("/opt/hm/bin/gh", "gh"), "git/credentials": "https://me:SECRET-t@git.example.com\n"})

    def test_it_asks(self):
        for typed in ("\n", "n\n"):
            self.terminal(typed)
            with self.assertRaisesRegex(HmError, "Nothing was changed"):
                self.hm(lambda: move.move("app"))
        self.assertLessEqual({c[0] for c in self.machine.calls}, {"ps", "inspect", "top", "exec"})
        self.assertFalse({c[0] for c in self.docker.calls} & {"create", "run", "volume", "network", "pull"})
        self.assert_old()
        self.assertFalse([c for c in self.machine.calls if c[0] == "run"])   # not even to look how large something is
        for words in ("Your code. It is the same folder", "Sign-ins of Claude", "Databases, images", "No tool is running in it", "hm update --undo app",
                      "Port 8080 is open to your network", "localhost", "Nothing of it is deleted"):
            self.assertIn(words, self.said.getvalue())
        self.terminal("y\n")
        self.hm(lambda: move.move("app"))
        self.assert_moved()

    def test_a_tool_is_working(self):
        self.machine.tops["hm-app"] = "  7 node /opt/hm/node/bin/claude-agent-acp\n  8 -bash\n  9 /opt/hm/bin/agy --x\n"
        with self.assertRaisesRegex(HmError, "In app now: agy, bash, claude.*--stop-running. Nothing was changed"):
            self.move()
        self.assert_old()
        self.assertIn("stops, and with it what runs in it now: agy, bash, claude", self.said.getvalue())
        self.move(stop_running=True)
        self.assert_moved()

    def test_a_tool_that_starts_after_the_question(self):
        """The downloads can take minutes."""
        def starts():
            self.machine.tops["hm-app"] = "  7 claude\n"
        with mock.patch.object(move.tools, "ensure_tools", starts):
            with self.assertRaisesRegex(HmError, "In app since then: claude.*--stop-running. Nothing was changed"):
                self.move()
            self.assert_old()
            self.assertIn("No tool is running in it", self.said.getvalue())
            for typed, moved in (("y\nn\n", False), ("y\ny\n", True)):
                self.machine.tops.clear()
                self.terminal(typed)
                with contextlib.nullcontext() if moved else self.assertRaisesRegex(HmError, "Nothing was changed"):
                    self.hm(lambda: move.move("app"))
                self.assertIn("since you were asked: claude", self.said.getvalue())
                self.assert_moved() if moved else self.assert_old()

    def test_the_old_one_can_be_used_during_the_downloads(self):
        def look():
            self.assertFalse(old.cut_off("app").exists())
            self.assertEqual(len(self.old_runs()), 2)
            with project.lock(Project("app", "", "")), self.assertRaises(Passed):
                old.route(["enter", "app"])
        with mock.patch.object(move.tools, "ensure_tools", look):
            self.move()
        self.assert_moved()

    def test_a_download_that_fails(self):
        self.docker.on("pull", code=1)
        with self.assertRaisesRegex(HmError, "could not be downloaded(?s:.*)app did not move, and goes on in the old setup as before"):
            self.move()
        self.assert_old()
        self.assertEqual([c for c in self.machine.calls if c[0] in ("stop", "start")], [])

    def test_room_for_the_accounts(self):
        """They are packed and unpacked in your home folder, which can be on another disk than hm's Docker."""
        self.machine.volume("hm-accounts", {"claude/default/big": "x" * (3 << 20), "agy/default/.cache/huge": "x" * (9 << 20)})
        self.assertTrue(3 << 20 <= move._size("app", "hm-accounts", "x") < 5 << 20)
        with mock.patch.object(move, "_size", lambda *_: 7 << 30):
            for where, words in ((self.data, "and about 14 GB for this"), (disk.DATA, "hm keeps 10 GB, because")):
                with mock.patch.object(disk, "free", lambda path=disk.DATA: (9 if str(path) == str(where) else 100) << 30):
                    with self.assertRaisesRegex(HmError, words):
                        self.move()
                self.assert_old()
                self.assertEqual([c for c in self.machine.calls if c[0] in ("stop", "start")], [])
            self.assertIn("conversations, 7.0 GB. The old app is stopped meanwhile", self.move())

    def test_a_name_that_ends_in_docker(self):
        folder = self.folder("ws/lab")
        self.env("lab-docker", folder)
        self.machine.project("lab-docker", folder)
        self.machine.tops["hm-lab-docker"] = "  9 claude\n"
        with self.assertRaisesRegex(HmError, "In lab-docker now: claude"):
            self.hm(lambda: move.move("lab-docker", True))

    def test_refused_before_anything_changes(self):
        def no_setup():
            self.docker.on("info", code=1)

        def silent():
            self.machine.answers = False

        def nested():
            config.save(Project("twin", self.app, "node:24-trixie"))
        for change, words in ((no_setup, "hm setup"), (silent, "systemctl start docker"), (nested, "same folder"),
                              (lambda: self.docker.info["SecurityOptions"].remove("name=userns"), "hm setup"),
                              (lambda: self.env("app", self.app + "-gone"), "does not exist"), (lambda: self.env("app", "/etc"), "belongs to this machine"),
                              (lambda: self.env("app", self.app, HM_BASE_IMAGE="bad;image"), "Bad image name")):
            with self.subTest(words):
                self.again()
                change()
                with self.assertRaisesRegex(HmError, words):
                    self.move()
                self.machine.answers = True
                self.assert_old()
        self.again()
        with mock.patch.object(disk, "free", lambda *_: 5 << 30), self.assertRaisesRegex(HmError, "Too little disk space"):
            self.move()
        self.env("tools", self.folder("ws/tools"))
        for name, words in (("tools", "tools stays in your old setup.*hm update tools is for the coding tools.*Nothing was changed"), ("nothing", "No project called"), ("../x", "No project called")):
            with self.assertRaisesRegex(HmError, words):
                self.hm(lambda name=name: move.move(name, True))
        self.assert_old()

    def test_old_settings(self):
        def convert(**values):
            return move.convert("app", {"PROJECT_DIR": self.app, **values})
        p, notes = convert(HM_PORTS="3000 3000:3000 53:53/udp 5000-5001:5000-5001 9000:9000/tcp 19999:19999", HM_PACKAGES="jq ;id", HM_MEM="lots", HM_DOCKER="0")
        self.assertEqual((p.ports, p.packages, p.memory, p.docker), ([3000, "0.0.0.0:9000:9000"], ["jq"], "none", False))
        for n, words in enumerate(("Package left out", "3000:3000 is left out: port 3000", "53:53/udp is left out", "5000-5001:5000-5001 is left out",
                                   "Port 9000 is open to your network", "19999:19999 is left out", "No memory cap")):
            self.assertIn(words, notes[n])
        self.assertEqual(convert(HM_MEM="1g", DOCKER_MEM="512m")[0].memory, "1536m")
        self.assertEqual(convert(HM_MEM="1g", DOCKER_MEM="512m", HM_DOCKER="0")[0].memory, "1g")
        for firewall, words in (("ufw", "has ufw on, .*: sudo ufw allow 8080/tcp$"), ("firewalld", "has firewalld on, .*: sudo firewall-cmd --add-port=8080/tcp")):
            with mock.patch.object(move, "_firewall", lambda: firewall):
                self.assertRegex(convert(HM_PORTS="8080:3000")[1][0], words)
        (self.home / "link").symlink_to(self.app)
        with self.assertRaisesRegex(HmError, "is a link"):
            move.convert("app", {"PROJECT_DIR": str(self.home / "link")})

    def test_without_a_settings_file(self):
        old.env_file("app").unlink()
        self.machine.containers["hm-app"]["sidecar"] = False
        del self.machine.containers["hm-app-docker"]
        self.assertIn("did not save which image", self.move())
        self.assertEqual((config.load("app").dir, config.load("app").docker), (self.app, False))
        self.undo()
        self.assert_old(["hm-app"])

    def test_without_containers(self):
        """After hm down. Then an image of 0.2 that is there reads the volumes."""
        self.v02([str(old.V02), "down"])
        self.move()
        self.assert_moved()
        self.assertTrue(all("abc123" in c for c in self.machine.calls if c[0] == "run"))
        self.undo()
        self.assertEqual(self.v02_calls[-1], ["up", "app"])
        self.assert_old()

    def test_without_accounts(self):
        shutil.rmtree(self.machine.root)
        self.move()
        self.assertTrue(config.exists("app"))
        self.assertFalse([c for c in self.machine.calls if c[0] == "run"])

    def test_ports_and_folders_of_other_new_projects(self):
        config.save(Project("try", self.folder("ws"), "node:24-trixie", ports=["8080:1"]))
        text = self.move()
        self.assertIn("Port 8080 of this machine belongs to the new project try", text)
        self.assertIn("inside the folder of try", text)
        create = next(c for c in self.docker.calls if c[0] == "create")
        self.assertEqual(create[create.index("--restart") + 1], "no")

    def test_files_that_nobody_can_open(self):
        for path in ("pgdata/base", "src/a", "src/cache/x"):
            (Path(self.app) / path).mkdir(parents=True)
        real = os.lstat

        def lstat(path, **kw):
            found = real(path, **kw)
            return mock.Mock(st_uid=100999) if str(path).endswith(("pgdata", "base", "cache")) else found
        with mock.patch.object(move.os, "lstat", lstat):
            self.assertEqual(move._strangers(self.app), (["pgdata", "src/cache"], True))
            with mock.patch.object(move, "LOOK", -1):
                self.assertEqual(move._strangers(self.app), ([], False))
                self.assertIn("did not look at the whole project folder", " ".join(move._nobody_can_open(self.app)))
            self.terminal("n\n")
            with self.assertRaises(HmError):
                self.hm(lambda: move.move("app"))
        self.assertIn("containers of the other side made them: pgdata, src/cache", self.said.getvalue())

    def test_what_is_there_already(self):
        self.move()
        self.machine.calls.clear()
        self.assertIn("is in the new setup, and runs", self.move())
        self.assertFalse([c for c in self.machine.calls if c[0] in ("stop", "start", "run")])
        config.save(Project("new", self.folder("ws/new"), "node:24-trixie"))
        self.hm(lambda: move.move("new", True))
        self.assertIn("nothing to move", self.said.getvalue())
        with self.assertRaisesRegex(HmError, "made in the new setup"):
            self.hm(lambda: move.undo("new", True))


class Merging(MoveTest):
    """Conversations from both sides."""

    def new(self, files):
        for path, text in files.items():
            file = self.accounts / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)

    def test_the_rule(self):
        one = "claude/default/projects/x/"
        self.machine.volume("hm-accounts", {one + "longer-here": "a\n", one + "longer-there": "a\nb\n", one + "same": "a\n", one + "different": "a\nold\n",
                                            one + "empty-here": "a\n", one + "only-there": "a\n", one + "folder-here": "a\n"})
        self.new({one + "longer-here": "a\nb\n", one + "longer-there": "a\n", one + "same": "a\n", one + "different": "a\nnew\n", one + "empty-here": "",
                  one + "only-here": "n\n", one + "folder-here/x": "n\n", "claude/default/.credentials.json": '{"accessToken": "mine"}'})
        text = self.move()
        tree = self.tree(self.accounts)
        self.assertEqual({k.removeprefix(one): v for k, v in tree.items() if k.startswith(one)}, {
            "longer-here": "a\nb\n", "longer-there": "a\nb\n", "same": "a\n", "different": "a\nnew\n", "empty-here": "a\n", "only-there": "a\n", "only-here": "n\n",
            "folder-here/x": "n\n"})
        self.assertEqual(self.tree(self.data / "from-0.2"), {one + "different": "a\nold\n", one + "folder-here": "a\n"})
        self.assertIn(f"not the same: {one}different, {one}folder-here.", text)
        self.assertEqual(tree["claude/default/.credentials.json"], '{"accessToken": "mine"}')
        self.assertIn("hm run app claude@work", text)
        self.assertNotRegex(text, r"hm run app claude[,\n]")   # it has a sign-in there
        self.undo()
        self.machine.volume("hm-accounts", {one + "different": "a\nold\nmore\n"})
        self.move()
        self.assertEqual(self.tree(self.data / "from-0.2")[one + "different"], "a\nold\nmore\n")

    def test_what_claude_does_not_get(self):
        """You signed in at app-try first, so these files are on both sides. A list of names does not say what that means."""
        servers, rules = '{"mcpServers": {"db": {}}}', '{"hooks": {"Stop": [1]}, "permissions": {"allow": ["Read"]}}'
        self.machine.volume("hm-accounts", {"claude/work/.claude.json": servers, "claude/work/settings.json": rules, "claude/default/settings.json": '{"hooks": {"Stop": [1]}}',
                                            "claude/default/.claude.json": '{"projects": {"/ws/app": {"mcpServers": {"db": {}}}}}', "claude/default/history.jsonl": "old\n",
                                            "qwen/default/settings.json": rules, "claude/broken/settings.json": "[1"})
        self.new({"claude/work/.claude.json": '{"userID": "1"}', "claude/work/settings.json": '{"model": "opus"}', "claude/default/settings.json": '{"model": "opus"}',
                  "claude/default/.claude.json": '{"projects": []}', "claude/default/history.jsonl": "new\n", "qwen/default/settings.json": '{"a": 1}', "claude/broken/settings.json": "{}"})
        text = " ".join(self.move().split())
        self.assertIn("From the old setup, these of Claude are not active in claude@work, because it has files of its own already: MCP servers, hooks, permission rules. Nothing is lost: "
                      f"copy what you miss from .claude.json and settings.json in {self.data}/from-0.2/claude/work into the same file in {self.accounts}/claude/work", text)
        self.assertIn("not active in claude@default, because it has files of its own already: MCP servers, hooks. Nothing", text)
        self.assertIn("not active in claude@broken, because it has files of its own already: hooks, permission rules. Nothing", text)   # hm cannot see what is in it
        self.assertEqual(text.count("not active in"), 3)
        self.assertEqual((self.data / "from-0.2/claude/work/.claude.json").read_text(), servers)

    def test_claude_misses_nothing(self):
        """After a sign-in in both setups, .claude.json is always different. Without MCP servers in the old one, or after you have copied them, nothing is missing."""
        self.machine.volume("hm-accounts", {"claude/work/.claude.json": '{"userID": "1", "projects": {"/ws/app": {"mcpServers": {}}}}', "claude/work/settings.json": '{"model": "opus", "hooks": {}}',
                                            "claude/default/.claude.json": '{"mcpServers": {"db": {}}}'})
        self.new({"claude/work/.claude.json": '{"userID": "2"}', "claude/work/settings.json": '{"model": "sonnet"}', "claude/default/.claude.json": '{"userID": "2", "mcpServers": {"db": {}, "x": {}}}'})
        text = self.move()
        self.assertIn("are not the same", text)
        self.assertNotIn("not active", text)

    def test_claude_gets_everything(self):
        self.assertNotIn("not active", self.move())

    def test_large_files_are_compared_to_the_end(self):
        big = "x" * (1 << 20)
        self.machine.volume("hm-accounts", {f"claude/default/{n}": big + n for n in ("a", "b", "c")})
        self.new({"claude/default/a": big, "claude/default/b": big + "b" + big, "claude/default/c": big + "d"})
        self.move()
        self.assertEqual([len((self.accounts / "claude/default" / n).read_text()) - len(big) for n in "abc"], [1, 1 + len(big), 1])
        self.assertEqual(list(self.tree(self.data / "from-0.2")), ["claude/default/c"])

    def test_links_of_agents_are_not_followed(self):
        """An agent in a new project can put links in the accounts folder, and one in an old project in the old one."""
        out = self.home / "private"
        out.mkdir()
        (out / "history.jsonl").write_text("")
        self.new({"claude/default/x": ""})
        (self.accounts / "claude/default/projects").symlink_to(out)
        (self.accounts / "claude/default/history.jsonl").symlink_to(out / "history.jsonl")
        self.move()
        self.assertEqual(self.tree(out), {"history.jsonl": ""})
        self.assertIn("claude/default/projects/-ws-oauth-token/1.jsonl", self.tree(self.data / "from-0.2"))
        self.again(lambda: (self.accounts / "claude").mkdir(parents=True))
        (self.accounts / "claude/default").symlink_to(out)
        with self.assertRaisesRegex(HmError, "Cannot use.*claude/default(?s:.*)The old one runs again"):
            self.move()
        self.assertEqual(self.tree(out), {"history.jsonl": ""})
        self.assert_old()

    def test_a_read_only_folder(self):
        self.machine.volume("hm-accounts", {"claude/default/ro/new": "x", "claude/default/ro/sub/a": "old"})
        self.new({"claude/default/ro/sub/a": "mine"})
        (self.accounts / "claude/default/ro").chmod(0o500)
        self.addCleanup(lambda: (self.accounts / "claude/default/ro").chmod(0o700))
        self.move()
        self.assertEqual((self.accounts / "claude/default/ro/sub/a").read_text(), "mine")
        self.assertEqual(self.tree(self.data / "from-0.2")["claude/default/ro/new"], "x")

    def test_tools_that_write_meanwhile(self):
        """The old projects that go on share this volume. tar says so with exit code 1."""
        real = subprocess.run

        def run(argv, **kw):
            done = real(argv, **kw)
            if argv[0] == "sh" and "tar" in argv[2]:
                done.returncode = code
            return done
        for code, good in ((1, True), (2, False), (137, False)):
            self.again()
            shutil.rmtree(self.machine.root / "hm-app_git-auth")   # nobody writes to that one
            with mock.patch("tests.test_move.subprocess.run", run):
                if good:
                    self.move()
                    self.assert_moved()
                else:
                    with self.assertRaisesRegex(HmError, "Could not copy the volume hm-accounts(?s:.*)The old one runs again"):
                        self.move()
                    self.assert_old()

    def test_a_copy_without_its_end(self):
        real = self.machine.answer

        def answer(args):
            out, err, code = real(args)
            return (out[:len(out) // 2 // 512 * 512] if args[0] == "run" and "tar" in args[args.index("-c") + 1] else out), err, code
        self.machine.answer = answer
        with self.assertRaisesRegex(HmError, "Could not copy the volume"):
            self.move()
        self.assert_old()

    def test_every_sign_in_that_hm_knows_is_left_out(self):
        import fnmatch
        for tool, files in accounts._tools().items():
            for file in set(files) - {".env", "settings.json"}:   # these hold API keys of Qwen, and those come along
                self.assertTrue(any(fnmatch.fnmatch(file.replace("*", "x"), p) for p in move.SIGN_INS[tool]), (tool, file))
        self.assertEqual(set(move.SIGN_INS), set(config.TOOLS))

    def test_notes_of_claude(self):
        """The shell lines themselves."""
        for path, text in {"work/projects/-ws-app/memory/MEMORY.md": "work", "default/projects/-ws-app/memory/MEMORY.md": "default",
                           "work/projects/-ws-app/memory/w.md": "w", "work/projects/-ws-other/memory/o.md": "o"}.items():
            self.new({"claude/" + path: text})
        notes = self.home / "dev/.hm/notes/claude"
        script = move.COPY_NOTES.replace("/home/dev/.accounts", str(self.accounts)).replace("/home/dev", str(self.home / "dev"))
        for _ in range(2):
            done = subprocess.run(["sh", "-c", script, "sh", "-ws-app"], capture_output=True, text=True, check=True)
            self.assertEqual(set(done.stdout.split()), {"default", "work"})
        self.assertEqual(self.tree(notes), {"MEMORY.md": "default", "w.md": "w"})
        subprocess.run(["sh", "-c", script, "sh", "-nothing"], check=True)


class Undo(MoveTest):
    def test_back_and_forth(self):
        self.move()
        before = config.settings_file("app").read_text()
        volumes = self.tree(self.machine.root)
        self.machine.calls.clear()
        text = self.undo()
        self.assert_old()
        self.assertEqual([c for c in self.machine.calls if c[0] in ("start", "stop", "run")], [["start", "hm-app-docker"], ["start", "hm-app"]])
        self.assertEqual(self.tree(self.machine.root), volumes)
        self.assertEqual(set(self.docker.volumes), {"hm-app-home", "hm-app-docker"})
        self.assertIn("in the old setup again, and runs", text)
        self.assertIn("only containers with a restart policy started again", text)
        # What was said in the old setup meanwhile comes along, but not its Git logins: the new ones may be newer.
        self.machine.volume("hm-accounts", {"claude/default/projects/-ws-oauth-token/1.jsonl": "one\ntwo\nthree\n"})
        self.docker.calls.clear()
        self.docker.inputs.clear()
        text = self.move()
        self.assertIn("goes on there as you left it", text)
        self.assertEqual(config.settings_file("app").read_text(), before)
        self.assertFalse(config.aside_file("app").exists())
        self.assertEqual((self.accounts / "claude/default/projects/-ws-oauth-token/1.jsonl").read_text(), "one\ntwo\nthree\n")
        self.assertEqual([c for c in self.docker.calls if c[0] == "create" or "tar -xf" in c[-1] or c[-1].endswith("setup.sh")], [])
        self.assertTrue(self.new_runs())

    def test_it_asks(self):
        self.move()
        self.docker.on("exec bash -s", out="claude@work\n")
        self.docker.on("exec hm-app docker ps", out="service db\n")
        self.terminal("\n")
        with self.assertRaisesRegex(HmError, "Nothing was changed"):
            self.hm(lambda: move.undo("app"))
        self.assertIn("what runs in it now: claude@work, db.", self.said.getvalue())
        self.assert_moved()

    def asked(self):
        self.terminal("\n")
        with self.assertRaisesRegex(HmError, "Nothing was changed"):
            self.hm(lambda: move.undo("app"))
        return self.said.getvalue()

    def test_it_says_what_is_gone(self):
        self.move()
        said = self.asked()
        self.assertIn("The old one starts with the databases, logins and settings that it had", said)
        self.assertNotIn("gone", said)
        shutil.rmtree(self.machine.root / "hm-app_docker-data")
        said = self.asked()
        self.assertIn("These are gone from the old one, and it starts without them: databases and images. The rest is as it was", said)
        self.assertNotIn("starts with the databases", said)
        self.assertNotIn("by hand", said)
        for volume in ("hm-app_git-auth", "hm-accounts"):
            shutil.rmtree(self.machine.root / volume)
        for container in ("hm-app", "hm-app-docker"):
            del self.machine.containers[container]
        said = self.asked()
        self.assertIn("without them: databases and images, Git logins, settings, logins and conversations of the tools.", said)
        self.assertIn("Programs that you installed by hand in it are lost", said)
        self.assertNotIn("hm build", said)
        self.machine.images = False
        self.assertIn("Run hm build app after this, then hm update --undo app again.", self.asked())
        self.assert_moved()

    def test_no_databases_to_miss(self):
        """A project without a private Docker never had that volume."""
        self.machine.containers.clear()
        self.machine.project("app", self.app, sidecar=False)
        self.machine.project("db", self.folder("ws/db"))
        shutil.rmtree(self.machine.root / "hm-app_docker-data")
        self.move()
        self.assertNotIn("gone", self.asked())

    def test_the_private_docker_does_not_answer(self):
        self.move()
        self.machine.private_docker = False
        self.machine.calls.clear()
        text = self.undo()
        self.assertEqual(self.v02_calls, [])   # hm up of 0.2 could also make the project's own container again
        self.assertEqual([c for c in self.machine.calls if c[0] in ("start", "stop", "rm")],
                         [["start", "hm-app-docker"], ["start", "hm-app"], ["stop", "-t", "60", "hm-app-docker"], ["rm", "hm-app-docker"]])
        self.assertEqual(self.compose_env, {"PROJECT_NAME": "app", "PROJECT_DIR": self.app, "HM_MEM_LIMIT": "8g", "DOCKER_MEM_LIMIT": "4g"})
        self.assertIn("makes its container again", text)
        self.assertTrue(self.machine.private_docker)
        self.assert_old()

    def test_the_private_docker_never_answers(self):
        self.move()
        self.machine.private_docker = False
        real = self.machine.answer
        self.machine.answer = lambda args: ("", "no space left", 1) if args[0] == "compose" else real(args)
        with self.assertRaisesRegex(HmError, "in the old setup again, but does not run as it should.*could not be made again: no space left(?s:.*)"
                                             "databases are not lost(?s:.*)hm update --undo app"):
            self.undo()
        self.machine.answer = real
        self.undo()   # finishes it, although the container was removed
        self.assertEqual(self.v02_calls, [])
        self.assert_old()

    def test_the_old_one_does_not_start(self):
        self.move()
        real = self.machine.answer
        self.machine.answer = lambda args: ("", "port is already allocated", 1) if args[0] == "start" else real(args)
        for run in (self.undo, self.undo, lambda: self.hm(lambda: old.route(["up", "app"]))):
            with self.assertRaisesRegex(HmError, "does not start: port is already allocated(?s:.*)hm down app, then hm up app. Its databases(?s:.*)by hand.*are lost"):
                run()
        self.assertIn("hm update app", self.said.getvalue() or "hm update app")
        self.assertEqual((self.old_runs(), self.new_runs()), ([], False))
        self.machine.answer = real
        self.move()   # and forward again from there
        self.assert_moved()

    def test_the_way_out_when_it_never_starts(self):
        """Such as after docker network prune. The two commands that the message names get by hm's own look at the old side."""
        self.move()
        real = self.machine.answer
        self.machine.answer = lambda args: ("", "network 0123 not found", 1) if args[0] == "start" else real(args)
        with self.assertRaises(HmError):
            self.undo()
        for command in ("down", "up"):
            with self.assertRaises(Passed):
                self.hm(lambda command=command: old.route([command, "app"]))
            self.v02([str(old.V02), command, "app"])
        self.assert_old()

    def test_a_project_without_a_private_docker_gets_none(self):
        """hm up app --no-docker of 0.2, while its settings say HM_DOCKER=1."""
        self.machine.containers.clear()
        self.machine.project("app", self.app, sidecar=False)
        self.machine.project("db", self.folder("ws/db"))
        self.move()
        self.assertNotIn("restart policy", self.undo())
        self.assert_old(["hm-app"])
        self.assertNotIn("hm-app-docker", self.machine.containers)
        self.assertEqual(self.v02_calls, [])

    def test_only_the_container_of_the_private_docker_is_gone(self):
        self.move()
        del self.machine.containers["hm-app-docker"]
        self.undo()
        self.assert_old()
        self.assertEqual(self.v02_calls, [])

    def test_the_service_is_off_but_something_goes_on(self):
        """hm setup --undo could not reach hm's Docker, so it only turned the service off."""
        self.move()
        self.docker.on("", err="Cannot connect", code=1)
        (self.home / "enabled").unlink()
        with mock.patch.object(setup, "still_running", lambda: True), self.assertRaisesRegex(HmError, "still runs(?s:.*)hm setup, or restart"):
            self.undo()
        self.assertTrue(config.exists("app"))
        self.assertEqual(self.old_runs(), [])

    def test_hms_docker_is_down(self):
        self.move()
        self.docker.on("", err="Cannot connect", code=1)
        with self.assertRaisesRegex(HmError, "systemctl restart hm-docker"):
            self.undo()
        self.assertTrue(config.exists("app"))
        self.assertEqual(self.old_runs(), [])
        (self.home / "enabled").unlink()   # hm setup --undo stopped all that ran in it
        self.docker.containers["hm-app"]["State"] = "exited"
        self.undo()
        self.assert_old()

    def test_nothing_to_go_back_to(self):
        self.assertIn("never moved", self.undo())
        self.assertEqual([c for c in self.machine.calls if c[0] == "start"], [])
        self.move()
        self.v02([str(old.V02), "down"])
        old.env_file("app").unlink()
        with self.assertRaisesRegex(HmError, "The old app is gone"):
            self.undo()
        self.assertTrue(self.new_runs())
        with self.assertRaisesRegex(HmError, "No project called"):
            self.hm(lambda: move.undo("nothing", True))

    def test_another_folder_since_then(self):
        self.move()
        self.undo()
        self.env("app", self.folder("ws/elsewhere"))
        with self.assertRaisesRegex(HmError, "in the new setup before with the folder"):
            self.move()
        self.assert_old()


class OneSide(MoveTest):
    """Whatever starts one of them, the other one does not run."""

    def test_the_old_one_was_started_by_hand(self):
        self.move()
        p = config.load("app")
        project.stop(p)
        self.machine.project("app", self.app)
        for start in (project.ensure_running, project.create):
            with self.assertRaisesRegex(HmError, "runs in your old setup.*right now(?s:.*)hm update app"):
                self.hm(lambda start=start: start(p))
        self.assertFalse(self.new_runs())
        self.assertEqual(len(self.old_runs()), 2)
        with self.assertRaisesRegex(HmError, "no terminal"):   # stopping it needs your yes
            self.hm(lambda: move.move("app"))
        self.assertEqual(len(self.old_runs()), 2)
        self.move()
        self.assert_moved()

    def test_other_new_projects_do_not_ask_the_machines_docker(self):
        p = Project("new", self.folder("ws/new"), "node:24-trixie")
        config.save(p)
        project.create(p)
        self.assertEqual(self.machine.calls, [])

    def test_hm_rm_brings_the_old_one_back(self):
        self.move()
        with mock.patch.object(os, "getuid", return_value=1000):
            self.hm(lambda: cli.main(["rm", "app", "--yes"]))
        self.assertIn("Its old copy from hm 0.2 is still there", self.said.getvalue())
        self.assertTrue(old.is_old("app"))

    def test_a_command_waits_for_a_move(self):
        """An editor that connects meanwhile gets the new side."""
        config.write_private(old.cut_off("app"), "{}")

        def lock(p):
            config.save(Project("app", self.app, "node:24-trixie"))   # the other hm finished
            return contextlib.nullcontext()
        with mock.patch.object(project, "lock", lock):
            old.route(["acp", "app", "claude"])   # returns, so the new hm goes on
        self.assertEqual(self.machine.calls, [])


    def test_hms_docker_is_off_and_the_old_one_runs(self):
        """You went back to hm 0.2 for a while, and installed this one again."""
        self.move()
        self.docker.containers["hm-app"]["State"] = "exited"
        (self.home / "enabled").unlink()
        self.machine.project("app", self.app)
        self.docker.on("", err="Cannot connect", code=1)
        words = "app runs in your old setup.*hm update --undo app"
        with mock.patch.object(os, "getuid", return_value=1000):
            self.assertEqual(self.hm(lambda: cli.main(["acp", "app", "claude"])), 1)
            self.assertRegex(self.said.getvalue(), words)
            self.machine.containers["hm-app"]["running"] = self.machine.containers["hm-app-docker"]["running"] = False
            self.assertEqual(self.hm(lambda: cli.main(["acp", "app", "claude"])), 1)
            self.assertRegex(self.said.getvalue(), "run: hm setup(?s:.*)Or take app back to your old setup .hm 0.2.: hm update --undo app")
            self.machine.project("app", self.app)
            self.hm(lambda: cli.main(["ls"]))
            self.assertRegex(self.said.getvalue(), r"app +old one runs")
        with self.assertRaisesRegex(HmError, words):
            self.move()
        self.assertEqual(len(self.old_runs()), 2)
        self.undo()
        self.assert_old()


class Signals(MoveTest):
    """Real ones, which arrive in the middle of something."""

    def setUp(self):
        super().setUp()
        self.shown, real = [], os.write
        patch = mock.patch.object(setup.os, "write", lambda fd, data: self.shown.append(data) if fd == 2 else real(fd, data))
        patch.start()
        self.addCleanup(patch.stop)

    def when(self, words, do):
        """Does this at the first docker command with these words."""
        real, done = self.docker_runner, []

        def runner(argv, **kw):
            hit = not done and words in " ".join(map(str, argv))
            if hit:
                done.append(kw.get("start_new_session"))
            result = real(argv, **kw)
            if hit:
                do()
            return result
        patch = mock.patch.object(docker, "runner", runner)
        patch.start()
        self.addCleanup(patch.stop)
        return done

    def ctrl_c(self):
        for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            os.kill(os.getpid(), number)

    def test_while_it_goes_back(self):
        for words in ("start hm-app-docker", "stop -t 30 hm-app", "exec hm-app timeout 5"):
            self.again()
            self.shown.clear()
            self.machine.while_copying = lambda: None
            self.docker.on("create --name hm-app", err="no", code=1) if "stop" not in words else self.docker.on("exec /opt/hm/setup.sh", code=1)
            apart = self.when(words, self.ctrl_c)
            with self.subTest(words), self.assertRaisesRegex(HmError, "The old one runs again"):
                self.move()
            self.assert_old()
            self.assertEqual(apart, [True])   # the docker command did not get them either
            self.assertIn(b"starting the old app again. Please wait", self.shown[0])
        self.assertFalse(docker.apart)
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)

    def test_a_ctrl_c_that_ends_a_docker_command_before_it_begins(self):
        """It is out of reach of the terminal only when it runs. Once in CI, a Ctrl-C came just before, and the old project stayed stopped."""
        for at in range(12):   # each command of the way back, one at a time
            self.again()
            self.docker.on("exec /opt/hm/setup.sh", code=1)
            real, count = self.docker_runner, []

            def runner(argv, **kw):
                if kw.get("start_new_session"):
                    count.append(argv)
                    if len(count) == at + 1:
                        return subprocess.CompletedProcess(argv, -signal.SIGINT, b"", b"")
                return real(argv, **kw)
            with mock.patch.object(docker, "runner", runner), self.subTest(at), self.assertRaisesRegex(HmError, "The old one runs again"):
                self.move()
            self.assertGreater(len(count), at + 1)
            self.assertEqual(count[at], count[at + 1])
            self.assert_old()

    def test_many_ctrl_c_on_a_real_terminal(self):
        pid, terminal = pty.fork()
        if pid == 0:
            try:
                with mock.patch.object(docker, "runner", subprocess.run), setup.finishing("wait"):
                    os.write(1, b"ready\n")
                    codes = {docker.try_run(["-c", "exit 3"], command=("sh",))[0] for _ in range(300)}
                    os.write(1, f"codes {codes}.\n".encode())
            finally:
                os._exit(0)
        shown = b""
        with contextlib.suppress(OSError):   # it has ended
            while b"}." not in shown[-100:] and (new := os.read(terminal, 1 << 16)):
                shown += new
                select.select([], [], [], 0.001)   # move.time.sleep does nothing here
                os.write(terminal, b"\x03")   # it is shown as ^C, so the next one follows
        os.close(terminal)
        os.waitpid(pid, 0)
        self.assertIn(b"codes {3}.", shown.replace(b"^C", b""))
        self.assertGreater(shown.count(b"^C"), 50)

    def test_while_undo_starts_the_old_one(self):
        for words in ("stop -t 30 hm-app", "start hm-app-docker", "start hm-app"):
            self.again(self.move)
            self.when(words, self.ctrl_c)
            with self.subTest(words):
                self.assertIn("in the old setup again, and runs", self.undo())
            self.assert_old()

    def test_docker_goes_on_stopping(self):
        """A Ctrl-C ends the docker command, and not what Docker does. So the container still runs for a while."""
        for answers in (True, False):
            self.again()
            self.machine.calls.clear()
            real, state = self.docker_runner, {"cut": False}

            def runner(argv, **kw):
                if "stop -t 60 hm-app-docker" in " ".join(map(str, argv)) and not state["cut"]:
                    state["cut"] = True
                    self.machine.private_docker = answers
                    raise KeyboardInterrupt
                if argv[1:3] == ["start", "hm-app-docker"]:
                    self.machine.private_docker = True
                return real(argv, **kw)
            with mock.patch.object(docker, "runner", runner), self.subTest(answers=answers), self.assertRaisesRegex(HmError, "The old one runs again"):
                self.move()
            self.assertEqual([c[-1] for c in self.machine.calls if c[0] == "stop"], ["hm-app", "hm-app-docker"])   # this one waits for the end
            self.assertEqual([c[-1] for c in self.machine.calls if c[0] == "start"], ["hm-app-docker", "hm-app"])
            self.assertNotIn("rm", [c[0] for c in self.machine.calls])
            self.assert_old()

    def test_it_stops_again(self):
        """Then hm does not say that it runs."""
        self.move()
        real = self.machine.answer

        def answer(args):
            result = real(args)
            if args[0] == "exec":
                self.machine.containers["hm-app"]["running"] = False
            return result
        self.machine.answer = answer
        with self.assertRaisesRegex(HmError, "stopped again. To see why: docker logs hm-app\n"):
            self.undo()
        self.assertTrue(old.cut_off("app").exists())

    def test_the_terminal_is_gone(self):
        """A real one, whose other end goes away while hm copies. Everything that hm says after that fails."""
        ready, tell = os.pipe()
        pid, terminal = pty.fork()
        if pid == 0:
            end = "nothing"
            try:
                def gone():
                    os.write(tell, b"ready\n")
                    signal.sigtimedwait([], 5)   # until the hangup
                self.machine.while_copying = gone
                sys.stderr = open(2, "w", buffering=1)
                move.move("app", yes=True)
            except BaseException as e:
                end = f"{type(e).__name__} {e}"
            os.write(tell, json.dumps([end, self.old_runs(), self.new_runs(), old.cut_off("app").exists()]).encode())
            os._exit(0)
        os.close(tell)
        with open(ready) as f:
            self.assertEqual(f.readline(), "ready\n")
            os.close(terminal)
            end, old_runs, new_runs, cut_off = json.loads(f.read())
        os.waitpid(pid, 0)
        self.assertRegex(end, "HmError Interrupted(?s:.*)The old one runs again, as before")
        self.assertEqual((old_runs, new_runs, cut_off), (["hm-app", "hm-app-docker"], False, False))


class Interrupted(MoveTest):
    """Cut off at every step. self.steps has them all after a run without a cut."""

    def every_step(self, how, run, prepare=lambda: None, only=lambda step: True):
        """With both kinds of Docker."""
        for self.machine.starts_once in (False, True):
            yield from self.each(how, run, prepare, only)

    def each(self, how, run, prepare, only):
        self.again(prepare)
        self.cut(None, None, run)
        steps = list(self.steps)
        self.assertGreater(len(steps), 5)
        for at, step in enumerate(steps):
            if only(step):
                self.again(prepare)
                with self.subTest(how=how, at=at, step=step[:90]):
                    yield self.cut(how, at, run), step

    def start(self):
        move.move("app", yes=True)

    def moved_once(self):
        self.move()

    def back_once(self):
        self.move()
        self.undo()

    def hm_up(self):
        """hm up app, whichever side that is. Then what Docker does when the machine starts."""
        try:
            self.hm(lambda: old.route(["up", "app"]))
        except Passed:
            self.assertEqual(self.v02([str(old.V02), "up", "app"]).returncode, 0)
            self.assertTrue(self.machine.private_docker)
        else:
            self.hm(lambda: project.ensure_running(config.load("app")))
        self.assertFalse(self.new_runs() and self.old_runs())

    def test_killed_and_run_again(self):
        for prepare in (lambda: None, self.back_once):
            for e, _ in self.every_step("kill", self.start, prepare):
                self.assertIsInstance(e, Killed)
                self.move()
                self.assert_moved()
                self.undo()
                self.assert_old()

    def test_killed_and_hm_up_instead(self):
        for prepare in (lambda: None, self.back_once):
            for _ in self.every_step("kill", self.start, prepare):
                was_new = config.exists("app")
                self.hm_up()
                self.assertEqual((self.new_runs(), len(self.old_runs())), (True, 0) if was_new else (False, 2))
                self.assertFalse(old.cut_off("app").exists() and not was_new)
                self.move()
                self.assert_moved()

    def test_killed_and_hm_down_instead(self):
        """That does not start the old one first."""
        at = next(n for n, s in enumerate(self.count()) if s.startswith("run --rm") and "tar" in s)
        self.again()
        self.cut("kill", at, self.start)
        self.assertEqual(self.old_runs(), [])
        with self.assertRaises(Passed):
            self.hm(lambda: old.route(["down", "app"]))
        self.assert_old(())

    def test_killed_and_undo_instead(self):
        for e, step in self.every_step("kill", self.start):
            self.undo()
            self.assert_old()
            self.move()
            self.assert_moved()

    def test_git_logins_arrive_after_a_kill(self):
        for _ in self.every_step("kill", self.start):
            had = [i for i in self.docker.inputs if i and b"SECRET-t" in i]
            self.move()
            self.assertTrue(had or [i for i in self.docker.inputs if i and b"SECRET-t" in i])

    def test_an_error_or_ctrl_c_puts_the_old_one_back(self):
        """Some steps may fail without harm. All others leave the old project running, as if nothing had been."""
        for how in ("fail", "interrupt"):
            for prepare in (lambda: None, self.back_once):
                for e, step in self.every_step(how, self.start, prepare):
                    if e is None or config.exists("app"):
                        self.assertTrue(config.exists("app"))
                    else:
                        self.assert_old()
                        if isinstance(e, HmError):
                            self.assertNotIn("hm start app", str(e))
                    self.move()
                    self.assert_moved()

    def test_docker_run_is_cut_off_before_it_starts(self):
        """--rm removes only what has started. Nothing of hm may stay in the machine's Docker."""
        def cut(*_):
            self.machine.leftover = [f"{move.LOOKS}=db", f"{move.LOOKS}=app"]
            raise KeyboardInterrupt
        self.machine.while_copying = cut
        with self.assertRaisesRegex(HmError, "The old one runs again"):
            self.move()
        self.assertEqual(self.machine.leftover, [f"{move.LOOKS}=db"])   # that one can belong to another hm, just now
        with mock.patch.object(move, "_size", side_effect=cut), self.assertRaisesRegex(HmError, "goes on in the old setup as before"):
            self.move()
        self.assertEqual(self.machine.leftover, [f"{move.LOOKS}=db"])

    def test_a_stopped_project_stays_stopped(self):
        def stopped():
            for name in ("hm-app", "hm-app-docker"):
                self.machine.containers[name]["running"] = False
        for e, _ in self.every_step("fail", self.start, stopped):
            if e is not None:
                self.assert_old(())

    def test_undo_is_cut_off(self):
        run = lambda: move.undo("app", yes=True)
        for how in ("kill", "interrupt", "fail"):
            for e, step in self.every_step(how, run, self.moved_once):
                self.assertFalse(self.new_runs() and self.old_runs())
                self.undo()
                self.assert_old()
                self.move()
                self.assert_moved()

    def test_undo_is_killed_and_then_hm_up(self):
        for _ in self.every_step("kill", lambda: move.undo("app", yes=True), self.moved_once):
            self.hm_up()
            self.assertTrue(self.new_runs() or self.old_runs())

    def test_hms_docker_is_down_after_a_kill(self):
        """Then nobody knows whether the new side runs, so the old one does not start. With hm's service turned off, it does."""
        *_, at = (n for n, s in enumerate(self.count()) if s.startswith("start hm-app"))
        self.again()
        self.cut("kill", at + 1, self.start)
        self.assertTrue(self.new_runs())
        self.docker.on("", err="Cannot connect", code=1)
        with self.assertRaisesRegex(HmError, "systemctl restart hm-docker"):
            self.hm(lambda: old.route(["up", "app"]))
        self.docker.containers["hm-app"]["State"] = "exited"
        (self.home / "enabled").unlink()
        with self.assertRaises(Passed):
            self.hm(lambda: old.route(["up", "app"]))

    def count(self):
        self.again()
        self.cut(None, None, self.start)
        return self.steps

    def test_a_lost_connection_is_like_ctrl_c(self):
        self.machine.while_copying = lambda: os.kill(os.getpid(), signal.SIGHUP)
        with self.assertRaisesRegex(HmError, "Interrupted(?s:.*)The old one runs again"):
            self.move()
        self.assert_old()

    def test_no_sign_in_reaches_the_disk(self):
        """Not even in the files that are only there meanwhile."""
        seen = []

        def look():
            for file in self.data.rglob("*"):
                if file.is_file() and b"SECRET-a" in file.read_bytes():
                    seen.append(file)
        real = self.docker_runner

        def runner(argv, **kw):
            done = real(argv, **kw)
            if hasattr(kw.get("stdout"), "flush"):
                kw["stdout"].flush()
            look()
            return done
        with mock.patch.object(docker, "runner", runner):
            self.move()
        self.assertEqual(seen, [])


class Settings(MoveTest):
    def test_marker(self):
        self.cut("kill", self.first("stop -t 60 hm-app"), lambda: move.move("app", yes=True))
        self.assertEqual(json.loads(old.cut_off("app").read_text()), {"running": ["hm-app", "hm-app-docker"], "stopping": ["hm-app"]})

    def first(self, words):
        self.cut(None, None, lambda: move.move("app", yes=True))
        at = next(n for n, s in enumerate(self.steps) if s.startswith(words))
        self.again()
        return at
