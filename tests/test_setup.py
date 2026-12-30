"""hm setup on a pretended machine: the files are in a temporary folder, sudo is left out, and systemctl,
useradd, ip and dockerd are stand-ins. No test touches the real /etc."""
import contextlib
import io
import ipaddress
import json
import os
import pwd
import subprocess
from pathlib import Path
from unittest import mock

from hmlib import config, disk, docker, firewall, project, setup, versions
from hmlib.errors import HmError

from tests.fake import HmTest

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


class Texts(HmTest):
    def test_docker_json(self):
        data = json.loads(setup.docker_json("10.220", {}))
        # Without these two, a Docker deletes docker0 when it starts, and that is the machine's Docker's.
        self.assertIs(data["live-restore"], True)
        self.assertEqual(data["bridge"], "hmbr255")
        # Its own firewall rules would cut off the containers of the machine's Docker.
        self.assertEqual((data["iptables"], data["ip6tables"]), (False, False))
        self.assertEqual((data["userns-remap"], data["features"]), ("hm-remap", {"containerd-snapshotter": False}))
        self.assertEqual(data["default-address-pools"], [{"base": "10.220.0.0/17", "size": 24}])
        self.assertEqual(data["hosts"], ["unix:///run/hm-docker.sock"])
        for key in ("data-root", "exec-root", "pidfile"):
            self.assertIn("hm-docker", data[key])

    def test_what_comes_from_the_machines_docker(self):
        theirs = {"dns": ["10.0.0.2"], "registry-mirrors": ["https://m"], "proxies": {"http-proxy": "http://p"}, "insecure-registries": [],
                  "live-restore": False, "iptables": True, "bridge": "none", "data-root": "/data", "hosts": ["tcp://0.0.0.0"], "userns-remap": "x"}
        plain, data = json.loads(setup.docker_json("10.213", {})), json.loads(setup.docker_json("10.213", theirs))
        self.assertEqual({k: v for k, v in data.items() if plain.get(k) != v}, {k: theirs[k] for k in ("dns", "registry-mirrors", "proxies")})

    def test_free_net(self):
        nets = setup.networks("2: eth0    inet 192.168.1.5/24 brd 192.168.1.255 scope global eth0\\n"
                              "default via 10.213.0.1 dev eth0\n0.0.0.0/1 via 10.8.0.1 dev tun0\n128.0.0.0/1 via 10.8.0.1 dev tun0\n"
                              "10.213.4.0/24 dev hmbr3 proto kernel\nlocal 172.17.0.1 dev docker0 table local\n172.18.0.0/16\n")
        self.assertEqual([str(n) for n in nets], ["192.168.1.0/24", "172.17.0.1/32", "172.18.0.0/16"])
        self.assertEqual(setup.free_net(nets), "10.213")
        for taken, free in ((["10.213.200.0/24"], "10.214"), (["10.208.0.0/12"], "10.224"), (["10.213.0.0/16", "10.214.1.1/32"], "10.215")):
            self.assertEqual(setup.free_net([ipaddress.ip_network(n) for n in taken]), free)
        with self.assertRaisesRegex(HmError, "VPN"):
            setup.free_net([ipaddress.ip_network("10.0.0.0/8")])


class Machine(HmTest):
    """A machine with Docker, where the user is in the docker group. Docker of hm is off."""

    def setUp(self):
        super().setUp()
        self.etc = self.home.parent / "etc"
        for name in ("docker", "hm", "wants"):
            (self.etc / name).mkdir(parents=True)
        self.daemon, self.enabled, self.config, self.net = self.etc / "docker/daemon.json", self.etc / "wants/hm-docker", self.etc / "hm/docker.json", self.etc / "hm/net"
        self.daemon.write_text('{"dns": ["10.0.0.2"], "log-driver": "journald"}')
        for name in ("subuid", "subgid", "unit", "dockerd"):
            (self.etc / name).write_text(OTHERS if name.startswith("sub") else "")
        self.ran, self.user, self.accepts, self.starts, self.out = [], False, True, True, io.StringIO()
        (self.etc / "os-release").write_text("NAME=Ubuntu\nID=ubuntu\n")
        self.direct, self.can_repair = "", True
        self.version, self.active, self.addresses, self.firewall, self.rules = "28.0.4", set(), "", "", ""
        self.service(False)
        for target, name, value in (
                (setup, "SUBUID", str(self.etc / "subuid")), (setup, "SUBGID", str(self.etc / "subgid")), (setup, "THEIRS", str(self.daemon)),
                (setup, "NET", str(self.net)), (setup, "CONFIG", str(self.config)), (setup, "ENABLED", str(self.enabled)), (setup, "ENFORCING", str(self.etc / "enforce")),
                (setup, "OS_RELEASE", str(self.etc / "os-release")), (setup, "FIREWALLD", str(self.etc / "firewalld")),
                (setup, "UNIT", str(self.etc / "unit")), (setup, "DOCKERD", str(self.etc / "dockerd")), (disk, "DATA", str(self.etc / "data")),
                (setup, "runner", self.runner), (setup, "_systemd", lambda: True), (setup, "WAIT", 2),
                (setup, "_has_user", lambda: self.user), (setup, "_members", lambda group: [pwd.getpwuid(os.getuid()).pw_name]),
                (setup.shutil, "which", lambda name: "/usr/bin/" + name), (setup.time, "sleep", lambda s: None),
                (setup.os, "geteuid", lambda: UID), (docker, "join_group", lambda command: None)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def service(self, runs):
        self.docker.rules = [] if runs else [([], "", "Cannot connect", 1)]

    def runner(self, argv, input=None, text=None, stdout=None):
        self.ran.append(argv)
        args, code, out = [a for a in argv if a != "sudo"], 0, ""
        if args[0] == "timeout":
            args = args[2:]
        if args[0] == "useradd":
            self.user = True
        elif args[0] == "userdel":
            self.user = False
        elif args[0] == str(self.etc / "dockerd"):
            if args[1] == "--version":
                out = f"Docker version {self.version}, build x\n"
            else:
                code = 0 if self.accepts else 1
        elif args[0] == "systemctl":
            code = self.systemctl(*args[1:])
        elif args[0] == "ip":
            out = self.addresses if "addr" in args else ""
        elif args[0] == "iptables":
            self.assertEqual(args[1:], ["-S", "DOCKER-USER"])
            out = "-N DOCKER-USER\n-A DOCKER-USER -j HM-FORWARD\n" + self.rules + "-A DOCKER-USER -j RETURN\n"
        elif args[:2] == ["sh", "-c"] and "--direct" in args[2]:
            code, out = (1, "") if self.direct is None else (0, self.direct)
        elif args[0] == setup.FIREWALL:
            if args[1] == "up":
                self.fw_up()
            if args[1] == "down":
                self.active.discard("hm-fw")   # it stops that service itself
            code, out = (1 if self.firewall else 0), self.firewall if args[1] == "check" else ""
        elif args[0] not in ("groupadd", "usermod", "curl", "journalctl", setup.KEEP) and args[:2] != ["sh", args[1] if "get-docker" in args[1] else ""]:
            self.assertTrue(all(a.startswith(str(self.etc)) for a in args[1:] if a.startswith("/")), args)
            return subprocess.run(args, input=input, text=text, stdout=stdout)
        return subprocess.CompletedProcess(argv, code, out)

    def fw_up(self):
        if self.can_repair:
            self.firewall = ""

    def systemctl(self, verb, *args):
        if verb == "is-active":
            return 0 if args[0] in self.active else 3
        self.assertIn(args, ((), ("hm-docker",), ("--now", "hm-docker"), ("hm-fw",)), "only hm's own services may be touched")
        if args == ("hm-fw",):   # the one that puts firewall rules back
            self.assertEqual(verb, "start")
            self.active.add("hm-fw")
            return 0
        if verb == "enable" and not self.enabled.is_symlink():
            self.enabled.symlink_to("x")
        if verb == "disable":
            self.enabled.unlink(missing_ok=True)
            self.service(False)
        if verb in ("start", "restart"):
            if isinstance(self.starts, BaseException):
                raise self.starts
            self.service(self.starts)
            if self.starts:
                self.fw_up()
        return 0

    def files(self):
        return {str(f.relative_to(self.etc)): "" if f.is_symlink() else f.read_text() for f in self.etc.rglob("*") if f.is_file() or f.is_symlink()}

    def setup(self, *argv):
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            return setup.setup(list(argv))

    def services(self):
        """What systemctl was asked to do."""
        return [" ".join(c[c.index("systemctl") + 1:]) for c in self.ran if "systemctl" in c and "is-active" not in c]

    def assert_machine_untouched(self):
        """The first rule: nothing of the machine's own Docker is stopped, started, changed or hidden."""
        self.assertEqual(self.daemon.read_text(), '{"dns": ["10.0.0.2"], "log-driver": "journald"}')
        looks = {("info",), ("ps",), ("inspect",), ("network", "ls"), ("network", "inspect")}
        for call in self.old_docker.calls:
            self.assertTrue(tuple(call[:1]) in looks or tuple(call[:2]) in looks, call)
        for command in self.ran:
            if "systemctl" not in command:
                self.assertNotIn("docker.service", " ".join(command))


class Setup(Machine):
    def test_adds_the_service(self):
        self.setup("--yes")
        self.assertEqual(self.net.read_text(), "HM_NET=10.213\n")
        self.assertEqual(self.config.read_text(), setup.docker_json("10.213", {"dns": ["10.0.0.2"]}))
        self.assertEqual(ids((self.etc / "subuid").read_text())[1000], os.getuid())
        self.assertEqual(self.services(), ["daemon-reload", "reset-failed hm-docker", "enable hm-docker", "start hm-docker", "start hm-fw"])
        said = self.out.getvalue()
        for words in ("The service hm-docker", "10.213.0.0/16", "The same dns as in", "does not change or restart", "Next: hm init"):
            self.assertIn(words, said)
        self.assertNotIn("10.0.0.2", said)   # the address of a proxy can hold a password
        self.assert_machine_untouched()
        # Again: nothing to do.
        self.ran.clear()
        before = self.files()
        self.setup()
        self.assertEqual((self.files(), self.services()), (before, []))
        self.assertNotIn("useradd", str(self.ran))

    def test_files_for_projects_that_are_gone_come_back(self):
        """packaging/hm-keep made them when hm was installed, and somebody removed them."""
        self.setup("--yes")
        self.ran.clear()
        with mock.patch.object(versions, "own", lambda: "0.3.0-aaaaaaaaaaaa"), mock.patch.object(versions, "KEPT", self.home / "kept"):
            with self.assertRaisesRegex(HmError, "nothing was changed"):
                self.setup()
            self.assertNotIn(["sudo", setup.KEEP], self.ran)
            self.setup("--yes")
        self.assertIn(["sudo", setup.KEEP], self.ran)
        self.assertEqual(self.services(), [])

    def test_asks(self):
        before = self.files()
        with self.assertRaisesRegex(HmError, "nothing was changed"):
            self.setup()
        self.assertEqual((self.files(), self.services(), self.user), (before, [], False))
        with mock.patch("sys.stdin", mock.Mock(isatty=lambda: True, readline=lambda: "\n")), self.assertRaisesRegex(HmError, "Nothing was changed"):
            self.setup()
        self.assertEqual((self.files(), self.services(), self.user), (before, [], False))

    def test_old_projects(self):
        config.write_private(config.paths().config_dir / "app.env", "PROJECT_DIR=/x\nHM_BASE_IMAGE=python:3.14-trixie\nHM_PACKAGES=redis-server jq\n")
        self.setup("--yes")
        self.assertIn("Your projects of hm 0.2 go on as before: app.", self.out.getvalue())
        self.assertIn("  hm init ~/ws/app-try --repo URL --image python:3.14-trixie --packages 'redis-server jq' --ports 8080:3000 --memory 8g\n", self.out.getvalue())
        self.assertIn("such as .env, are not in a clone", self.out.getvalue())
        self.assert_machine_untouched()

    def test_a_range_that_is_taken(self):
        self.addresses = "9: tun0    inet 10.213.7.1/24 scope global tun0"
        self.old_docker.on("network ls", out="abc\n")
        self.old_docker.on("network inspect", out="10.214.0.0/16\n")
        self.setup("--yes")
        self.assertEqual(self.net.read_text(), "HM_NET=10.215\n")
        # Once projects have addresses from it, it stays, also when something else takes it later.
        self.addresses = "9: tun0    inet 10.215.7.1/24 scope global tun0"
        self.setup("--yes")
        self.assertEqual(self.net.read_text(), "HM_NET=10.215\n")
        self.assertEqual(self.setup("--check"), 1)
        self.assertIn("10.215.7.0/24 is in it", self.out.getvalue())

    def test_refuses(self):
        cases = {"firewalld is active": lambda: self.active.add("firewalld"),
                 "SELinux is on here": lambda: (self.etc / "enforce").write_text("1"),
                 "with nftables": lambda: self.old_docker.info.update(FirewallBackend={"Driver": "nftables"}),
                 "Docker 28 or newer.*27.5.1": lambda: setattr(self, "version", "27.5.1"),
                 "does not run from it": lambda: (self.etc / "unit").unlink(),
                 "3.0 GB is free": lambda: setattr(disk, "free", lambda *_: 3 << 30)}
        for words, spoil in cases.items():
            with self.subTest(words), mock.patch.object(disk, "free", disk.free):
                before = self.active.copy(), self.version, dict(self.old_docker.info)
                spoil()
                files = self.files()
                with self.assertRaisesRegex(HmError, words + ".*Nothing was changed|from it"):
                    self.setup("--yes")
                self.assertEqual((self.files(), self.services(), self.user), (files, [], False))
                (self.etc / "unit").touch()
                (self.etc / "enforce").write_text("0")   # permissive: it only writes down what it would deny
                self.active, self.version, self.old_docker.info = before[0], before[1], before[2]
        self.setup("--yes")

    def fedora(self, conf="# FirewallBackend=iptables\nFirewallBackend=nftables\n"):
        (self.etc / "os-release").write_text("NAME=Fedora\nID=fedora\nID_LIKE=x\n")
        (self.etc / "enforce").write_text("1")
        (self.etc / "firewalld").mkdir(exist_ok=True)
        (self.etc / "firewalld/firewalld.conf").write_text(conf)
        self.active.add("firewalld")

    def test_fedora(self):
        self.fedora()
        self.setup("--yes")
        self.assertRegex(self.out.getvalue(), r"A zone for firewalld, hm-projects, in .*reach the network, but no services of this machine, except those that you add there.*Your zones and rules stay")
        self.assertNotIn("--reload", str(self.ran))   # it would drop what the owner has not saved
        self.assertEqual([c for c in self.services() if "firewalld" in c], [])
        self.setup("--undo", "--yes")
        self.assertIn("also the zone hm-projects of firewalld", self.out.getvalue())
        self.assert_machine_untouched()

    def test_firewalld_that_would_remove_the_rules(self):
        before = self.files()
        for words, conf, direct in (("uses iptables here", "FirewallBackend = iptables\n", ""), ("has direct rules", "", "ipv4 filter INPUT 0 -j DROP\n")):
            self.fedora(conf)
            self.direct = direct
            with self.assertRaisesRegex(HmError, f"firewalld {words}.*removes hm's firewall rules.*Nothing was changed"):
                self.setup("--yes")
            self.assertEqual((self.services(), self.user), ([], False))
            self.assertRegex(self.check_text(), f"PROBLEM  firewalld {words}.*projects may reach each other")
        self.assertEqual({k: v for k, v in self.files().items() if k in before and k != "os-release"}, {k: v for k, v in before.items() if k != "os-release"})
        self.direct = None
        with self.assertRaisesRegex(HmError, "firewalld does not answer.*Nothing was changed"):
            self.setup("--yes")
        self.active.clear()   # without it, neither matters
        self.setup("--yes")

    def check_text(self):
        self.out = io.StringIO()
        self.setup("--check")
        return self.out.getvalue()

    def test_refuses_before_it_installs_docker(self):
        (self.etc / "dockerd").unlink()
        for spoil in (lambda: self.active.add("firewalld"), lambda: (self.etc / "enforce").write_text("1\n")):
            self.active.clear()
            spoil()
            with mock.patch.object(setup.shutil, "which", lambda name: None), self.assertRaisesRegex(HmError, "Nothing was changed"):
                self.setup("--yes")
            self.assertEqual([r for r in self.ran if r[0] != "systemctl"], [])

    def test_a_service_that_does_not_start_leaves_nothing(self):
        for start in (False, KeyboardInterrupt()):
            for user in (False, True):
                self.starts, self.user, before = start, user, self.files()
                with self.assertRaisesRegex(HmError, "taken back. The Docker that this machine has was not touched"):
                    self.setup("--yes")
                self.assertEqual((self.files(), self.user), (before, user))
        self.assertIn(["sudo", setup.FIREWALL, "down"], self.ran)
        self.accepts = False
        with self.assertRaisesRegex(HmError, "does not accept the settings"):
            self.setup("--yes")
        self.assertEqual(self.files(), before)
        self.assert_machine_untouched()

    def test_new_settings_that_do_not_work(self):
        """The service was good before: it gets its earlier settings back, and is not removed."""
        self.setup("--yes")
        before = self.files()
        self.daemon.write_text('{"dns": ["10.0.0.3"]}')
        real, self.starts = self.systemctl, False

        def once(verb, *args):
            done = real(verb, *args)
            self.starts = self.starts or verb == "restart"
            return done
        with mock.patch.object(self, "systemctl", once), self.assertRaisesRegex(HmError, "taken back"):
            self.setup("--yes")
        self.assertEqual({**self.files(), "docker/daemon.json": ""}, {**before, "docker/daemon.json": ""})
        self.assertNotIn("disable", " ".join(self.services()))
        self.setup("--yes")
        self.assertIn("10.0.0.3", self.config.read_text())
        self.assertIn("hm-docker restarts", self.out.getvalue())

    def test_a_service_that_is_down_is_started(self):
        self.setup("--yes")
        self.service(False)
        self.setup("--yes")
        self.assertIn("hm starts it again", self.out.getvalue())
        self.assertEqual(self.services()[-2:], ["restart hm-docker", "start hm-fw"])

    def test_firewall_rules_that_are_gone_come_back(self):
        """Such as after a reload of firewalld with a direct rule, that was added after hm setup."""
        for prepare in (lambda: None, self.fedora):
            prepare()
            self.setup("--yes")
            before = self.files()
            self.firewall = "nothing leads to the chain HM-FORWARD\n"
            self.assertEqual(self.setup("--check"), 1)
            self.assertRegex(self.out.getvalue(), "nothing leads to the chain HM-FORWARD.*(?s:.*)may reach each other.*run: hm setup")
            self.ran.clear()
            self.out = io.StringIO()
            with self.assertRaisesRegex(HmError, "nothing was changed"):
                self.setup()
            self.assertRegex(self.out.getvalue(), "(?s)firewall rules are missing.*nothing leads to the chain HM-FORWARD.*Nothing restarts")
            self.assertNotIn("up", [c[-1] for c in self.ran])
            self.assertNotIn("hm is ready", self.out.getvalue())
            self.setup("--yes")
            self.assertEqual((self.services(), self.firewall, self.files()), ([], "", before))   # no restart, so no port closes
            self.assertIn("hm is ready", self.out.getvalue())
            self.ran.clear()
            self.setup()   # now there is nothing to do
            self.assertNotIn("up", [c[-1] for c in self.ran])
        self.assert_machine_untouched()

    def test_the_service_that_puts_rules_back(self):
        """Somebody stopped it. hm setup asks, starts it, and touches nothing else."""
        self.setup("--yes")
        self.assertIn("The service hm-fw puts them back when another program removes them", self.out.getvalue())
        self.active.discard("hm-fw")
        self.assertRegex(self.check_text(), "PROBLEM  nothing puts hm's firewall rules back.*run: hm setup")
        self.ran.clear()
        with self.assertRaisesRegex(HmError, "nothing was changed"):
            self.setup()
        self.assertEqual(self.services(), [])
        self.setup("--yes")
        self.assertEqual(self.services(), ["start hm-fw"])
        self.assertNotIn(["sudo", setup.FIREWALL, "up"], self.ran)
        self.assertNotIn("PROBLEM  nothing puts", self.check_text())
        self.setup("--undo", "--yes")
        self.assertNotIn("hm-fw", self.active)

    def test_what_happened_to_the_rules(self):
        self.setup("--yes")
        config.write_private(firewall.FILE, "1798570920 back nothing leads to the chain HM-FORWARD\n")
        self.assertRegex(self.check_text(), "note +another program removed firewall rules of hm on 2026-12-2.*What was wrong then: nothing leads to the chain HM-FORWARD")
        config.write_private(firewall._told(), "1798570920\n")
        self.setup("--undo", "--yes")
        self.assertFalse(firewall._told().exists())

    def test_rules_that_do_not_come_back(self):
        self.setup("--yes")
        self.out = io.StringIO()
        self.firewall, self.can_repair = "the rules in HM-FORWARD are not hm's\n", False
        with self.assertRaisesRegex(HmError, "could not put its firewall rules back: the rules in HM-FORWARD.*may reach each other"):
            self.setup("--yes")
        self.assertNotIn("hm is ready", self.out.getvalue())

    def test_rules_that_hm_cannot_look_at(self):
        self.setup("--yes")
        self.out = io.StringIO()
        self.firewall = "\n"   # it failed and said nothing, as without a password for sudo
        with self.assertRaisesRegex(HmError, "could not look at its firewall rules"):
            self.setup("--yes")
        self.assertNotIn("hm is ready", self.out.getvalue())

    def test_a_restart_that_would_stop_projects_says_so(self):
        self.setup("--yes")
        self.config.write_text("{}")
        for on, words in ((True, "Agents go on"), (False, "live-restore off, so this stops your new projects")):
            self.docker.info["LiveRestoreEnabled"] = on
            with self.assertRaisesRegex(HmError, "nothing was changed"):
                self.setup()
            self.assertRegex(self.out.getvalue(), f"hm-docker restarts. .*{words}")

    def test_a_service_without_the_safety_rules_is_not_good(self):
        self.docker.info["LiveRestoreEnabled"] = False
        with self.assertRaisesRegex(HmError, "taken back"):
            self.setup("--yes")


    def test_the_password_of_a_proxy(self):
        self.setup("--yes")
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o644)
        self.daemon.write_text('{"proxies": {"http-proxy": "http://me:secret@proxy.example"}}')
        self.daemon.chmod(0o644)
        self.setup("--yes")
        self.assertIn("secret", self.config.read_text())
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("secret", self.out.getvalue())

    def test_firewall_rules_of_yours(self):
        self.rules = "-A DOCKER-USER -d 192.168.0.0/16 -j DROP\n"
        self.setup("--yes")
        self.assertIn("The firewall chain DOCKER-USER has 1 rules that are not hm's", self.out.getvalue())


class InstallDocker(Machine):
    def test_missing_docker(self):
        (self.etc / "dockerd").unlink()
        members, groups = [], []
        with mock.patch.object(setup.shutil, "which", return_value=None), mock.patch.object(setup, "_members", lambda group: members), \
                mock.patch.object(docker, "join_group", side_effect=lambda command: groups.append(command) or (self.etc / "dockerd").touch()):
            with self.assertRaisesRegex(HmError, "nothing was changed"):
                self.setup()
            self.assertEqual(self.ran, [["systemctl", "is-active", "firewalld"]])   # that only looks
            self.setup("--yes")
        done = [c[:3] for c in self.ran]
        self.assertIn(["sudo", "groupadd", "-f"], done)
        self.assertEqual(groups[0][-2:], ["setup", "--yes"])

    def test_docker_from_somewhere_else(self):
        (self.etc / "dockerd").unlink()
        with self.assertRaisesRegex(HmError, "snap.*Nothing was changed"):
            self.setup("--yes")
        self.assertEqual(self.ran, [["systemctl", "is-active", "firewalld"]])   # that only looks

    def test_a_docker_that_does_not_run_is_left_alone(self):
        self.old_docker.on("", err="Cannot connect", code=1)
        self.setup("--yes")
        self.assertTrue(all("hm-docker" in s or s in ("daemon-reload", "start hm-fw") for s in self.services()))


class Undo(Machine):
    def setUp(self):
        super().setUp()
        self.setup("--yes")
        self.docker.containers.update({"hm-app": {"State": "running", "Labels": {}}, "hm-app-port-3000": {"State": "running", "Labels": {}}})
        config.save(config.Project("app", self.folder(), "node:24-trixie"))
        self.ran.clear()

    def test_undo_and_again(self):
        ids_before, net = (self.etc / "subuid").read_text(), self.net.read_text()
        with self.assertRaisesRegex(HmError, "nothing was changed"):
            self.setup("--undo")
        self.assertEqual(self.services(), [])
        self.setup("--undo", "--yes")
        self.assertIn("Your new projects stop, with everything that runs in them: app", self.out.getvalue())
        self.assertEqual(self.docker.find("stop")[0][:3], ["stop", "-t", "30"])
        self.assertEqual({c["State"] for c in self.docker.containers.values()}, {"exited"})
        self.assertFalse(self.enabled.is_symlink() or self.config.exists())
        self.assertIn(["sudo", setup.FIREWALL, "down"], self.ran)
        # With another base or range, hm setup could not bring the projects back.
        self.assertEqual(((self.etc / "subuid").read_text(), self.net.read_text()), (ids_before, net))
        self.assert_machine_untouched()
        with self.assertRaisesRegex(HmError, "nothing to take back"):
            self.setup("--undo", "--yes")
        self.setup("--yes")
        self.assertIn("hm-app", self.docker.containers)

    def test_projects_that_moved(self):
        self.setup("--undo", "--yes")
        self.assertNotIn("came from hm 0.2", self.out.getvalue())
        self.setup("--yes")
        for name in ("one", "two"):
            config.save(config.Project(name, self.folder(name), "node:24-trixie", extra={"from": "0.2"}))
        with self.assertRaisesRegex(HmError, "nothing was changed"):
            self.setup("--undo")
        self.assertIn("on neither side then: one, two. To take them back first: hm update --undo one, hm update --undo two", self.out.getvalue())

    def test_what_goes_on_without_docker(self):
        """containerd's own process for a container. The tests' own Docker, if any, has another namespace."""
        self.assertFalse(setup.still_running())
        for namespace, found in (("moby", False), ("hm", True)):
            process = subprocess.Popen(["/usr/bin/containerd-shim-runc-v2", "-c", "read x; :", "-namespace", namespace, "-id", "x"], executable="/bin/sh", stdin=subprocess.PIPE)
            try:
                self.assertEqual(setup.still_running(), found)
            finally:
                process.communicate(b"\n")

    def test_a_service_that_does_not_answer(self):
        self.service(False)
        self.starts = False
        self.setup("--undo", "--yes")
        self.assertIn("goes on until this machine restarts", self.out.getvalue())
        self.assertFalse(self.enabled.is_symlink())


class RemovalOfThePackage(HmTest):
    """before_removal in build-deb.sh, which runs as root when the package is removed, with stand-ins for what it calls."""

    def remove(self, answers):
        """answers: does hm's Docker answer: at once, after a start of its service, or never"""
        text = (Path(__file__).resolve().parent.parent / "packaging/build-deb.sh").read_text(encoding="utf-8")
        script = text.partition("before_removal=\"$(cat <<'EOT'\n")[2].partition("\nEOT\n")[0]
        there = self.home / "on"
        there.symlink_to("x")
        script = script.replace("/etc/systemd/system/multi-user.target.wants/hm-docker.service", str(there)).replace("/usr/share/harness-manager/hm-fw", "hm-fw")
        (self.home / "bin").mkdir()
        up = self.home / "up"
        if answers == "at once":
            up.touch()
        for name, does in (("docker", f'[ -e {up} ] || exit 1\ncase "$*" in *" ps -q") echo c1 ;; esac'), ("hm-fw", ""),
                           ("systemctl", f'case "$1 {answers}" in "start later") touch {up} ;; "start never") exit 1 ;; esac')):
            (self.home / "bin" / name).write_text(f'#!/bin/sh\necho "{name} $*" >> {self.home}/log\n{does}\n')
            (self.home / "bin" / name).chmod(0o755)
        done = subprocess.run(["sh", "-ec", script], env={**os.environ, "PATH": f"{self.home}/bin:{os.environ['PATH']}"}, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout, (self.home / "log").read_text()

    def test_docker_answers(self):
        said, ran = self.remove("at once")
        self.assertRegex(ran, "stop -t 30 c1\n(?s:.*)disable --now hm-docker\nhm-fw down\n$")
        self.assertNotIn("systemctl start", ran)
        self.assertNotIn("goes on", said)

    def test_its_service_was_stopped(self):
        """The containers go on without it, and only it can stop them."""
        said, ran = self.remove("later")
        self.assertRegex(ran, "systemctl start hm-docker\n(?s:.*)stop -t 30 c1\n(?s:.*)disable --now hm-docker\nhm-fw down\n$")
        self.assertNotIn("goes on", said)

    def test_docker_does_not_answer(self):
        said, ran = self.remove("never")
        self.assertNotIn("stop -t", ran)
        self.assertRegex(ran, "disable --now hm-docker\nhm-fw down\n$")
        self.assertIn("What still runs in your new projects goes on until this machine restarts.", said)


class InstallOfThePackage(HmTest):
    """after_install and after_removal in build-deb.sh: what an update of hm does to its services."""

    def run_part(self, name, *there):
        text = (Path(__file__).resolve().parent.parent / "packaging/build-deb.sh").read_text(encoding="utf-8")
        script = text.partition(f"{name}=\"$(cat <<'EOT'\n")[2].partition("\nEOT\n")[0] or text.partition(f"{name}='")[2].partition("'\n")[0]
        for path in ("/run/systemd/system", "/etc/systemd/system/multi-user.target.wants/hm-docker.service", "/usr/lib/systemd/system/hm-fw.service"):
            here = self.home / Path(path).name
            here.unlink(missing_ok=True) if here.name != "system" else here.mkdir(exist_ok=True)
            if here.name in there:
                here.symlink_to("/")
            script = script.replace(path, str(here))
        (self.home / "bin").mkdir(exist_ok=True)
        for command in ("systemctl", "python3"):
            (self.home / "bin" / command).write_text(f'#!/bin/sh\n[ {command} = python3 ] || echo "$*" >> {self.home}/log\n')
            (self.home / "bin" / command).chmod(0o755)
        (self.home / "log").write_text("")
        subprocess.run(["sh", "-ec", script.replace("/proc/sys", str(self.home))], env={**os.environ, "PATH": f"{self.home}/bin:{os.environ['PATH']}"}, check=True)
        return (self.home / "log").read_text().splitlines()

    def test_an_update(self):
        """The firewall rules of the new hm hold at once. hm's Docker, and with it the ports of projects, goes on."""
        self.assertEqual(self.run_part("after_install", "hm-docker.service"), ["daemon-reload", "restart hm-fw.service"])

    def test_without_hm_setup(self):
        self.assertEqual(self.run_part("after_install"), ["daemon-reload"])

    def test_a_step_back_to_an_hm_without_that_service(self):
        self.assertEqual(self.run_part("after_removal"), ["stop hm-fw.service", "daemon-reload"])
        self.assertEqual(self.run_part("after_removal", "hm-fw.service"), ["daemon-reload"])


class Check(Machine):
    def check(self, code):
        self.out = io.StringIO()
        with mock.patch.object(os, "access", return_value=True), mock.patch.object(project, "APPARMOR_PROFILE", "/"):
            real = os.path.exists
            with mock.patch.object(os.path, "exists", lambda path: str(path).startswith("/dev/") or real(path)):
                self.assertEqual(self.setup("--check"), code, self.out.getvalue())
        return self.out.getvalue()

    def test_good(self):
        self.setup("--yes")
        self.docker.info["ServerVersion"] = "28.0.4"
        before = self.files()
        text = self.check(0)
        self.assertNotIn("PROBLEM", text)
        self.assertNotIn("still runs", text)
        self.assertEqual(self.files(), before)
        self.docker.info["ServerVersion"] = "28.0.1"
        self.assertIn("28.0.4 is installed: to change to it, run: sudo systemctl restart hm-docker", self.check(0))

    def test_problems(self):
        self.assertIn("not set up: run: hm setup", self.check(1))
        self.setup("--yes")
        self.firewall = "the rules in HM-FORWARD are not hm's\n"
        self.assertRegex(self.check(1), "PROBLEM  firewall: the rules .*may reach each other.*run: hm setup")
        self.firewall = ""
        self.docker.info["LiveRestoreEnabled"] = False
        self.assertIn("PROBLEM  a restart of hm's Docker stops all projects", self.check(1))
        self.docker.info["LiveRestoreEnabled"] = True
        self.active.add("firewalld")
        self.assertIn("PROBLEM  firewalld", self.check(1))
        self.active.clear()
        (self.etc / "enforce").write_text("1")
        self.assertIn("PROBLEM  SELinux", self.check(1))
        (self.etc / "enforce").unlink()
        with mock.patch.object(disk, "free", lambda *_: 2 << 30):
            self.assertIn("Only 2.0 GB", self.check(1))
        self.service(False)
        self.assertIn("PROBLEM  hm's own Docker service does not answer", self.check(1))
