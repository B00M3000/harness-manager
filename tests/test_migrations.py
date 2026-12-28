"""The layouts, the gate, and the steps, cut off at every point. move.py and setup.py are replaced by
small stand-ins here: they have their own tests, and the upgrade job in CI runs the real ones."""
import contextlib
import io
import json
import os
import subprocess
import tarfile
import types
import unittest
from unittest import mock

import hmlib
from hmlib import config, migrations, move, project, setup
from hmlib.setup import _daemon, _changes
from hmlib.errors import HmError
from tests.fake import HmTest

COMMANDS = ("init", "window", "enter", "shell", "run", "acp", "ls", "start", "stop", "restart", "rm", "port", "memory", "auth",
            "account", "accounts", "config", "tools", "up", "down", "build")


class Crash(BaseException):
    """The power goes out. Not an Exception, so nothing can catch it by accident."""


class World:
    """One machine: the old volumes, and Docker's settings. Every action can be the last one before a crash."""

    def __init__(self, test):
        self.test, self.count, self.crash_at = test, 0, None
        self.volumes = {"hm-accounts": "login"}
        self.busy, self.docker_error, self.accept = [], None, True
        self.daemon = test.home / "etc/daemon.json"
        self.daemon.parent.mkdir()
        self.daemon.write_text('{"old": true}')
        self.before = test.home / "etc/daemon.json.before-hm"
        self.remap(False)

    def tick(self):
        self.count += 1
        if self.count == self.crash_at:
            raise Crash

    def remap(self, on):
        options = ["name=seccomp"] + (["name=userns"] if on else [])
        self.test.docker.info["SecurityOptions"] = options

    @property
    def remapped(self):
        return "name=userns" in self.test.docker.info["SecurityOptions"]

    # --- hmlib.move

    def preview(self):
        return ["  app: carried over", "Not carried over:", "  Databases"], list(self.busy)

    def carry(self):
        moved, target = [], config.paths().data_dir / "accounts/claude/default/login"
        self.tick()
        if not self.remapped and not target.exists():
            config.write_private(target, self.volumes["hm-accounts"])
        for file in config.old_settings():
            self.tick()
            folder = file.read_text().partition("=")[2].strip()
            if not config.exists(file.stem):
                config.save(config.Project(file.stem, folder, "node:24-trixie"))
            moved.append(file.stem)
            self.tick()
            config.private_dir(move.old_dir())
            file.rename(move.old_dir() / file.name)
        self.tick()
        return moved

    # --- hmlib.setup

    def docker_plan(self):
        if self.docker_error:
            raise HmError(self.docker_error)
        return [] if self.remapped else ["  userns-remap is added", "  Docker restarts."]

    def change_docker(self):
        self.tick()
        if not self.remapped:
            if "userns-remap" not in self.daemon.read_text():   # as setup.py does: the first copy is the right one
                self.before.write_text(self.daemon.read_text())
            self.tick()
            self.daemon.write_text('{"old": true, "userns-remap": "hm-remap"}')
            self.tick()
            self.remap(self.accept)
        self.tick()

    def read(self, path):
        return open(path).read() if os.path.exists(path) else ""

    def sh(self, *args, **kw):
        assert args in (("sudo", "test", "yes"), ("sudo", "rm", "-f", str(self.before))), args
        self.tick()

    def undo(self, yes):
        assert yes is True, "the caller has asked already"
        self.tick()
        if self.remapped:
            self.daemon.write_text(self.before.read_text())
            self.tick()
            self.remap(False)
        self.tick()
        move.put_back()
        self.tick()


class MigrationTest(HmTest):
    """A home folder with nothing in it, and a World."""

    def setUp(self):
        super().setUp()
        self.world = World(self)
        self.docker.on("volume ls", out="")
        namespaces = self.home / "etc/max_user_namespaces"
        namespaces.write_text("1000\n")
        write = config.write_private

        def ticking(path, text):
            self.world.tick()
            write(path, text)
            self.world.tick()

        w = self.world
        setup = types.SimpleNamespace(docker_plan=w.docker_plan, change_docker=w.change_docker, undo=w.undo, _daemon=_daemon,
                                      _changes=_changes, _read=w.read, _sh=w.sh, USER="hm-remap", DAEMON=str(w.daemon), BEFORE=str(w.before))
        for patch in (mock.patch.object(hmlib, "setup", setup, create=True),
                      mock.patch.object(move, "preview", w.preview, create=True),
                      mock.patch.object(move, "carry", w.carry, create=True),
                      mock.patch.object(config, "write_private", ticking),
                      mock.patch.object(migrations, "SYSTEM_FILES", (w.daemon, self.home / "etc/missing")),
                      mock.patch.object(migrations, "USER_NAMESPACES", namespaces),
                      mock.patch.object(migrations, "IMAGES", 0),
                      mock.patch.object(migrations, "version", lambda: "0.3.0")):
            patch.start()
            self.addCleanup(patch.stop)

    @property
    def config_dir(self):
        return config.paths().config_dir

    def old_data(self):
        self.config_dir.mkdir(parents=True, exist_ok=True)
        (self.config_dir / "app.env").write_text(f"PROJECT_DIR={self.folder()}\n")

    def state(self):
        return json.loads(migrations.state_file().read_text())

    def forward(self, **kw):
        with contextlib.redirect_stderr(io.StringIO()):
            migrations.run_steps(migrations.pending(), **kw)

    def back(self):
        migrations.undo_step(*migrations.last_step())

    def assert_moved(self):
        self.assertEqual(migrations.layout(), migrations.current())
        self.assertEqual(migrations.pending(), [])
        migrations.gate("ls")
        self.assertNotIn("pending", self.state())
        self.assertEqual(config.load("app").dir, self.folder())
        self.assertEqual((config.paths().data_dir / "accounts/claude/default/login").read_text(), "login")
        self.assertTrue((move.old_dir() / "app.env").exists())
        self.assertTrue(self.world.remapped)
        # The backup has the state from before, however often it was cut off.
        backup = migrations.backups() / self.state()["history"][-1]["backup"]
        self.assertTrue(backup.name.startswith("2-"))
        self.assertEqual(backup.stat().st_mode & 0o777, 0o700)
        self.assertTrue((backup / "config/app.env").exists())
        self.assertEqual((backup / f"system{self.world.daemon}").read_text(), '{"old": true}')

    def assert_old(self):
        self.assertEqual(migrations.layout(), 2)
        self.assertNotIn("pending", self.state())
        self.assertTrue((self.config_dir / "app.env").exists())
        self.assertEqual(self.world.daemon.read_text(), '{"old": true}')
        self.assertFalse(self.world.remapped)
        with self.assertRaisesRegex(HmError, "from an older hm"):
            migrations.gate("ls")

    def snapshot(self):
        return {str(f.relative_to(self.home)): f.read_bytes() if f.is_file() else None for f in self.home.rglob("*")}


class LayoutTest(MigrationTest):
    def test_new_machine(self):
        self.assertIsNone(migrations.layout())
        self.assertEqual(migrations.pending(), [])
        migrations.gate("ls")
        migrations.start_new()
        self.assertEqual(self.state(), {"layout": 3, "hm": "0.3.0", "history": []})
        self.assertEqual(migrations.state_file().stat().st_mode & 0o777, 0o600)
        self.assertEqual(migrations.last_step(), (None, ""))   # nothing to take back

    def test_old_settings(self):
        self.old_data()
        self.assertEqual(migrations.layout(), 2)
        self.assertEqual([s.new for s in migrations.pending()], [3])
        with self.assertRaisesRegex(HmError, "hm update"):
            migrations.start_new()   # hm setup would hide the old volumes

    def test_old_logins_without_settings(self):
        self.docker.on("volume ls", out="hm-accounts\n")   # "hm up FOLDER" saved no settings
        self.assertEqual(migrations.layout(), 2)

    def test_docker_does_not_answer(self):
        self.docker.on("volume ls", err="Cannot connect", code=1)
        self.assertIsNone(migrations.layout())
        with self.assertRaises(HmError):   # it could have old logins, so do not call this machine new
            migrations.start_new()
        self.assertFalse(migrations.state_file().exists())

    def test_state_was_lost(self):
        config.save(config.Project("app", self.folder(), "node:24-trixie"))
        self.assertEqual(migrations.layout(), 3)

    def test_damaged_state(self):
        good = {"layout": 3, "hm": "", "history": []}
        entry = {"from": 2, "to": 3, "backup": "2-x"}
        for bad in ("", "[]", "3", "{}", '{"layout": "3"}', '{"layout": true}', '{"layout": 0}',
                    json.dumps({**good, "history": {}}), json.dumps({**good, "history": [1]}),
                    json.dumps({**good, "history": [{**entry, "backup": "../../etc"}]}),
                    json.dumps({**good, "pending": {"to": 3, "backup": "..", "done": {}}}),
                    json.dumps({**good, "pending": 1})):
            with self.subTest(bad):
                self.config_dir.mkdir(parents=True, exist_ok=True)
                migrations.state_file().write_text(bad)
                with self.assertRaisesRegex(HmError, "Cannot read"):
                    migrations.gate("ls")
                self.assertEqual(migrations.state_file().read_text(), bad)

    def test_damaged_state_has_a_copy(self):
        self.old_data()
        self.forward()
        migrations.state_file().write_text("{")
        with self.assertRaisesRegex(HmError, "state.json.bak") as e:
            migrations.gate("ls")
        copy = migrations.state_file().with_name("state.json.bak")
        self.assertIn(f"cp {copy} {migrations.state_file()}", str(e.exception))
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        # Both ways that the message names work.
        migrations.state_file().write_text(copy.read_text())
        if migrations.pending():
            self.forward()
        self.assert_moved()
        migrations.state_file().unlink()
        self.assertEqual(migrations.layout(), 3)

    def test_unknown_keys_and_the_version_are_kept(self):
        migrations.write_state({"layout": 3, "hm": "0.2.9", "history": [], "later": 1})
        migrations.note_version()
        self.assertEqual(self.state(), {"layout": 3, "hm": "0.3.0", "history": [], "later": 1})

    def test_layout_without_a_step(self):
        migrations.write_state({"layout": 1, "history": []})
        with self.assertRaisesRegex(HmError, "does not know how"):
            migrations.pending()


class GateTest(MigrationTest):
    def check(self, wanted):
        """Every command is stopped, with one message, no output and no change."""
        before = self.snapshot()
        for command in COMMANDS:
            out = io.StringIO()
            with self.subTest(command), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                with self.assertRaises(HmError) as e:
                    migrations.gate(command)
                self.assertEqual(str(e.exception), wanted)
                self.assertEqual(out.getvalue(), "")
        for command in ("update", "setup", "version", "help", "--version", None, "--help"):
            migrations.gate(command)
        self.assertEqual(self.snapshot(), before)

    def test_old_data(self):
        self.old_data()
        self.check("Your projects are from an older hm. Nothing is lost. Run: hm update")

    def test_newer_data(self):
        migrations.write_state({"layout": 9, "history": []})
        self.check("This hm is older than your data. Run: hm update")
        for refuses in (migrations.pending, migrations.last_step, migrations.start_new):
            with self.assertRaisesRegex(HmError, "older than your data"):
                refuses()

    def test_half_finished(self):
        self.old_data()
        self.world.crash_at = 8
        with self.assertRaises(Crash):
            self.forward()
        self.world.crash_at = None
        self.check("Your projects are from an older hm. Nothing is lost. Run: hm update")

    def test_acp_through_the_command_line(self):
        from hmlib import cli
        self.old_data()
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli.docker, "join_group"), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["acp", "app", "claude"]), 1)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("Run: hm update", err.getvalue())


class StepTest(MigrationTest):
    def setUp(self):
        super().setUp()
        self.old_data()

    def test_move(self):
        text = "\n".join(migrations.plan_lines(migrations.pending()))
        for words in ("0.2 to 0.3", "carried over", "Not carried over", "userns-remap", "Projects are stopped"):
            self.assertIn(words, text)
        self.assertFalse(migrations.state_file().exists())   # showing it changes nothing
        self.forward()
        self.assert_moved()
        self.assertEqual([(h["from"], h["to"], h["hm"]) for h in self.state()["history"]], [(2, 3, "0.3.0")])

    def test_crash_after_every_action(self):
        self.world.count = 0
        self.forward()
        actions = self.world.count
        self.assertGreater(actions, 15)
        for n in range(1, actions + 1):
            with self.subTest(f"action {n} of {actions}"):
                self.doCleanups()
                self.setUp()
                self.world.count, self.world.crash_at = 0, n
                with self.assertRaises(Crash):
                    self.forward()
                self.world.crash_at = None
                if migrations.pending():   # else the crash came right after the last write
                    self.forward()
                self.assert_moved()
                self.assertEqual(len(self.state()["history"]), 1)
                self.back()
                self.assert_old()

    def test_crash_in_undo_after_every_action(self):
        self.forward()
        self.world.count = 0
        self.back()
        actions = self.world.count
        for n in range(1, actions + 1):
            for then in ("undo", "update"):
                with self.subTest(f"action {n} of {actions}, then {then}"):
                    self.doCleanups()
                    self.setUp()
                    self.forward()
                    self.world.count, self.world.crash_at = 0, n
                    with self.assertRaises(Crash):
                        self.back()
                    self.world.crash_at = None
                    if then == "undo" and migrations.last_step()[0]:
                        self.back()
                        self.assert_old()
                    if migrations.pending():
                        self.forward()
                    self.assert_moved()
                    self.back()   # the history is still right
                    self.assert_old()
                    self.assertEqual(migrations.last_step(), (None, ""))

    def test_undo_of_a_cut_off_step(self):
        self.world.count, self.world.crash_at = 0, 9
        with self.assertRaises(Crash):
            self.forward()
        self.world.crash_at = None
        self.back()
        self.assert_old()
        self.assertEqual(self.state()["history"], [])
        self.forward()
        self.assert_moved()

    def test_undo_then_again(self):
        for _ in range(3):
            self.forward()
            self.assert_moved()
            self.back()
            self.assert_old()
            self.assertEqual(migrations.last_step(), (None, ""))
        self.assertEqual(len(list(migrations.backups().iterdir())), 3)
        self.assertTrue(config.exists("app"))   # changes made with 0.3 are kept for next time

    def test_verify_fails(self):
        self.world.accept = False   # Docker restarts, but without the map
        with self.assertRaisesRegex(HmError, "(?s)Not finished.*root in a container.*hm update --undo"):
            self.forward()
        self.assertEqual(self.state()["layout"], 2)
        self.assertEqual(self.state()["history"], [])
        with self.assertRaises(HmError):
            migrations.gate("run")
        self.world.accept = True
        self.forward()
        self.assert_moved()

    def test_running_tool(self):
        self.world.busy = ["claude in app"]
        before = self.snapshot()
        with self.assertRaisesRegex(HmError, "(?s)claude in app.*--stop-running.*Nothing was changed"):
            self.forward()
        self.assertEqual(self.snapshot(), before)
        self.forward(stop_running=True)
        self.world.busy = []
        with mock.patch.object(project, "sessions", return_value=["bash", "claude@work"]):
            bad = migrations.undo_problems(*migrations.last_step(), stop_running=False)
            self.assertIn("claude@work in app", bad[0])
            self.assertNotIn("bash", bad[0])
            self.assertEqual(migrations.undo_problems(*migrations.last_step(), stop_running=True), [])

    def test_things_in_the_way(self):
        def problem():
            return " ".join(migrations.problems(migrations.pending()[0], False))
        self.assertEqual(problem(), "")
        self.world.docker_error = "Docker already maps users."
        self.assertEqual(problem(), "Docker already maps users.")
        self.world.docker_error = None
        with mock.patch.object(migrations, "IMAGES", 1 << 62):
            self.assertIn("Too little disk space", problem())
        rows = [{"Name": "hm-accounts", "Size": "4000000TB"}, {"Name": "other", "Size": "1B"}]
        self.docker.on("system df", out=json.dumps(rows))
        self.assertIn("copying your logins", problem())
        self.docker.on("system df", out=json.dumps([{"Name": "hm-accounts", "Size": "1.5kB"}, {"Name": "hm-app_git-auth", "Size": "0B"}, rows[1]]))
        self.assertEqual(migrations._old_logins_size(), 1500)
        for text in ("0\n", None):
            migrations.USER_NAMESPACES.unlink() if text is None else migrations.USER_NAMESPACES.write_text(text)
            self.assertIn("user namespaces", problem())

    def test_undo_leaves_docker_changed(self):
        self.forward()
        with mock.patch.object(hmlib.setup, "undo"), self.assertRaisesRegex(HmError, "systemctl restart docker"):
            self.back()
        self.assertEqual(self.state()["layout"], 2)
        self.back()   # goes on
        self.assert_old()

    def test_backup_is_gone(self):
        self.forward()
        step, backup = migrations.last_step()
        (migrations.backups() / backup).rename(self.home / "elsewhere")
        self.assertIn("is gone", migrations.undo_problems(step, backup, False)[0])


class LaterStepTest(MigrationTest):
    """A made-up step to layout 4, as a later release would add it."""

    def setUp(self):
        super().setUp()
        self.old_data()
        self.ok, self.undoable = True, True

        def run(ctx):
            for p in config.all_projects():
                ctx.keep(config.settings_file(p.name))
                p.extra["four"] = True
                config.save(p)

        def undo(ctx):
            for p in config.all_projects():
                p.extra.pop("four", None)
                config.save(p)

        step = migrations.Step(3, 4, "Add a four", restarts=False, old_hm="0.3.7", plan=lambda ctx: ["Every project gets a four."],
                               check=lambda ctx: [], run=run, undo=undo, verify=lambda ctx: [] if self.ok else ["no four"])
        self.step = step
        patch = mock.patch.object(migrations, "STEPS", [*migrations.STEPS, step])
        patch.start()
        self.addCleanup(patch.stop)

    def test_skips_a_version(self):
        self.assertEqual([s.new for s in migrations.pending()], [3, 4])
        text = "\n".join(migrations.plan_lines(migrations.pending()))
        self.assertIn("Step 1 of 2", text)
        self.assertIn("Projects keep running.", text)
        self.forward()
        self.assert_moved_to_4()

    def assert_moved_to_4(self):
        self.assertEqual(self.state()["layout"], 4)
        self.assertEqual([h["to"] for h in self.state()["history"]], [3, 4])
        self.assertTrue(config.load("app").extra["four"])

    def test_crash_after_every_action(self):
        self.world.count = 0
        self.forward()
        actions = self.world.count
        for n in range(1, actions + 1):
            with self.subTest(f"action {n} of {actions}"):
                self.doCleanups()
                self.setUp()
                self.world.count, self.world.crash_at = 0, n
                with self.assertRaises(Crash):
                    self.forward()
                self.world.crash_at = None
                if migrations.pending():
                    self.forward()
                self.assert_moved_to_4()

    def test_second_step_fails(self):
        self.ok = False
        with self.assertRaisesRegex(HmError, "no four"):
            self.forward()
        self.assertEqual(self.state()["layout"], 3)   # the first one counts
        self.ok = True
        self.assertEqual([s.new for s in migrations.pending()], [4])
        self.forward()
        self.assert_moved_to_4()

    def test_undo_both(self):
        self.forward()
        self.back()
        self.assertEqual(self.state()["layout"], 3)
        self.assertNotIn("four", config.load("app").extra)
        self.back()
        self.assert_old()
        self.assertEqual(migrations.last_step(), (None, ""))
        self.forward()
        self.assertEqual(self.state()["layout"], 4)

    def test_step_that_cannot_be_undone(self):
        self.forward()
        self.step.undo = None
        self.assertIn("cannot be taken back", migrations.undo_problems(*migrations.last_step(), False)[0])


class RealModulesTest(HmTest):
    """The same with the real move.py and setup.py. sudo is left out: the commands after it run on files in
    the test's folder, and what a container does to a volume runs in a folder."""

    def setUp(self):
        super().setUp()
        self.count, self.crash_at, self.has_user = 0, None, False
        self.useradd_fails, self.sudo_works, self.docker_dies = False, True, False
        self.etc = self.home / "etc"
        self.etc.mkdir()
        (self.etc / "daemon.json").write_text('{"log-driver": "local"}\n')
        (self.etc / "subuid").write_text("someone:100000:65536\n")
        (self.etc / "subgid").write_text("someone:100000:65536\n")
        self.volume = self.home / "volumes"
        for path, text in (("hm-accounts/claude/work/.credentials.json", "login"), ("hm-app_git-auth/git/config", "[user]")):
            (self.volume / path).parent.mkdir(parents=True)
            (self.volume / path).write_text(text)
        self.folder()
        self.settings = config.paths().config_dir
        self.settings.mkdir(parents=True)
        (self.settings / "app.env").write_text(f"PROJECT_DIR={self.folder()}\nHM_PORTS=3000\n")
        old = {"com.docker.compose.project": "hm-app"}
        self.docker.containers["hm-app"] = {"State": "running", "Labels": old, "Args": []}
        self.docker.volumes = {name.name: {} for name in self.volume.iterdir()}
        self.docker.info["SecurityOptions"] = ["name=seccomp"]
        self.other_side = {}, {}   # containers and volumes that Docker shows with the other settings
        etc, write = self.etc, config.write_private

        def ticking(path, text):
            self.tick()
            write(path, text)

        for patch in (mock.patch.object(setup, "SUBUID", str(etc / "subuid")), mock.patch.object(setup, "SUBGID", str(etc / "subgid")),
                      mock.patch.object(setup, "DAEMON", str(etc / "daemon.json")), mock.patch.object(setup, "BEFORE", str(etc / "before")),
                      mock.patch.object(setup, "runner", self.system), mock.patch.object(setup, "_systemd", lambda: True),
                      mock.patch.object(setup, "_has_user", lambda: self.has_user), mock.patch.object(config, "write_private", ticking),
                      mock.patch.object(migrations.docker, "runner", self.docker_command), mock.patch.object(migrations, "IMAGES", 0),
                      mock.patch.object(migrations, "SYSTEM_FILES", tuple(etc / n for n in ("daemon.json", "subuid", "subgid")))):
            patch.start()
            self.addCleanup(patch.stop)

    def tick(self):
        self.count += 1
        if self.count == self.crash_at:
            raise Crash

    @property
    def remapped(self):
        return "name=userns" in self.docker.info["SecurityOptions"]

    def as_root(self, file):
        mode = os.stat(file).st_mode
        os.chmod(file, 0o600)
        try:
            with open(file) as f:
                return f.read()
        finally:
            os.chmod(file, mode)

    def system(self, args, **kw):
        self.tick()
        args = args[1:] if args[0] == "sudo" else args
        if args[0] == "useradd":
            self.has_user = True
            if self.useradd_fails:
                return subprocess.CompletedProcess(args, 1, "", "")
        elif args[0] == "test":
            return subprocess.CompletedProcess(args, 0 if self.sudo_works else 1, "", "")
        elif args[0] == "systemctl" and "restart" in args:
            on = "userns-remap" in self.as_root(self.etc / "daemon.json")
            if on != self.remapped:
                here = self.docker.containers, self.docker.volumes
                (self.docker.containers, self.docker.volumes), self.other_side = self.other_side, here
                self.docker.info["SecurityOptions"] = ["name=userns"] if on else ["name=seccomp"]
        elif args[0] == "cat":
            return subprocess.CompletedProcess(args, 0, self.as_root(args[1]), "")
        elif args[0] in ("mkdir", "sh", "chmod", "mv", "rm"):
            self.assertTrue(any(str(self.etc) in a for a in args), args)
            return subprocess.run(args, **kw)
        else:
            self.assertIn(args[0], ("systemctl", "dockerd"))
        return subprocess.CompletedProcess(args, 0, "", "")

    def docker_command(self, argv, stdout=None, **kw):
        self.tick()
        if self.docker_dies and self.remapped:   # it does not start with hm's settings any more
            return subprocess.CompletedProcess(argv, 1, b"", b"Cannot connect to the Docker daemon")
        if argv[1] == "run":
            name = argv[argv.index("-v") + 1].partition(":")[0]
            self.assertIn(name, self.docker.volumes)
            self.docker.calls.append(argv[1:])
            return subprocess.run(argv[argv.index(move.IMAGE) + 1:], cwd=self.volume / name, stdout=stdout)
        return self.docker.runner(argv, stdout=stdout, **kw)

    def forward(self):
        steps = migrations.pending()
        said = io.StringIO()
        with contextlib.redirect_stderr(said), contextlib.redirect_stdout(said):
            migrations.run_steps(steps)
        return said.getvalue()

    def back(self):
        said = io.StringIO()
        with contextlib.redirect_stderr(said), contextlib.redirect_stdout(said):
            migrations.undo_step(*migrations.last_step())
        return said.getvalue()

    def assert_moved(self):
        self.assertEqual((migrations.layout(), migrations.pending()), (3, []))
        self.assertTrue(self.remapped)
        self.assertEqual(config.load("app").ports, [3000])
        data = config.paths().data_dir
        self.assertEqual((data / "accounts/claude/work/.credentials.json").read_text(), "login")
        self.assertTrue((data / "moving/app.tar").exists())
        self.assertTrue((self.volume / "hm-accounts/claude/work/.credentials.json").exists())
        self.assertIn("hm-app", self.other_side[0])   # the old container is still there

    def assert_old(self):
        self.assertEqual(migrations.layout(), 2)
        self.assertFalse(self.remapped)
        self.assertEqual((self.etc / "daemon.json").read_text(), '{"log-driver": "local"}\n')
        self.assertTrue((self.settings / "app.env").exists())
        self.assertIn("hm-accounts", self.docker.volumes)

    def test_plan_changes_nothing(self):
        def snapshot():
            return {str(f): f.read_bytes() if f.is_file() else None for f in self.home.rglob("*")}
        before = snapshot()
        text = "\n".join(migrations.plan_lines(migrations.pending()))
        self.assertEqual(migrations.problems(migrations.pending()[0], False), [])
        for words in ("Not carried over", "userns-remap", "claude", "Docker restarts"):
            self.assertIn(words.lower(), text.lower())
        self.assertEqual(snapshot(), before)
        self.docker.on("top hm-app", out="PID COMMAND\n7 claude --continue\n")
        self.assertIn("claude in app", migrations.problems(migrations.pending()[0], False)[0])

    def test_crash_after_every_action(self):
        self.count = 0
        self.forward()
        self.assert_moved()
        actions = self.count
        for n in range(1, actions + 1):
            with self.subTest(f"action {n} of {actions}"):
                self.doCleanups()
                self.setUp()
                self.count, self.crash_at = 0, n
                with self.assertRaises(Crash):
                    self.forward()
                self.crash_at = None
                if migrations.pending():
                    self.forward()
                self.assert_moved()
                self.back()
                self.assert_old()
                self.forward()
                self.assert_moved()

    def test_crash_in_undo_after_every_action(self):
        self.forward()
        self.count = 0
        self.back()
        self.assert_old()
        actions = self.count
        for n in range(1, actions + 1):
            with self.subTest(f"action {n} of {actions}"):
                self.doCleanups()
                self.setUp()
                self.forward()
                self.count, self.crash_at = 0, n
                with self.assertRaises(Crash):
                    self.back()
                self.crash_at = None
                if migrations.last_step()[0]:
                    self.back()   # also when it was cut off between the old file and the restart
                self.assert_old()
                self.forward()
                self.assert_moved()

    # --- 0.3, back to 0.2, and 0.3 again

    LOGIN = "claude/work/.credentials.json"

    def accounts(self, path):
        return config.paths().data_dir / "accounts" / path

    def start(self):
        """What the first start in 0.3 leaves: a container, and no Git tar."""
        self.docker.containers["hm-app"] = {"State": "running", "Labels": {"hm.project": "app"}, "Args": []}
        move.git_tar("app").unlink()

    def in_02(self, **settings):
        values = {"PROJECT_DIR": self.folder(), "HM_PORTS": "3000", **settings}
        (self.settings / "app.env").write_text("".join(f"{k}={v}\n" for k, v in values.items()))

    def test_round_trip(self):
        self.forward()
        self.start()
        self.back()
        self.assert_old()
        self.in_02(HM_PORTS="3000 4000", HM_PACKAGES="ffmpeg", HM_MEM="4g", DOCKER_MEM="4g", HM_BASE_IMAGE="debian:13")
        (self.volume / "hm-accounts" / self.LOGIN).write_text("renewed")
        (self.volume / "hm-accounts/claude/work/history.jsonl").write_text("new in 0.2")
        (self.volume / "hm-app_git-auth/git/config").write_text("[user]\n\tname = New\n")
        text = "\n".join(migrations.plan_lines(migrations.pending()))
        self.assertIn("app, changed in 0.2: image debian:13, memory 8g, ports 3000 4000, packages ffmpeg", text)
        self.assertIn("Git logins and settings of a project come from 0.2", text)
        said = self.forward()
        self.assertEqual(self.accounts(self.LOGIN).read_text(), "renewed")
        self.assertEqual(self.accounts("claude/work/history.jsonl").read_text(), "new in 0.2")
        p = config.load("app")
        self.assertEqual((p.ports, p.packages, p.memory), ([3000, 4000], ["ffmpeg"], "8g"))
        self.assertTrue(self.docker.find("update"))   # the container has the new cap too
        # A container that exists keeps its image, and the owner reads that.
        self.assertEqual(p.image, "node:24-trixie")
        self.assertIn("Not used from hm 0.2: image debian:13", said)
        with tarfile.open(move.git_tar("app")) as tar:
            self.assertIn(b"New", tar.extractfile("./git/config").read())
        self.assertTrue(project._unfinished(p).exists())   # so the next start unpacks it and installs ffmpeg
        # What was replaced is in the backup.
        backup = migrations.backups() / migrations.last_step()[1]
        self.assertEqual((backup / "replaced" / self.LOGIN).read_text(), "login")
        self.assertFalse((backup / "from-0.2").exists())

    def test_round_trip_with_changes_in_03_only(self):
        self.forward()
        self.start()
        self.accounts(self.LOGIN).write_text("renewed in 0.3")
        p = config.load("app")
        p.ports, p.packages = [5000], ["vim"]
        config.save(p)
        for _ in range(2):
            self.back()
            text = "\n".join(migrations.plan_lines(migrations.pending()))
            self.assertIn("app stays as it is in 0.3: ports 5000, packages vim. NOT USED FROM 0.2: ports 3000, packages none", text)
            said = self.forward()
            self.assertEqual(self.accounts(self.LOGIN).read_text(), "renewed in 0.3")
            self.assertEqual((config.load("app").ports, config.load("app").packages), ([5000], ["vim"]))
            self.assertFalse(move.git_tar("app").exists())   # 0.2 did not change it, so the project's own is right
            self.assertNotIn("from-0.2", said)

    def test_round_trip_with_changes_on_both_sides(self):
        self.forward()
        self.start()
        self.accounts(self.LOGIN).write_text("renewed in 0.3")
        p = config.load("app")
        p.ports = [5000]
        config.save(p)
        self.back()
        self.forward()   # an uneventful round first: hm must still know what 0.3 changed
        self.back()
        (self.volume / "hm-accounts" / self.LOGIN).write_text("renewed in 0.2")
        self.in_02(HM_PORTS="4000")
        said = self.forward()
        self.assertEqual(self.accounts(self.LOGIN).read_text(), "renewed in 0.3")
        self.assertEqual(config.load("app").ports, [5000])
        self.assertIn(self.LOGIN, said)
        self.assertIn("ports 5000. Not used from hm 0.2: ports 4000", said)
        backup = migrations.backups() / migrations.last_step()[1]
        self.assertIn(str(backup / "from-0.2"), said)
        spare = backup / "from-0.2" / self.LOGIN
        self.assertEqual(spare.read_text(), "renewed in 0.2")
        self.assertEqual(spare.parent.stat().st_mode & 0o777, 0o700)

    @unittest.skipIf(os.getuid() == 0, "root can read everything")
    def test_round_trip_with_a_file_of_root(self):
        self.forward()
        self.start()
        self.accounts(self.LOGIN).chmod(0)
        self.back()
        (self.volume / "hm-accounts" / self.LOGIN).write_text("renewed")
        self.assertIn(self.LOGIN, self.forward())
        self.accounts(self.LOGIN).chmod(0o600)
        self.assertEqual(self.accounts(self.LOGIN).read_text(), "login")

    def test_round_trip_does_not_follow_a_link_out(self):
        self.forward()
        self.start()
        outside = self.home / "outside"
        outside.mkdir()
        (outside / ".credentials.json").write_text("login")
        folder = self.accounts("claude/work")
        folder.rename(self.home / "elsewhere")
        folder.symlink_to(outside)
        self.back()
        (self.volume / "hm-accounts" / self.LOGIN).write_text("renewed")
        said = self.forward()
        self.assertEqual((outside / ".credentials.json").read_text(), "login")
        self.assertIn(self.LOGIN, said)

    def test_round_trip_cut_off_after_every_action(self):
        def prepare():
            self.forward()
            self.start()
            self.accounts("claude/work/both").write_text("0.3")
            self.back()
            self.in_02(HM_PORTS="4000", HM_PACKAGES="ffmpeg")
            (self.volume / "hm-accounts" / self.LOGIN).write_text("renewed")
            (self.volume / "hm-accounts/claude/work/both").write_text("0.2")
            (self.volume / "hm-app_git-auth/git/config").write_text("new")
            self.count = 0

        def check():
            self.assertEqual(self.accounts(self.LOGIN).read_text(), "renewed")
            self.assertEqual(self.accounts("claude/work/both").read_text(), "0.3")
            backup = migrations.backups() / migrations.last_step()[1]
            self.assertEqual((backup / "from-0.2/claude/work/both").read_text(), "0.2")
            self.assertEqual((backup / "replaced" / self.LOGIN).read_text(), "login")
            p = config.load("app")
            self.assertEqual((p.ports, p.packages), ([4000], ["ffmpeg"]))
            self.assertTrue(move.git_tar("app").exists())
            self.assertTrue(project._unfinished(p).exists())
            self.assertFalse(move._staged().exists())   # no copies of logins stay behind

        prepare()
        self.forward()
        check()
        actions = self.count
        for n in range(1, actions + 1):
            with self.subTest(f"action {n} of {actions}"):
                self.doCleanups()
                self.setUp()
                prepare()
                self.crash_at = n
                with self.assertRaises(Crash):
                    self.forward()
                self.crash_at = None
                if migrations.pending():
                    self.forward()
                check()

    def test_first_move_cut_off_then_back_in_02(self):
        """Nobody used 0.3 yet, so everything newer in 0.2 is right."""
        with mock.patch.object(setup, "change_docker", side_effect=HmError("no")), self.assertRaises(HmError):
            self.forward()
        self.back()
        (self.volume / "hm-accounts" / self.LOGIN).write_text("renewed")
        self.in_02(HM_PORTS="4000")
        self.forward()
        self.assertEqual(self.accounts(self.LOGIN).read_text(), "renewed")
        self.assertEqual(config.load("app").ports, [4000])

    # --- undo and Docker's settings

    def daemon(self):
        return json.loads((self.etc / "daemon.json").read_text())

    def test_undo_keeps_other_changes(self):
        self.forward()
        mine = {**self.daemon(), "data-root": "/data", "registry-mirrors": ["https://mirror.example.com"]}
        mine["features"]["other"] = True
        (self.etc / "daemon.json").write_text(json.dumps(mine))
        step, backup = migrations.last_step()
        text = "\n".join(step.undo_plan(migrations.Context(migrations.backups() / backup)))
        self.assertIn("userns-remap", text)   # the owner sees the change before the question
        self.back()
        self.assertFalse(self.remapped)
        self.assertEqual(self.daemon(), {"log-driver": "local", "data-root": "/data", "registry-mirrors": ["https://mirror.example.com"],
                                         "features": {"other": True}})
        self.assertEqual(json.loads((migrations.backups() / backup / "before-undo/daemon.json").read_text()), mine)

    def test_undo_text(self):
        now = {"userns-remap": "hm-remap", "live-restore": True, "features": {"containerd-snapshotter": False}}
        for old in ({}, {"live-restore": False}, {"features": {}}, {"features": {"containerd-snapshotter": True}}, {"userns-remap": ""}):
            self.assertEqual(json.loads(migrations._undo_text(json.dumps({**now, "x": 1}), json.dumps(old))), {"x": 1, **old})
            self.assertEqual(migrations._undo_text(json.dumps(now), json.dumps(old)), json.dumps(old))   # as it was written
        self.assertIsNone(migrations._undo_text(json.dumps(now), ""))
        self.assertIsNone(migrations._undo_text("{}", "{}"))

    @unittest.skipIf(os.getuid() == 0, "root can read everything")
    def test_settings_that_only_root_can_read(self):
        (self.etc / "daemon.json").chmod(0)
        self.assertEqual(migrations.problems(migrations.pending()[0], False), [])
        self.forward()
        self.assert_moved()
        copy = migrations.backups() / migrations.last_step()[1] / "system" / str(self.etc / "daemon.json").lstrip("/")
        self.assertEqual(copy.read_text(), '{"log-driver": "local"}\n')
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        with mock.patch.object(setup, "_read", side_effect=HmError("This failed: sudo cat")):   # then nothing is installed
            self.assertIn("sudo cat", migrations.undo_problems(*migrations.last_step(), True)[0])
            self.assertIn("sudo cat", " ".join(migrations._check_3(migrations.Context())))

    def test_undo_when_docker_does_not_start(self):
        self.forward()
        self.docker_dies = True
        step, backup = migrations.last_step()
        self.assertEqual(migrations.undo_problems(step, backup, False), [])
        self.assertIn("cannot see or stop", "\n".join(step.undo_plan(migrations.Context(migrations.backups() / backup))))
        self.back()
        self.assert_old()
        self.docker_dies = False
        self.forward()
        self.assert_moved()

    def test_undo_without_the_old_settings(self):
        self.forward()
        (self.etc / "before").unlink()
        text = migrations.undo_problems(*migrations.last_step(), True)[0]
        self.assertIn(f"system{self.etc}", text)
        self.assertEqual(migrations.layout(), 3)
        copy = migrations.backups() / migrations.last_step()[1] / "system" / str(self.etc / "daemon.json").lstrip("/")
        (self.etc / "before").write_text(copy.read_text())   # what the message says
        self.assertEqual(migrations.undo_problems(*migrations.last_step(), True), [])
        self.back()
        self.assert_old()

    def test_undo_when_docker_is_down_for_another_reason(self):
        self.forward()
        (self.etc / "daemon.json").write_text("{}")
        state = migrations.state_file().read_text()
        with mock.patch.object(migrations.docker, "info", side_effect=HmError("Cannot reach Docker")):
            self.assertIn("journalctl", migrations.undo_problems(*migrations.last_step(), True)[0])
        self.assertEqual(migrations.state_file().read_text(), state)

    # --- failing halfway

    def test_docker_change_fails(self):
        self.useradd_fails = True
        with self.assertRaisesRegex(HmError, "(?s)useradd.*old data is still there.*may be stopped.*: hm update\n.*hm update --undo"):
            self.forward()
        self.assertIn("old_hm", migrations.read_state()["pending"])
        self.back()
        self.assert_old()

    def test_interrupted(self):
        with mock.patch.object(setup, "change_docker", side_effect=KeyboardInterrupt), self.assertRaisesRegex(HmError, "(?s)Interrupted.*--undo"):
            self.forward()

    def test_wrong_password(self):
        self.sudo_works = False
        with self.assertRaisesRegex(HmError, "sudo does not work"):
            self.forward()
        self.assertEqual(self.docker.containers["hm-app"]["State"], "running")   # nothing was stopped or moved
        self.assertTrue((self.settings / "app.env").exists())

    def test_own_containers(self):
        self.docker.containers["prod-db"] = {"State": "running", "Labels": {}, "Args": []}
        self.forward()
        step, backup = migrations.last_step()
        self.assertIn("stay stopped: prod-db", "\n".join(step.undo_plan(migrations.Context(migrations.backups() / backup))))
        said = self.back()
        self.assertEqual(self.docker.containers["prod-db"]["State"], "exited")
        self.assertIn("docker start prod-db\n", said)

    def test_logins_made_in_a_shell(self):
        plan = "\n".join(migrations.plan_lines(migrations.pending()))
        self.assertNotIn("in a shell of", plan.split("Not carried over")[0])
        self.assertEqual(migrations._shell_login_lines(), [])
        self.docker.on("diff hm-app", out="C /home\nC /home/dev\nA /home/dev/.claude\nA /home/dev/.claude/.credentials.json\n")
        self.assertIn("only in the old container of app", "\n".join(migrations.plan_lines(migrations.pending())))


if __name__ == "__main__":
    unittest.main()
