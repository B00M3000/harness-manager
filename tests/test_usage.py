"""usage.py, run the way the tools run it, and what guest/bar makes of its files. tests/test_look.py has bar in a real tmux."""
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

GUEST = Path(__file__).resolve().parent.parent / "guest"
HOUR = 3600


def claude(session="s-1", used=(23.5, 41.2), resets=(2.5 * HOUR, 80 * HOUR), context=43, cost=1.234, api=1000, **more):
    """What Claude sends to a status line command. used=None: an account without limits."""
    now = time.time()
    data = {"session_id": session, "model": {"id": "claude-x", "display_name": "Opus 5.5"},
            "context_window": {"used_percentage": context, "total_input_tokens": 1},
            "cost": {"total_cost_usd": cost, "total_api_duration_ms": api}, **more}
    if used:
        data["rate_limits"] = {k: {"used_percentage": u, "resets_at": int(now + r)}
                               for k, u, r in zip(("five_hour", "seven_day"), used, resets)}
    return data


class UsageTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state, self.accounts = self.root / "state", self.root / "accounts"
        self.work = self.account("claude", "work")

    def account(self, tool, name):
        folder = self.accounts / tool / name
        folder.mkdir(parents=True)
        return folder

    def run_guest(self, script, *args, input="", **env):
        base = {"PATH": "/usr/bin:/bin", "HM_STATE": str(self.state), "HM_ACCOUNTS": str(self.accounts)}
        done = subprocess.run([sys.executable, "-B", str(GUEST / script), *args], input=input, env={**base, **env},
                              capture_output=True, text=True, timeout=20)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout.rstrip("\n")

    def report(self, data, tool="claude", folder=None, window=None, **env):
        variable = {"claude": "CLAUDE_CONFIG_DIR", "qwen": "QWEN_HOME", "agy": "HOME"}[tool]
        env = {variable: str(folder or self.work), **({"HM_WINDOW": window} if window else {}), **env}
        return self.run_guest("usage.py", tool, input=data if isinstance(data, str) else json.dumps(data), **env)

    def saved(self, folder=None):
        return json.loads(((folder or self.work) / ".hm-usage.json").read_text())

    def edit(self, folder, **changes):
        (folder / ".hm-usage.json").write_text(json.dumps({**self.saved(folder), **changes}))

    def window(self, name="w1", tool="claude", account="work", session="s-1"):
        (self.state / "windows").mkdir(parents=True, exist_ok=True)
        (self.state / "windows" / f"{name}.json").write_text(json.dumps({"tool": tool, "account": account, "session": session, "boot": "b"}))
        return name

    def module(self):
        """guest/bar as a module that reads this test's folders."""
        with mock.patch.dict(os.environ, {"HM_STATE": str(self.state), "HM_ACCOUNTS": str(self.accounts)}), \
                mock.patch.object(sys, "path", [str(GUEST), *sys.path]), mock.patch.object(sys, "dont_write_bytecode", True), mock.patch.dict(sys.modules):
            sys.modules.pop("usage", None)
            loader = importlib.machinery.SourceFileLoader("bar", str(GUEST / "bar"))
            bar = importlib.util.module_from_spec(importlib.util.spec_from_loader("bar", loader))
            loader.exec_module(bar)
        return bar

    def bar(self, window="", width=200, colours=False):
        """The usage line as a person sees it, with one = for each cell of a meter."""
        bar, now = self.module(), time.time()
        line = bar.usage_line(window, now, width, bar.others(now), False)
        plain = re.sub(r"#\{=(\d+):@hm_[a-z_]+\}", lambda m: "=" * int(m[1]), line)
        plain = re.sub(r"#\[(#\{[^{}]*\}|[^]#])*\]", "", plain).replace("#{E:@hm_font_hint}", "HINT")
        self.assertNotIn("#", plain)
        self.assertLessEqual(len(plain), width)
        return line if colours else plain

    # --- saving

    def test_saves_the_numbers_of_the_account(self):
        self.report(claude())
        data = self.saved()
        self.assertEqual((data["model"], data["context"], data["cost"]), ("Opus 5.5", 43, 1.234))
        self.assertEqual({k: v["used"] for k, v in data["limits"].items()}, {"5h": 23.5, "7d": 41.2})
        self.assertAlmostEqual(data["limits"]["5h"]["resets"], time.time() + 2.5 * HOUR, delta=5)
        self.assertAlmostEqual(data["seen"], time.time(), delta=5)
        self.assertEqual((self.work / ".hm-usage.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual([f.name for f in self.work.iterdir()], [".hm-usage.json"])   # no temporary file stays

    def test_an_idle_session_does_not_bring_old_numbers_back(self):
        old = claude("idle", used=(10, 20), api=1)
        self.report(old)
        self.report(claude("busy", used=(60, 30), api=5))
        self.report(old)
        self.assertEqual(self.saved()["limits"]["5h"]["used"], 60)
        self.report(claude("idle", used=(61, 30), api=2))   # it was used again
        self.assertEqual(self.saved()["limits"]["5h"]["used"], 61)

    def test_a_new_session_without_limits_keeps_the_known_ones(self):
        self.report(claude())
        self.edit(self.work, seen=100)
        self.report(claude("new", used=None, cost=0))
        self.assertEqual(set(self.saved()["limits"]), {"5h", "7d"})
        self.assertEqual(self.saved()["seen"], 100)   # nothing new was learned about them

    def test_only_folders_of_accounts_are_written(self):
        other = self.root / "mine"
        other.mkdir()
        self.report(claude(), folder=other)
        self.assertEqual(list(other.iterdir()), [])
        self.assertFalse(self.state.exists())

    def test_broken_input_is_ignored(self):
        for text in ("", "nonsense", "[]", "3", "[" * 100000,
                     '{"model": 3, "context_window": [], "cost": {"total_cost_usd": "x"}, "rate_limits": {"five_hour": {"used_percentage": NaN}}}'):
            self.report(text)
        self.assertIsNone(self.saved()["context"])
        (self.work / ".hm-usage.json").write_text("{broken")
        self.report(claude())
        self.assertEqual(self.saved()["context"], 43)

    def test_the_record_follows_the_conversation(self):
        self.window(session="s-1")
        self.report(claude("s-2", session_name="Fix #(it)", transcript_path="/x/s-2.jsonl"), window="w1")   # after /clear
        self.assertEqual(json.loads((self.state / "windows/w1.json").read_text()),
                         {"tool": "claude", "account": "work", "session": "s-2", "boot": "b"})
        usage = json.loads((self.state / "windows/w1.usage").read_text())
        self.assertEqual((usage["title"], usage["transcript"], usage["context"]), ("Fix (it)", "/x/s-2.jsonl", 43))
        self.report(claude("--bad"), window="w1")
        self.assertEqual(json.loads((self.state / "windows/w1.json").read_text())["session"], "s-2")

    def test_a_window_that_was_closed_stays_gone(self):
        self.report(claude(), window="w9")
        self.report(claude(), window="../../x")
        self.assertFalse((self.state / "windows").exists())

    # --- what the tool shows

    def test_without_a_window_it_prints_one_short_line(self):
        self.assertRegex(self.report(claude()), r"^claude@work \| Opus 5\.5 \| ctx 43% \| 5h 24% \(2h[23]\dm\) \| 7d 41% \(3d7h\)$")
        self.assertEqual(len(self.report(claude(), COLUMNS="40")), 36)
        default = self.account("claude", "default")
        self.assertEqual(self.report(claude(used=None, context=None), folder=default), "claude | Opus 5.5 | ~$1.23")
        self.assertEqual(self.report(claude("new", used=None, context=None, cost=None), folder=default), "claude | Opus 5.5")   # nothing of the other one

    def test_in_a_window_it_prints_nothing(self):
        self.window()
        self.assertEqual(self.report(claude(), window="w1"), "")

    def test_the_owners_status_line_runs_with_the_same_input(self):
        def owner(folder, command, name="settings.json", **more):
            folder.mkdir(exist_ok=True)
            (folder / name).write_text(json.dumps({"statusLine": {"type": "command", "command": command, **more}}))
        data = claude(workspace={"project_dir": str(self.root / "code")})
        (self.root / "code").mkdir()
        owner(self.work, "printf 'mine\\033[32m '; cat")
        self.assertEqual(self.report(data), "mine\x1b[32m " + json.dumps(data))
        self.assertEqual(self.report(data, window=self.window()), "mine\x1b[32m " + json.dumps(data))
        self.assertEqual(self.saved()["context"], 43)
        owner(self.root / "code/.claude", "echo project $COLUMNS")   # Claude's own order: the project wins
        self.assertEqual(self.report(data, COLUMNS="77"), "project 77")
        owner(self.root / "code/.claude", "echo local", "settings.local.json")
        self.assertEqual(self.report(data), "local")

    def test_a_status_line_that_is_hms_own_does_not_loop(self):
        (self.work / "settings.json").write_text(json.dumps({"statusLine": {"command": f"{sys.executable} -B {GUEST}/usage.py"}}))
        self.assertIn("ctx 43%", self.report(claude()))

    # --- the bar

    def test_bar_shows_the_focused_window(self):
        self.window()
        self.report(claude(), window="w1")
        self.assertRegex(self.bar("w1"), r"^ claude@work  Opus 5\.5  context =+ 43%   5-hour limit =+ 24% resets in 2h[23]\dm   7-day limit =+ 41% resets in 3d7h$")
        self.assertRegex(self.bar("w1", 120), r"^ claude@work  Opus 5\.5  context ={10} 43%  5h ={10} 24% resets 2h[23]\dm  7d ={10} 41% resets 3d7h$")
        self.assertEqual(self.bar("w1", 50), " claude@work  ctx ==== 43%  5h 24%  7d 41%")
        self.assertEqual(self.bar("w1", 36), " claude@work  ctx 43% 5h 24% 7d 41%")
        self.assertEqual(self.bar("w1", 34), " @work  ctx 43% 5h 24% 7d 41%")   # the numbers matter most

    def test_bar_for_a_tool_that_has_not_reported_yet(self):
        self.report(claude())
        self.assertRegex(self.bar(self.window("w2")), r"^ claude@work +5-hour limit =+ 24%")

    def test_bar_lists_the_other_accounts_with_their_age(self):
        home, router = self.account("claude", "home"), self.account("claude", "router")
        self.account("claude", "never-used-here")
        self.report(claude(used=(80, 20)), folder=home)
        self.edit(home, seen=time.time() - 12 * 60 - 5)
        os.utime(self.state / "used/claude@home", (time.time() - 12 * 60 - 5,) * 2)
        self.report(claude(used=None, cost=0.5), folder=router)
        self.report(claude(), window=self.window())
        line = self.bar("w1", 300)
        self.assertIn("   claude@home 5h 80% 7d 20% 12m ago", line)
        self.assertIn("   claude@router used now", line)   # no cost: it would be that of one conversation
        self.assertNotIn("$", line)
        self.assertEqual(line.count("claude@work"), 1)
        self.assertNotIn("never", line)
        self.assertIn("#[#{@hm_warn_text}]80%#[default]", self.bar("w1", 300, colours=True))
        self.assertTrue(self.bar("", 60).startswith(" claude@"))   # a shell or the chooser has the focus

    def test_the_cost_is_that_of_the_conversation_in_the_window(self):
        for session, cost in (("s-1", 25.0), ("s-2", 0.02)):
            self.report(claude(session, used=None, cost=cost), window=self.window(session, session=session))
        self.assertIn("  ~$25.00", self.bar("s-1"))
        self.assertIn("  ~$0.02", self.bar("s-2"))
        self.assertEqual(self.bar(""), " claude@work used now")

    def test_accounts_that_work_without_telling_numbers(self):
        """Workers over ACP report nothing. guest/launch only notes that they started."""
        qwen, now = self.account("qwen", "default"), time.time()
        self.report(claude("s-9", used=(95, 40), resets=(HOUR, -10)))
        self.edit(self.work, seen=now - 3 * HOUR - 5)
        self.report({"session_id": "q-1", "model": {"display_name": "qwen-3"}}, "qwen", qwen)
        used = self.state / "used"

        def started(name, ago):
            (used / name).touch()
            os.utime(used / name, (now - ago, now - ago))
        started("claude@work", 3 * HOUR + 4)
        started("qwen@default", 125)
        self.assertEqual(self.bar(""), " claude@work 5h  95%!  7d ? 3h00m ago   qwen used 2m ago")   # numbers first
        started("claude@work", 60)
        self.assertEqual(self.bar(""), " claude@work 5h  95%+!  7d ? 3h00m ago   qwen used 2m ago")
        started("qwen@default", 25 * HOUR)
        self.assertNotIn("qwen", self.bar(""))
        self.assertNotIn("+", self.bar(self.window()))
        self.report(claude("s-9", used=(95, 40), resets=(HOUR, -10)))   # an idle window repeats itself
        self.assertAlmostEqual((used / "claude@work").stat().st_mtime, now - 60, delta=1)
        self.report(claude("s-9", used=(96, 40), resets=(HOUR, -10), api=2))
        self.assertEqual(self.bar(""), " claude@work 5h  96%!  7d ? now")

    def test_a_limit_that_was_reset_is_unknown(self):
        self.report(claude(resets=(-10, HOUR)), window=self.window())
        self.assertRegex(self.bar("w1"), r"   5-hour limit \?   7-day limit =+ 41% resets in (59m|60m|1h00m)$")
        self.report(claude("s-3", resets=(-10, -10), api=2), folder=self.account("claude", "home"))
        self.assertIn("claude@home 5h ? 7d ? now", self.bar("w1", 300))

    def test_bar_with_hostile_files(self):
        bad = "#(touch /tmp/x)\x1b[31m#[bg=red]$(x)"
        self.window()
        self.report(claude(model=None), window="w1")
        self.edit(self.work, limits={bad: {"used": 1, "resets": None}, "x": bad, "5h": {"used": "9"}})
        usage = self.state / "windows/w1.usage"
        usage.write_text(json.dumps({"model": bad, "context": bad, "cost": [bad]}))
        self.assertEqual(self.bar("w1"), " claude@work  (touch /tmp/x)31mbgred(x   (touch /tmp/x)31mbgr " + "=" * 16 + " 1%")
        (self.state / "used" / bad.replace("/", "")).touch()
        (self.work / ".hm-usage.json").unlink()
        os.mkfifo(self.work / ".hm-usage.json")   # reading it must not wait for ever
        self.assertTrue(self.bar("w1").startswith(" claude@work"))

    def test_bar_with_nothing_to_show(self):
        for window in ("", "w1", "../../etc/passwd"):
            self.assertEqual(self.bar(window), "HINT")   # before the first tool: about the font

    # --- the other tools

    def test_qwen_reports_model_and_context_only(self):
        folder = self.account("qwen", "default")
        self.window("q1", "qwen", "default")
        data = {"session_id": "q-1", "model": {"display_name": "qwen-3"}, "context_window": {"used_percentage": 34.3, "current_usage": 45000}}
        self.assertEqual(self.report(data, "qwen", folder, "q1"), "")
        self.assertEqual(self.bar("q1"), " qwen  qwen-3  context " + "=" * 16 + " 34%")
        self.assertEqual(self.bar(""), " qwen used now")   # no limits: only that it was used

    def test_agy_reports_its_quota_and_its_conversation(self):
        folder = self.account("agy", "work")
        self.window("a1", "agy", "work", session=None)
        data = {"conversation_id": "a-1", "conversation_title": "T", "email": "someone@example.com", "model": {"display_name": "Gemini"},
                "context_window": {"used_percentage": 14.24}, "cost": {"total_usd": 0.42},
                "quota": {"gemini-weekly": {"remaining_fraction": 0.25, "reset_time": "2020-01-01T00:00:00Z", "reset_in_seconds": 7260},
                          "off": {"remaining_fraction": 1, "disabled": True}, "amount": {"remaining_amount": 5}}}
        self.assertEqual(self.report(data, "agy", folder, "a1"), "")
        self.assertRegex(self.bar("a1"), r"^ agy@work  Gemini  context =+ 14%   gemini-weekly =+ 75% resets in 2h0[01]m$")
        self.assertEqual(json.loads((self.state / "windows/a1.json").read_text())["session"], "a-1")
        self.assertNotIn("example.com", "".join(f.read_text() for f in self.root.rglob("*") if f.is_file()))
        settings = folder / ".gemini/antigravity-cli/settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({"statusLine": {"command": "echo mine"}}))
        self.assertEqual(self.report(data, "agy", folder), "mine")
        settings.write_text(json.dumps({"statusLine": {"command": "echo mine", "enabled": False}}))
        self.assertEqual(self.report(data, "agy", folder), "")

    # --- Claude's SessionStart hook

    def hook(self, source, session="s-2", window="w1", folder=None, **more):
        data = {"hook_event_name": "SessionStart", "source": source, "session_id": session, "transcript_path": "/t/s-2.jsonl", **more}
        out = self.run_guest("usage.py", "claude", "session", input=json.dumps(data), HM_WINDOW=window, CLAUDE_CONFIG_DIR=str(folder or self.work))
        self.assertEqual(out, "")   # it would go to the model
        file = self.state / "windows/w1.json"
        return json.loads(file.read_text())["session"] if file.exists() else None

    def test_a_cleared_conversation_is_continued_under_its_new_id(self):
        self.window()
        self.report(claude(transcript_path="/t/s-1.jsonl"), window="w1")
        self.assertEqual(self.hook("clear"), "s-2")
        usage = json.loads((self.state / "windows/w1.usage").read_text())
        self.assertEqual((usage["transcript"], usage["model"]), ("/t/s-2.jsonl", "Opus 5.5"))
        self.assertEqual(self.hook("resume", "s-3"), "s-3")

    def test_the_hook_ignores_what_is_not_this_conversation(self):
        self.window()
        self.assertEqual(self.hook("startup"), "s-1")
        self.assertEqual(self.hook("clear", folder=self.account("claude", "other")), "s-1")
        self.assertEqual(self.hook("clear", session="../../x"), "s-1")
        self.assertEqual(self.hook("clear", session=None), "s-1")
        self.assertEqual(self.hook("clear", window="../w1"), "s-1")
        (self.state / "windows/w1.json").unlink()
        self.assertIsNone(self.hook("clear"))   # a window that is gone does not come back

    # --- the first line

    def test_a_git_that_never_answers(self):
        """The bar goes on after a second, and what that git started ends too."""
        tools = self.root / "bin"
        tools.mkdir()
        (tools / "git").write_text(f"#!/bin/sh\nsleep 77 & echo $! > {self.root}/child\nwait\n")
        (tools / "git").chmod(0o755)
        start = time.monotonic()
        with mock.patch.dict(os.environ, {"PATH": f"{tools}:/usr/bin:/bin"}):
            self.assertIsNone(self.module().run_git(self.root, [], "status"))
        self.assertLess(time.monotonic() - start, 5)
        child = Path("/proc") / (self.root / "child").read_text().strip() / "stat"
        for _ in range(50):
            if not child.exists() or child.read_text().rpartition(")")[2].split()[0] == "Z":
                return
            time.sleep(.1)
        self.fail("sleep still runs")

    def test_cpu_is_the_part_of_what_the_project_may_use(self):
        bar = self.module()
        bar.CGROUP = self.root
        for quota, expected in (("200000 100000", 50), ("max 100000", 25)):   # one core of two, and of the four of the machine
            (self.root / "cpu.max").write_text(quota)
            with mock.patch.object(bar.os, "sched_getaffinity", return_value={0, 1, 2, 3}), mock.patch.object(bar.time, "monotonic", side_effect=(100, 102)):
                load = bar.Load()
                for used in (7000000, 9000000):
                    (self.root / "cpu.stat").write_text(f"usage_usec {used}\n")
                    cpu, memory = load.measure()
            self.assertEqual((round(cpu), memory), (expected, None))   # there is no file about memory here

    # --- devices

    def test_which_devices_count(self):
        bar = self.module()
        now = 10000
        laptop, phone, ignored = (now - 5, "laptop", "attached"), (now - 300, "phone", "attached,UTF-8"), "attached,ignore-size"
        self.assertEqual(bar.sizes([laptop, phone], now), [("phone", "ignore-size")])
        self.assertEqual(bar.sizes([laptop, (now - 299, "phone", "attached")], now), [])
        self.assertEqual(bar.sizes([(now - 60, "laptop", "attached"), phone], now), [])   # nobody works right now
        self.assertEqual(bar.sizes([phone], now), [])
        self.assertEqual(bar.sizes([laptop, (now - 400, "phone", ignored)], now), [])     # it stays so
        self.assertEqual(bar.sizes([laptop, (now - 2, "phone", ignored)], now), [("phone", "!ignore-size")])

    def test_the_tool_files(self):
        for tool, new, resume in (("claude", True, True), ("qwen", True, True), ("agy", False, True)):
            spec = json.loads((GUEST / "tools" / f"{tool}.json").read_text())
            self.assertEqual((bool(spec["new_session"]), bool(spec["resume"])), (new, resume))
            for key in ("new_session", "resume"):
                self.assertTrue(spec[key] is None or "{id}" in spec[key])
            if spec["status"]:   # launch puts these before the user's own arguments
                option, settings = spec["status"]
                self.assertEqual(option, "--settings")
                self.assertEqual(json.loads(settings)["statusLine"]["command"], f"/opt/hm/usage.py {tool}")
                if tool == "claude":
                    hooks = json.loads(settings)["hooks"]
                    self.assertEqual(hooks, {"SessionStart": [{"hooks": [{"type": "command", "command": "/opt/hm/usage.py claude session"}]}]})


if __name__ == "__main__":
    unittest.main()
