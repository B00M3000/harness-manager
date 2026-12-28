import fcntl
import os
import subprocess
import stat
import threading
from unittest import mock

from hmlib import config, plan, project, ui
from hmlib.config import Project
from hmlib.errors import HmError
from tests.fake import HmTest


class ProjectTest(HmTest):
    def setUp(self):
        super().setUp()
        self.tools = self.stub("tools")
        profile = self.home / "profile"
        profile.touch()
        patch = mock.patch.object(project, "APPARMOR_PROFILE", str(profile))
        patch.start()
        self.addCleanup(patch.stop)
        self.p = Project("app", self.folder(), "node:24-trixie")
        config.save(self.p)

    def made(self, p=None):
        """A project that is up, with the calls so far forgotten."""
        project.create(p or self.p)
        self.docker.calls.clear()
        self.docker.inputs.clear()
        self.err.truncate(0)

    def setups(self):
        return [c for c in self.docker.find("exec") if c[-1] == "/opt/hm/setup.sh"]


class Create(ProjectTest):
    def test_create(self):
        project.create(self.p)
        self.tools.ensure_tools.assert_called_once()
        self.assertEqual(self.docker.containers["hm-app"]["State"], "running")
        self.assertEqual(set(self.docker.volumes), {"hm-app-home", "hm-app-docker"})
        self.assertEqual(set(self.docker.networks), {"hm-app"})
        self.assertEqual(self.docker.find("create"), [plan.create_args(self.p, project.this_host(self.docker.info))])
        order = [c[0] for c in self.docker.calls if c[0] in ("create", "start", "exec")]
        self.assertEqual(order[:2], ["create", "start"])
        self.assertEqual(len(self.setups()), 1)
        self.assertEqual(self.out.getvalue(), "")   # hm's messages never go to stdout
        self.assertNotIn("makes it again", self.err.getvalue())

    def test_refused_without_userns_remap(self):
        self.docker.info["SecurityOptions"].remove("name=userns")
        for p in (self.p, Project("plain", self.folder(), "node", docker=False), Project("iso", "", "node", isolated=True)):
            for start in (project.create, project.ensure_running):
                with self.subTest(p=p.name), self.assertRaisesRegex(HmError, "hm setup"):
                    start(p)
        self.assertEqual((self.docker.containers, self.docker.volumes, self.docker.networks), ({}, {}, {}))
        self.assertEqual(self.docker.find("create"), [])

    def test_apparmor_profile_is_needed_for_docker_inside(self):
        with mock.patch.object(project, "APPARMOR_PROFILE", "/nope"):
            with self.assertRaisesRegex(HmError, "AppArmor"):
                project.create(self.p)
            project.create(Project("plain", self.folder(), "node", docker=False))
            self.docker.info["SecurityOptions"].remove("name=apparmor")
            project.create(self.p)
        self.assertNotIn("apparmor=harness-manager", self.docker.containers["hm-app"]["Args"])

    def test_accounts_folder_is_made_private(self):
        project.create(self.p)
        folder = config.paths().data_dir / "accounts"
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)

    def test_isolated_makes_no_shared_accounts(self):
        project.create(Project("iso", "", "node", isolated=True))
        self.assertFalse((config.paths().data_dir / "accounts").exists())

    def test_folder_is_checked(self):
        os.rmdir(self.p.dir)
        with self.assertRaisesRegex(HmError, "does not exist"):
            project.create(self.p)
        secret = self.folder("secret")
        os.symlink(secret, self.p.dir)   # as an agent in a project around it could do
        with self.assertRaisesRegex(HmError, "link"):
            project.create(self.p)
        self.assertEqual(self.docker.containers, {})

    def test_foreign_container_is_left_alone(self):
        self.docker.containers["hm-app"] = {"State": "exited", "Labels": {"com.docker.compose.project": "hm-app"}, "Args": []}
        with self.assertRaisesRegex(HmError, "did not make"):
            project.create(self.p)
        self.assertEqual(self.docker.find("start"), [])

    def test_packages_go_to_setup(self):
        self.p.packages = ["redis-server"]
        self.docker.on("exec hm-app cat /home/dev/.hm/packages", out="git\nopenssh-server\nredis-server\n-y\n$(id)\n")
        project.create(self.p)
        self.assertIn("HM_PACKAGES=redis-server git openssh-server", self.setups()[0])

    def test_without_sudo_the_saved_list_is_not_trusted(self):
        self.docker.on("exec cat /home/dev/.hm/packages", out="nmap\n")
        project.create(Project("iso", "", "node", isolated=True, docker=False, packages=["jq"]))
        self.assertIn("HM_PACKAGES=jq", self.setups()[0])

    def test_failed_setup_goes_on_later(self):
        self.docker.on("exec hm-app /opt/hm/setup.sh", code=1)
        for _ in range(2):   # also when the container is running by then
            with self.assertRaisesRegex(HmError, "hm enter app"):
                project.create(self.p)
        self.docker.rules.clear()
        project.ensure_running(self.p)
        self.assertEqual(len(self.setups()), 3)
        self.assertEqual(len(self.docker.find("create")), 1)
        project.ensure_running(self.p)
        self.assertEqual(len(self.setups()), 3)

    def test_moved_git_logins_are_unpacked_once(self):
        tar = config.private_dir(config.paths().data_dir / "moving") / "app.tar"
        tar.write_bytes(b"tar bytes")
        self.docker.on("exec hm-app sh -c", code=1)
        with self.assertRaisesRegex(HmError, "old Git logins"):
            project.create(self.p)
        self.assertTrue(tar.exists())
        self.docker.rules.clear()
        project.create(self.p)
        self.assertFalse(tar.exists())
        at = self.docker.inputs.index(b"tar bytes", self.docker.inputs.index(b"tar bytes") + 1)
        self.assertIn("dev", self.docker.calls[at])
        self.assertEqual(self.docker.calls[at + 1][-2:], ["/opt/hm/git-login", "sync"])   # so SSH addresses work too

    def test_newer_git_settings_are_kept_when_old_ones_arrive(self):
        """The shell line itself, for a project that was in 0.3 before."""
        tar = config.private_dir(config.paths().data_dir / "moving") / "app.tar"
        tar.write_bytes(b"x")
        project.create(self.p)
        line = next(c for c in self.docker.calls if "tar -xf" in c[-1])[-1]
        old = self.home / "old/git"
        old.mkdir(parents=True)
        (old / "config").write_text("old")
        packed = subprocess.run(["tar", "-cf", "-", "-C", old.parent, "."], capture_output=True, check=True).stdout
        for name, now, copied in (("new", "", False), ("used", "newer", True)):
            home = self.home / name
            (home / ".config/git").mkdir(parents=True)
            (home / ".config/git/config").write_text(now)
            for _ in range(1 + copied):   # again after it was cut off: the copy stays the first one
                subprocess.run(["sh", "-c", line.replace("/home/dev", str(home))], input=packed, check=True, stdout=subprocess.DEVNULL)
            self.assertEqual((home / ".config/git/config").read_text(), "old")
            self.assertEqual([f.read_text() for f in home.glob(".config-before-update-*/git/config")], ["newer"] if copied else [])

    def test_every_move_keeps_the_git_settings_that_it_replaces(self):
        home, tar = self.home / "dev", config.private_dir(config.paths().data_dir / "moving") / "app.tar"
        (home / ".config").mkdir(parents=True)
        for n in range(3):
            (home / ".config/login").write_text(f"made in 0.3, {n}")
            tar.write_bytes(b"x")
            os.utime(tar, (1900000000 + n, 1900000000 + n))
            project._unfinished(self.p).parent.mkdir(parents=True, exist_ok=True)
            project._unfinished(self.p).touch()
            self.docker.calls.clear()
            project.create(self.p)
            line = next(c for c in self.docker.calls if "tar -xf" in c[-1])[-1].replace("tar -xf - -C .config", "true").replace("/home/dev", str(home))
            said = subprocess.run(["sh", "-c", line], check=True, capture_output=True, text=True).stdout
            kept = {f.read_text() for f in home.glob(".config-before-update-*/login")}
            self.assertEqual(kept, {f"made in 0.3, {i}" for i in range(n + 1)})
            self.assertIn("~/.config-before-update-20", said)

    def test_a_project_inside_another_one_starts_only_with_hm(self):
        """hm makes none, but 0.2 did. An agent in the outer one can put a link where the inner folder is."""
        inner = Project("inner", self.folder("ws/app/inner"), "node")
        config.save(inner)
        project.create(inner)
        project.create(self.p)
        args = self.docker.find("create", "--name", "hm-inner")[0]
        self.assertEqual(args[args.index("--restart") + 1], "no")
        self.assertIn("inside the folder of the project app", self.err.getvalue())
        args = self.docker.find("create", "--name", "hm-app")[0]
        self.assertEqual(args[args.index("--restart") + 1], "unless-stopped")

    def test_warns_when_the_scripts_belong_to_you(self):
        owner = os.stat(config.paths().guest_dir).st_uid
        for user, warned in ((owner, owner != 0), (owner + 1, False)):
            self.docker.containers.clear()
            self.err.truncate(0)
            with mock.patch.object(os, "getuid", return_value=user):
                project.create(self.p)
            self.assertEqual("WARNING: this hm does not run from its .deb" in self.err.getvalue(), warned)

    def test_a_taken_port_does_not_stop_the_project(self):
        self.p.ports = [3000, "8080:80"]
        self.docker.on("run hm-app-port-3000", err="port is already allocated", code=125)
        project.create(self.p)
        self.assertIn("Port 3000 is not open. Port 3000 of this machine is in use", self.err.getvalue())
        self.assertIn("hm set app port-=3000 port+=3001:3000", self.err.getvalue())
        self.assertIn("hm-app-port-80", self.docker.containers)
        self.assertIn(["rm", "-f", "hm-app-port-3000"], self.docker.calls)


class Running(ProjectTest):
    def test_nothing_to_do(self):
        self.made()
        project.ensure_running(self.p)
        self.assertEqual(self.docker.calls, [["container", "inspect", "hm-app"]])   # hm run must be quick
        self.assertEqual(self.err.getvalue(), "")

    def test_starts_a_stopped_one(self):
        self.p.ports = [3000]
        self.made()
        project.stop(self.p)
        self.assertEqual({c["State"] for c in self.docker.containers.values()}, {"exited"})
        project.ensure_running(self.p)
        self.assertEqual({c["State"] for c in self.docker.containers.values()}, {"running"})
        self.assertEqual(self.docker.find("create") + self.setups(), [])

    def test_makes_a_pruned_one_again(self):
        self.made()
        self.docker.containers.clear()
        self.docker.networks.clear()
        self.docker.on("exec hm-app cat /home/dev/.hm/packages", out="openssh-server\n")
        project.ensure_running(self.p)
        self.assertIn("makes it again", self.err.getvalue())
        self.assertEqual(self.docker.containers["hm-app"]["State"], "running")
        self.assertIn("HM_PACKAGES=openssh-server", self.setups()[0])
        self.assertEqual(self.docker.find("volume", "rm"), [])

    def test_the_image_is_downloaded_only_when_it_is_missing(self):
        self.made()
        self.assertEqual(self.docker.find("pull"), [])
        self.docker.containers.clear()
        self.docker.on("image inspect", err="No such image", code=1)
        project.ensure_running(self.p)
        self.assertEqual(self.docker.find("pull"), [["pull", "-q", "node:24-trixie"]])
        self.docker.containers.clear()
        self.docker.on("pull", err="Error response from daemon: manifest unknown\n\nRun 'docker pull --help' for more information\n", code=1)
        with self.assertRaises(HmError) as e:
            project.ensure_running(self.p)
        self.assertEqual(str(e.exception), "The base image node:24-trixie could not be downloaded. Check its name and your connection. Docker said: manifest unknown")

    def test_a_container_that_does_not_start(self):
        self.made()
        project.stop(self.p)
        self.docker.on("start hm-app", err="network hm-app not found", code=1)
        with self.assertRaisesRegex(HmError, "app does not start.*network hm-app not found\n.*docker rm hm-app"):
            project.ensure_running(self.p)

    def test_docker_is_down(self):
        self.docker.on("inspect", err="Cannot connect to the Docker daemon", code=1)
        self.docker.on("info", err="Cannot connect to the Docker daemon", code=1)
        with self.assertRaisesRegex(HmError, "hm setup"):
            project.ensure_running(self.p)

    def test_sessions(self):
        self.assertEqual(project.sessions(self.p), [])
        self.made()
        self.docker.on("exec hm-app bash -s", out="bash\nclaude@work\n")
        self.assertEqual(project.sessions(self.p), ["bash", "claude@work"])
        self.assertIn(b"claude-agent-acp", self.docker.inputs[-1])
        project.stop(self.p)
        self.assertEqual(project.sessions(self.p), [])

    def test_a_process_cannot_write_on_your_terminal(self):
        self.made()
        evil = "\x1b]52;c;aGk=\x07\x1b[3A\x1b[J"
        self.docker.on("exec hm-app bash -s", out=f"bash\nclaude@w{evil}\n{evil}\nx y\nqwen@a\rb\n{'x' * 81}\n")
        self.assertEqual(project.sessions(self.p), ["bash", "claude", "something", "qwen"])
        with self.assertRaises(HmError):
            ui.confirm([f"This stops {evil}\tapp"], False)
        ui.say(f"x{evil}y")
        self.assertNotRegex(self.err.getvalue(), "[\x1b\x07]")

    def test_lock(self):
        order = []
        with project.lock(self.p):
            other = threading.Thread(target=lambda: (project.create(self.p), order.append("second")))
            other.start()
            other.join(0.3)
            self.assertTrue(other.is_alive())
            self.assertEqual(self.docker.find("create"), [])
            order.append("first")
        other.join(10)
        self.assertEqual(order, ["first", "second"])
        with open(config.paths().data_dir / "locks/app.lock") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)   # free again


class Remove(ProjectTest):
    def test_remove(self):
        self.p.ports = [3000]
        self.made()
        self.made(Project("app2", self.folder("ws/app2"), "node"))
        self.docker.volumes.update({"hm-tools": {}, "hm-accounts": {}, "hm-app_git-auth": {"com.docker.compose.project": "hm-app"}})
        account = config.private_dir(config.paths().data_dir / "accounts/claude/work")
        open(os.path.join(self.p.dir, "code"), "w").close()
        project.remove(self.p)
        self.assertEqual(set(self.docker.containers), {"hm-app2"})
        self.assertEqual(set(self.docker.networks), {"hm-app2"})
        self.assertEqual(set(self.docker.volumes), {"hm-app2-home", "hm-app2-docker", "hm-tools", "hm-accounts", "hm-app_git-auth"})
        self.assertEqual(os.listdir(self.p.dir), ["code"])
        self.assertTrue(account.exists())
        self.assertFalse(config.exists("app"))
        project.remove(self.p)   # again, after a crash half way

    def test_confirm(self):
        self.assertTrue(ui.confirm(["This removes x."], True))
        with self.assertRaisesRegex(HmError, "nothing was changed.*--yes"):
            ui.confirm(["This removes x."], False)
        for typed, ok in (("y\n", True), ("YES\n", True), ("\n", False), ("n\n", False), ("", False), ("yellow\n", False)):
            with self.subTest(typed=typed):
                self.terminal(typed)
                if ok:
                    self.assertTrue(ui.confirm(["x"], False))
                else:
                    with self.assertRaisesRegex(HmError, "Nothing was changed"):
                        ui.confirm(["x"], False)
        self.assertIn("This removes x.", self.err.getvalue())
        self.assertEqual(self.out.getvalue(), "")


class Changes(ProjectTest):
    def test_memory(self):
        self.made()
        with mock.patch.object(project, "_machine_memory", return_value=(100, 20)):
            project.set_memory(self.p, "8g")
            project.set_memory(self.p, "none")
        cap = str(8 << 30)
        self.assertEqual(self.docker.find("update"), [["update", "--memory", cap, "--memory-swap", cap, "hm-app"],
                                                      ["update", "--memory", "100", "--memory-swap", "120", "hm-app"]])
        self.assertEqual(config.load("app").memory, "none")
        self.docker.on("update", err="no", code=1)
        with self.assertRaises(HmError):
            project.set_memory(self.p, "8g")
        self.assertEqual((config.load("app").memory, self.p.memory), ("none", "none"))
        with self.assertRaises(HmError):
            project.set_memory(self.p, "lots")

    def test_memory_in_use(self):
        self.made()
        for text, size in (("512MiB / 15GiB", 512 << 20), ("1.5GiB / 15GiB", 3 << 29), ("900KiB / 1GiB", 900 << 10), ("12B / 0B", 12), ("--", None)):
            self.docker.on("stats hm-app", out=text + "\n")
            self.assertEqual(project.memory_in_use(self.p), size)
        self.docker.on("stats hm-app", out="1GiB", code=1)
        self.assertIsNone(project.memory_in_use(self.p))
        project.stop(self.p)
        self.assertEqual(project.memory_in_use(self.p), 0)

    def test_machine_memory(self):
        memory, swap = project._machine_memory()
        self.assertGreater(memory, 1 << 20)
        self.assertGreaterEqual(swap, 0)

    def test_ports(self):
        self.made()
        project.add_port(self.p, "3000")
        project.add_port(self.p, "0.0.0.0:8080:80")
        self.assertEqual(config.load("app").ports, [3000, "0.0.0.0:8080:80"])
        self.assertEqual(self.docker.find("run")[0], plan.relay_args(self.p, 3000))
        with self.assertRaisesRegex(HmError, "already open"):
            project.add_port(self.p, "3001:3000")
        project.remove_port(self.p, "80")
        project.remove_port(self.p, 3000)
        self.assertEqual((config.load("app").ports, set(self.docker.containers)), ([], {"hm-app"}))
        with self.assertRaisesRegex(HmError, "not open"):
            project.remove_port(self.p, "3000")

    def test_two_hm_at_the_same_time_lose_nothing(self):
        self.made()
        first, second = config.load("app"), config.load("app")
        project.add_port(first, 3000)
        project.set_memory(second, "2g")
        project.add_port(second, 3001)
        p = config.load("app")
        self.assertEqual((p.ports, p.memory), ([3000, 3001], "2g"))

    def test_port_that_is_taken_is_not_saved(self):
        self.made()
        self.docker.on("run hm-app-port-3000", err="port is already allocated", code=125)
        with self.assertRaisesRegex(HmError, "Port 3000 of this machine is in use.*3001:3000"):
            project.add_port(self.p, "3000")
        self.docker.on("run hm-app-port-3000", err="docker: Error response from daemon: odd\n\nRun 'docker run --help' for more information", code=125)
        with self.assertRaises(HmError) as e:
            project.add_port(self.p, "3000")
        self.assertEqual(str(e.exception), "Port 3000 could not be opened. Something went wrong in Docker: odd")
        self.assertEqual(config.load("app").ports, [])
        self.assertIn(["rm", "-f", "hm-app-port-3000"], self.docker.calls)

    def test_port_of_a_stopped_project_opens_when_it_starts(self):
        self.made()
        project.stop(self.p)
        project.add_port(self.p, "3000")
        self.assertEqual(self.docker.find("run"), [])
        project.ensure_running(self.p)
        self.assertEqual(self.docker.containers["hm-app-port-3000"]["State"], "running")
