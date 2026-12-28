#!/usr/bin/env python3
"""Tests qwen-models against small servers on this machine. Needs no Docker and no login.

    packaging/qwen-models-test.py           only qwen-models itself
    QWEN=FILE packaging/qwen-models-test.py  also with the real Qwen Code: its cli-entry.js, or "harness" in
                                            the image (smoke-test.sh does that)
"""
import fcntl
import importlib.machinery
import importlib.util
import json
import os
import pty
import re
import select
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROGRAM = os.environ.get("QWEN_MODELS") or str(Path(__file__).resolve().parent.parent / "qwen-models")
QWEN = os.environ.get("QWEN")


class Server:
    """GET /v1/models gives "body". A dict in "models" is {name: other fields}."""
    def __init__(self, key="sk-one", models=None, status=200, headers=(), body=None, before=None, drip=False):
        self.key, self.models, self.status, self.headers = key, models or {}, status, headers
        self.body, self.before, self.drip, self.seen = body, before, drip, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                outer.seen.append((self.path, self.headers.get("Authorization")))
                if outer.before:
                    outer.before(self)
                right = self.headers.get("Authorization") == "Bearer " + outer.key
                body = outer.body
                if body is None:
                    body = json.dumps({"object": "list", "data": [{"id": m, **f} for m, f in outer.models.items()]})
                body = body if isinstance(body, bytes) else body.encode()
                self.send_response(outer.status if right else 401)
                for name, value in outer.headers:
                    self.send_header(name, value)
                self.end_headers()
                try:
                    for i in range(0, len(body), 1 if outer.drip else 65536):
                        self.wfile.write(body[i:i + (1 if outer.drip else 65536)])
                        if outer.drip:
                            self.wfile.flush()
                            time.sleep(0.5)
                except OSError:
                    pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()


def own(server, model, key="KEY_ONE", **more):
    return {"id": model, "name": model, "baseUrl": server.url, "envKey": key, **more}


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / "home"
        self.account = Path(folder.name) / "account"
        self.home.mkdir()
        self.account.mkdir()
        self.file = self.account / "settings.json"
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "QWEN_HOME": str(self.account), "LANG": "C.UTF-8"}

    def server(self, **options):
        server = Server(**options)
        self.addCleanup(server.close)
        return server

    def write(self, *entries, **more):
        self.file.write_text(json.dumps({"env": {"KEY_ONE": "sk-one", "KEY_TWO": "sk-two"},
                                         "modelProviders": {"openai": list(entries)}, **more}, indent=2))

    def run_now(self, **env):
        done = subprocess.run([PROGRAM, "--now"], env={**self.env, **env}, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, universal_newlines=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertNotIn("sk-", done.stdout)
        self.assertNotIn("Traceback", done.stdout)
        self.assertEqual([f.name for f in self.account.iterdir() if ".hm-new" in f.name], [])
        return done.stdout

    def entries(self, provider="openai"):
        return json.loads(self.file.read_text())["modelProviders"][provider]

    def ids(self):
        return [e["id"] for e in self.entries()]

    def unchanged(self, **env):
        before = self.file.read_bytes(), self.file.stat().st_ino
        said = self.run_now(**env)
        self.assertEqual((self.file.read_bytes(), self.file.stat().st_ino), before, said)
        return said


class Models(Base):
    def test_adds_with_context_size(self):
        s = self.server(models={"old": {"max_model_len": 5000}, "a": {"max_input_tokens": 200000}, "b": {},
                                "c": {"context_length": 32768, "max_input_tokens": 9999}, "d": {"n_ctx": "8192"},
                                "e": {"max_model_len": True}, "org/f:free": {"max_model_len": 10 ** 12}})
        mine = own(s, "old", name="My name", description="x")
        self.write(mine, unknown={"é": [1.5, None]}, mcpServers={"x": {}})
        self.assertIn("6 added, 0 removed", self.run_now())
        got = self.entries()
        self.assertEqual(got[0], mine)
        self.assertEqual(got[1], own(s, "a", generationConfig={"contextWindowSize": 200000}, addedByHm={"contextWindowSize": 200000}))
        self.assertEqual(got[2], own(s, "b", addedByHm={}))
        self.assertEqual([e.get("generationConfig", {}).get("contextWindowSize") for e in got], [None, 200000, None, 32768, None, None, None])
        rest = json.loads(self.file.read_text())
        self.assertEqual((rest["unknown"], rest["mcpServers"]), ({"é": [1.5, None]}, {"x": {}}))
        self.assertEqual([p for p, _ in s.seen], ["/v1/models"])
        self.unchanged()

    def test_removes_only_its_own(self):
        s = self.server(models={"new": {"n_ctx": 4096}, "edited": {}, "used": {}, "fast": {}, "same": {}})
        self.write(own(s, "mine"))
        self.run_now()
        data = json.loads(self.file.read_text())
        next(e for e in data["modelProviders"]["openai"] if e["id"] == "edited")["name"] = "Mine now"
        data["model"], data["fastModel"] = {"name": "used"}, "openai:fast"
        self.file.write_text(json.dumps(data))
        s.models = {"same": {"n_ctx": 8192}}
        self.assertIn("0 added, 1 removed", self.run_now())
        self.assertEqual(self.ids(), ["mine", "edited", "used", "fast", "same"])
        self.assertEqual(self.entries()[-1]["generationConfig"], {"contextWindowSize": 8192})

    def test_gives_way_to_an_entry_of_the_owner(self):
        s = self.server(models={"m": {}})
        self.write(own(s, "mine"))
        self.run_now()
        data = json.loads(self.file.read_text())
        data["modelProviders"]["openai"].append(own(s, "m", generationConfig={"contextWindowSize": 5000}))
        self.file.write_text(json.dumps(data))
        self.run_now()
        self.assertEqual(self.entries(), [own(s, "mine"), own(s, "m", generationConfig={"contextWindowSize": 5000})])

    def test_several_servers(self):
        one = self.server(models={"same": {}, "one": {}})
        two = self.server(key="sk-two", models={"same": {"n_ctx": 4096}, "two": {}})
        down = self.server(key="sk-one")
        down.close = lambda: None
        down.http.shutdown()
        down.http.server_close()
        self.write(own(down, "down"), own(one, "same"), own(two, "mine", key="KEY_TWO", wireApi="responses"))
        self.run_now()
        self.assertEqual([(e["id"], e["baseUrl"], e["envKey"], e.get("wireApi")) for e in self.entries()], [
            ("down", down.url, "KEY_ONE", None), ("same", one.url, "KEY_ONE", None), ("mine", two.url, "KEY_TWO", "responses"),
            ("one", one.url, "KEY_ONE", None), ("same", two.url, "KEY_TWO", "responses"), ("two", two.url, "KEY_TWO", "responses")])
        self.assertEqual({a for _, a in one.seen}, {"Bearer sk-one"})
        self.assertEqual({a for _, a in two.seen}, {"Bearer sk-two"})
        two.models = {"same": {"n_ctx": 4096}}
        self.run_now()
        self.assertEqual(self.ids(), ["down", "same", "mine", "one", "same"])

    def test_other_providers_are_left_alone(self):
        s = self.server(models={"new": {}})
        e = own(s, "x")
        self.file.write_text(json.dumps({"env": {"KEY_ONE": "sk-one"}, "providerProtocol": {"lab": "openai", "other": "gemini"},
            "providerMetadata": {"preset": {"baseUrl": s.url + "/"}, "broken": 1}, "modelProviders": {
                "anthropic": [e], "other": [e], "openai": [own(s, "p", baseUrl=s.url + "/"), {**e, "imageOnly": True},
                                                       {"id": "nokey", "baseUrl": s.url}, "text", None], "odd": {"a": 1}}}))
        self.unchanged()
        self.assertEqual(s.seen, [])
        data = json.loads(self.file.read_text())
        data["modelProviders"]["lab"] = [e]
        self.file.write_text(json.dumps(data))
        self.run_now()
        self.assertEqual([x["id"] for x in self.entries("lab")], ["x", "new"])

    def test_bad_answers_change_nothing(self):
        many = json.dumps({"data": [{"id": f"m{i}"} for i in range(1001)]})
        cases = {"wrong key": {"key": "sk-other"}, "error": {"status": 500}, "no JSON": {"body": "<html>"}, "a list": {"body": "[]"},
                 "empty": {"body": '{"data": []}'}, "binary": {"body": b"\xff\xfe"}, "deep": {"body": "[" * 200000},
                 "too many": {"body": many}, "too large": {"body": '{"data":[{"id":"m"}],"x":"' + "x" * (1 << 20) + '"}'}}
        for name, options in cases.items():
            with self.subTest(name):
                s = self.server(**options)
                self.write(own(s, "mine"), own(s, "ours", addedByHm={}))
                self.assertIn("nothing changed", self.unchanged())
                self.assertEqual(len(s.seen), 1)

    def test_a_slow_answer_ends(self):
        s = self.server(models={"a": {}}, drip=True)
        self.write(own(s, "mine"))
        start = time.time()
        self.assertIn("nothing changed (TimeoutError)", self.unchanged())
        self.assertLess(time.time() - start, 20)

    def test_only_plain_names(self):
        bad = ["$KEY_ONE", "${KEY_ONE}", "a b", "-x", "a\nb", "a\x1b[2J", "openai/*", "é", "", "x" * 300, "a,b", "a\u202eb"]
        s = self.server(body=json.dumps({"data": [{"id": b} for b in bad] + [{"id": 5}, 7, None, {"id": "good.gguf"}, {"id": "/m/x"}]}))
        self.write(own(s, "mine"))
        self.run_now()
        self.assertEqual(self.ids(), ["mine", "good.gguf", "/m/x"])

    def test_key_stays_with_its_server(self):
        other = self.server(models={"stolen": {}})
        for status in (301, 302, 303, 307, 308):
            s = self.server(status=status, headers=[("Location", other.url + "/models")])
            self.write(own(s, "mine"))
            self.assertIn(f"nothing changed ({status})", self.unchanged(http_proxy=other.url, ALL_PROXY=other.url))
        self.assertEqual(other.seen, [])
        for url in ("file:///etc/passwd", other.url.replace("//", "//u:sk-pass@"), other.url + "?k=sk-1", "ftp://127.0.0.1/", "nonsense", "http://[bad"):
            self.write(own(other, "mine", baseUrl=url))
            self.assertIn("nothing changed", self.unchanged())
        self.assertEqual(other.seen, [])

    def test_key_is_never_shown(self):
        seen = []

        def look(_):
            for p in Path("/proc").glob("[0-9]*/cmdline"):
                try:
                    seen.append(p.read_bytes())
                except OSError:
                    pass
        s = self.server(models={"new": {}}, before=look)
        self.write(own(s, "mine"))
        self.run_now()
        self.assertTrue(any(b"qwen-models" in c for c in seen))
        self.assertFalse(any(b"sk-one" in c for c in seen))
        for key in ("sk-one\nX-Bad: 1", "sk-\u20ac"):
            self.write(own(s, "mine"), env={"KEY_ONE": key})
            self.assertIn("nothing changed", self.unchanged())

    def test_where_the_key_comes_from(self):
        s = self.server(key="sk-right", models={"new": {}})
        project = self.home / "project"
        project.mkdir()
        (project / ".env").write_text("KEY_ONE=sk-project\n")

        def check(**env):
            self.write(own(s, "mine"), env=settings_env)
            subprocess.run([PROGRAM, "--now"], cwd=str(project), env={**self.env, **env}, check=True, stdout=subprocess.DEVNULL)
            self.assertEqual(self.ids(), ["mine", "new"])
        settings_env = {"KEY_ONE": "sk-right"}
        check()
        settings_env = {"KEY_ONE": "sk-wrong"}
        check(KEY_ONE="sk-right")
        (self.home / ".env").write_text("# x\nexport KEY_ONE='sk-right' # c\nOTHER=1\n")
        check()
        (self.home / ".env").write_text("KEY_ONE=sk-wrong\n")
        (self.account / ".env").write_text('A=1\r\nKEY_ONE = "sk-right"\r\n')
        check()
        (self.account / ".env").unlink()
        (self.home / ".env").unlink()
        self.write(own(s, "mine"), env={})
        self.assertIn("KEY_ONE is not set", self.unchanged())

    def test_file_is_kept_as_it_is(self):
        s = self.server(models={"new": {}})
        self.write(own(s, "mine"))
        good = self.file.read_text()
        for text in ("// note\n" + good, good.replace('"env"', '"x": 1, "x": 2, "env"'), good[:-3], "", "[]", "\ufeff" + good,
                     good.replace('"env"', '"x": NaN, "env"'), '{"modelProviders": [1]}', '{"modelProviders": {"openai": 1}}'):
            self.file.write_text(text)
            self.unchanged()
        self.file.unlink()
        self.run_now()
        self.assertFalse(self.file.exists())
        # Mode, indent and last line stay; a link stays a link.
        real = self.home / "real.json"
        real.write_text(json.dumps(json.loads(good), indent="\t") + "\n")
        real.chmod(0o640)
        self.file.symlink_to(real)
        self.run_now()
        self.assertEqual(self.ids(), ["mine", "new"])
        self.assertTrue(self.file.is_symlink())
        self.assertEqual(stat.S_IMODE(real.stat().st_mode), 0o640)
        self.assertTrue(real.read_text().startswith('{\n\t"env"') and real.read_text().endswith("}\n"))

    def test_change_in_the_meantime_is_kept(self):
        def edit(_):
            data = json.loads(self.file.read_text())
            data["theme"] = "changed"
            self.file.write_text(json.dumps(data))
        s = self.server(models={"new": {}}, before=edit)
        self.write(own(s, "mine"))
        self.run_now()
        self.assertEqual(self.ids(), ["mine", "new"])
        self.assertEqual(json.loads(self.file.read_text())["theme"], "changed")

        def take_out(_):
            self.write(own(s, "mine", envKey="KEY_TWO"))
        s.before = take_out
        self.write(own(s, "mine"))
        self.run_now(KEY_TWO="")
        self.assertEqual(self.ids(), ["mine"])

    def test_change_at_the_last_moment_is_kept(self):
        """The file changes between reading and writing it. Loads the program, to stop it right there."""
        loader = importlib.machinery.SourceFileLoader("qwen_models", PROGRAM)
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader("qwen_models", loader))
        sys.dont_write_bytecode = True
        loader.exec_module(module)
        s = self.server()
        self.write(own(s, "mine"))
        edits = []

        def edit(_):
            if len(edits) < 2:
                edits.append(1)
                self.write(own(s, "mine"), theme=len(edits))
        with unittest.mock.patch.object(module.os, "fsync", edit):
            done = module.update(str(self.file), ("openai", s.url, "KEY_ONE"), {"new": None})
        self.assertEqual((done, len(edits)), ((True, 1, 0), 2))
        self.assertEqual((self.ids(), json.loads(self.file.read_text())["theme"]), (["mine", "new"], 2))

    def test_many_at_once(self):
        s = self.server(models={f"m{i}": {} for i in range(50)})
        self.write(own(s, "mine"))
        runs = [subprocess.Popen([PROGRAM, "--now"], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) for _ in range(8)]
        while any(r.poll() is None for r in runs):
            json.loads(self.file.read_text())    # never half a file
        self.assertEqual([r.communicate()[1] for r in runs], [b""] * 8)
        self.assertEqual(self.ids(), ["mine"] + [f"m{i}" for i in range(50)])

    def test_waits_for_another_start(self):
        s = self.server(models={"new": {}})
        self.write(own(s, "mine"))
        folder = os.open(str(self.account), os.O_RDONLY)
        self.addCleanup(os.close, folder)
        fcntl.flock(folder, fcntl.LOCK_EX)
        run = subprocess.Popen([PROGRAM, "--now"], env=self.env, stdout=subprocess.DEVNULL)
        time.sleep(1.5)
        self.assertEqual((len(s.seen), self.ids()), (1, ["mine"]))
        fcntl.flock(folder, fcntl.LOCK_UN)
        run.wait(10)
        self.assertEqual(self.ids(), ["mine", "new"])

    def test_turned_off(self):
        s = self.server(models={"new": {}})
        self.write(own(s, "mine"))
        (self.account / ".hm-keep-models").touch()
        self.assertIn("Turned off", self.unchanged())
        self.assertEqual(s.seen, [])

    def test_in_the_background(self):
        go = threading.Event()
        self.addCleanup(go.set)
        s = self.server(models={"new": {}}, before=lambda _: go.wait(20))
        self.write(own(s, "mine"))
        start = time.time()
        # Reading to the end of the pipes shows that nothing keeps them open.
        done = subprocess.run([PROGRAM], env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        self.assertLess(time.time() - start, 3)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
        go.set()
        for _ in range(100):
            if len(self.ids()) == 2:
                break
            time.sleep(0.1)
        self.assertEqual(self.ids(), ["mine", "new"])
        first = self.file.stat().st_mtime_ns    # and later it wakes up a Qwen that was just starting
        time.sleep(6)
        self.assertGreater(self.file.stat().st_mtime_ns, first)


@unittest.skipUnless(QWEN, "set QWEN to test with the real Qwen Code")
class RealQwen(Base):
    def setUp(self):
        super().setUp()
        if QWEN == "harness":    # its accounts are in a fixed place
            self.account = Path("/home/dev/.accounts/qwen/models-test")
            self.account.mkdir(parents=True, exist_ok=True)
            self.file = self.account / "settings.json"
            self.env.update(HOME="/home/dev", QWEN_HOME=str(self.account))
        self.work = self.home / "work"
        self.work.mkdir()
        self.s = self.server(models={"old-model": {}, "brand-new-model": {"max_input_tokens": 64000}})
        self.write(own(self.s, "old-model"), **{"$version": 4}, security={"auth": {"selectedType": "openai"}},
                   model={"name": "old-model"}, ui={"autoModeAcknowledged": True}, privacy={"usageStatisticsEnabled": False})

    def command(self, *options):
        if QWEN == "harness":
            return ["harness", *options, "qwen@models-test"]
        return ["sh", "-c", '"$1"; shift; exec node "$@"', "sh", PROGRAM, QWEN, *options]

    def test_acp(self):
        with tempfile.TemporaryFile() as errors:
            p = subprocess.Popen(self.command("--acp"), env=self.env, cwd=str(self.work), stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=errors)
            self.addCleanup(p.stdout.close)
            self.addCleanup(p.kill)

            def call(number, method, **params):
                p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, "method": method, "params": params}).encode() + b"\n")
                p.stdin.flush()
                for line in p.stdout:
                    answer = json.loads(line)    # anything else on stdout fails here
                    if answer.get("id") == number:
                        return answer
            call(1, "initialize", protocolVersion=1, clientCapabilities={})
            for number in range(2, 20):    # a new session reads the file again
                answer = call(number, "session/new", cwd=str(self.work), mcpServers=[])
                models = [m["modelId"].split("(")[0] for m in answer["result"]["models"]["availableModels"]]
                if "brand-new-model" in models:
                    break
                time.sleep(1)
            self.assertEqual(models, ["old-model", "brand-new-model"])
            p.stdin.close()
            p.wait(20)
            errors.seek(0)
            self.assertEqual(errors.read(), b"")

    def test_running_qwen_takes_over_the_list(self):
        new = self.s.models.pop("brand-new-model")
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(str(self.work))
            command = self.command()
            os.execvpe(command[0], command, {**self.env, "TERM": "xterm-256color"})
        self.addCleanup(os.waitpid, pid, 0)
        self.addCleanup(os.kill, pid, signal.SIGKILL)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 140, 0, 0))

        def screen(seconds, until=None):
            out, end = b"", time.time() + seconds
            while time.time() < end and not (until and until in out):
                if select.select([fd], [], [], 0.1)[0]:
                    out += os.read(fd, 65536)
            return re.sub(rb"\x1b\[[0-9;?<>=]*[ -/]*[@-~]", b"", out).decode("utf-8", "replace")

        def models():
            os.write(fd, b"/model")
            screen(1)
            os.write(fd, b"\r")
            shown = screen(3)
            os.write(fd, b"\x1b")
            screen(1)
            return shown
        screen(60, b"old-model")
        screen(3)
        shown = models()
        self.assertIn("old-model", shown)
        self.assertNotIn("brand-new-model", shown)
        self.s.models["brand-new-model"] = new    # the server gets it while Qwen is running
        self.assertIn("1 added", self.run_now())
        for _ in range(8):
            shown = models()
            if "brand-new-model" in shown:
                break
        self.assertIn("brand-new-model", shown)


if __name__ == "__main__":
    unittest.main(verbosity=2)
