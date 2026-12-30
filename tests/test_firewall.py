"""packaging/hm-fw with stand-ins for iptables, ip and firewalld that remember what they were told, and what hm says about it.
No test touches the firewall of this machine. The real ones are in packaging/it.sh and packaging/fedora-test.sh."""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

from hmlib import cli, config, firewall, project
from tests.fake import HmTest, Replaced

HM_FW = Path(__file__).resolve().parent.parent / "packaging/hm-fw"
STAND_IN = r'''#!SHEBANG -IS
import json, re, sys
from pathlib import Path
state_file = Path("STATE")
s = json.loads(state_file.read_text())
name, args = Path(sys.argv[0]).name, sys.argv[1:]
s["ran"].append([name, *args])

def end(code=0, out=""):
    state_file.write_text(json.dumps(s))
    print(out, end="")
    sys.exit(code)

if name in s["broken"]:
    print(f"{name}: it does not work", file=sys.stderr)
    end(4)
if name in ("iptables", "ip6tables"):
    assert args[:2] == ["-w", "10"], args
    args, table = args[2:], "filter"
    if args[0] == "-t":
        table, args = args[1], args[2:]
    chains, (op, chain, *rule) = s[name][table], args
    rule = " ".join(rule)
    if op == "-N":
        if chain in chains:
            end(1)
        chains[chain] = []
    elif chain not in chains:
        end(1)
    elif op == "-S":
        end(0, f"-N {chain}\n" + "".join(f"-A {chain} {r}\n" for r in chains[chain]))
    elif op == "-P":
        s["policy"] = rule
    elif op == "-F":
        chains[chain] = []
    elif op == "-X":
        del chains[chain]
    elif op == "-I":
        chains[chain].insert(0, rule)
    elif op == "-A":
        chains[chain].append(rule)
    elif rule not in chains[chain]:   # -C and -D
        end(1)
    elif op == "-D":
        chains[chain].remove(rule)
elif name == "iptables-restore":
    assert args == ["-w", "10", "--noflush"], args
    for line in sys.stdin.read().splitlines():
        if line.startswith(":"):
            s["iptables"]["filter"][line[1:].split()[0]] = []
        elif line.startswith("-A "):
            _, chain, rule = line.split(" ", 2)
            s["iptables"]["filter"][chain].append(rule)
elif name == "ip":
    link = args[-1]
    if args[:2] == ["link", "show"]:
        end(0 if link in s["links"] else 1)
    if args[:2] == ["link", "add"]:
        s["links"].append(args[2])
    if args[:2] == ["link", "del"]:
        s["links"].remove(link)
elif name == "busctl":
    assert args[:2] == ["--auto-start=no", "call"], args   # it must not start a firewalld that is off
    if not s["firewalld"]:
        end(1)
    zones, (method, _, *words) = s["memory"], args[5:]
    if method == "getZoneOfInterface":
        end(0, 's "%s"\n' % next((z for z in zones if words[0] in zones[z]), ""))
    end(0, "b %s\n" % str(words[1] in zones[words[0]]).lower())
elif name == "firewall-cmd":
    assert s["firewalld"] and args[0] == "-q", args
    assert not {"--reload", "--complete-reload"} & set(args)   # it would drop what the owner has not saved
    saved = "--permanent" in args
    zones = s["saved" if saved else "memory"]
    option = {a.partition("=")[0]: a.partition("=")[2] for a in args if "=" in a}
    if "--delete-zone" in option:
        if zones.pop(option["--delete-zone"], None) is None:
            end(112)
        Path("ZONE").unlink(missing_ok=True)
    elif "--new-zone-from-file" in option:
        assert saved and option["--name"] not in zones
        text = Path(option["--new-zone-from-file"]).read_text()
        zones[option["--name"]] = [text]
        Path("ZONE").write_text(text)
    else:
        what = next(a for a in option if a != "--zone")
        have, value = zones[option["--zone"]], option[what]
        if what.startswith("--query"):
            end(0 if value in have else 1)
        have.append(value) if what.startswith("--add") else have.remove(value)
elif name == "sleep":   # what happens on the machine while "watch" waits. When there is nothing more, it ends
    if not s["happens"]:
        end(1)
    for change in s["happens"].pop(0):
        exec(change)
end()
'''
DNS, NONE = 'rule service name="dns" accept', 'rule priority="32767" reject'
OLD_ZONE = '''<?xml version="1.0" encoding="utf-8"?>
<zone target="ACCEPT">
  <short>hm projects</short>
  <port port="5432" protocol="tcp"/>
  <interface name="hmbr+"/>
</zone>
'''


class HmFw(HmTest):
    """The script itself. Only the names of files in it are other ones."""

    def setUp(self):
        super().setUp()
        self.at = self.home / "machine"
        (self.at / "bin").mkdir(parents=True)
        self.state, self.zone, self.said, self.forward = self.at / "state", self.at / "zones/hm-projects.xml", self.at / "said/firewall", self.at / "forward"
        text = HM_FW.read_text()
        for path, here in (("/etc/os-release", self.at / "os-release"), ("/etc/firewalld/zones", self.at / "zones"), ("/proc/sys/net/ipv4/ip_forward", self.forward),
                           ("/proc/net/if_inet6", self.at / "bin"), ("/run/hm-projects.xml", self.at / "new.xml"), ("/sys/class/net/hmbr*", self.at / "links/hmbr*"),
                           ("/var/lib/harness-manager/firewall", self.said)):
            self.assertIn(path, text)
            text = text.replace(path, str(here))
        self.script = self.at / "hm-fw"
        self.script.write_text(text)
        self.script.chmod(0o755)
        stand_in = STAND_IN.replace("SHEBANG", sys.executable).replace("STATE", str(self.state)).replace("ZONE", str(self.zone))
        for name in ("iptables", "ip6tables", "iptables-restore", "ip", "busctl", "firewall-cmd", "systemctl", "sleep"):
            (self.at / "bin" / name).write_text(stand_in)
            (self.at / "bin" / name).chmod(0o755)
        (self.at / "net").write_text("HM_NET=10.213\n")
        (self.at / "os-release").write_text("ID=ubuntu\n")
        self.forward.write_text("1\n")
        # A machine with rules of others: its Docker, a firewall, and the owner.
        tables = {"filter": {"INPUT": ["-j ufw-input"], "FORWARD": ["-j DOCKER-USER", "-j DOCKER-FORWARD", "-j ufw-forward"], "DOCKER-USER": ["-s 192.0.2.1 -j DROP"],
                             "DOCKER-FORWARD": ["-i docker0 -j ACCEPT"]}, "nat": {"POSTROUTING": ["-s 172.17.0.0/16 ! -o docker0 -j MASQUERADE"]}}
        self.put(iptables=tables, ip6tables={"filter": {"INPUT": ["-j ufw6-input"]}}, links=[], ran=[], broken=[], happens=[], policy="ACCEPT",
                 firewalld=False, memory={"trusted": ["lo-of-mine"], "public": []}, saved={"trusted": [], "public": []})
        self.before = self.others()

    def put(self, **changes):
        self.state.write_text(json.dumps({**(json.loads(self.state.read_text()) if self.state.exists() else {}), **changes}))

    def get(self, name):
        return json.loads(self.state.read_text())[name]

    def fw(self, command, code=0):
        self.put(ran=[])
        done = subprocess.run(["sh", str(self.script), command], env={"PATH": f"{self.at}/bin:{os.environ['PATH']}", "HM_NET_FILE": str(self.at / "net")},
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        if code is not None:
            self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        self.errors = done.stderr
        return done.stdout

    def others(self):
        """Every rule that is not hm's, in order."""
        return {(program, table, chain): [r for r in rules if "HM-FORWARD" not in r and "hmbr" not in r]
                for program in ("iptables", "ip6tables") for table, chains in self.get(program).items() for chain, rules in chains.items() if chain != "HM-FORWARD"}

    def watch(self, *happens):
        """happens: for every half minute, what changes on the machine. Returns the lines for hm, without the time."""
        self.put(happens=[[change] if change else [] for change in happens])
        self.fw("watch", None)
        return [re.sub(r"^\d+ ", "", line) for line in self.said.read_text().splitlines()] if self.said.exists() else []

    def fedora(self):
        (self.at / "os-release").write_text("NAME=Fedora\nID=fedora\n")
        self.zone.parent.mkdir()

    def changes(self):
        """What was asked for that changes something, without looks."""
        looks = {"-C", "-S", "show", "sleep", "busctl"}
        return [c for c in self.get("ran") if not looks & set(c)]


FLUSH = 's["iptables"]["filter"] = {c: [] for c in s["iptables"]["filter"]}'   # iptables -F
AWAY = 's["iptables"] = {"filter": {"INPUT": [], "FORWARD": []}, "nat": {"POSTROUTING": []}}; s["ip6tables"] = {"filter": {"INPUT": []}}'   # nft flush ruleset
JUMP = 's["iptables"]["filter"]["DOCKER-USER"].remove("-j HM-FORWARD")'


class Watch(HmFw):
    def test_what_another_program_removed_comes_back(self):
        self.fw("up")
        self.assertEqual(self.fw("check"), "")
        good = self.get("iptables")
        for name, change, words in (
                ("iptables -F", FLUSH, "nothing leads to the chain DOCKER-USER;nothing leads to the chain HM-FORWARD;the rules in HM-FORWARD are not hm's"),
                ("nft flush ruleset", AWAY, "nothing leads to the chain DOCKER-USER;.*;projects have no way to the internet .*"),
                ("only the way in", JUMP, "nothing leads to the chain HM-FORWARD"),
                ("other rules in its place", 's["iptables"]["filter"]["HM-FORWARD"] = ["-j ACCEPT"]', "the rules in HM-FORWARD are not hm's"),
                ("nat", 's["iptables"]["nat"]["POSTROUTING"].pop()', "projects have no way to the internet .*"),
                ("the bridge", 's["links"] = []', "the bridge hmbr255 is gone")):
            with self.subTest(name):
                self.put(iptables=good)
                self.said.unlink(missing_ok=True)
                said = self.watch(change, None)
                self.assertEqual(len(said), 1, said)
                self.assertRegex(said[0], f"^back {words}$")
                self.assertEqual(self.fw("check"), "")
                self.assertEqual(self.get("iptables")["filter"]["HM-FORWARD"], good["filter"]["HM-FORWARD"])

    def test_rules_of_others_stay_as_they_are(self):
        self.fw("up")
        self.assertEqual(self.others(), self.before)
        self.put(iptables=self.get("iptables"))
        # What is there when hm repairs is what somebody else wants now, also when that is new.
        self.watch(JUMP, 's["iptables"]["filter"]["FORWARD"] = ["-j my-tool"]; s["iptables"]["filter"]["my-tool"] = ["-j DROP"]', None)
        now = self.others()
        self.assertEqual(now["iptables", "filter", "FORWARD"], ["-j DOCKER-USER", "-j my-tool"])   # the way to hm's chain
        self.assertEqual({k: v for k, v in now.items() if k[2] not in ("FORWARD", "my-tool")}, {k: v for k, v in self.before.items() if k[2] != "FORWARD"})
        self.assertEqual(self.get("policy"), "ACCEPT")

    def test_it_changes_and_says_nothing_when_all_is_well(self):
        self.fw("up")
        self.assertEqual(self.watch(), [])   # what it does once when it starts
        first = self.changes()
        self.assertEqual(self.watch(None, None, None), [])
        self.assertEqual(self.changes(), first)
        self.assertFalse(self.said.parent.exists())
        self.assertEqual([c for c in self.get("ran") if c[0] in ("systemctl", "firewall-cmd")], [])

    def test_new_rules_after_an_update_are_not_news(self):
        """The service starts again with a new hm. What an older one did not have is no work of another program."""
        self.assertEqual(self.watch(), [])
        self.assertEqual(self.fw("check"), "")

    def test_forwarding_is_not_a_rule_of_hm(self):
        self.fw("up")
        self.forward.write_text("0\n")
        self.assertEqual(self.watch(None, None, None), ["missing the kernel does not forward packets (net.ipv4.ip_forward is 0)"])   # once
        self.assertEqual((self.forward.read_text(), self.get("policy")), ("0\n", "ACCEPT"))
        self.fw("up")   # hm setup, after a yes
        self.assertEqual((self.forward.read_text(), self.get("policy")), ("1\n", "DROP"))
        self.assertFalse(self.said.exists())   # so hm does not go on about it

    def test_what_cannot_be_put_back(self):
        self.fw("up")
        broken = JUMP + '; s["broken"] = ["iptables-restore"]; s["iptables"]["filter"]["HM-FORWARD"] = []'
        said = self.watch(broken, None, None, 's["broken"] = []', None)
        self.assertRegex(said[0], "^missing nothing leads to the chain HM-FORWARD;the rules in HM-FORWARD are not hm's$")
        self.assertRegex("\n".join(said[1:]), "^back .*$")   # one line each
        self.assertEqual(self.fw("check"), "")

    def test_the_journal_does_not_fill_up(self):
        """While a repair fails, it is tried again every half minute, for days. Why it fails is written down once."""
        self.fw("up")
        self.put(happens=[[JUMP + '; s["broken"] = ["iptables-restore"]; s["iptables"]["filter"]["HM-FORWARD"] = []']] + [[]] * 5)
        out = self.fw("watch", None)
        self.assertEqual(len(re.findall("^missing", out, re.MULTILINE)), 1, out)
        self.assertEqual((out + self.errors).count("iptables-restore: it does not work"), 1, out + self.errors)

    def test_what_somebody_else_put_right(self):
        """The list says what was wrong, not that it is right now."""
        self.fw("up")
        self.forward.write_text("0\n")
        said = self.watch(None, None, f'Path({str(self.forward)!r}).write_text("1")', None)
        self.assertEqual(said, [f"{what} the kernel does not forward packets (net.ipv4.ip_forward is 0)" for what in ("missing", "back")])

    def test_the_list_does_not_grow(self):
        self.fw("up")
        self.said.parent.mkdir()
        self.said.write_text("1 back x\n" * 150)
        self.assertEqual(len(self.watch(JUMP)), 100)
        self.assertEqual(self.said.stat().st_mode & 0o044, 0o044)   # hm reads it as you

    def test_down_leaves_nothing(self):
        """Also hm setup --undo and the removal of the package do this. It stops the service first, which would put all back."""
        self.fw("up")
        self.watch(JUMP)
        self.fw("down")
        self.assertEqual(self.get("ran")[0], ["systemctl", "stop", "hm-fw.service"])
        self.assertEqual(self.others(), self.before)
        self.assertNotRegex(json.dumps([self.get("iptables"), self.get("ip6tables")]), "HM-|hmbr")
        self.assertFalse(self.said.exists())

    def test_down_with_rules_that_are_there_twice(self):
        """Such as after "iptables-restore --noflush" with saved rules."""
        self.fedora()
        self.fw("up")
        twice = self.get("iptables")
        twice["nat"]["POSTROUTING"] *= 2
        twice["filter"]["DOCKER-USER"].insert(0, "-j HM-FORWARD")
        self.put(iptables=twice, ip6tables={"filter": {"INPUT": self.get("ip6tables")["filter"]["INPUT"] * 2}})
        self.fw("down")
        self.assertNotRegex(json.dumps([self.get("iptables"), self.get("ip6tables")]), "HM-|hmbr")
        self.assertEqual(self.others()["iptables", "nat", "POSTROUTING"], self.before["iptables", "nat", "POSTROUTING"] * 2)   # not hm's

    def test_help(self):
        self.assertEqual(subprocess.run(["sh", str(HM_FW)], env={**os.environ, "HM_NET_FILE": str(self.at / "net")}, capture_output=True).returncode, 1)


class Firewalld(HmFw):
    def setUp(self):
        super().setUp()
        self.fedora()

    def trusted(self, rule):
        return rule.replace("rule ", 'rule family="ipv4" source address="10.213.0.0/16" ', 1) if "service" in rule else rule.replace(" reject", ' family="ipv4" source address="10.213.0.0/16" reject')

    def closed(self, text):
        """The zone lets projects out, and to this machine only with names."""
        self.assertRegex(text, r'(?s)<zone target="ACCEPT">.*<interface name="hmbr\+"/>.*<rule>\s*<service name="dns"/>\s*<accept/>\s*</rule>\s*<rule priority="32767">\s*<reject/>\s*</rule>\s*</zone>\s*$')

    def test_while_it_is_off(self):
        self.fw("up")
        self.closed(self.zone.read_text())
        self.assertEqual(self.fw("check"), "")
        self.assertEqual([c for c in self.get("ran") if c[0] == "firewall-cmd"], [])

    def test_until_it_reloads(self):
        self.put(firewalld=True)
        self.fw("up")
        self.closed(self.zone.read_text())
        self.assertEqual(sorted(self.get("saved")), ["hm-projects", "public", "trusted"])   # so the documented command works at once
        self.assertEqual(self.get("saved")["trusted"], [])
        self.assertEqual(self.get("memory"), {"trusted": ["lo-of-mine", self.trusted(DNS), self.trusted(NONE), "hmb+"], "public": []})   # closed before it is used
        self.assertIn("-i hmbr+ -j DROP", self.get("ip6tables")["filter"]["INPUT"])
        self.assertEqual(self.fw("check"), "")
        self.fw("down")
        self.assertEqual((self.get("memory"), self.get("saved")), ({"trusted": ["lo-of-mine"], "public": []}, {"trusted": [], "public": []}))
        self.assertEqual((self.others(), list(self.zone.parent.iterdir())), (self.before, []))

    def test_what_was_saved_from_memory_goes_too(self):
        self.put(firewalld=True)
        self.fw("up")
        self.put(saved={**self.get("saved"), "trusted": self.get("memory")["trusted"]})
        self.fw("down")
        self.assertEqual(self.get("saved"), {"trusted": ["lo-of-mine"], "public": []})

    def test_from_0_3_0(self):
        """It let projects reach this machine. The zone gets closed without a reload, and keeps what the owner added."""
        for name, memory in (("reloaded", {"trusted": [], "hm-projects": ["hmbr+", "5432/tcp"]}), ("not reloaded", {"trusted": ["hmb+"]})):
            with self.subTest(name):
                self.zone.write_text(OLD_ZONE if name == "reloaded" else OLD_ZONE.rstrip("\n"))   # as some editors leave it
                self.put(firewalld=True, memory=memory, saved={"trusted": [], **({"hm-projects": [OLD_ZONE]} if name == "reloaded" else {})})
                self.assertRegex(self.fw("check", 1), "(?s)an old one.*projects can reach services of this machine that firewalld hides from your network")
                self.assertEqual(self.watch(), [])
                self.assertEqual(self.fw("check"), "")
                self.closed(self.zone.read_text())
                self.assertIn('<port port="5432" protocol="tcp"/>', self.zone.read_text())
                now = self.get("memory")
                self.assertEqual(now, {"trusted": [], "hm-projects": ["hmbr+", "5432/tcp", DNS, NONE]} if name == "reloaded" else {"trusted": ["hmb+", self.trusted(DNS), self.trusted(NONE)]})
                self.assertEqual(self.zone.read_text().count("32767"), 1)

    def test_one_that_starts_later(self):
        """Without the zone, it would cut projects off from the network."""
        self.zone.parent.rmdir()
        self.fw("up")
        said = self.watch(f's["firewalld"] = True; Path({str(self.zone.parent)!r}).mkdir()', None)
        self.assertRegex(said[0], "^back .*firewalld does not let projects through")
        self.assertEqual(self.fw("check"), "")

    def test_a_zone_that_lost_the_rule(self):
        self.put(firewalld=True, memory={"trusted": [], "hm-projects": ["hmbr+"]}, saved={"trusted": [], "hm-projects": []})
        self.fw("up")
        self.assertEqual(self.watch('s["memory"]["hm-projects"] = ["hmbr+", "mine"]', None), ["back projects can reach services of this machine that firewalld hides from your network"])
        self.assertEqual(self.get("memory")["hm-projects"], ["hmbr+", "mine", DNS, NONE])

    def test_a_zone_that_the_owner_chose(self):
        self.put(firewalld=True, memory={"trusted": [], "public": ["hmbr+"]})
        self.fw("up")
        self.assertEqual(self.get("memory"), {"trusted": [], "public": ["hmbr+"]})
        self.assertEqual(self.fw("check"), "")

    def test_on_ubuntu_nothing_of_it(self):
        (self.at / "os-release").write_text("ID=ubuntu\n")
        self.fw("up")
        self.assertEqual(self.fw("check"), "")
        self.assertEqual([c for c in self.get("ran") if c[0] in ("busctl", "firewall-cmd", "ip6tables")], [])
        self.assertFalse(self.zone.exists())


class Tell(HmTest):
    """What the next hm command says."""

    def setUp(self):
        super().setUp()
        self.file = Path(firewall.FILE)
        self.at = int(time.mktime((2026, 12, 29, 14, 2, 0, 0, 0, -1)))
        for patch in (mock.patch.object(cli.docker, "join_group"), mock.patch.object(os, "getuid", return_value=1000), mock.patch.object(project, "APPARMOR_PROFILE", "/")):
            patch.start()
            self.addCleanup(patch.stop)
        self.p = config.Project("app", self.folder(), "node:24-trixie")
        config.save(self.p)
        project.create(self.p)

    def hm(self, *argv):
        """(stdout, stderr) in one line each."""
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(self.stderr()) as err, contextlib.suppress(Replaced):
            cli.main(list(argv))
        return out.getvalue(), " ".join(err.getvalue().split())

    def stderr(self):
        stream = io.StringIO()
        stream.isatty = lambda: self.on_terminal
        return stream

    on_terminal = False

    def write(self, *lines):
        self.file.parent.mkdir(exist_ok=True)
        self.file.write_text("".join(f"{self.at + 60 * n} {line}\n" for n, line in enumerate(lines)))

    def test_nothing_happened(self):
        self.assertEqual(self.hm("ls")[1], "")
        self.assertFalse(firewall._told().exists())
        self.assertEqual(firewall.history(), "")

    def test_once(self):
        self.write("back nothing leads to the chain HM-FORWARD")
        out, err = self.hm("ls")
        self.assertRegex(err, "^Another program removed firewall rules of hm on 2026-12-29 at 14:02. hm has put them back, and nothing restarted. "
                              "For up to half a minute, your new projects could reach each other, or had no internet.$")
        self.assertNotIn("firewall", out)
        self.assertEqual(self.hm("ls")[1], "")
        self.write("back x", "back nothing leads to the chain DOCKER-USER;nothing leads to the chain HM-FORWARD", "back x")
        self.assertRegex(self.hm("ls")[1], "2 times since 2026-12-29 at 14:03, the last time on 2026-12-29 at 14:04.*sudo systemctl restart docker$")
        self.assertEqual(self.hm("ls")[1], "")
        self.assertRegex(firewall.history(), "3 times since .*What was wrong then: x$")

    def test_every_command_on_a_terminal(self):
        for command in (("ls",), ("run", "app", "--", "true"), ("set", "app"), ("account", "ls")):
            with self.subTest(command):
                self.on_terminal = True
                self.write("back x")
                self.assertIn("removed firewall rules of hm", self.hm(*command)[1])
                self.assertNotIn("removed firewall rules", self.hm(*command)[1])
                firewall.forget()

    def test_never_where_nobody_reads_it(self):
        """An editor and a script would swallow the one time that it is said."""
        self.write("back x")
        for command in (("acp", "app", "claude"), ("ls", "--json"), ("ls", "-q"), ("run", "app", "--", "true")):
            with self.subTest(command):
                out, err = self.hm(*command)
                self.assertNotIn("firewall", out + err)
                if "--json" in command:
                    json.loads(out)
        self.assertIn("removed firewall rules", self.hm("ls")[1])

    def test_what_is_still_missing_is_said_every_time(self):
        self.write("back x", "missing the kernel does not forward packets (net.ipv4.ip_forward is 0)")
        for command in (("ls",), ("ls", "--json"), ("ls", "--json"), ("acp", "app", "claude"), ("run", "app", "--", "true")):
            with self.subTest(command):
                out, err = self.hm(*command)
                self.assertRegex(err, r"WARNING: hm's firewall rules are not complete.*\(net.ipv4.ip_forward is 0\). Your new projects may reach each other.*Run: hm setup")
                self.assertNotIn("firewall", out)
        self.write("back x", "missing y", "back y")   # perhaps not by hm
        self.assertRegex(self.hm("ls")[1], "They are back, and nothing restarted. Until then, your new projects could reach each other")
        self.assertRegex(firewall.history(), "They are back. What was wrong then: y$")

    def test_only_what_hm_fw_writes(self):
        self.write("back \x1b[31mred", "nonsense")
        self.file.write_text(self.file.read_text() + "x\n12 other y\n\n99999999999999999999 back z\n")
        self.assertEqual([(what, text) for _, what, text in firewall.events()], [("back", "[31mred")])
        self.file.write_bytes(b"\xff\xfe\n")
        self.assertEqual(self.hm("ls")[1], "")

    def test_a_home_folder_that_is_full(self):
        self.write("back x")
        with mock.patch.object(config, "write_private", side_effect=OSError(28, "No space left")):
            self.assertIn("removed firewall rules", self.hm("ls")[1])


del HmFw   # only what is made from it has tests
