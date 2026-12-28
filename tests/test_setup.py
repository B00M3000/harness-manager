"""hm setup on a pretended machine: the files are in a temporary folder, sudo is left out, and systemctl,
useradd and dockerd are stand-ins. No test touches the real /etc."""
import contextlib
import io
import json
import os
import pwd
import signal
import subprocess
from unittest import mock

from hmlib import config, docker, migrations, move, setup
from hmlib.errors import HmError

from tests.fake import HmTest
from tests import test_move

UID, GID = os.getuid() or 1000, os.getgid() or 1000
OTHERS = "me:100000:65536\nyou:165536:65536\n"


def ids(text):
    """What Docker makes of the lines for hm-remap: {ID in a container: ID on the machine}."""
    found, at = {}, 0
    for line in text.splitlines():
        name, start, count = line.split(":")
        if name == "hm-remap":
            found |= {at + i: int(start) + i for i in range(int(count))}
            at += int(count)
    return found


class SubidText(HmTest):
    def test_projects_go_by_their_own_name(self):
        config.save(config.Project("app", str(self.folder("ws/app")), "node:24-trixie"))
        self.assertEqual(setup._shown(["hm-app", "hm-app-port-3000", "hm-other", "my-db"]), "app, hm-other, my-db")

    def test_new(self):
        self.assertEqual(setup.subid_text("", 1000, 1000000), "hm-remap:1000000:1000\nhm-remap:1000:1\nhm-remap:1001001:64535\n")

    def test_the_map(self):
        for owner in (1000, 1234, 501, 70000):
            for old in ("", OTHERS, "x:1000000:65536\n"):
                got = ids(setup.subid_text(old, owner, 1000000))
                self.assertEqual(sorted(got), list(range(65536)))
                self.assertEqual(got[1000], owner)
                self.assertEqual(len(set(got.values())), 65536)   # the kernel refuses an ID that is used twice
                self.assertNotIn(0, got.values())
                self.assertGreater(min(set(got.values()) - {owner}), 999999)

    def test_keeps_other_lines(self):
        for old in (OTHERS, OTHERS.rstrip("\n"), "# note\n\nodd line\n" + OTHERS):
            new = setup.subid_text(old, 1000, 1000000)
            self.assertTrue(new.startswith(old))
            self.assertEqual(new.count("hm-remap:"), 3)

    def test_again_changes_nothing(self):
        new = setup.subid_text(OTHERS, 1000, 1000000)
        self.assertEqual(setup.subid_text(new, 1000, 1000000), new)
        self.assertEqual(setup.subid_text(new, 1000, 5000000), new)   # another base would hide every project

    def test_moves_the_base(self):
        for line, base in (("x:1000000:65536", 1065536), ("x:1065535:1", 1065536), ("x:1065536:1", 1000000), ("x:999999:1", 1000000),
                           ("x:900000:200000", 1131072), ("x:1000000:65536\ny:1065536:65536", 1131072)):
            with self.subTest(line):
                self.assertIn(f"hm-remap:{base}:1000\n", setup.subid_text(line + "\n", 1000, 1000000))
        # The owner's own ID can be up there, from a company's directory.
        self.assertIn("hm-remap:1065536:1000\n", setup.subid_text("", 1000500, 1000000))
        with self.assertRaisesRegex(HmError, "No free range"):
            setup.subid_text("x:1000000:4294967295\n", 1000, 1000000)

    def test_replaces_half_or_wrong_lines(self):
        for old in ("hm-remap:1000000:1000\n", "hm-remap:100000:65536\n", "hm-remap:1000:1\nhm-remap:1000000:1000\nhm-remap:1001001:64535\n"):
            self.assertEqual(setup.subid_text(old, 1000, 1000000), setup.subid_text("", 1000, 1000000))

    def test_someone_else_has_it(self):
        with self.assertRaisesRegex(HmError, "Only one person"):
            setup.subid_text(setup.subid_text("", 1000, 1000000), 1001, 1000000)


class DaemonJson(HmTest):
    def test_new(self):
        for old in ("", "{}", " \n"):
            self.assertEqual(json.loads(setup.daemon_json(old)),
                             {"userns-remap": "hm-remap", "live-restore": True, "features": {"containerd-snapshotter": False}})

    def test_merges(self):
        old = '{"log-driver": "local", "features": {"cdi": true, "containerd-snapshotter": true}, "live-restore": false}'
        self.assertEqual(json.loads(setup.daemon_json(old)), {
            "log-driver": "local", "features": {"cdi": True, "containerd-snapshotter": False}, "live-restore": True, "userns-remap": "hm-remap"})

    def test_again_changes_nothing(self):
        new = setup.daemon_json('{"dns": ["1.1.1.1"]}')
        self.assertEqual(setup.daemon_json(new), new)
        odd = json.dumps(json.loads(new))   # the same settings, written in another way
        self.assertEqual(setup.daemon_json(odd), odd)

    def test_refuses(self):
        for old, why in (("{", "not valid JSON"), ("[]", "does not look like"), ('{"features": 1}', "does not look like"),
                         ('{"userns-remap": "default"}', "in its own way")):
            with self.assertRaisesRegex(HmError, why):
                setup.daemon_json(old)


class Machine(HmTest):
    """A machine with Docker, where the user is in the docker group."""

    def setUp(self):
        super().setUp()
        self.etc = self.home.parent / "etc"
        (self.etc / "docker").mkdir(parents=True)
        self.daemon, self.before = self.etc / "docker/daemon.json", self.etc / "docker/daemon.json.before-hm"
        for name in ("subuid", "subgid"):
            (self.etc / name).write_text(OTHERS)
        self.docker.info["SecurityOptions"] = ["name=apparmor"]
        self.sudo, self.user, self.accepts, self.starts, self.out = [], False, lambda data: True, lambda data: True, io.StringIO()
        self.docker_works = True
        for target, name, value in (
                (setup, "SUBUID", str(self.etc / "subuid")), (setup, "SUBGID", str(self.etc / "subgid")), (setup, "DAEMON", str(self.daemon)),
                (setup, "BEFORE", str(self.before)), (setup, "runner", self.runner), (setup, "_systemd", lambda: True),
                (setup, "_has_user", lambda: self.user), (setup, "_members", lambda group: [pwd.getpwuid(os.getuid()).pw_name]),
                (setup.shutil, "which", lambda name: "/usr/bin/" + name), (setup.time, "sleep", lambda s: None),
                (setup.os, "geteuid", lambda: UID), (docker, "join_group", lambda command: None)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def runner(self, argv, input=None, text=None, stdout=None):
        self.sudo.append(argv)
        args, code = [a for a in argv if a != "sudo"], 0
        if args[0] == "useradd":
            self.user = True
        elif args[0] == "dockerd":
            code = 0 if self.accepts(json.loads(open(args[-1]).read())) else 1
        elif args[0] == "systemctl" and args[1] == "restart":
            data = json.loads(self.daemon.read_text())
            self.docker_works = bool(self.starts(data))
            self.docker.rules = [] if self.docker_works else [(["version"], "", "Cannot connect", 1), (["info"], "", "Cannot connect", 1)]
            self.docker.info["SecurityOptions"] = ["name=apparmor"] + (["name=userns"] if data.get("userns-remap") else [])
        elif args[0] not in ("systemctl", "groupadd", "usermod", "curl") and args[:2] != ["sh", args[1] if "get-docker" in args[1] else ""]:
            self.assertTrue(all(a.startswith(str(self.etc)) for a in args[1:] if a.startswith("/")), args)
            return subprocess.run(args, input=input, text=text, stdout=stdout)
        return subprocess.CompletedProcess(argv, code, "")

    def files(self):
        return {f.name: f.read_text() for f in self.etc.rglob("*") if f.is_file()}

    def setup(self, *argv):
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            return setup.setup(list(argv))

    def restarts(self):
        return [" ".join(c) for c in self.sudo if "restart" in c]


class Setup(Machine):
    def test_changes_docker(self):
        self.daemon.write_text('{"dns": ["1.1.1.1"]}')
        self.daemon.chmod(0o600)
        self.setup("--yes")
        self.assertEqual(json.loads(self.daemon.read_text()), {
            "dns": ["1.1.1.1"], "userns-remap": "hm-remap", "live-restore": True, "features": {"containerd-snapshotter": False}})
        self.assertEqual(self.daemon.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.before.read_text(), '{"dns": ["1.1.1.1"]}')
        self.assertEqual(self.before.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.etc / "subuid").read_text(), OTHERS + f"hm-remap:1000000:1000\nhm-remap:{os.getuid()}:1\nhm-remap:1001001:64535\n")
        self.assertEqual((self.etc / "subgid").read_text(), OTHERS + f"hm-remap:1000000:1000\nhm-remap:{os.getgid()}:1\nhm-remap:1001001:64535\n")
        self.assertEqual(sorted(self.files()), ["daemon.json", "daemon.json.before-hm", "subgid", "subuid"])
        self.assertIn(["sudo", "useradd", "-r", "-U", "-s", "/usr/sbin/nologin", "hm-remap"], self.sudo)
        # systemd would refuse a fourth start within a minute.
        lines = [" ".join(c) for c in self.sudo]
        self.assertEqual(lines[lines.index("sudo systemctl restart docker") - 1], "sudo systemctl reset-failed docker.service")
        for text in ('+  "userns-remap": "hm-remap"', "+hm-remap:1000000:1000", "Docker restarts", "system user hm-remap"):
            self.assertIn(text, self.out.getvalue())
        self.assertEqual(migrations.layout(), migrations.current())

        self.assertEqual(setup.docker_plan(), [])
        done, self.sudo = self.files(), []
        self.setup()   # asks nothing, so it needs no terminal
        setup.change_docker()
        self.assertEqual((self.files(), self.restarts()), (done, []))

    def test_asks(self):
        before = self.files()
        with self.assertRaisesRegex(HmError, "nothing was changed"):
            self.setup()
        with mock.patch("sys.stdin", mock.Mock(isatty=lambda: True, readline=lambda: "\n")), self.assertRaisesRegex(HmError, "Docker.s settings were not changed.*hm setup"):
            self.setup()
        self.assertEqual(self.files(), before)
        self.assertFalse([c for c in self.sudo if c[0] == "sudo"])

    def test_same_base_in_both_files(self):
        (self.etc / "subgid").write_text("x:1000000:65536\n")
        self.setup("--yes")
        for name in ("subuid", "subgid"):
            self.assertIn("hm-remap:1065536:1000\n", (self.etc / name).read_text())

    def test_useradd_writes_to_the_files_too(self):
        real = self.runner

        def runner(argv, **kw):
            if "useradd" in argv:
                with open(self.etc / "subuid", "a") as f:
                    f.write("hm-remap:231072:65536\n")
            return real(argv, **kw)
        with mock.patch.object(setup, "runner", runner):
            self.setup("--yes")
        self.assertEqual((self.etc / "subuid").read_text().count("hm-remap:"), 3)

    def test_other_containers(self):
        self.docker.containers |= {"db": {"State": "running", "Labels": {}}, "idle": {"State": "exited", "Labels": {}},
                                   "hm-old": {"State": "running", "Labels": {"com.docker.compose.project": "hm-old"}}}
        with self.assertRaisesRegex(HmError, "older hm"):   # hm update first, or its logins would be hidden
            self.setup("--yes")
        self.assertFalse(self.restarts())
        del self.docker.containers["hm-old"]
        with self.assertRaisesRegex(HmError, "nothing was changed"):
            self.setup()
        self.assertIn("DISAPPEAR FROM DOCKER THIS WAY: db, idle", self.out.getvalue())
        self.assertFalse(self.docker.find("stop"))
        self.setup("--yes")
        self.assertEqual(self.docker.containers["db"]["State"], "exited")   # with live-restore it would run on, unseen
        self.assertFalse(self.docker.find("rm"))

    def test_docker_does_not_start(self):
        self.docker.containers["db"] = {"State": "running", "Labels": {}}
        for old in ('{"dns": ["1.1.1.1"]}', None):
            with self.subTest(old=old):
                self.daemon.write_text(old) if old else self.daemon.unlink()
                self.starts = lambda data: "userns-remap" not in data
                with self.assertRaisesRegex(HmError, "previous ones are back and Docker runs"):
                    self.setup("--yes")
                self.assertEqual(json.loads(self.daemon.read_text()), json.loads(old or "{}"))
                self.assertEqual(len(self.restarts()), 2)
                self.assertEqual(self.docker.containers["db"]["State"], "running")
                self.assertTrue(setup.docker_plan())
                self.sudo = []
        self.starts = lambda data: True
        self.setup("--yes")   # and later it works
        self.assertEqual(setup.docker_plan(), [])

    def test_a_lost_connection_puts_the_settings_back(self):
        """SIGHUP while hm waits for Docker, as when SSH drops. A second one must not stop the way back."""
        real, before = setup._restart_docker, [signal.getsignal(s) for s in (signal.SIGHUP, signal.SIGTERM)]
        for undo in (False, True):
            for number in (signal.SIGHUP, signal.SIGTERM):
                with self.subTest(undo=undo, number=number):
                    self.docker.containers["db"] = {"State": "running", "Labels": {}}
                    was = self.daemon.read_text() if self.daemon.exists() else "{}\n"

                    def restart():
                        os.kill(os.getpid(), number)
                        return real()
                    with mock.patch.object(setup, "_restart_docker", restart), self.assertRaisesRegex(HmError, "interrupted.*previous ones are back"):
                        self.setup("--yes", *(["--undo"] if undo else []))
                    self.assertEqual(self.daemon.read_text(), was)
                    self.assertEqual(self.docker.containers["db"]["State"], "running")
                    self.assertEqual([signal.getsignal(s) for s in (signal.SIGHUP, signal.SIGTERM)], before)
            self.setup("--yes")

    def test_names_the_way_back_when_docker_is_down(self):
        self.setup("--yes")
        self.docker.rules = [(["version"], "", "Cannot connect", 1), (["info"], "", "Cannot connect", 1)]
        with self.assertRaisesRegex(HmError, "hm setup --undo"):
            self.setup("--yes")
        self.daemon.write_text("{}")
        with self.assertRaisesRegex(HmError, "Cannot reach Docker"):
            self.setup("--yes")

    def test_docker_ignores_the_settings(self):
        """It answers, but does not remap: another daemon.json, for example of a Docker from snap."""
        with mock.patch.object(docker, "remapped", lambda info: False), self.assertRaisesRegex(HmError, "previous ones are back"):
            self.setup("--yes")
        self.assertEqual(self.daemon.read_text(), "{}\n")

    def test_docker_never_comes_back(self):
        self.starts = lambda data: False
        with self.assertRaisesRegex(HmError, "does not answer.*journalctl"):
            self.setup("--yes")
        self.assertNotIn("userns-remap", self.daemon.read_text())

    def test_docker_rejects_the_settings(self):
        self.accepts = lambda data: False
        with self.assertRaisesRegex(HmError, "does not accept"):
            self.setup("--yes")
        self.assertFalse(self.daemon.exists())
        self.assertFalse(self.restarts())
        self.assertFalse(list(self.etc.rglob("*.hm-new")))

    def test_cut_off_before_the_restart(self):
        self.daemon.write_text('{"dns": ["1.1.1.1"]}')
        with mock.patch.object(setup, "_restart_docker", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.setup("--yes")
        self.assertIn("hm-remap", self.daemon.read_text())
        self.assertTrue(setup.docker_plan())
        self.setup("--yes")
        self.assertEqual(self.before.read_text(), '{"dns": ["1.1.1.1"]}')   # not a copy of hm's own settings
        self.assertEqual(setup.docker_plan(), [])

    def test_refuses(self):
        self.docker.info["SecurityOptions"] = ["name=rootless"]
        with self.assertRaisesRegex(HmError, "rootless"):
            self.setup("--yes")
        with mock.patch.object(setup.os, "geteuid", lambda: 0), self.assertRaisesRegex(HmError, "not with sudo"):
            self.setup("--yes")
        self.assertFalse(self.restarts())


class InstallDocker(Machine):
    def test_missing_docker(self):
        with mock.patch.object(setup.shutil, "which", lambda name: None), mock.patch.object(setup, "_members", lambda group: []):
            with self.assertRaisesRegex(HmError, "nothing was changed"):
                self.setup()
            self.assertFalse([c for c in self.sudo if c[0] == "sudo"])
            self.assertIn("docker group. Its members can do anything on this machine, like root", self.out.getvalue())
            self.setup("--yes")
        lines = [" ".join(c) for c in self.sudo if "is-active" not in c]
        self.assertTrue(lines[0].startswith("curl -fsSL https://get.docker.com -o "), lines)
        self.assertRegex(lines[1], "^sudo sh .*get-docker.sh$")
        self.assertIn(f"sudo usermod -aG docker {pwd.getpwuid(os.getuid()).pw_name}", lines)

    def test_working_docker_is_left_alone(self):
        self.setup("--yes")
        self.assertFalse([c for c in self.sudo if {"groupadd", "usermod", "curl", "enable"} & set(c)])


class Undo(Machine):
    def test_undo(self):
        self.daemon.write_text('{"dns": ["1.1.1.1"]}')
        self.setup("--yes")
        subids = (self.etc / "subuid").read_text()
        self.docker.containers["hm-app"] = {"State": "running", "Labels": {"hm.project": "app"}}
        with self.assertRaisesRegex(HmError, "nothing was changed"):
            self.setup("--undo")
        self.assertIn("hm-remap", self.daemon.read_text())
        self.setup("--undo", "--yes")
        self.assertEqual(self.daemon.read_text(), '{"dns": ["1.1.1.1"]}')
        self.assertFalse(self.before.exists())
        self.assertEqual(self.docker.containers["hm-app"]["State"], "exited")
        self.assertEqual((self.etc / "subuid").read_text(), subids)   # so that the next hm setup finds the same projects
        with self.assertRaisesRegex(HmError, "nothing to undo"):
            self.setup("--undo", "--yes")
        self.setup("--yes")
        self.assertEqual((self.etc / "subuid").read_text(), subids)
        self.assertEqual(self.before.read_text(), '{"dns": ["1.1.1.1"]}')

    def test_cut_off_before_the_restart(self):
        for old in ('{"dns": ["1.1.1.1"]}', None):
            with self.subTest(old=old):
                self.daemon.write_text(old) if old else self.daemon.unlink()
                self.setup("--yes")
                with mock.patch.object(setup, "_restart_docker", side_effect=SystemExit), self.assertRaises(SystemExit):
                    self.setup("--undo", "--yes")
                self.assertNotIn("userns-remap", self.daemon.read_text())
                self.sudo = []
                self.setup("--undo", "--yes")
                self.assertEqual(len(self.restarts()), 1)
                self.assertFalse(docker.remapped(docker.info()))
                self.assertFalse(self.before.exists())

    def test_what_you_changed_since_then_stays(self):
        self.daemon.write_text('{"dns": ["1.1.1.1"]}')
        self.setup("--yes")
        self.daemon.write_text(json.dumps({**json.loads(self.daemon.read_text()), "dns": ["9.9.9.9"], "debug": True}))
        self.setup("--undo", "--yes")
        self.assertEqual(json.loads(self.daemon.read_text()), {"dns": ["9.9.9.9"], "debug": True})

    def test_docker_does_not_answer(self):
        self.setup("--yes")
        self.docker.rules = [(["ps"], "", "Cannot connect", 1)]
        self.setup("--undo", "--yes")
        self.assertIn("cannot see or stop", self.out.getvalue())
        self.assertNotIn("userns-remap", self.daemon.read_text())

    def test_there_was_no_file(self):
        self.setup("--yes")
        self.setup("--undo", "--yes")
        self.assertEqual(self.daemon.read_text(), "{}\n")

    def test_undo_fails(self):
        self.setup("--yes")
        self.starts = lambda data: "userns-remap" in data
        with self.assertRaisesRegex(HmError, "previous ones are back"):
            self.setup("--undo", "--yes")
        self.assertIn("hm-remap", self.daemon.read_text())
        self.assertTrue(self.before.exists())

    def test_backup_is_gone(self):
        self.setup("--yes")
        self.before.unlink()
        with self.assertRaisesRegex(HmError, "is gone"):
            self.setup("--undo", "--yes")

    def test_puts_the_old_projects_back(self):
        """As hm update --undo calls it. It may have been cut off after Docker was changed back."""
        move.old_dir().mkdir(parents=True)
        (move.old_dir() / "app.env").write_text("PROJECT_DIR=/x\n")
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            setup.undo(True)
        self.assertFalse(self.restarts())
        self.assertTrue((move.old_dir().parent.parent / "app.env").exists())
        self.assertFalse(move.moved())


class FromOldToNew(Machine):
    """hm update from 0.2 with the real move.py, setup.py and migrations.py. Docker shows other volumes and
    containers once it remaps users, as the real one does."""

    env, typical, tree = test_move.MoveTest.env, test_move.MoveTest.typical, test_move.MoveTest.tree

    def setUp(self):
        super().setUp()
        root = self.home.parent / "volumes"
        root.mkdir()
        self.docker = test_move.OldDocker(root)
        self.conf, self.data = config.paths()[:2]
        self.hidden = ({}, {})
        for patch in (mock.patch.object(docker, "runner", self.docker.runner), mock.patch.object(migrations, "IMAGES", 0)):
            patch.start()
            self.addCleanup(patch.stop)
        self.typical()

    def runner(self, argv, **kw):
        before = docker.remapped(self.docker.info)
        done = super().runner(argv, **kw)
        if docker.remapped(self.docker.info) != before:
            self.assertFalse([n for n, c in self.docker.containers.items() if c["State"] == "running"])
            self.hidden, (self.docker.containers, self.docker.volumes) = (self.docker.containers, self.docker.volumes), self.hidden
        return done

    def test_there_and_back_and_there(self):
        app = self.folder("ws/app")
        with self.assertRaisesRegex(HmError, "older hm"):
            self.setup("--yes")   # would hide the old logins
        steps = migrations.pending()
        self.assertIn("app", "\n".join(migrations.plan_lines(steps)))
        self.assertEqual(migrations.problems(steps[0], False), [])
        migrations.run_steps(steps)
        self.assertEqual((config.load("app").dir, migrations.layout(), setup.docker_plan()), (app, 3, []))
        self.assertNotIn("hm-accounts", self.docker.volumes)
        self.assertTrue((self.data / "accounts/claude/work/.credentials.json").exists())

        step, backup = migrations.last_step()
        self.docker.containers["hm-app"] = {"State": "running", "Labels": {"hm.project": "app"}}
        migrations.undo_step(step, backup)
        self.assertEqual((self.daemon.read_text(), migrations.layout()), ("{}\n", 2))
        self.assertFalse(self.before.exists())
        self.assertIn("hm-accounts", self.docker.volumes)
        self.assertTrue((self.conf / "app.env").exists())

        migrations.run_steps(migrations.pending())
        self.assertEqual((migrations.layout(), setup.docker_plan()), (3, []))
        self.assertIn("hm-app", self.docker.containers)

    def test_docker_does_not_start_with_the_new_settings(self):
        self.starts = lambda data: "userns-remap" not in data
        with self.assertRaisesRegex(HmError, "previous ones are back"):
            migrations.run_steps(migrations.pending())
        self.assertIn("hm-accounts", self.docker.volumes)
        self.starts = lambda data: True
        migrations.run_steps(migrations.pending())
        self.assertEqual(migrations.layout(), 3)

    def test_a_copy_fails(self):
        self.docker.break_copy = lambda volume, args, out: 1
        with self.assertRaisesRegex(HmError, "Nothing was moved"):
            migrations.run_steps(migrations.pending())
        self.assertFalse(self.restarts())
        self.assertFalse(self.daemon.exists())
        self.assertEqual(self.docker.containers["hm-app"]["State"], "running")
