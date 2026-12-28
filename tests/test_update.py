"""hm update with a made-up GitHub, package and sudo. Nothing here reaches the network or installs anything."""
import contextlib
import email.message
import hashlib
import http.client
import io
import subprocess
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from hmlib import config, migrations, move, update
from hmlib.errors import HmError
from tests.test_migrations import Crash, MigrationTest

CHANGELOG = """# Changelog

## Unreleased

- secret plans

## 0.5.0 - 2027-02-01

- Many small things.

### Upgrade notes

Projects restart once.

### Fixed

- A typo.

## 0.4.0 - 2027-01-01

- Only a list here.

## 0.3.0 - 2026-12-30

- Old news.
"""
BLOCKED = "In the way: Still running"


class Replaced(BaseException):
    """hm became another program."""


class Answer(io.BytesIO):
    def __init__(self, url, body=b"", length=None):
        super().__init__(body)
        self.url, self.headers = url, email.message.Message()
        self.headers["Content-Length"] = str(len(body) if length is None else length)


class UpdateTest(MigrationTest):
    def setUp(self):
        super().setUp()
        self.root = self.home / "package"
        self.root.mkdir()
        self.set_version("0.3.0")
        self.release, self.deb = "0.5.0", b"a package" * 1000
        self.sums = f"{hashlib.sha256(self.deb).hexdigest()}  harness-manager.deb\n"
        self.changelog, self.broken, self.urls = CHANGELOG, {}, []
        self.ran, self.codes, self.fields = [], {}, None
        for patch in (mock.patch.object(update, "ROOT", self.root), mock.patch.object(update, "PACKAGE", self.root),
                      mock.patch.object(update, "open_url", self.open_url), mock.patch.object(update, "runner", self.runner),
                      mock.patch.object(update, "execv", self.execv),
                      mock.patch.object(migrations, "version", lambda: (self.root / "VERSION").read_text().strip())):
            patch.start()
            self.addCleanup(patch.stop)

    def set_version(self, version):
        (self.root / "VERSION").write_text(version + "\n")

    def open_url(self, request, timeout):
        url = request.full_url
        self.urls.append(url)
        self.assertGreater(timeout, 0)
        name = url.rpartition("/")[2]
        if name in self.broken:
            what = self.broken[name]
            if isinstance(what, BaseException):
                raise what
            return what
        if name == "latest":
            return Answer(f"https://github.com/x/y/releases/tag/v{self.release}")
        body = {"harness-manager.deb": self.deb, "SHA256SUMS": self.sums.encode(), "CHANGELOG.md": self.changelog.encode()}[name]
        return Answer(url, body)

    def runner(self, args, **kw):
        words = " ".join(args)
        self.ran.append(args)
        self.assertEqual(kw.get("stdin"), subprocess.DEVNULL)
        for part, code in self.codes.items():
            if part in words:
                if isinstance(code, BaseException):
                    raise code
                return subprocess.CompletedProcess(args, code, "E: \x1b[31mno\n", "")
        out = ""
        if args[:2] == ["dpkg-deb", "-f"]:
            out = self.fields or f"Package: harness-manager\nVersion: {self.release}\n"
        if "install" in args:
            self.assertEqual(Path(args[-1]).read_bytes(), self.deb)
            self.assertEqual(Path(args[-1]).parent.stat().st_mode & 0o777, 0o755)   # apt's own user reads it
            self.set_version(self.release)
        return subprocess.CompletedProcess(args, 0, out, "")

    def execv(self, path, args):
        self.ran.append(args)
        raise Replaced(args)

    def hm(self, *args, answer=None):
        """Runs hm update; returns (what it printed, how it ended). answer is typed on a terminal."""
        out, end = io.StringIO(), 0
        stdin = io.StringIO((answer or "") + "\n")
        stdin.isatty = lambda: answer is not None
        with mock.patch("sys.stdin", stdin), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                end = update.update(list(args)) or 0
            except (HmError, Replaced) as e:
                end = e
        text = out.getvalue()
        self.assertNotIn("\x1b", text + str(end))
        return text, end

    def installs(self):
        return [r for r in self.ran if "sudo" in r]

    def assert_nothing_changed(self, end, words="Nothing was changed"):
        self.assertIsInstance(end, HmError)
        self.assertIn(words, str(end))
        self.assertEqual((self.root / "VERSION").read_text(), "0.3.0\n")
        self.assertFalse([r for r in self.ran if "--finish" in r])


class LookTest(UpdateTest):
    def test_check(self):
        text, end = self.hm("--check")
        self.assertEqual(end, 0)
        for words in ("hm 0.5.0 is available. You have 0.3.0.", "Projects restart once.", "Only a list here.", "To install it: hm update"):
            self.assertIn(words, text)
        for words in ("Unreleased", "secret", "Old news", "Many small things", "A typo"):
            self.assertNotIn(words, text)
        self.assertEqual(self.ran, [])
        self.assertTrue(all(u.startswith("https://") for u in self.urls))
        self.assertEqual(len(self.urls), 2)

    def test_check_with_the_newest(self):
        for release in ("0.3.0", "0.2.9"):   # never goes back by itself
            self.release = release
            text, end = self.hm("--check")
            self.assertEqual((text, end), ("hm 0.3.0 is the newest version.\n", 0))
        self.old_data()
        self.assertIn("still need: Move your projects", self.hm("--check")[0])

    def test_numbers_are_compared_as_numbers(self):
        self.release = "0.10.0"
        self.assertIn("0.10.0 is available", self.hm("--check")[0])

    def test_lookup_fails(self):
        for error in (urllib.error.URLError("no \x1b[2Jnetwork"), TimeoutError("slow"), http.client.RemoteDisconnected("gone")):
            self.broken["latest"] = error
            for args in ([], ["--check"], ["--dry-run"], ["--yes"]):
                with self.subTest(error=error, args=args):
                    _, end = self.hm(*args)
                    self.assert_nothing_changed(end)
                    self.assertIn("Could not ask GitHub", str(end))

    def test_lookup_answers_something_else(self):
        for release in ("", "1.0", "1.0.0-rc1", "1.0.0;reboot", "../../x", "1.0.0\n", "\x1b[31m9.9.9", "9.9.9 --yes", "٩.٩.٩", "9" * 5000 + ".0.0"):
            with self.subTest(release[:20]):
                self.release = release
                _, end = self.hm("--yes")
                self.assert_nothing_changed(end, "did not name a release")
        self.assertEqual(self.ran, [])

    def test_hostile_notes(self):
        self.changelog = "## 0.4.0 - \x1b]0;title\x07x\n\n- a\x1b[2J\x9b31mb\r\u202ec\n" + "- line\n" * 500
        text, _ = self.hm("--check")   # hm() checks for escape characters
        self.assertIn("- a[2J31mbc", text)
        self.assertLess(text.count("\n"), 80)
        self.assertIn("...", text)
        self.assertEqual([c for c in text if c != "\n" and not c.isprintable()], [])

    def test_no_notes(self):
        self.broken["CHANGELOG.md"] = OSError("404")
        text, end = self.hm("--check")
        self.assertEqual(end, 0)
        self.assertIn("Could not load the release notes", text)

    def test_dry_run_asks_the_new_version(self):
        text, end = self.hm("--dry-run")
        self.assertEqual(end, 0)
        self.assertIn("Nothing was changed", text)
        self.assertEqual(self.ran[-1][1:], ["update", "--plan", "0.3.0"])
        self.assertEqual(self.installs(), [])
        self.assertFalse((config.paths().data_dir).exists())


class DownloadTest(UpdateTest):
    def test_all_of_it(self):
        text, end = self.hm(answer="y")
        self.assertEqual(end.args[0], [str(self.root / "hm"), "update", "--finish", "0.3.0"])
        self.assertIn("Projects restart once.", text)
        names = [r[-1] if r[0] == "dpkg-deb" else r[1] for r in self.ran]
        order = [next(i for i, r in enumerate(self.ran) if word in r) for word in ("-f", "-x", "--plan", "install", "--finish")]
        self.assertEqual(order, sorted(order), names)
        self.assertEqual([u for u in self.urls if "/v0.5.0/" not in u], [update.RELEASES + "/latest"])   # the version that was shown
        self.assertFalse(Path(self.installs()[-1][-1]).exists())   # the download is gone

    def test_options_go_to_the_new_hm(self):
        _, end = self.hm("--yes", "--stop-running")
        self.assertEqual(end.args[0][-2:], ["--yes", "--stop-running"])
        self.assertIn(["update", "--plan", "0.3.0", "--stop-running"], [r[1:] for r in self.ran])

    def test_answer_no(self):
        for answer in ("", "n", None):   # None: there is no terminal
            _, end = self.hm(answer=answer)
            self.assert_nothing_changed(end, "othing was changed")
        self.assertEqual(self.installs(), [])

    def test_bad_downloads(self):
        good = f"{hashlib.sha256(self.deb).hexdigest()}  harness-manager.deb\n"
        cut = Answer("https://x", self.deb[:100], len(self.deb))
        incomplete = Answer("https://x")
        incomplete.read = mock.Mock(side_effect=http.client.IncompleteRead(b"abc"))
        for name, sums, broken, words in (
                ("wrong sum", "0" * 64 + "  harness-manager.deb\n", {}, "checksum is wrong"),
                ("no sum", "", {}, "checksum is wrong"),
                ("sum of another file", good.replace("harness", "other"), {}, "checksum is wrong"),
                ("two sums", good + "0" * 64 + "  harness-manager.deb\n", {}, "checksum is wrong"),
                ("cut off", good, {"harness-manager.deb": cut}, "cut off after 100 of 9000"),
                ("cut off in a chunk", good, {"harness-manager.deb": incomplete}, "cut off"),
                ("no package", good, {"harness-manager.deb": OSError("404")}, "download failed"),
                ("no sums file", good, {"SHA256SUMS": OSError("404")}, "download failed")):
            with self.subTest(name):
                self.sums, self.broken = sums, broken
                _, end = self.hm("--yes")
                self.assert_nothing_changed(end)
                self.assertIn(words, str(end))
                self.assertEqual(self.ran, [])

    def test_too_large(self):
        with mock.patch.object(update, "MOST_DEB", 1000):
            self.assert_nothing_changed(self.hm("--yes")[1], "far too large")

    def test_another_package(self):
        for fields in ("Package: other\nVersion: 0.5.0\n", "Package: harness-manager\nVersion: 0.4.0\n"):
            self.fields = fields
            self.assert_nothing_changed(self.hm("--yes")[1], "not hm 0.5.0")
        self.assertEqual(self.installs(), [])

    def test_the_new_version_refuses(self):
        self.codes["--plan"] = 1
        self.assert_nothing_changed(self.hm("--yes")[1], "cannot take over your projects yet")
        self.assertEqual(self.installs(), [])

    def test_the_new_version_cannot_run_yet(self):
        for code in (126, 127, FileNotFoundError(2, "no python")):
            self.set_version("0.3.0")
            self.codes["--plan"] = code
            text, end = self.hm("--yes")
            self.assertIn("cannot look at your projects before", text)
            self.assertIsInstance(end, Replaced)

    def test_install_fails(self):
        self.codes["apt-get install"] = 100
        text, end = self.hm("--yes")
        self.assert_nothing_changed(end, "The install failed. Your projects and settings were not touched. hm is now: 0.3.0")
        self.assertIn("E: [31mno", text)   # what apt said

    def test_install_does_nothing(self):
        self.codes["apt-get install"] = 0   # says it worked, but the version is the old one
        self.assert_nothing_changed(self.hm("--yes")[1], "The install failed")

    def test_no_sudo(self):
        self.codes["sudo"] = FileNotFoundError(2, "No such file")
        self.assert_nothing_changed(self.hm("--yes")[1], "Cannot run sudo")

    def test_from_a_folder(self):
        with mock.patch.object(update, "PACKAGE", Path("/usr/share/harness-manager")):
            self.assert_nothing_changed(self.hm("--yes")[1], "git pull")
        self.assertEqual(self.ran, [])

    def test_only_https(self):
        for url in ("http://x/y", "ftp://x/y", "file://host/y", "/etc/passwd"):
            with self.assertRaisesRegex(OSError, "only https"):
                update.fetch(url, 10)
        request = urllib.request.Request("https://x/y")
        with self.assertRaisesRegex(OSError, "away from https"):
            update._HttpsOnly().redirect_request(request, None, 302, "", {}, "http://x/z")
        self.assertEqual(update._HttpsOnly().redirect_request(request, None, 302, "", {}, "https://x/z").full_url, "https://x/z")

    def test_local_release_for_the_tests(self):
        folder = self.home / "dist"
        folder.mkdir()
        for name, body in (("harness-manager.deb", self.deb), ("SHA256SUMS", self.sums.encode()), ("CHANGELOG.md", b"## 0.5.0\n\nLocal.\n")):
            (folder / name).write_bytes(body)
        env = {"HM_LATEST": "0.5.0", "HM_DOWNLOAD_URL": f"file://{folder}"}
        with mock.patch.dict("os.environ", env), mock.patch.object(update, "open_url", urllib.request.build_opener(update._HttpsOnly).open):
            text, end = self.hm("--yes")
        self.assertIn("Local.", text)
        self.assertIsInstance(end, Replaced)

    def test_one_at_a_time(self):
        with update.lock():
            self.assert_nothing_changed(self.hm("--yes")[1], "Another hm update is running")
        self.assertIsInstance(self.hm("--yes")[1], Replaced)

    def test_newer_data_gets_the_newer_hm(self):
        migrations.write_state({"layout": 9, "history": []})
        self.assertIsInstance(self.hm("--yes")[1], Replaced)
        self.set_version("0.5.0")
        self.assertIn("your data is from a newer hm", str(self.hm("--yes")[1]))
        self.broken["latest"] = OSError("offline")
        self.assertIn("Could not ask GitHub", str(self.hm("--yes")[1]))


class FinishTest(UpdateTest):
    def setUp(self):
        super().setUp()
        self.release = "0.3.0"

    def test_new_machine(self):
        for args in ([], ["--finish", "0.2.4"], ["--finish"]):
            text, end = self.hm(*args)
            self.assertEqual(end, 0)
            self.assertIn("need no changes", text)
            self.assertIn("Next: hm setup", text)
        self.assertFalse(migrations.state_file().exists())   # only hm setup says that this is a new machine

    def test_current(self):
        migrations.write_state({"layout": 3, "hm": "0.2.9", "history": []})
        text, end = self.hm("--finish", "0.2.9")
        self.assertEqual(end, 0)
        self.assertIn("need no changes", text)
        self.assertEqual(self.state()["hm"], "0.3.0")

    def test_from_the_old_hm(self):
        self.old_data()
        text, end = self.hm("--finish", "0.2.4", answer="y")
        self.assertEqual(end, 0)
        for words in ("carried over", "Not carried over", "Docker restarts", "To go back: hm update --undo"):
            self.assertIn(words, text)
        self.assert_moved()
        self.assertEqual(self.installs(), [])
        self.assertEqual(self.urls, [])   # it needs no network

    def test_answer_no(self):
        self.old_data()
        before = self.snapshot()
        for answer in ("", "no", None):
            _, end = self.hm(answer=answer)
            self.assertRegex(str(end), "(?i)nothing was changed.*When you are ready: hm update")
        after = self.snapshot()
        self.assertEqual({k: v for k, v in after.items() if "locks" not in k and k not in (".local", ".local/share", ".local/share/harness-manager")}, before)

    def test_plan_for_an_older_hm(self):
        """0.2.4 runs this from a temporary folder, without a terminal, before it installs."""
        self.assertEqual(self.hm("--plan", "0.2.4")[1], 0)
        self.old_data()
        before = self.snapshot()
        text, end = self.hm("--plan", "0.2.4")
        self.assertEqual(end, 0)
        self.assertIn("Not carried over", text)
        self.world.busy = ["claude in app"]
        text, end = self.hm("--plan", "0.2.4")
        self.assertEqual(end, 1)
        self.assertIn(BLOCKED, text)
        self.assertEqual(self.hm("--plan", "0.2.4", "--stop-running")[1], 0)
        self.assertEqual(self.hm("--dry-run")[1], 1)
        self.assertEqual(self.snapshot(), before)

    def test_running_tool(self):
        self.old_data()
        self.world.busy = ["claude in app"]
        text, end = self.hm("--yes")
        self.assertIn(BLOCKED, text)
        self.assertIn("Nothing was changed", str(end))
        self.assertFalse(move.old_dir().exists())
        self.assertEqual(self.hm("--yes", "--stop-running")[1], 0)
        self.world.busy = []
        self.assert_moved()

    def test_cut_off_then_offline(self):
        self.old_data()
        self.world.count, self.world.crash_at = 0, 8
        with self.assertRaises(Crash):
            self.hm("--yes")
        self.world.crash_at = None
        self.broken["latest"] = OSError("offline")
        text, end = self.hm("--yes")
        self.assertEqual(end, 0)
        self.assertIn("Could not ask GitHub", text)
        self.assertNotIn("is the newest", text)
        self.assert_moved()

    def test_undo_and_again(self):
        self.old_data()
        self.assertIn("nothing to take back", str(self.hm("--undo", "--yes")[1]))
        self.assertEqual(self.hm("--yes")[1], 0)
        self.assertIn("Nothing was changed", str(self.hm("--undo", answer="")[1]))
        self.assert_moved()
        text, end = self.hm("--undo", answer="y")
        self.assertEqual(end, 0)
        self.assertIn("HM_INSTALL_VERSION=0.2.4 bash", text)
        self.assertIn("log in", text)
        self.assert_old()
        self.assertEqual(self.hm("--yes")[1], 0)
        self.assert_moved()

    def test_way_back_before_anything_moved(self):
        """install.sh put 0.3 in place of 0.2, but this machine cannot be moved, or the owner says no."""
        self.old_data()
        for args, answer in ((["--yes"], None), (["--finish", "0.2.4"], "n"), ([], "n"), (["--undo"], None)):
            self.world.docker_error = "This is a rootless Docker." if "--yes" in args else None
            with self.subTest(args):
                text, end = self.hm(*args, answer=answer)
                self.assertIsInstance(end, HmError)
                self.assertIn("HM_INSTALL_VERSION=0.2.4 bash", str(end))
                self.assertIn("hm help migrate", str(end))
        self.assertFalse(migrations.state_file().exists())
        # Once something was moved, only installing the old version is not enough.
        self.world.crash_at = self.world.count + 14
        with self.assertRaises(Crash):
            self.hm("--yes")
        self.world.crash_at = None
        end = self.hm(answer="n")[1]
        self.assertIn("hm update --undo", str(end))
        self.assertNotIn("HM_INSTALL_VERSION", str(end))

    def test_way_back_names_the_version_from_before(self):
        for old, named in (("0.2.9", "0.2.9"), ("0.2.1", "0.2.4"), ("", "0.2.4"), ("0.3.0", "0.2.4"), ("0.2.9;reboot", "0.2.4"), ("0.2.9\n", "0.2.4")):
            with self.subTest(old):
                self.doCleanups()
                self.setUp()
                self.old_data()
                self.assertEqual(self.hm("--finish", old, "--yes")[1], 0)
                self.assertIn(f"HM_INSTALL_VERSION={named} bash", self.hm("--undo", "--yes")[0])
                self.assertIn(f"HM_INSTALL_VERSION={named} bash", str(self.hm("--undo", "--yes")[1]))   # still, later

    def test_settings_of_the_old_hm_after_the_move(self):
        """0.2 was installed again without --undo, and made a project."""
        self.old_data()
        self.hm("--yes")
        (self.config_dir / "web.env").write_text(f"PROJECT_DIR={self.folder('ws/web')}\n")
        (self.config_dir / "app.env").write_text(f"PROJECT_DIR={self.folder()}\nHM_PORTS=4000\n")
        migrations.gate("ls")   # what works goes on working
        before = self.snapshot()
        for args in (["--check"], ["--plan", "0.3.0"], ["--dry-run"]):
            text, end = self.hm(*args)
            self.assertEqual(end, 0)
            self.assertIn("does not use: app, web", text)
        self.assertEqual(self.snapshot(), before)
        text, end = self.hm(answer="n")
        self.assertEqual(end, 0)
        self.assertIn("app exists in 0.3 already and keeps its settings. NOT USED FROM 0.2: ports 4000", text)
        self.assertFalse(config.exists("web"))
        self.world.busy = ["claude in web"]
        self.assertIn("claude in web", str(self.hm("--yes")[1]))
        self.assertFalse(config.exists("web"))
        self.world.busy = []
        self.assertEqual(self.hm(answer="y")[1], 0)
        self.assertEqual(config.load("web").dir, self.folder("ws/web"))
        self.assertEqual(config.load("app").ports, [])
        self.assertEqual(migrations.strays(), [])
        self.assertNotIn("does not use", self.hm("--check")[0])

    def test_undo_asks_about_running_tools(self):
        self.old_data()
        self.hm("--yes")
        with mock.patch.object(migrations.project, "sessions", return_value=["qwen"]):
            self.assertIn("qwen in app", str(self.hm("--undo", "--yes")[1]))
            self.assert_moved()
            self.assertEqual(self.hm("--undo", "--yes", "--stop-running")[1], 0)
        self.assert_old()

    def test_options_that_do_not_go_together(self):
        for args in (["--check", "--undo"], ["--dry-run", "--finish"], ["claude"]):
            with self.assertRaises(SystemExit):
                self.hm(*args)


class GuideTest(unittest.TestCase):
    def test_guide(self):
        """What hm help migrate prints."""
        text = (Path(update.__file__).resolve().parent.parent / "docs/migrating.md").read_text(encoding="utf-8")
        for words in ("hm update --undo", "pg_dumpall", "mysqldump", "HM_INSTALL_VERSION=0.2.4", "NOT carried over", "docker volume ls", "hm setup --check"):
            self.assertIn(words, text)
        self.assertEqual([c for c in text if c != "\n" and not c.isprintable()], [])
