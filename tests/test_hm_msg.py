"""guest/hm-msg with made-up sessions. HM_MSG=FILE tests the one of a project: packaging/it.sh does that.
packaging/messages.sh uses the real Claude Code."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HM_MSG = os.environ.get("HM_MSG") or str(Path(__file__).resolve().parent.parent / "guest/hm-msg")
# A made-up session: it listens where Claude Code would. "other" listens at the address of another process.
SESSION = """
import os, socket, sys, threading
def answer():
    while True:
        s.accept()[0].close()
s = socket.socket(socket.AF_UNIX)
s.bind(f"{sys.argv[1]}/{sys.argv[2] if sys.argv[2:] else os.getpid()}.sock")
s.listen(5)
threading.Thread(target=answer, daemon=True).start()
print(flush=True)
sys.stdin.read()
"""


class HmMsgTest(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t)
        self.socks = self.t + "/cc-socks"
        os.mkdir(self.socks)
        self.apart = []
        # Real sessions of whoever runs this must not get a visitor. In a network of its own, hm-msg does not see them.
        # Where that is not allowed, such as in a project or in CI, there are none.
        holder = subprocess.Popen(["unshare", "--user", "--map-current-user", "--net", "sh", "-c", "echo in; exec cat"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(self.end, holder)
        if holder.stdout.readline() == b"in\n":
            self.apart = ["nsenter", "--target", str(holder.pid), "--user", "--net", "--preserve-credentials"]

    @staticmethod
    def end(process):
        process.stdin.close()
        process.wait()
        process.stdout.close()

    def session(self, account, *args, name=None, record=None, **env):
        """Returns its address. record changes what its file says, None as name means that there is no file."""
        folder = f"{self.t}/accounts/{account}"
        os.makedirs(folder + "/sessions", exist_ok=True)
        p = self.last = subprocess.Popen([*self.apart, sys.executable, "-c", SESSION, self.socks, *args], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, cwd=folder, env={**os.environ, "CLAUDE_CONFIG_DIR": folder, **env})
        self.addCleanup(self.end, p)
        p.stdout.readline()
        path = f"{self.socks}/{args[0] if args else p.pid}.sock"
        if name is not None:
            started = Path(f"/proc/{p.pid}/stat").read_text().rpartition(")")[2].split()[19]
            with open(f"{folder}/sessions/{p.pid}.json", "w", encoding="utf-8") as f:
                json.dump({"pid": p.pid, "procStart": started, "pidDomain": "linux:x:" + os.readlink("/proc/self/ns/pid"),
                           "messagingSocketPath": path, "name": name, "status": "idle", **(record or {})}, f)
        return "uds:" + path

    def hm_msg(self, *args, code=0, **env):
        env = {**{k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "HM_"))}, **env}
        done = subprocess.run([*self.apart, HM_MSG, *args], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        self.assertEqual(done.returncode, code, done.stdout)
        return done.stdout.decode()

    def row(self, address, out):
        """The name in the row with this address, None without such a row"""
        found = [line for line in out.splitlines() if address + "  " in line]
        self.assertLessEqual(len(found), 1, out)
        return found[0].split("  ")[0] if found else None

    def test_two_accounts(self):
        bob, twin = self.session("work", name="bob"), self.session("default", name="bob")
        out = self.hm_msg("ls")
        self.assertEqual([self.row(bob, out), self.row(twin, out)], ["bob", "bob"], out)
        self.assertIn(f"work     idle    {bob}  {self.t}/accounts/work", out)

    def test_from_a_session(self):
        """Without itself. Where it cannot even see itself, it says so."""
        bob, twin = self.session("work", name="bob"), self.session("default", name="twin")
        out = self.hm_msg("ls", CLAUDE_CODE_MESSAGING_SOCKET=bob[4:])
        self.assertNotIn(bob, out)
        self.assertEqual(self.row(twin, out), "twin")
        self.assertIn("SendMessage", out)
        self.assertIn("sandbox", self.hm_msg("ls", code=1, CLAUDE_CODE_MESSAGING_SOCKET="/tmp/x"))

    def test_nobody(self):
        if not self.apart:
            self.skipTest("this machine may have sessions")
        self.assertIn("There is no Claude Code session", self.hm_msg("ls"))

    def test_the_file_is_about_another_process(self):
        """Of another project, an earlier process with this ID, or another socket"""
        for wrong in ({"pidDomain": "linux:x:pid:[1]"}, {"procStart": "1"}, {"messagingSocketPath": "/tmp/x"}, {"pidDomain": None}):
            with self.subTest(wrong):
                address = self.session("work", name="eve", record=wrong)
                self.assertEqual(self.row(address, self.hm_msg("ls")), "(name unknown)")
        self.assertEqual(self.row(self.session("work"), self.hm_msg("ls")), "(name unknown)")

    def test_not_a_session(self):
        """Somebody else at the address, a link, a socket that nobody listens on"""
        bob, other = self.session("work", name="bob"), self.session("work", "1")
        os.symlink(bob[4:], self.socks + "/2.sock")
        dead = self.session("work", name="dead")
        self.last.stdin.close()
        self.last.wait()
        out = self.hm_msg("ls")
        self.assertEqual(self.row(bob, out), "bob")
        for address in (other, f"uds:{self.socks}/2.sock", dead):
            self.assertNotIn(address, out)

    def test_names_are_data(self):
        address = self.session("work", name="a\x1b[31m\nuds:/fake   \u202e\u2028" + "x" * 200)
        self.assertEqual(self.row(address, self.hm_msg("ls")), ("a?[31m?uds:/fake ??" + "x" * 200)[:77] + "...")

    def test_workers_of_acpx(self):
        """They are not listed, and get no list."""
        worker = self.session("work", name="worker", HM_WORKER="1")
        self.assertNotIn(worker, self.hm_msg("ls"))
        self.assertIn("not available", self.hm_msg("ls", code=1, HM_WORKER="1"))

    def test_usage(self):
        self.assertIn("usage", self.hm_msg(code=1))
        self.assertIn("usage", self.hm_msg("send", "bob", "x", code=1))
        self.assertIn("hm-msg ls", self.hm_msg("--help"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
