"""The files in guest/ run inside a project container. Here they run in temporary folders, with
stand-ins for the tools, Docker and the package managers."""
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from hmlib import config

GUEST = Path(__file__).resolve().parent.parent / "guest"
BASH = ("boot.sh", "setup.sh", "update-tools.sh", "claude-worker")
PYTHON = ("launch", "portd.py", "acpx", "hm-msg", "qwen-models")


def script(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


class TempTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.t = Path(os.path.realpath(temp.name))

    def bash(self, source, code, env=None, ok=True):
        """Runs code after the functions of a script in guest/ were loaded."""
        done = subprocess.run(["bash", "-c", f'. "{GUEST}/{source}"\nT="{self.t}"\n{code}'], capture_output=True, text=True,
                              timeout=60, stdin=subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C.UTF-8", **(env or {})})
        if ok:
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done


class Files(unittest.TestCase):
    def test_syntax(self):
        for name in BASH:
            subprocess.run(["bash", "-n", GUEST / name], check=True)
        subprocess.run(["bash", "-n", GUEST / "acpx-completion.bash"], check=True)
        for name in PYTHON:
            compile((GUEST / name).read_text(), name, "exec")

    def test_they_can_be_started(self):
        for name in (*BASH, *PYTHON):
            self.assertTrue(os.access(GUEST / name, os.X_OK), name)

    def test_ascii(self):
        for name in (*BASH, *PYTHON, "acpx-completion.bash", "relay.js"):
            self.assertTrue((GUEST / name).read_bytes().isascii(), name)

    def test_seccomp_is_dockers_profile_plus_one_entry(self):
        # To take over a newer one, set commit to the newest of
        # https://github.com/moby/profiles/commits/main/seccomp/default.json, run this, and change the two values below:
        #   curl -fsSL https://raw.githubusercontent.com/moby/profiles/$commit/seccomp/default.json > default.json
        #   python3 -c 'import json, sys; d = json.load(open("default.json")); o = json.load(open("guest/seccomp.json"))["syscalls"][-1]
        #   o["comment"] = o["comment"].rsplit(" ", 1)[0] + " " + sys.argv[1]; d["syscalls"].append(o); print(json.dumps(d, indent="\t"))' $commit > new.json
        #   mv new.json guest/seccomp.json; sha256sum default.json; diff default.json guest/seccomp.json
        commit = "9ee3204f0d0cfa19ca2c6a7b0fcf5a2b353954ae"
        sha256 = "3320527d4568265ac97a077609b1bfd4cfd0d789eeb9239b7e094b1526675406"
        profile = json.loads((GUEST / "seccomp.json").read_text())
        own = profile["syscalls"].pop()
        self.assertEqual(own.pop("comment").split()[-1], commit)
        self.assertEqual(own, {"names": ["add_key", "keyctl", "pivot_root", "request_key"], "action": "SCMP_ACT_ALLOW"})
        self.assertEqual(hashlib.sha256(json.dumps(profile, indent="\t").encode()).hexdigest(), sha256)
        self.assertEqual(profile["defaultAction"], "SCMP_ACT_ERRNO")

    def test_tool_definitions(self):
        for file in (GUEST / "tools").glob("*.json"):
            spec = json.loads(file.read_text())
            with self.subTest(file.stem):
                self.assertLessEqual({"bin", "env", "cmd", "acp", "login_files", "account_env", "new_session", "resume", "status"}, set(spec))
                current = f"/opt/hm-tools/{file.stem}/current/"
                self.assertTrue(spec["bin"].startswith(current))
                if file.stem in ("gh", "gt", "fj"):   # so that git works after a login with them
                    self.assertEqual(spec["cmd"], ["/opt/hm/git-login", "run", file.stem])
                    continue
                self.assertIn(spec["bin"], spec["cmd"])
                for word in spec["cmd"] + (spec["acp"] or [])[:2]:
                    self.assertTrue(word.startswith(current) or word == "acp", word)
                self.assertTrue(all(isinstance(v, str) for v in spec["env"].values()))
        env = {t: json.loads((GUEST / f"tools/{t}.json").read_text())["account_env"] for t in ("claude", "qwen", "agy", "gh")}
        self.assertEqual(env, {"claude": "CLAUDE_CONFIG_DIR", "qwen": "QWEN_HOME", "agy": "HOME", "gh": None})
        self.assertLessEqual({f.stem for f in (GUEST / "tools").glob("*.json")}, set(config.ALL_TOOLS))


class Launch(TempTest):
    """Stand-in tools print what they were started with."""

    def setUp(self):
        super().setUp()
        self.home, self.tools = self.t / "home", self.t / "tools"
        (self.home / ".accounts").mkdir(parents=True)
        show = "#!/bin/sh\nprintf '%s\\n' \"$0\" \"$@\"; echo ---; env\n"
        for tool, files in (("claude", ("bin/claude", "node")), ("qwen", ("node",)), ("agy", ("agy",)), ("gh", ("gh",))):
            for name in files:
                script(self.tools / tool / "1.0" / name, show)
            (self.tools / tool / "1.0/.lock").touch()
            (self.tools / tool / "current").symlink_to("1.0")

    def launch(self, *args, called="launch", env=None, status=None):
        """Runs the real file with other folders; tools/*.json come along changed in the same way."""
        guest = self.t / "guest"
        (guest / "tools").mkdir(parents=True, exist_ok=True)
        for f in (GUEST / "tools").glob("*.json"):
            changed = {"status": status} if f.stem == "claude" else {}
            (guest / "tools" / f.name).write_text(json.dumps({**json.loads(self.moved(f.read_text())), **changed}))
        script(guest / "launch", self.moved((GUEST / "launch").read_text()).replace("#!/usr/bin/python3 -I", f"#!{sys.executable} -I"))
        script(guest / "git-login", self.moved((GUEST / "git-login").read_text()))
        program = guest / "launch"
        if called != "launch":
            program = self.t / "bin" / called
            program.parent.mkdir(exist_ok=True)
            program.unlink(missing_ok=True)
            program.symlink_to(guest / "launch")
        done = subprocess.run([program, *args], capture_output=True, text=True, timeout=30, env={"PATH": os.environ["PATH"], **(env or {})})
        words, _, rest = done.stdout.partition("\n---\n")
        return done, words.split("\n"), dict(line.split("=", 1) for line in rest.splitlines() if "=" in line)

    def moved(self, text):
        return text.replace("/opt/hm-tools", str(self.tools)).replace("/home/dev", str(self.home)).replace("/opt/hm/git-login", str(self.t / "guest/git-login"))

    def account(self, name, keys=None):
        folder = self.home / ".accounts" / name
        folder.mkdir(parents=True)
        if keys is not None:
            (folder / ".hm-env.json").write_text(keys if isinstance(keys, str) else json.dumps(keys))
        return str(folder)

    def test_default_account(self):
        done, words, env = self.launch("claude", "-p", "two words")
        self.assertEqual(done.stderr, "")
        # The version's own path, so an update in between does not mix two versions.
        self.assertEqual(words, [str(self.tools / "claude/1.0/bin/claude"), "-p", "two words"])
        folder = self.home / ".accounts/claude/default"
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], str(folder))
        self.assertEqual(env["DISABLE_AUTOUPDATER"], "1")
        self.assertEqual(env["HOME"], str(self.home))
        self.assertEqual(env["PATH"].split(":")[0], str(self.home / ".local/bin"))
        for f in (folder, folder.parent):
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o700)

    def test_notes_which_accounts_a_project_uses(self):
        used = self.home / ".hm/used"
        self.account("claude/work")
        for tool in ("claude", "claude@work", "claude@work"):
            self.launch(tool)
        self.assertEqual(sorted(f.name for f in used.iterdir()), ["claude@default", "claude@work"])
        self.assertEqual(stat.S_IMODE(used.stat().st_mode), 0o700)
        shutil.rmtree(used)
        used.write_text("in the way")
        self.assertEqual(self.launch("claude")[0].returncode, 0)   # it is only a note

    def test_named_account_is_made_private(self):
        folder = Path(self.account("claude/work"))
        folder.chmod(0o755)
        _, _, env = self.launch("claude@work")
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], str(folder))
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)

    def test_unknown_account(self):
        self.account("claude/work")
        done, _, _ = self.launch("claude@wrok")
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("it has: work", done.stderr)
        self.assertIn("--new", done.stderr)
        self.assertFalse((self.home / ".accounts/claude/wrok").exists())
        done, _, env = self.launch("--new", "claude@wrok")
        self.assertEqual(done.returncode, 0)
        self.assertTrue(env["CLAUDE_CONFIG_DIR"].endswith("/claude/wrok"))

    def test_bad_names(self):
        for bad in ("claude@", "claude@../x", "claude@-x", "claude@a b", "codex", "../claude", "", "claude@x\n"):
            done, _, _ = self.launch("--new", bad)
            self.assertEqual((done.returncode, done.stdout), (2, ""), bad)
        self.assertEqual(list((self.home / ".accounts").iterdir()), [])

    def test_acp(self):
        for tool, program, rest in (("claude", "claude/1.0/node", [str(self.tools / "claude/1.0/bin/claude-agent-acp")]),
                                    ("qwen", "qwen/1.0/node", [str(self.tools / "qwen/1.0/bin/qwen"), "--acp"]),
                                    ("agy", "agy/1.0/agy", ["acp"])):
            _, words, _ = self.launch("--acp", tool)
            self.assertEqual(words, [str(self.tools / program), *rest])
        done, _, _ = self.launch("--acp", "gh")
        self.assertEqual((done.returncode, done.stdout), (2, ""))

    def test_antigravity_uses_home(self):
        _, _, env = self.launch("--new", "agy@work")
        self.assertEqual(env["HOME"], str(self.home / ".accounts/agy/work"))
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], str(self.home / ".config/git/config"))
        # What it starts gets the normal home folder back.
        _, _, env = self.launch("gh", env={"HOME": env["HOME"]})
        self.assertEqual(env["HOME"], str(self.home))

    def test_called_by_the_name_of_a_tool(self):
        _, words, env = self.launch("--acp", "--new", "x@y", called="claude")
        self.assertEqual(words[1:], ["--acp", "--new", "x@y"])    # all of it is for the tool
        self.assertTrue(env["CLAUDE_CONFIG_DIR"].endswith("/default"))

    def test_plain_name_inside_an_account_stays_there(self):
        folder = self.account("claude/work")
        _, _, env = self.launch(called="claude", env={"CLAUDE_CONFIG_DIR": folder})
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], folder)
        _, _, env = self.launch(called="claude", env={"CLAUDE_CONFIG_DIR": "/somewhere/else"})
        self.assertTrue(env["CLAUDE_CONFIG_DIR"].endswith("/.accounts/claude/default"))

    def test_account_keys(self):
        router = self.account("claude/router", {"ANTHROPIC_BASE_URL": "https://r.example", "ANTHROPIC_AUTH_TOKEN": "s3cret"})
        self.account("claude/work")
        _, _, env = self.launch("claude@router")
        self.assertEqual((env["ANTHROPIC_BASE_URL"], env["ANTHROPIC_AUTH_TOKEN"]), ("https://r.example", "s3cret"))
        inside = {k: v for k, v in env.items() if k.startswith(("ANTHROPIC", "HM_"))}
        # Another account must not send its login to that endpoint, and the same one still works.
        _, _, env = self.launch("claude@work", env=inside)
        self.assertFalse([k for k in env if k.startswith(("ANTHROPIC", "HM_ACCOUNT"))])
        _, _, env = self.launch("claude", env={**inside, "CLAUDE_CONFIG_DIR": router})
        self.assertEqual(env["ANTHROPIC_AUTH_TOKEN"], "s3cret")
        _, _, env = self.launch("gh", env=inside)
        self.assertEqual(env["ANTHROPIC_AUTH_TOKEN"], "s3cret")

    def test_the_account_folder_wins_over_its_keys(self):
        folder = self.account("claude/x", {"CLAUDE_CONFIG_DIR": "/elsewhere"})
        _, _, env = self.launch("claude@x")
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], folder)

    def test_keys_that_would_run_code_are_ignored(self):
        bad = ["HOME", "PATH", "LD_PRELOAD", "NODE_OPTIONS", "BASH_ENV", "ENV", "PYTHONPATH", "GIT_SSH_COMMAND"]
        self.account("claude/x", {**dict.fromkeys(bad, "/evil"), "ANTHROPIC_API_KEY": "s3cret"})
        done, _, env = self.launch("claude@x")
        self.assertNotIn("/evil", env.values())
        self.assertEqual((env["ANTHROPIC_API_KEY"], env["HM_ACCOUNT_KEYS"]), ("s3cret", "ANTHROPIC_API_KEY"))
        self.assertIn("LD_PRELOAD", done.stderr)
        self.assertNotIn("s3cret", done.stderr)
        # hm account set refuses the same ones.
        from hmlib import accounts
        self.assertIn(f'CODE = r"HOME|PATH|{accounts.CODE}"', (GUEST / "launch").read_text())

    def test_damaged_account_keys(self):
        for i, bad in enumerate(('{"A": "s3cret"', '["s3cret"]', '{"A B": "s3cret"}', '{"A": 5}', '{"A": "s3cret\\u0000"}')):
            self.account(f"claude/bad{i}", bad)
            done, _, _ = self.launch(f"claude@bad{i}")
            self.assertEqual((done.returncode, done.stdout), (1, ""), bad)
            self.assertIn(".hm-env.json", done.stderr)
            self.assertNotIn("s3cret", done.stderr)

    def test_status_line(self):
        status = ["--settings", '{"statusLine": 1}']
        _, words, _ = self.launch("claude", "fix it", status=status)
        self.assertEqual(words[1:], [*status, "fix it"])
        for own in (["--settings", "mine.json"], ["--settings=mine.json"], ["mcp", "list"]):
            _, words, _ = self.launch("claude", *own, status=status)
            self.assertEqual(words[1:], own)
        _, words, _ = self.launch("--acp", "claude", status=status)
        self.assertNotIn("--settings", words)

    def test_the_skill_for_antigravity(self):
        """It looks for skills in its own HOME, which is the account."""
        skill = self.home / ".accounts/agy/default/.agents/skills/hm-agents"
        self.launch("agy")
        self.assertEqual(os.readlink(skill), "/opt/hm/skills/hm-agents")
        skill.unlink()
        skill.mkdir()   # one of your own stays
        done, _, _ = self.launch("agy")
        self.assertEqual((done.stderr, skill.is_symlink()), ("", False))

    def test_the_projects_name(self):   # the skill hm-agents tells agents to use it
        self.assertEqual(self.launch("agy")[2]["HM_PROJECT"], os.uname().nodename)

    def test_claude_as_a_worker(self):
        """guest/acpx sets HM_WORKER. Only then, and only over ACP, claude-worker comes in between."""
        for args, env, worker in ((("--acp", "claude"), {"HM_WORKER": "1"}, True), (("--acp", "claude"), {}, False), (("claude",), {"HM_WORKER": "1"}, False)):
            got = self.launch(*args, env=env)[2]
            self.assertEqual((got.get("CLAUDE_CODE_EXECUTABLE"), got.get("HM_CLAUDE_OF_ACP")),
                             (f"{self.t}/guest/claude-worker", f"{self.tools}/claude/1.0/bin/claude-of-acp") if worker else (None, None))

    def test_a_window_belongs_to_the_tool_that_the_chooser_started(self):
        """Not to what an agent runs in it: "claude -p --resume" would change which conversation Continue opens."""
        self.account("claude/work")
        env = self.launch("claude@work", env={"HM_WINDOW": "w1", "HM_PANE": "%1"})[2]
        self.assertEqual((env["HM_WINDOW"], env["HM_PANE"]), ("w1", "%1"))
        for tool in ("claude", "qwen"):
            inner = self.launch(tool, env=env)[2]
            self.assertFalse({"HM_WINDOW", "HM_PANE"} & set(inner), tool)

    def test_new_models_for_qwen(self):
        """qwen-models gets the variables that Qwen gets, and neither its output nor its result matters."""
        self.account("qwen/work", {"OPENAI_API_KEY": "k"})
        script(self.t / "guest/qwen-models", f'#!/bin/sh\necho noise; echo noise >&2; echo "$QWEN_HOME $OPENAI_API_KEY $OPENAI_MODEL" >> {self.t}/asked; exit 3\n')
        for args in (("qwen@work",), ("--acp", "qwen@work"), ("claude",)):
            done, words, env = self.launch(*args, env={"OPENAI_MODEL": "m"})
            self.assertEqual((done.stderr, "noise" in done.stdout), ("", False))
        self.assertEqual((self.t / "asked").read_text(), f"{self.home}/.accounts/qwen/work k m\n" * 2)

    def test_tool_that_is_not_installed(self):
        (self.tools / "claude/current").unlink()
        done, _, _ = self.launch("claude")
        self.assertEqual((done.returncode, done.stdout), (127, ""))
        self.assertIn("hm update tools claude", done.stderr)
        self.assertFalse((self.home / ".accounts/claude").exists())

    def test_each_hm_starts_its_own_acpx(self):
        """The volume is shared, and a later hm can bring another one."""
        pin = json.loads((GUEST / "tools/acpx.json").read_text())["version"]
        for version in ("9.9.9", pin):
            script(self.tools / "acpx" / version / "node", '#!/bin/sh\necho "$1"\n')
            (self.tools / "acpx" / version / ".lock").touch()
        (self.tools / "acpx/current").symlink_to("9.9.9")
        self.assertEqual(self.launch("acpx")[0].stdout, f"{self.tools}/acpx/{pin}/bin/acpx\n")
        (self.tools / "acpx" / pin / ".lock").unlink()   # not there, or not completely
        self.assertEqual(self.launch("acpx")[0].stdout, f"{self.tools}/acpx/9.9.9/bin/acpx\n")

    def test_exit_code(self):
        script(self.tools / "claude/1.0/bin/claude", "#!/bin/sh\nexit 7\n")
        self.assertEqual(self.launch("claude")[0].returncode, 7)

    def test_a_running_tool_keeps_its_version(self):
        lock = self.tools / "claude/1.0/.lock"
        script(self.tools / "claude/1.0/bin/claude", f"#!/bin/sh\nflock -n -x {lock} true && echo free || echo held\n")
        self.assertEqual(self.launch("claude")[0].stdout, "held\n")
        self.assertEqual(subprocess.run(["flock", "-n", "-x", lock, "true"]).returncode, 0)
        # Another project cannot use the lock to stop this one.
        with open(lock) as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.assertEqual(self.launch("claude")[0].returncode, 0)


class Boot(TempTest):
    """boot.sh with its folders moved, and a dockerd that only writes down what happens to it."""

    FOLDERS = 'state=$T/state tools=$T/tools home=$T/home cgroup=$T/cgroup run=$T/run first=$T/first here=$T\nas_dev() { "$@"; }\n'

    def setUp(self):
        super().setUp()
        for folder in ("state", "home/.hm", "cgroup", "run/docker", "first", "tools/docker/29.1/bin", "bin"):
            (self.t / folder).mkdir(parents=True)
        (self.t / "tools/docker/29.1/.lock").touch()
        (self.t / "tools/docker/current").symlink_to("29.1")
        script(self.t / "tools/docker/29.1/bin/dockerd", f"""#!/usr/bin/env bash
            [ ! -e {self.t}/run/docker.pid ] || {{ echo "refused: old pid file" >> {self.t}/log; exit 1; }}
            echo $$ > {self.t}/run/docker.pid
            echo "start $* container=$container lock=$(flock -n -x {self.t}/tools/docker/29.1/.lock true && echo free || echo held)" >> {self.t}/log
            trap 'echo TERM >> {self.t}/log; [ -e {self.t}/slow ] || {{ rm {self.t}/run/docker.pid; exit 0; }}' TERM
            while :; do
              if grep -qs 1 {self.t}/cgroup/docker/cgroup.kill; then echo "containers gone" >> {self.t}/log; exit 0; fi
              sleep 0.05
            done""")
        (self.t / "portd.py").write_text("import time\nprint('portd', flush=True)\ntime.sleep(600)\n")

    def start(self, docker="1"):
        # A stand-in for apt-mark comes first, so no real package manager runs.
        script(self.t / "bin/apt-mark", f"#!/bin/sh\ncat {self.t}/installed\n")
        (self.t / "installed").write_text("git\nredis\nbase\n")
        (self.t / "state/packages.base").write_text("base\ngit\n")
        code = f'. "{GUEST}/boot.sh"\nT="{self.t}"\n{self.FOLDERS}main'
        p = subprocess.Popen(["bash", "-c", code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
                             env={**os.environ, "PATH": f"{self.t}/bin:{os.environ['PATH']}", "HM_DOCKER": docker})
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(self.kill_group, p.pid)
        return p

    def kill_group(self, group):   # only what the test started: it has its own session
        try:
            os.killpg(group, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def log(self):
        file = self.t / "log"
        return file.read_text().splitlines() if file.exists() else []

    def wait_for(self, what, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if what():
                return
            time.sleep(0.05)
        self.fail(f"waited too long; log: {self.log()}")

    def stop(self, p, seconds):
        started = time.monotonic()
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(20), 0)
        self.assertLess(time.monotonic() - started, seconds)

    def test_start_and_stop(self):
        (self.t / "run/docker.pid").write_text("1\n")          # left by an unclean stop
        (self.t / "run/docker/containerd.pid").write_text("1\n")
        p = self.start()
        self.wait_for((self.t / "run/hm-boot-id").exists)
        time.sleep(0.7)
        self.assertEqual(self.log(), [])                       # nothing before setup.sh is done
        (self.t / "state/ready").touch()
        self.wait_for(self.log)
        self.assertEqual(self.log(), [f"start --host=unix://{self.t}/run/docker.sock --group docker --default-address-pool base=10.212.0.0/16,size=24 container=docker lock=held"])
        self.assertFalse((self.t / "run/docker").exists())
        packages = self.t / "home/.hm/packages"
        self.wait_for(packages.exists)
        self.assertEqual(packages.read_text(), "redis\n")
        (self.t / "installed").write_text("git\nredis\nbase\nnginx\n")
        self.stop(p, 3)
        self.assertEqual(self.log()[1:], ["TERM"])
        self.assertEqual(packages.read_text(), "nginx\nredis\n")

    def test_stop_before_setup_is_done(self):
        p = self.start()
        self.wait_for((self.t / "run/hm-boot-id").exists)
        self.stop(p, 2)

    def test_the_containers_variables_for_acpx(self):
        """From the first process, and not what this script has: hm-environ is all that a worker gets."""
        (self.t / "first/environ").write_bytes(b"PATH=/image/bin\0OWN=a=b\0")
        self.start()
        file = self.t / "run/hm-environ"
        self.wait_for(file.exists)
        self.assertEqual((file.read_bytes(), file.stat().st_mode & 0o777), (b"PATH=/image/bin\0OWN=a=b\0", 0o644))

    def test_every_start_has_another_id(self):
        ids = set()
        for _ in range(2):
            (self.t / "run/hm-boot-id").unlink(missing_ok=True)
            p = self.start()
            self.wait_for(lambda: (self.t / "run/hm-boot-id").exists() and (self.t / "run/hm-boot-id").read_text().strip())
            ids.add((self.t / "run/hm-boot-id").read_text())
            self.stop(p, 2)
        self.assertEqual(len(ids), 2)

    def test_docker_that_dies_is_started_again(self):
        (self.t / "state/ready").touch()
        self.start()
        self.wait_for(self.log)
        os.kill(int((self.t / "run/docker.pid").read_text()), signal.SIGKILL)   # leaves its pid file behind
        self.wait_for(lambda: len(self.log()) == 2)
        self.assertTrue(self.log()[1].startswith("start "))

    def test_slow_containers_do_not_cost_docker_its_clean_stop(self):
        (self.t / "state/ready").touch()
        (self.t / "slow").touch()
        (self.t / "cgroup/docker").mkdir()
        p = self.start()
        self.wait_for(self.log)
        self.stop(p, 9.5)                                      # docker stop gives 10 seconds
        self.assertEqual(self.log()[1:], ["TERM", "containers gone"])

    def test_no_docker(self):
        (self.t / "state/ready").touch()
        (self.t / "cgroup/cgroup.controllers").write_text("cpu memory\n")
        p = self.start(docker="0")
        self.assertEqual(p.stdout.readline(), "portd\n")
        self.assertEqual(self.log(), [])
        self.assertFalse((self.t / "cgroup/init").exists())
        self.stop(p, 3)

    def test_docker_is_not_in_the_volume_yet(self):
        (self.t / "state/ready").touch()
        (self.t / "tools/docker/current").unlink()
        p = self.start()
        self.assertIn("hm update tools docker", p.stdout.readline())
        self.assertEqual(p.stdout.readline(), "portd\n")
        self.stop(p, 3)

    def test_nest_cgroups(self):
        cgroup = self.t / "cgroup"
        (cgroup / "cgroup.controllers").write_text("cpuset cpu io memory pids\n")
        (cgroup / "cgroup.procs").write_text("1\n7\n")
        # The first tries fail, as they do when "docker exec" adds a process in between.
        (cgroup / "cgroup.subtree_control").mkdir()
        done = self.bash("boot.sh", self.FOLDERS + """
            tries=0; sleep() { tries=$((tries + 1)); [ $tries -lt 3 ] || rmdir "$cgroup/cgroup.subtree_control"; }
            nest_cgroups; echo "tries $tries" """)
        self.assertEqual(done.stdout, "tries 3\n")
        self.assertEqual((cgroup / "cgroup.subtree_control").read_text(), "+cpuset +cpu +io +memory +pids\n")
        self.assertEqual((cgroup / "init/cgroup.procs").read_text(), "7\n")   # the last one written

    def test_cgroup_v1_is_left_alone(self):
        self.bash("boot.sh", self.FOLDERS + "nest_cgroups")
        self.assertEqual(list((self.t / "cgroup").iterdir()), [])

    def test_packages_that_failed_stay_on_the_list(self):
        (self.t / "state/packages.base").write_text("base\n")
        (self.t / "state/packages.missing").write_text("own-tool\n")
        self.bash("boot.sh", self.FOLDERS + 'manual_packages() { printf "base\\nredis\\n"; }; save_packages')
        self.assertEqual((self.t / "home/.hm/packages").read_text(), "own-tool\nredis\n")
        # A package manager that fails must not empty the list.
        self.bash("boot.sh", self.FOLDERS + "manual_packages() { return 1; }; save_packages")
        self.assertEqual((self.t / "home/.hm/packages").read_text(), "own-tool\nredis\n")


class Setup(TempTest):
    """setup.sh with its folders moved. Commands that need root only write down that they were called."""

    # The image has a user "node" with ID 1000, its own npm, and git.
    STANDINS = r"""
        state=$T/state tools=$T/tools home=$T/home etc=$T/etc bin=$T/bin plugins=$T/libexec/cli-plugins isolated=$T/isolated
        log() { echo "$*" >> "$T/log"; }
        as_dev() { "$@"; }
        id() { case "$*" in
          -u) echo 0 ;; "-u dev") grep -s . "$T/dev" ;; dev) [ -e "$T/dev" ] ;; "-nG dev") echo dev $(cat "$T/groups" 2>/dev/null) ;; esac; }
        getent() { case "$*" in
          "passwd 1000") [ ! -e "$T/node" ] || echo node:x:1000:1000::/home/node:/bin/bash ;;
          "group 1000") [ ! -e "$T/node-group" ] || echo node:x:1000: ;;
          *) return 2 ;; esac; }
        userdel() { log "userdel $*"; rm "$T/node"; }
        groupdel() { log "groupdel $*"; }
        groupadd() { log "groupadd $*"; }
        useradd() { log "useradd $*"; echo "$3" > "$T/dev"; }
        usermod() { log "usermod $*"; echo docker > "$T/groups"; }
        chown() { log "chown $*"; }
        getconf() { echo "glibc ${glibc:-2.41}"; }
        stat() { echo "${owner:-1000}"; }
        have() { grep -qxF -- "$1" "$T/installed"; }
        manual_packages() { sort "$T/installed"; }
        dnf() { apt-get "$@"; }
        apt-get() {
          local p; log "$manager $*"
          case "$*" in *broken*) return 1 ;; *install*) ;; *) return 0 ;; esac
          for p in "$@"; do case "$p" in -*|install|*::*|*=*) ;; *) echo "$p" >> "$T/installed" ;; esac; done; }
        """

    def setUp(self):
        super().setUp()
        for folder in ("state", "etc/skel", "etc/profile.d", "bin", "image", "isolated/app"):
            (self.t / folder).mkdir(parents=True)
        (self.t / "etc/skel/.bashrc").write_text("# from the image\n")
        for f in ("node", "node-group"):
            (self.t / f).touch()
        (self.t / "installed").write_text("git\n")
        script(self.t / "image/npm", "#!/bin/sh\n")

    def run_setup(self, code, ok=True, **env):
        # Only the programs that the image would have, so nothing here depends on this machine.
        for name in ("bash", "git", "useradd", "sudo", "setpriv", *"cat chmod cp cut dirname grep head ln mkdir mv readlink rm sed sort tail tr".split()):
            real = subprocess.run(["bash", "-c", f"type -P {name}"], capture_output=True, text=True).stdout.strip()
            link = self.t / "image" / name
            if not link.exists():
                link.symlink_to(real) if real else script(link, "#!/bin/sh\n")
        return self.bash("setup.sh", self.STANDINS + code, {"PATH": f"{self.t}/bin:{self.t}/image", "GIT_CONFIG_SYSTEM": str(self.t / "etc/gitconfig"), **env}, ok)

    def log(self):
        file = self.t / "log"
        return file.read_text().splitlines() if file.exists() else []

    def test_only_missing_packages_are_installed(self):
        self.run_setup("manager=apt; install_packages git jq curl; install_packages git jq curl")
        calls = self.log()
        self.assertEqual(len(calls), 2)
        self.assertRegex(calls[0], "^apt update ")
        self.assertRegex(calls[1], "^apt install .* jq curl$")

    def test_one_bad_package_does_not_cost_the_others(self):
        done = self.run_setup("""manager=apt; HM_PACKAGES="redis broken nginx" more_packages; echo "${failed[*]}" """)
        self.assertEqual(done.stdout, "broken\n")
        self.assertEqual((self.t / "state/packages.missing").read_text(), "broken\n")
        self.assertEqual((self.t / "installed").read_text(), "git\nredis\nnginx\n")
        self.run_setup("manager=apt; HM_PACKAGES= more_packages")
        self.assertFalse((self.t / "state/packages.missing").exists())

    def test_image_user_with_the_same_id_is_removed(self):
        self.run_setup("make_user")
        self.assertEqual(self.log(), [
            "userdel node", "groupdel node", "groupadd -o -g 1000 dev",
            f"useradd -o -u 1000 -g dev -M -d {self.t}/home -s /bin/bash dev", "groupadd -r docker", "usermod -aG docker dev"])
        self.assertIn("NOPASSWD", (self.t / "etc/sudoers.d/hm").read_text())

    def test_isolated_user(self):
        self.run_setup("make_user", HM_DEV_UID="1001", HM_SUDO="0")
        self.assertNotIn("userdel node", self.log())
        self.assertIn(f"useradd -o -u 1001 -g dev -M -d {self.t}/home -s /bin/bash dev", self.log())
        self.assertFalse((self.t / "etc/sudoers.d/hm").exists())

    def test_bad_user_id(self):
        for bad in ("0", "root", "1000;id"):
            self.assertNotEqual(self.run_setup("make_user", ok=False, HM_DEV_UID=bad).returncode, 0)
        self.assertEqual(self.log(), [])

    def test_a_finished_project_keeps_its_user(self):
        (self.t / "state/ready").touch()
        (self.t / "dev").write_text("1001\n")
        (self.t / "groups").write_text("docker\n")
        self.run_setup("make_user")   # without the ID that it was made with
        self.assertEqual(self.log(), ["groupadd -r docker"])
        self.assertFalse((self.t / "etc/sudoers.d/hm").exists())

    def test_home(self):
        self.run_setup("owner=0 make_home")
        home = self.t / "home"
        lines = (home / ".bashrc").read_text().splitlines()
        self.assertEqual(lines[0], "# from the image")
        self.assertIn("/etc/profile.d/hm.sh", lines[1])
        for f in (".hm/notes/claude", ".local/bin", ".config/git/config", ".accounts"):
            self.assertTrue((home / f).exists(), f)
        self.assertEqual(os.readlink(home / ".agents/skills/hm-agents"), "/opt/hm/skills/hm-agents")   # Qwen looks there
        self.assertEqual(self.log(), [f"chown dev:dev {self.t}/{d}" for d in ("home", "home/.accounts", "isolated/app")])
        # Again, after somebody changed things.
        (home / ".bashrc").write_text("mine\n. /etc/profile.d/hm.sh\n")
        (home / ".config/git/config").write_text("[user]\n")
        self.run_setup("make_home")
        self.assertEqual((home / ".bashrc").read_text(), "mine\n. /etc/profile.d/hm.sh\n")
        self.assertEqual((home / ".config/git/config").read_text(), "[user]\n")
        self.assertEqual(len(self.log()), 3)

    def test_an_existing_gitconfig_stays_the_only_one(self):
        (self.t / "home").mkdir()
        (self.t / "home/.gitconfig").touch()
        self.run_setup("make_home")
        self.assertFalse((self.t / "home/.config/git/config").exists())

    def test_profile(self):
        self.run_setup("write_profile", PATH=f"{self.t}/image:/usr/local/go/bin:/bad dir:$(id):/usr/bin")
        profile = self.t / "etc/profile.d/hm.sh"
        self.assertNotIn("bad", profile.read_text())
        self.assertNotIn("$(id)", profile.read_text())

        def path(before, shell="sh"):
            return subprocess.run([shell, "-c", f'. {profile}; echo "$PATH"'], env={"PATH": before}, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True).stdout.strip()
        home = "/home/dev/.local/bin:/home/dev/.cargo/bin:/home/dev/go/bin"
        # What the image had and /etc/profile dropped comes back, in the same order.
        self.assertEqual(path("/usr/bin:/bin"), f"{home}:{self.t}/image:/usr/local/go/bin:/usr/bin:/bin")
        # A second time changes nothing, so an active virtual environment stays in front.
        once = path("/usr/bin:/bin")
        self.assertEqual(path("/venv/bin:" + once, "bash"), "/venv/bin:" + once)

    def test_links(self):
        script(self.t / "image/npm", "#!/bin/sh\n")
        for _ in range(2):
            self.run_setup("link_tools")
            links = {f.name: os.readlink(f) for f in (self.t / "bin").iterdir()}
            self.assertEqual(links, {**{t: "/opt/hm/launch" for t in ("claude", "qwen", "agy", "gh", "gt", "fj")}, "acpx": "/opt/hm/acpx", "hm-msg": "/opt/hm/hm-msg",
                                     "docker": f"{self.t}/tools/docker/current/bin/docker",
                                     "node": f"{self.t}/tools/node/current/bin/node", "npx": f"{self.t}/tools/node/current/bin/npx"})
            self.assertEqual(os.readlink(self.t / "libexec/cli-plugins"), f"{self.t}/tools/docker/current/cli-plugins")

    def test_the_skill_for_claude(self):
        for _ in range(2):
            self.run_setup("agent_skills")
        self.assertEqual(os.readlink(self.t / "etc/claude-code/.claude/skills/hm-agents"), "/opt/hm/skills/hm-agents")
        self.assertIn("name: hm-agents\n", (GUEST / "skills/hm-agents/SKILL.md").read_text())

    def test_no_fj_where_it_cannot_start(self):
        for glibc, there in (("2.36", False), ("2.38", False), ("2.39", True), ("2.100", True)):
            (self.t / "bin/fj").unlink(missing_ok=True)
            done = self.run_setup("link_tools", glibc=glibc)
            self.assertEqual((os.path.lexists(self.t / "bin/fj"), "fj is left out" in done.stderr), (there, not there), glibc)

    @unittest.skipUnless(os.access("/usr/bin/python3", os.X_OK), "needs /usr/bin/python3")
    def test_claude_settings(self):
        file = self.t / "etc/claude-code/managed-settings.json"
        self.run_setup("claude_settings")
        self.assertEqual(json.loads(file.read_text()), {"autoMemoryDirectory": "/home/dev/.hm/notes/claude"})
        file.write_text('{"autoMemoryDirectory": "/own", "x": 1}')
        self.run_setup("claude_settings")
        self.assertEqual(json.loads(file.read_text()), {"autoMemoryDirectory": "/own", "x": 1})
        file.write_text("not json")
        self.assertIn("not valid JSON", self.run_setup("claude_settings").stderr)
        self.assertEqual(file.read_text(), "not json")

    @unittest.skipUnless(os.access("/usr/bin/python3", os.X_OK), "needs /usr/bin/python3")
    def test_everything_twice(self):
        done = self.run_setup("setup", HM_PACKAGES="redis broken")
        self.assertIn("Not installed: broken", done.stderr)
        self.assertTrue((self.t / "state/ready").exists())
        base = (self.t / "state/packages.base").read_text()
        self.assertIn("tmux", base)
        self.assertNotIn("redis", base)
        (self.t / "log").unlink()
        self.run_setup("setup")
        # Nothing is downloaded, no user is touched, and what counts as "added later" stays the same.
        self.assertEqual(self.log(), ["groupadd -r docker", "apt clean"])
        self.assertEqual((self.t / "state/packages.base").read_text(), base)
        self.assertEqual((self.t / "etc/gitconfig").read_text().count("helper = /opt/hm/git-login"), 1)

    def test_fedora(self):
        self.run_setup("unset -f apt-get; dnf() { log \"dnf $*\"; }; base_packages || true")
        self.assertRegex(self.log()[0], r"^dnf install .*procps-ng.*libssl\.so\.3\(\)\(64bit\)")

    def test_other_images_are_refused(self):
        done = self.run_setup("unset -f apt-get dnf; setup", ok=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("Debian, Ubuntu or Fedora", done.stderr)
        self.assertFalse((self.t / "state/ready").exists())

    def test_an_image_without_bash(self):
        """Such as Alpine: the container has to stay up, and setup.sh has to say what is wrong."""
        sh = subprocess.run(["bash", "-c", "type -P sh"], capture_output=True, text=True).stdout.strip()
        env = {"PATH": str(self.t / "image")}
        done = subprocess.run([sh, GUEST / "setup.sh"], capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 1)
        self.assertIn("Debian, Ubuntu or Fedora", done.stderr)
        script(self.t / "image/sleep", f"#!{sh}\necho stays up\n")
        self.assertEqual(subprocess.run([sh, GUEST / "boot.sh"], capture_output=True, text=True, env=env).stdout, "stays up\n")

    @unittest.skipIf(os.getuid() == 0, "as root this would set up this machine")
    def test_started_with_sh(self):
        done = subprocess.run(["sh", GUEST / "setup.sh"], capture_output=True, text=True, env={**os.environ, "POSIXLY_CORRECT": "1"})
        self.assertIn("has to run as root", done.stderr)

    def test_essentials_are_checked(self):
        done = self.run_setup("command() { case $2 in setpriv) return 1 ;; esac; builtin command \"$@\"; }; setup", ok=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("setpriv", done.stderr)
        self.assertFalse((self.t / "state/ready").exists())


class UpdateTools(TempTest):
    """update-tools.sh with a stand-in Node and stand-in files of the Docker image. No downloads."""

    def setUp(self):
        super().setUp()
        self.tools = self.t / "tools"
        # A stand-in for curl, so that no test reaches the network.
        script(self.t / "bin/curl", "#!/bin/sh\nexit 7\n")
        script(self.t / "bin/node", '#!/bin/sh\ncase "$2" in process.version) echo v24.1.0 ;; process.versions.node) echo 24.1.0 ;; *) exec sh "$@" ;; esac\n')
        script(self.t / "lib/npm/bin/npm-cli.js", "#!/usr/bin/env node\necho 11.0.0\n")
        (self.t / "bin/npm").symlink_to("../lib/npm/bin/npm-cli.js")

    def image(self, version):
        """What tools.py copies out of the Docker image before it runs the script."""
        for f in ("bin/dockerd", "bin/docker", "bin/runc", "cli-plugins/docker-compose"):
            script(self.tools / "docker/.image" / f, f'#!/bin/sh\necho "Docker version {version}, build abc123"\n')

    def update(self, *names, ok=True, guest=GUEST, keep=""):
        done = subprocess.run(["bash", guest / "update-tools.sh", *names], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                              env={"PATH": f"{self.t}/bin:{os.environ['PATH']}", "HOME": str(self.t), "HM_TOOLS": str(self.tools), "HM_KEEP": keep})
        self.assertEqual(done.returncode == 0, ok, done.stdout + done.stderr)
        return done

    def links(self, tool):
        return [os.readlink(self.tools / tool / n) if os.path.lexists(self.tools / tool / n) else None for n in ("current", "previous")]

    def test_docker(self):
        self.image("29.1.0")
        self.assertEqual(self.update("docker").stdout, "docker: 29.1.0\n")
        self.assertEqual(self.links("docker"), ["29.1.0", None])
        self.assertTrue((self.tools / "docker/29.1.0/cli-plugins/docker-compose").exists())
        self.assertFalse((self.tools / "docker/.image").exists())
        self.image("29.1.0")
        self.assertIn("already on 29.1.0", self.update("docker").stdout)
        self.assertEqual(self.links("docker"), ["29.1.0", None])

    def test_the_previous_version_stays_and_older_ones_go(self):
        for version in ("29.1.0", "29.2.0", "29.3.0"):
            self.image(version)
            done = self.update("docker")
        self.assertEqual(self.links("docker"), ["29.3.0", "29.2.0"])
        self.assertIn("removed 29.1.0", done.stdout)
        self.assertFalse((self.tools / "docker/29.1.0").exists())
        self.image("29.2.0")   # and back
        self.assertIn("29.3.0 -> 29.2.0", self.update("docker@29.2.0").stdout)
        self.assertEqual(self.links("docker"), ["29.2.0", "29.3.0"])

    def test_a_version_in_use_is_kept(self):
        self.image("29.1.0")
        self.update("docker")
        with open(self.tools / "docker/29.1.0/.lock") as f:
            fcntl.flock(f, fcntl.LOCK_SH)
            for version in ("29.2.0", "29.3.0"):
                self.image(version)
                done = self.update("docker")
            self.assertIn("kept 29.1.0", done.stdout)
            self.assertTrue((self.tools / "docker/29.1.0/bin/dockerd").exists())
        self.image("29.3.0")
        self.assertIn("removed 29.1.0", self.update("docker").stdout)

    def test_node(self):
        self.update("node")
        new = self.tools / "node/24.1.0"
        self.assertEqual(self.links("node"), ["24.1.0", None])
        self.assertEqual(os.readlink(new / "bin/npx"), "../lib/node_modules/npm/bin/npx-cli.js")
        self.assertIn("prefix=/home/dev/.local", (new / "lib/node_modules/npm/npmrc").read_text())
        self.assertTrue((new / "bin/node").samefile(self.tools / ".node/v24.1.0"))

    def test_a_server_that_does_not_answer(self):
        """One sentence that says which server it was, not what curl and Node print."""
        refused = 'for _ in 1 2 3; do echo "curl: (22) The requested URL returned error: 403" >&2; done; exit 22'
        page = 'while [ "$1" != -o ]; do shift; done; echo "<html>" > "$2"'
        (self.t / "bin/node").unlink()   # the real one: a page that is no JSON makes it fail
        for answer, why in ((refused, ": The requested URL returned error: 403"), (page, "")):
            script(self.t / "bin/curl", f"#!/bin/sh\n{answer}\n")
            for tool, server in (("gt", "https://gitea.com"), ("fj", "https://codeberg.org")):
                self.assertEqual(self.update(tool, ok=False).stderr.splitlines()[:2], [
                    f"{server} did not say which version is the newest{why}. Try again later.",
                    f"{tool}: that did not work, so its version stays the same."])
                self.assertEqual(self.links(tool), [None, None])

    def test_the_newest_version_comes_from_the_server(self):
        (self.t / "bin/node").unlink()
        script(self.t / "bin/curl", """#!/bin/sh
            for file; do :; done
            case "$*" in *api/v1/repos/gitea/cli/releases/latest*) echo '{"tag_name": "v1.2.3"}' ;;
              *install.sh*) echo 'printf "#!/bin/sh\\n" > "$GITEA_CLI_INSTALL_DIR/gt"; chmod +x "$GITEA_CLI_INSTALL_DIR/gt"' ;; esac > "$file" """)
        self.assertEqual(self.update("gt").stdout, "gt: 1.2.3\n")
        self.assertEqual(self.links("gt"), ["1.2.3", None])

    def npm_with_acpx(self):
        """npm notes what it was asked for, and the program it installs says its version."""
        (self.t / "bin/npm").unlink()
        script(self.t / "bin/npm", f"""#!/bin/sh
            echo "$*" >> {self.t}/npm; [ "$1" = install ] || exit 1
            mkdir -p "$4/bin"; for last; do :; done; echo "echo ${{last#acpx@}}" > "$4/bin/acpx" """)

    def test_a_later_hm_leaves_the_acpx_of_older_ones(self):
        self.npm_with_acpx()
        (self.t / "guest/tools").mkdir(parents=True)
        shutil.copy(GUEST / "update-tools.sh", self.t / "guest")
        for version in ("1.0.0", "1.1.0", "1.2.0", "1.3.0"):
            spec = json.loads((GUEST / "tools/acpx.json").read_text())
            (self.t / "guest/tools/acpx.json").write_text(json.dumps({**spec, "version": version}, indent=2) + "\n")
            done = self.update("acpx", guest=self.t / "guest", keep="1.0.0 1.3.0")
        self.assertEqual(done.stdout, "acpx: 1.2.0 -> 1.3.0\nacpx: removed 1.1.0\n")
        self.assertEqual(self.links("acpx"), ["1.3.0", "1.2.0"])
        self.assertTrue((self.tools / "acpx/1.0.0/.lock").exists())

    def test_acpx_is_pinned(self):
        pin = json.loads((GUEST / "tools/acpx.json").read_text())["version"]
        self.npm_with_acpx()
        self.assertIn(f"works only with {pin}", self.update("acpx@0.1.0", ok=False).stderr)
        self.assertEqual(self.update("acpx").stdout, f"acpx: {pin}\n")
        self.assertRegex((self.t / "npm").read_text(), rf"^install -g --prefix \S+ .*--ignore-scripts acpx@{re.escape(pin)}\n$")
        self.assertEqual(self.links("acpx"), [pin, None])

    def test_one_failure_does_not_stop_the_others(self):
        self.image("29.1.0")
        done = self.update("docker@28.0.0", "node", "fj@../x", ok=False)
        self.assertIn("asked for 28.0.0", done.stderr)
        self.assertTrue(done.stderr.endswith("Not updated: docker fj\n"), done.stderr)
        self.assertEqual(self.links("docker"), [None, None])
        self.assertEqual(self.links("node"), ["24.1.0", None])
        self.assertEqual([f.name for f in (self.tools / "docker").iterdir() if f.name.startswith(".new")], [])


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def connect(port, first=b""):
    for _ in range(100):
        try:
            s = socket.create_connection(("127.0.0.1", port), timeout=10)
            s.sendall(first)
            return s
        except ConnectionRefusedError:
            time.sleep(0.05)
    raise AssertionError(f"nothing listens on {port}")


def read_all(s):
    data = b""
    while part := s.recv(65536):
        data += part
    return data


class Echo(socketserver.ThreadingTCPServer):
    """Sends everything back, in capitals, but only after the client has finished sending."""
    daemon_threads = allow_reuse_address = True

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.sendall(read_all(self.request).upper())

    def __init__(self, address, family=socket.AF_INET):
        self.address_family = family
        super().__init__((address, 0), self.Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Ports(unittest.TestCase):
    def echo(self, *args):
        server = Echo(*args)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def start(self, *command):
        p = subprocess.Popen(command, stdout=subprocess.DEVNULL)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)

    def portd(self):
        """The real file on another port, so that tests can run side by side."""
        port = free_port()
        self.start(sys.executable, "-I", "-c", "import asyncio, importlib.util as u, sys\n"
                   "s = u.spec_from_file_location('portd', sys.argv[1]); m = u.module_from_spec(s); s.loader.exec_module(m)\n"
                   "asyncio.run(m.main('127.0.0.1', int(sys.argv[2])))", GUEST / "portd.py", str(port))
        return port

    def test_portd(self):
        door, port = self.portd(), self.echo("127.0.0.1")
        data = os.urandom(3_000_000).hex().encode()
        with connect(door, b"%d\n" % port + data) as s:   # the first bytes come with the port number
            s.shutdown(socket.SHUT_WR)                    # the answer still has to arrive after this
            self.assertEqual(read_all(s), data.upper())

    def test_portd_server_on_ipv6_localhost(self):
        try:
            port = self.echo("::1", socket.AF_INET6)
        except OSError:
            self.skipTest("no IPv6 here")
        with connect(self.portd(), b"%d\nhi" % port) as s:
            s.shutdown(socket.SHUT_WR)
            self.assertEqual(read_all(s), b"HI")

    def test_portd_closes_what_it_cannot_serve(self):
        door, unused = self.portd(), free_port()
        for first in (b"%d\n" % unused, b"0\n", b"99999\n", b"19999\n", b"GET / HTTP/1.1\r\n\r\n", b"-1\n", b" 80\n", b"\n", b"x" * 100_000):
            with connect(door, first) as s:
                try:
                    self.assertEqual(read_all(s), b"", first[:20])
                except ConnectionResetError:
                    pass
        with connect(door, b"%d\nstill here" % self.echo("127.0.0.1")) as s:
            s.shutdown(socket.SHUT_WR)
            self.assertEqual(read_all(s), b"STILL HERE")

    def test_relay_to_portd(self):
        node = subprocess.run(["sh", "-c", "command -v node"], capture_output=True, text=True).stdout.strip()
        if not node:
            self.skipTest("no node here")
        door, port = self.portd(), self.echo("127.0.0.1", socket.AF_INET)
        relay = self.relay_on_this_machine(node, port, door)
        data = os.urandom(1_000_000).hex().encode()
        for _ in range(3):
            with connect(relay, data) as s:
                s.shutdown(socket.SHUT_WR)
                self.assertEqual(read_all(s), data.upper())

    def relay_on_this_machine(self, node, port, door):
        """relay.js with another port to listen on, as both ends are on one machine here."""
        listen = free_port()
        source = (GUEST / "relay.js").read_text()
        self.assertIn(".listen(Number(port), '0.0.0.0'", source)
        source = source.replace(".listen(Number(port), '0.0.0.0'", f".listen({listen}, '127.0.0.1'")
        self.start(node, "-e", source, "127.0.0.1", str(port), str(door))
        return listen
