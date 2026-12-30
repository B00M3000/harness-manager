import errno
import fcntl
import json
import os
import re
import subprocess
import stat
import sys
import threading
import unittest
from unittest import mock

from hmlib import config, disk, old, plan, project, ui
from hmlib.config import Project
from hmlib.errors import HmError
from tests.fake import HmTest


def write_process(proc, pid, parent, words, env=""):
    folder = proc / str(pid)
    folder.mkdir(parents=True)
    (folder / "cmdline").write_text("".join(w + "\0" for w in words))
    (folder / "status").write_text(f"Name:\tx\nPid:\t{pid}\nPPid:\t{parent}\n")
    (folder / "environ").write_text(env + "\0")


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
        with self.assertRaisesRegex(HmError, "does not exist") as gone:
            project.create(self.p)
        secret = self.folder("secret place")
        os.symlink(secret, self.p.dir)   # as an agent in a project around it could do
        with self.assertRaisesRegex(HmError, "link") as link:
            project.create(self.p)
        self.assertEqual(self.docker.containers, {})
        self.assertIn(f"    mv NEW-FOLDER {self.p.dir}\n", str(gone.exception))
        self.assertIn(f"sudo mount --bind NEW-FOLDER {self.p.dir}\n", str(gone.exception))
        self.assertIn(f"    rm {self.p.dir} && mkdir {self.p.dir} && sudo mount --bind '{secret}' {self.p.dir}\n", str(link.exception))
        self.assertIn(f"    {secret.replace(' ', chr(92) + '040')} {self.p.dir} none bind,nofail 0 0\n", str(link.exception))
        for e in (gone, link):   # nobody has to delete a database for this
            self.assertNotIn("run: hm rm", str(e.exception))
            self.assertIn("would delete the databases", str(e.exception))

    def test_a_link_above_the_folder(self):
        """~/ws is a link to a bigger disk."""
        ws, big = self.home / "ws2", self.folder("big")
        p = Project("two", str(ws / "two"), "node:24-trixie")
        os.makedirs(f"{big}/two")
        ws.symlink_to(big)
        with self.assertRaisesRegex(HmError, f"^{ws} is a link to {big} now, so hm does not open {ws}/two.*") as e:
            project.create(p)
        self.assertIn(f"rm {ws} && mkdir {ws} && sudo mount --bind {big} {ws}\n", str(e.exception))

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
        with mock.patch.object(project.time, "sleep"):
            project.ensure_running(self.p)
        self.assertNotIn("cut off", self.err.getvalue())
        self.assertEqual(len(self.setups()), 3)
        self.assertEqual(len(self.docker.find("create")), 1)
        project.ensure_running(self.p)
        self.assertEqual(len(self.setups()), 3)

    def test_waits_for_a_setup_that_was_cut_off(self):
        """Without its hm it goes on in the project, and two at once cannot install packages."""
        self.docker.on("exec hm-app /opt/hm/setup.sh", code=1)
        with self.assertRaises(HmError):
            project.create(self.p)
        self.docker.rules.clear()
        self.docker.calls.clear()
        self.docker.inputs.clear()
        self.docker.on("exec hm-app bash -s", out="yes\n")
        slept = []

        def sleep(seconds):
            slept.append(len(self.setups()))
            if len(slept) == 3:
                self.docker.rules.clear()
        with mock.patch.object(project.time, "sleep", sleep):
            project.ensure_running(self.p)
        self.assertEqual((slept, len(self.setups())), ([0, 0, 0], 1))
        self.assertIn("The setup that was cut off is still running. Waiting for it", self.err.getvalue())

    def test_sees_a_setup_that_runs(self):
        def seen():
            return subprocess.run(["bash", "-s"], input=project.SETTING_UP.replace("/proc/", f"{self.home}/proc/"), capture_output=True, text=True).stdout
        for n, words in enumerate((["bash", "-s"], ["node", "/opt/hm/setup.sh.js"], ["vim", "/opt/hm/setup.sh"])):
            write_process(self.home / "proc", n + 5, 0, words)
        self.assertEqual(seen(), "")
        write_process(self.home / "proc", 40, 0, ["bash", "/opt/hm/setup.sh"])
        self.assertEqual(seen(), "yes\n")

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

    def test_says_when_projects_are_not_kept_apart(self):
        """hm's firewall rules can go away while everything runs. Only root sees them, so a start of a project tries it."""
        other = Project("other", "", "node", isolated=True)
        config.save(other)
        self.made(other)
        self.made()
        self.docker.on("container inspect hm-other", out='[{"NetworkSettings": {"Networks": {"hm-other": {"IPAddress": "10.213.1.2"}}}}]')
        for reached in (True, False):
            self.docker.on("exec hm-app bash 10.213.1.2", code=0 if reached else 1)
            self.docker.containers["hm-app"]["State"] = "exited"
            self.docker.calls.clear()
            self.err.truncate(0)
            project.ensure_running(self.p)
            self.assertEqual([c[-1] for c in self.docker.find("exec")], ["10.213.1.2"])
            self.assertIs(bool(re.search(r"WARNING: app is not kept apart from .*\(other\)(?s:.*)hm puts them back within half a minute", self.err.getvalue())), reached)
        self.docker.calls.clear()
        project.ensure_running(self.p)   # it runs already: no command of yours waits for this
        self.assertEqual(self.docker.find("exec"), [])
        self.docker.containers["hm-app"]["State"] = "exited"
        self.docker.on("container inspect hm-other", err="something", code=1)
        project.ensure_running(self.p)   # a problem with another project does not matter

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
        with self.assertRaisesRegex(HmError, "app does not start.*network hm-app not found\n.*docker -H unix:///run/hm-docker.sock rm hm-app"):
            project.ensure_running(self.p)

    def test_every_network_gets_its_own_bridge(self):
        """The firewall rules of hm's Docker know the projects by these names."""
        self.docker.networks.update(bridge={}, other={})
        self.docker.on("network inspect -f", out="\nhmbr0\nhmbr2\nhmbr255\n")
        project.create(self.p)
        create = self.docker.find("network", "create")[0]
        self.assertIn("com.docker.network.bridge.name=hmbr1", create)

    def test_too_little_disk_space(self):
        with mock.patch.object(disk, "free", lambda *_: 9 << 30), self.assertRaisesRegex(HmError, "(?s)9.0 GB is free.*Nothing was changed") as e:
            project.create(self.p)
        self.assertEqual((self.docker.containers, self.docker.volumes, self.docker.networks), ({}, {}, {}))
        first, last = str(e.exception).index("docker builder prune"), str(e.exception).index("hm rm PROJECT")
        self.assertLess(first, last)   # what loses nothing comes first
        self.assertIn("deletes the databases", str(e.exception)[last:])
        self.assertNotIn("Old copies", str(e.exception))
        with mock.patch.object(config, "all_projects", return_value=[]):   # as in the first hm setup
            self.assertEqual(disk.tips(), "Free some space first. ")
        moved = Project("shop", self.folder("ws/shop"), "node:24-trixie", extra={"from": "0.2"})
        config.save(moved)
        with mock.patch.object(old, "sides", return_value={"hm-shop": {"running": False}}):
            self.assertRegex(disk.tips(), "Old copies .*: shop\\.")

    def test_a_project_that_is_there_needs_less_disk_space(self):
        self.made()
        self.docker.containers.clear()   # as docker system prune does
        with mock.patch.object(disk, "free", lambda *_: 2 << 30), self.assertRaisesRegex(HmError, "hm keeps 3 GB"):
            project.ensure_running(self.p)
        with mock.patch.object(disk, "free", lambda *_: 4 << 30):
            project.ensure_running(self.p)
        self.assertEqual(self.docker.containers["hm-app"]["State"], "running")

    def test_a_full_disk_is_no_reason_to_make_it_again(self):
        self.made()
        for err, free in (("write /x: no space left on device", 50 << 30), ("odd", 1 << 30)):
            project.stop(self.p)
            self.docker.on("start hm-app", err=err, code=1)
            with mock.patch.object(disk, "free", lambda *_, free=free: free), self.assertRaisesRegex(HmError, "(?s)because the disk is full.*builder prune") as e:
                project.ensure_running(self.p)
            self.assertNotIn(" rm hm-app", str(e.exception))   # below 3 GB hm would not make it again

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

    def test_says_that_something_runs_when_it_cannot_see_what(self):
        self.made()
        self.docker.on("exec hm-app bash -s", err="cannot fork", code=1)
        self.assertEqual(project.sessions(self.p), ["something"])

    def test_what_counts_as_running(self):
        """No question of hm may say that nothing runs while something does."""
        proc, manager = self.home / "proc", ["/usr/bin/python3", "-Es", "/opt/hm/manager.py"]
        hms = ((1, 0, ["/sbin/docker-init", "--", "/opt/hm/boot.sh"]), (7, 1, ["bash", "/opt/hm/boot.sh"]), (8, 7, ["dockerd"]), (9, 7, ["/usr/bin/python3", "-I", "/opt/hm/portd.py"]),
               (10, 1, ["/opt/hm-tools/docker/current/bin/containerd-shim-runc-v2", "-id", "x"]), (11, 10, ["postgres"]),
               (20, 1, ["tmux", "-u", "-L", "hm", "new-session", "-d", "/opt/hm/manager.py"]), (21, 20, ["sh", "-c", "/opt/hm/bar"]), (22, 20, manager), (23, 22, ["tmux", "display-message"]),
               (30, 1, ["/opt/hm-tools/node/bin/node", "/opt/hm-tools/acpx/dist/cli.js", "__queue-owner"]))
        yours = {"a shell in a window": ((40, 22, ["bash"]),), "a job in it": ((41, 40, ["make", "-j8"]), (42, 41, ["gcc", "x.c"])),
                 "a tool in a window": ((43, 20, manager), (44, 43, ["/opt/hm-tools/claude/claude"])),
                 "hm enter, with an editor": ((50, 0, ["-bash"]), (51, 50, ["/usr/bin/vim", "x"])), "in the background, its shell has ended": ((60, 1, ["npm run watch"]),)}

        def seen():
            script = project.SESSIONS.replace("cd /proc", f"cd {proc}")
            return subprocess.run(["bash", "-s"], input=script, capture_output=True, text=True, check=True).stdout.split()
        for process in hms:
            write_process(proc, *process)
        self.assertEqual(seen(), [])
        found = []
        for what, processes in yours.items():
            for process in processes:
                write_process(proc, *process, env="CLAUDE_CONFIG_DIR=/home/dev/.accounts/claude/work")
            found.append(seen())
        self.assertEqual(found, [["bash"], ["bash", "make"], ["bash", "claude@work", "make"], ["bash", "claude@work", "make", "vim"], ["bash", "claude@work", "make", "npm", "vim"]])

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
        self.assertEqual(self.docker.find("run")[0], plan.relay_args(self.p, 3000, (config.paths().guest_dir / "relay.js").read_text()))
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

    def test_what_cannot_be_saved_is_not_done(self):
        """A full disk, or a settings folder that belongs to root."""
        self.made()
        project.add_port(self.p, 3000)
        before, ports = len(self.docker.calls), dict(self.docker.containers)
        for number, words in ((errno.ENOSPC, "no space left"), (errno.EACCES, "sudo chown -R")):
            for change in (lambda: project.add_port(self.p, 3001), lambda: project.remove_port(self.p, 3000), lambda: project.set_memory(self.p, "8g")):
                with mock.patch.object(config.tempfile, "mkstemp", side_effect=OSError(number, "x")), \
                        self.assertRaisesRegex(HmError, f"The settings of app cannot be saved.*{words}.*projects"):
                    change()
        self.assertEqual({c[0] for c in self.docker.calls[before:]} - {"container"}, set())
        self.assertEqual(self.docker.containers, ports)
        self.assertEqual((self.p.ports, self.p.memory, config.load("app").ports), ([3000], "none", [3000]))

    def test_port_of_a_stopped_project_opens_when_it_starts(self):
        self.made()
        project.stop(self.p)
        project.add_port(self.p, "3000")
        self.assertEqual(self.docker.find("run"), [])
        project.ensure_running(self.p)
        self.assertEqual(self.docker.containers["hm-app-port-3000"]["State"], "running")


def mounts_work():
    return subprocess.run(["unshare", "-rm", "true"], capture_output=True).returncode == 0


class OtherFolder(ProjectTest):
    """A project that runs keeps the folder it started with. A mount in a namespace and a root folder of its own shows the same as
    a container."""
    CONTAINER = """
import os, subprocess, sys, time
root, folder = sys.argv[1:]
os.makedirs(root + folder)
subprocess.run(["mount", "--bind", folder, root + folder], check=True)
os.chroot(root)
print("ready", flush=True)
time.sleep(60)"""

    @unittest.skipUnless(sys.platform == "linux" and mounts_work(), "needs unshare")
    def test_with_real_mounts(self):
        app, moved = self.p.dir, f"{self.p.dir} old"
        started = subprocess.Popen(["unshare", "-rm", sys.executable, "-c", self.CONTAINER, str(self.home / "root"), app], stdout=subprocess.PIPE, text=True)
        self.addCleanup(started.wait)
        self.addCleanup(started.kill)
        self.addCleanup(started.stdout.close)
        self.assertEqual(started.stdout.readline(), "ready\n")

        def there():
            return project.other_folder(started.pid, app)
        self.assertIsNone(there())
        os.rename(app, moved)
        self.assertIsNone(there())   # hm says something else then: the folder is not there
        os.mkdir(app)
        self.assertEqual(there(), moved)
        os.rename(app, f"{app}-new")
        os.symlink(moved, app)
        self.assertIsNone(there())   # the same one, by a link
        os.unlink(app)
        os.rename(f"{app}-new", app)
        os.rmdir(moved)
        self.assertEqual(there(), project.DELETED)
        with mock.patch.object(project, "LOCAL", ()):
            self.assertIsNone(there())
        os.rmdir(app)
        self.assertIsNone(there())

    def test_nothing_when_it_is_unclear(self):
        for pid in (None, 0, 2 ** 31, "x"):
            self.assertIsNone(project.other_folder(pid, self.p.dir))
        self.assertIsNone(project.other_folder(os.getpid(), self.p.dir))   # not mounted there

    def test_says_what_to_do(self):
        self.made()
        with mock.patch.object(project, "other_folder", return_value=f"{self.p.dir}-old"):
            self.assertTrue(project.ensure_running(self.p))
            self.assertIn(f"app still works in {self.p.dir}-old, ", self.err.getvalue())
            self.assertIn(f"To use {self.p.dir}: hm stop app, then hm enter app", self.err.getvalue())
            self.assertEqual(self.docker.calls, [["container", "inspect", "hm-app"]])   # still quick
            self.assertFalse(project.ensure_running(Project("iso", "", "node", isolated=True)))
        with mock.patch.object(project, "other_folder", return_value=project.DELETED):   # rm -r app, and then a new clone
            project.ensure_running(self.p)
        self.assertIn(f"app still works in the folder that was deleted while it ran, not in the new one. To use {self.p.dir}: hm stop app", self.err.getvalue())


class Lost(ProjectTest):
    """The settings file is gone, and Docker still has the project."""
    INSPECT = {"Config": {"Labels": {"hm.project": "app", "hm.role": "project"}, "Image": "node:24-trixie", "WorkingDir": "/home/me/my app", "Env": ["A=b", "HM_DOCKER=1"]},
               "HostConfig": {"Memory": 0}}

    def lose(self, **labels):
        self.made()
        config.settings_file("app").unlink()
        found = json.loads(json.dumps(self.INSPECT))
        found["Config"]["Labels"].update(labels)
        self.docker.on("container inspect hm-app", out=json.dumps([found]))
        return found

    def test_names_the_way_back(self):
        found = self.lose()
        self.docker.on("ps -a label=hm.project=app label=hm.role=port", out="hm-app-port-3000\nhm-app-port-80\n")
        for inside, outside in ((3000, ("127.0.0.1", "3000")), (80, ("0.0.0.0", "8080"))):
            self.docker.on(f"container inspect hm-app-port-{inside}", out=json.dumps(
                [{"HostConfig": {"PortBindings": {f"{inside}/tcp": [dict(zip(("HostIp", "HostPort"), outside))]}}}]))
        with self.assertRaises(HmError) as e:
            project.find("app")
        text, hm = str(e.exception), "    docker -H unix:///run/hm-docker.sock"
        self.assertTrue(text.startswith("app is still there, with its databases and logins. Only its settings file is gone: "))
        self.assertIn(f"{hm} stop -t 30 hm-app hm-app-port-3000 hm-app-port-80\n{hm} rm hm-app hm-app-port-3000 hm-app-port-80\n"
                      "    hm init '/home/me/my app' --name app --image node:24-trixie --docker --ports '127.0.0.1:3000:3000 0.0.0.0:8080:80' --yes", text)
        self.assertNotRegex(text, r"rm -|volume|hm rm")
        found["HostConfig"]["Memory"] = 1 << 30
        found["Config"]["Env"] = []
        self.docker.on("container inspect hm-app", out=json.dumps([found]))
        self.assertIn("--no-docker --memory 1024m --ports", project.lost("app"))

    def test_with_little_disk_space(self):
        """Without this, the first two commands work and the last one does not, and then hm does not know the project at all."""
        self.lose()
        self.assertNotIn("free", project.lost("app"))
        with mock.patch.object(disk, "free", lambda *_: 5 << 30):
            self.assertIn("in it stay. The last one needs 10 GB of free disk space, and 5.0 GB is free: free some first.\n    docker ", project.lost("app"))

    def test_isolated(self):
        self.lose(**{"hm.isolated": "1"})
        text = project.lost("app")
        self.assertIn("hm init --isolated --name app", text)
        self.assertIn("Its code, databases, logins", text)

    def test_only_for_a_project_of_hm(self):
        self.lose(**{"hm.role": "port"})
        self.assertEqual(project.lost("app"), "")
        with mock.patch.object(project.docker, "try_run", side_effect=HmError("Docker is not installed")):
            self.assertEqual(project.lost("app"), "")
        self.docker.on("container inspect", err="Cannot connect to the Docker daemon", code=1)
        with self.assertRaisesRegex(HmError, "No project called"):
            project.find("app")
