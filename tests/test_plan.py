"""Every security rule of a project container is asserted here."""
import inspect
import itertools
import unittest
from pathlib import Path

from hmlib import plan, versions
from hmlib.config import Project
from hmlib.errors import HmError

COPIES = "/var/lib/harness-manager/versions:/opt/hm-versions:ro"
HOST = plan.Host(version="0.3.0-1a2b3c4d5e6f", accounts_dir="/home/me/.local/share/harness-manager/accounts",
                 apparmor=True, seccomp_path="/usr/lib/harness-manager/guest/seccomp.json")
NORMAL = Project("app", "/home/me/ws/app", "node:24-trixie")
PLAIN = Project("app", "/home/me/ws/app", "node:24-trixie", docker=False)
ISOLATED = Project("iso", "", "node:24-trixie", isolated=True)
ISOLATED_PLAIN = Project("iso", "", "node:24-trixie", isolated=True, docker=False)
ALL = (NORMAL, PLAIN, ISOLATED, ISOLATED_PLAIN)


def values(args, option):
    return [b for a, b in zip(args, args[1:]) if a == option]


def mounts(args):
    return [v.split(":")[:2] for v in values(args, "-v")]


class SecurityRules(unittest.TestCase):
    def every_container(self):
        for p, apparmor in itertools.product(ALL, (True, False)):
            host = plan.Host(HOST.version, HOST.accounts_dir, apparmor, HOST.seccomp_path)
            with self.subTest(isolated=p.isolated, docker=p.docker, apparmor=apparmor):
                yield p, plan.create_args(p, host)
        for port in (3000, "0.0.0.0:80:80"):
            with self.subTest(port=port):
                yield None, plan.relay_args(NORMAL, port, "script")

    def test_nothing_is_shared_with_the_machine(self):
        for p, args in self.every_container():
            line = " ".join(args)
            for never in ("--privileged", "--userns", "--pid", "--ipc", "--uts", "--cgroupns", "--mount", "--volumes-from",
                          "--group-add", "docker.sock", "/run", "network host", "network container", "=host", "seccomp=unconfined",
                          "apparmor=unconfined"):
                self.assertNotIn(never, line.replace("--pids-limit", ""))
            self.assertEqual(values(args, "--network"), ["hm-app" if p is None else p.network])

    def test_capabilities_only_for_docker_inside(self):
        for p, args in self.every_container():
            expected = ["NET_BIND_SERVICE"] if p is None else ["ALL"] if p.docker else []
            self.assertEqual(values(args, "--cap-add"), expected)
        self.assertEqual(values(plan.relay_args(NORMAL, 3000, "script"), "--cap-drop"), ["ALL"])

    def test_security_options(self):
        def options(p, host=HOST):
            return values(plan.create_args(p, host), "--security-opt")
        docker = ["systempaths=unconfined", f"seccomp={HOST.seccomp_path}", "apparmor=harness-manager"]
        self.assertEqual(options(NORMAL), docker)
        self.assertEqual(options(ISOLATED), docker)
        self.assertEqual(options(NORMAL, plan.Host(HOST.version, "/a", False, HOST.seccomp_path)), docker[:2])
        self.assertEqual(options(PLAIN), [])                              # Docker's defaults
        self.assertEqual(options(ISOLATED_PLAIN), ["no-new-privileges"])
        self.assertIn("no-new-privileges", values(plan.relay_args(NORMAL, 3000, "script"), "--security-opt"))

    def test_devices(self):
        for p, args in self.every_container():
            self.assertEqual(values(args, "--device"), ["/dev/net/tun", "/dev/fuse"] if p and p.docker else [])

    def test_isolated_has_no_host_mount_but_the_scripts(self):
        for p in (ISOLATED, ISOLATED_PLAIN):
            args = plan.create_args(p, HOST)
            self.assertEqual([m for m in values(args, "-v") if m.startswith("/")], [COPIES])
            self.assertNotIn(HOST.accounts_dir, " ".join(args))
            self.assertIn(["hm-iso-accounts", "/home/dev/.accounts"], mounts(args))
            self.assertIn(["hm-iso-code", "/isolated/iso"], mounts(args))

    def test_a_checkout_shows_its_scripts_too(self):
        args = plan.create_args(ISOLATED, plan.Host("0.3.0-checkout", "/a", True, "/s"))
        self.assertEqual([m for m in values(args, "-v") if m.startswith("/")], [COPIES, f"{versions.ROOT}/guest:/opt/hm-checkout:ro"])

    def test_isolated_dev_is_not_the_owner(self):
        self.assertIn("HM_DEV_UID=1001", plan.create_args(ISOLATED, HOST))
        self.assertIn("HM_DEV_UID=1000", plan.create_args(NORMAL, HOST))

    def test_sudo(self):
        self.assertEqual([plan.has_sudo(p) for p in ALL], [True, True, True, False])
        self.assertIn("HM_SUDO=0", plan.create_args(ISOLATED_PLAIN, HOST))

    def test_normal_project_mounts(self):
        self.assertEqual(values(plan.create_args(NORMAL, HOST), "-v"), [
            COPIES, "hm-tools:/opt/hm-tools:ro", "hm-app-home:/home/dev", "hm-app-docker:/var/lib/docker",
            "/home/me/ws/app:/home/me/ws/app", f"{HOST.accounts_dir}:/home/dev/.accounts"])
        self.assertNotIn("hm-app-docker:/var/lib/docker", plan.create_args(PLAIN, HOST))

    def test_saved_git_logins_are_never_mounted(self):
        for p in ALL:
            for source, _ in mounts(plan.create_args(p, HOST)):
                self.assertFalse("/home/me/.local/share/harness-manager/git".startswith(source + "/"), source)

    def test_hm_files_and_tools_are_read_only(self):
        for p, args in self.every_container():
            for mount in values(args, "-v"):
                if ":/opt/" in mount:
                    self.assertTrue(mount.endswith(":ro"), mount)

    def test_ports_only_open_in_relays_and_locally(self):
        for p in ALL:
            p = Project(p.name, p.dir, p.image, p.isolated, p.docker, ports=[3000])
            args = plan.create_args(p, HOST)
            self.assertFalse({"-p", "-P", "--publish", "--publish-all"} & set(args))
        self.assertEqual(values(plan.relay_args(NORMAL, 3000, "script"), "-p"), ["127.0.0.1:3000:3000"])
        self.assertEqual(values(plan.relay_args(NORMAL, "8080:3000", "script"), "-p"), ["127.0.0.1:8080:3000"])
        self.assertEqual(values(plan.relay_args(NORMAL, "0.0.0.0:8080:3000", "script"), "-p"), ["0.0.0.0:8080:3000"])

    def test_rm_never_touches_host_folders_or_shared_things(self):
        existing = {"container": ["hm-app", "hm-app-port-3000", "hm-app-2", "db"], "network": ["hm-app", "other"],
                    "volume": ["hm-app-home", "hm-app-docker", "hm-tools", "hm-accounts", "hm-app_git-auth", "hm-app-code", "x"]}
        steps = plan.rm_plan(NORMAL, existing)
        self.assertEqual(steps, [["rm", "-f", "hm-app", "hm-app-port-3000"], ["network", "rm", "hm-app"],
                                 ["volume", "rm", "hm-app-home"], ["volume", "rm", "hm-app-docker"]])
        self.assertNotIn(NORMAL.dir, str(steps))
        self.assertEqual(plan.rm_plan(NORMAL, {}), [])
        existing = {"volume": ["hm-iso-home", "hm-iso-code", "hm-iso-accounts", "hm-tools"]}
        self.assertEqual([s[-1] for s in plan.rm_plan(ISOLATED_PLAIN, existing)], ["hm-iso-home", "hm-iso-code", "hm-iso-accounts"])

    def test_plan_runs_nothing(self):
        source = inspect.getsource(plan)
        for never in ("subprocess", "import os", "docker.run", "open("):
            self.assertNotIn(never, source)


class Create(unittest.TestCase):
    def test_options(self):
        args = plan.create_args(NORMAL, HOST)
        for option, value in (("--name", "hm-app"), ("--hostname", "app"), ("--restart", "unless-stopped"), ("--oom-score-adj", "500"),
                              ("--shm-size", "1g"), ("--pids-limit", "16384"), ("--log-opt", "max-size=10m"), ("-w", NORMAL.dir),
                              ("--user", "0:0"), ("--entrypoint", "/opt/hm/boot.sh")):
            self.assertEqual(values(args, option), [value], option)
        self.assertIn("--init", args)
        self.assertIn("LANG=C.UTF-8", values(args, "-e"))
        self.assertIn("HM_DOCKER=1", values(args, "-e"))
        self.assertIn("HM_DOCKER=0", values(plan.create_args(PLAIN, HOST), "-e"))
        self.assertEqual((args[0], args[-1]), ("create", "node:24-trixie"))

    def test_labels(self):
        self.assertEqual(values(plan.create_args(NORMAL, HOST), "--label"), ["hm.project=app", "hm.role=project", "hm.schema=1", "hm.isolated=0", "hm.version=0.3.0-1a2b3c4d5e6f"])
        self.assertIn("hm.isolated=1", plan.create_args(ISOLATED, HOST))
        self.assertEqual(values(plan.relay_args(NORMAL, 80, "script"), "--label"), ["hm.project=app", "hm.role=port"])
        self.assertEqual(plan.network_args(NORMAL, "hmbr3"),
                         ["network", "create", "-o", "com.docker.network.bridge.name=hmbr3", "--label", "hm.project=app", "hm-app"])
        self.assertEqual(plan.volume_args(NORMAL), [["volume", "create", "--label", "hm.project=app", v] for v in ("hm-app-home", "hm-app-docker")])
        self.assertEqual([a[-1] for a in plan.volume_args(ISOLATED)], ["hm-iso-home", "hm-iso-docker", "hm-iso-code", "hm-iso-accounts"])

    def test_bridges(self):
        self.assertEqual(plan.free_bridge([]), "hmbr0")
        self.assertEqual(plan.free_bridge(["hmbr0", "hmbr2", "hmbr255", "docker0"]), "hmbr1")
        full = [f"hmbr{n}" for n in range(128)]
        self.assertEqual(plan.free_bridge(full[:-1]), "hmbr127")
        with self.assertRaisesRegex(HmError, "128 projects"):
            plan.free_bridge(full)
        self.assertIn(f"-lt {plan.BRIDGES} ]", (Path(__file__).resolve().parent.parent / "packaging/hm-fw").read_text())   # a rule for each

    def test_every_named_volume_is_created_first(self):
        # A volume that Docker makes by itself would have no label, and hm rm would miss it.
        for p in ALL:
            named = {m[0] for m in mounts(plan.create_args(p, HOST)) if not m[0].startswith("/")}
            self.assertEqual(named - {"hm-tools"}, {a[-1] for a in plan.volume_args(p)})

    def test_memory(self):
        self.assertNotIn("--memory", plan.create_args(NORMAL, HOST))
        capped = Project("app", "/w", "node", memory="8g")
        self.assertEqual(values(plan.create_args(capped, HOST), "--memory"), [str(8 << 30)])
        self.assertEqual(plan.memory_args(capped, 1, 1), ["--memory", str(8 << 30), "--memory-swap", str(8 << 30)])
        self.assertEqual(plan.memory_args(NORMAL, 100, 20), ["--memory", "100", "--memory-swap", "120"])

    def test_relay(self):
        args = plan.relay_args(NORMAL, "8080:3000", "script")
        self.assertEqual(values(args, "--name"), ["hm-app-port-3000"])
        self.assertEqual(args[-4:], ["-e", "script", "hm-app", "3000"])
        self.assertEqual((args[-5], values(args, "--entrypoint"), values(args, "-v")), (plan.BASE, ["node"], []))


class Exec(unittest.TestCase):
    def test_with_a_terminal(self):
        args = plan.exec_args(NORMAL, ["bash"], tty=True, cwd="/w", env={"TERM": "tmux-256color", "COLORTERM": "truecolor"})
        self.assertEqual(args, ["exec", "-i", "-t", "--detach-keys", "ctrl-^,ctrl-^", "-u", "dev", "-w", "/w",
                                "-e", "TERM=tmux-256color", "-e", "COLORTERM=truecolor", "hm-app", "bash"])

    def test_without_a_terminal(self):
        self.assertEqual(plan.exec_args(NORMAL, ["cat"], tty=False, cwd="/w"), ["exec", "-i", "-u", "dev", "-w", "/w", "hm-app", "cat"])
        self.assertEqual(plan.exec_args(NORMAL, ["x"], tty=False, cwd="/", user="0", interactive=False), ["exec", "-u", "0", "-w", "/", "hm-app", "x"])

    def test_unknown_terminals(self):
        for term in ("xterm-ghostty", "xterm-kitty", "", None):
            env = {} if term is None else {"TERM": term}
            self.assertIn("TERM=xterm-256color", plan.exec_args(NORMAL, ["bash"], tty=True, cwd="/", env=env))
            self.assertNotIn("TERM", env if term is None else {})

    def test_terminal_env_takes_nothing_else(self):
        self.assertEqual(plan.terminal_env({"TERM": "xterm", "COLORTERM": "", "HM_GIT_TOKEN": "s"}), {"TERM": "xterm"})


if __name__ == "__main__":
    unittest.main()
