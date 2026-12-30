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

from hmlib import config, old, setup, update
from hmlib.errors import HmError
from tests.fake import HmTest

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


class Replaced(BaseException):
    """hm became another program."""


class Answer(io.BytesIO):
    def __init__(self, url, body=b"", length=None):
        super().__init__(body)
        self.url, self.headers = url, email.message.Message()
        self.headers["Content-Length"] = str(len(body) if length is None else length)


class UpdateTest(HmTest):
    kind = "deb"   # the package that this machine has

    def setUp(self):
        super().setUp()
        self.root = self.home / "package"
        self.root.mkdir()
        self.set_version("0.3.0")
        self.release, self.deb = "0.5.0", b"a package" * 1000
        self.sums = self.sum_line()
        self.changelog, self.broken, self.urls = CHANGELOG, {}, []
        self.ran, self.codes, self.fields = [], {}, None
        for patch in (mock.patch.object(update, "ROOT", self.root), mock.patch.object(update, "PACKAGE", self.root),
                      mock.patch.object(update, "open_url", self.open_url), mock.patch.object(update, "kind", lambda: self.kind),
                      mock.patch.object(update, "runner", self.runner),
                      mock.patch.object(update, "execv", self.execv), mock.patch.object(setup, "ENABLED", str(self.home / "enabled"))):
            patch.start()
            self.addCleanup(patch.stop)

    def sum_line(self):
        return ("# " if self.kind == "rpm" else "") + f"{hashlib.sha256(self.deb).hexdigest()}  harness-manager.{self.kind}\n"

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
        body = {f"harness-manager.{self.kind}": self.deb, "SHA256SUMS": self.sums.encode(), "CHANGELOG.md": self.changelog.encode()}[name]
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
        if args[:2] == {"deb": ["dpkg-deb", "-f"], "rpm": ["rpm", "-qp"]}[self.kind]:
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
            self.assertRegex(text, "^hm 0.3.0 is the newest version.\n$" if release == "0.3.0" else "The newest normal release is 0.2.9, so there is nothing")
            self.assertEqual((end, self.ran), (0, []))

    def test_numbers_are_compared_as_numbers(self):
        self.release = "0.10.0"
        self.assertIn("0.10.0 is available", self.hm("--check")[0])

    def test_lookup_fails(self):
        for error in (urllib.error.URLError("no \x1b[2Jnetwork"), TimeoutError("slow"), http.client.RemoteDisconnected("gone")):
            self.broken["latest"] = error
            for args in ([], ["--check"], ["--yes"]):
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


class DownloadTest(UpdateTest):
    def test_all_of_it(self):
        text, end = self.hm(answer="y")
        self.assertEqual(end.args[0], [str(self.root / "hm"), "update", "--finish", "0.3.0"])
        self.assertIn("Projects restart once.", text)
        looks, unpacks = {"deb": ("-f", "-x"), "rpm": ("-qp", "bash")}[self.kind]
        order = [next(i for i, r in enumerate(self.ran) if word in r) for word in (looks, unpacks, "--plan", "install", "--finish")]
        self.assertEqual(order, sorted(order), self.ran)
        self.assertEqual([word for r in self.installs() for word in r if word in ("apt-get", "dnf")], {"deb": ["apt-get"] * 2, "rpm": ["dnf"]}[self.kind])
        self.assertEqual([u for u in self.urls if "/v0.5.0/" not in u], [update.RELEASES + "/latest"])   # the version that was shown
        self.assertFalse(Path(self.installs()[-1][-1]).exists())   # the download is gone

    def test_options_go_to_the_new_hm(self):
        _, end = self.hm("--yes")
        self.assertEqual(end.args[0][-1], "--yes")
        self.assertIn(["update", "--plan", "0.3.0"], [r[1:] for r in self.ran])

    def test_answer_no(self):
        for answer in ("", "n", None):   # None: there is no terminal
            _, end = self.hm(answer=answer)
            self.assert_nothing_changed(end, "othing was changed")
        self.assertEqual(self.installs(), [])

    def test_bad_downloads(self):
        good, package = self.sum_line(), f"harness-manager.{self.kind}"
        cut = Answer("https://x", self.deb[:100], len(self.deb))
        incomplete = Answer("https://x")
        incomplete.read = mock.Mock(side_effect=http.client.IncompleteRead(b"abc"))
        for name, sums, broken, words in (
                ("wrong sum", "0" * 64 + f"  {package}\n", {}, "checksum is wrong"),
                ("no sum", "", {}, "checksum is wrong"),
                ("sum of another file", good.replace("harness", "other"), {}, "checksum is wrong"),
                ("only a sum of the other kind", good.replace("deb", "xxx").replace("rpm", "deb").replace("xxx", "rpm"), {}, "checksum is wrong"),
                ("two sums", good + "0" * 64 + f"  {package}\n", {}, "checksum is wrong"),
                ("cut off", good, {package: cut}, "cut off after 100 of 9000"),
                ("cut off in a chunk", good, {package: incomplete}, "cut off"),
                ("no package", good, {package: OSError("404")}, "download failed"),
                ("no sums file", good, {"SHA256SUMS": OSError("404")}, "download failed")):
            with self.subTest(name):
                self.sums, self.broken = sums, broken
                _, end = self.hm("--yes")
                self.assert_nothing_changed(end)
                self.assertIn(words, str(end))
                self.assertEqual(self.ran, [])

    def test_too_large(self):
        with mock.patch.object(update, "MOST_PACKAGE", 1000):
            self.assert_nothing_changed(self.hm("--yes")[1], "far too large")

    def test_another_package(self):
        for fields in ("Package: other\nVersion: 0.5.0\n", "Package: harness-manager\nVersion: 0.4.0\n"):
            self.fields = fields
            self.assert_nothing_changed(self.hm("--yes")[1], "not hm 0.5.0")
        self.assertEqual(self.installs(), [])

    def test_the_new_version_refuses(self):
        self.codes["--plan"] = 1
        self.assert_nothing_changed(self.hm("--yes")[1], "cannot be installed yet")
        self.assertEqual(self.installs(), [])

    def test_the_new_version_cannot_run_yet(self):
        for code in (126, 127, FileNotFoundError(2, "no python")):
            self.set_version("0.3.0")
            self.codes["--plan"] = code
            text, end = self.hm("--yes")
            self.assertIn("cannot look at your projects before", text)
            self.assertIsInstance(end, Replaced)

    def test_install_fails(self):
        self.codes[{"deb": "apt-get install", "rpm": "dnf install"}[self.kind]] = 100
        text, end = self.hm("--yes")
        self.assert_nothing_changed(end, "The install failed. Your projects and settings were not touched. hm is now: 0.3.0")
        self.assertIn("E: [31mno", text)   # what apt said

    def test_install_does_nothing(self):
        self.codes[" install "] = 0   # says it worked, but the version is the old one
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
        for name, body in ((f"harness-manager.{self.kind}", self.deb), ("SHA256SUMS", self.sums.encode()), ("CHANGELOG.md", b"## 0.5.0\n\nLocal.\n")):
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


class DownloadOnFedoraTest(DownloadTest):
    """The same with the .rpm."""
    kind = "rpm"


class KindTest(unittest.TestCase):
    def test_kind(self):
        """Ubuntu can have the rpm command too, without hm in its list."""
        for answer, kind in ((0, "rpm"), (1, "deb"), (FileNotFoundError(2, "no rpm"), "deb")):
            with mock.patch.object(update, "runner", side_effect=answer if isinstance(answer, OSError) else [mock.Mock(returncode=answer)]):
                self.assertEqual(update.kind(), kind)


class ProjectsTest(UpdateTest):
    """What an update means for the projects: nothing."""

    def old_project(self):
        file = config.paths().config_dir / "app.env"
        config.write_private(file, f"PROJECT_DIR={self.folder()}\n")
        return file

    def test_what_an_older_hm_runs(self):
        for option in ("--plan", "--finish"):
            text, end = self.hm(option, "0.2.2")
            self.assertEqual((text, end), ("Your projects, code and logins need no changes for hm 0.3.0.\n", 0))
        file = self.old_project()
        before = file.read_text(), file.stat()
        for option in ("--plan", "--finish"):
            text, end = self.hm(option, "0.2.2")
            self.assertEqual(end, 0)
            self.assertIn("go on as before, with the same commands: app.", text)
            self.assertIn("To try it: hm setup", text)
        (self.home / "enabled").symlink_to("x")
        self.assertNotIn("hm setup", self.hm("--finish", "0.2.2")[0])
        self.assertIn("hm update PROJECT", self.hm("--finish", "0.2.2")[0])
        self.assertEqual((file.read_text(), file.stat().st_mtime), (before[0], before[1].st_mtime))
        self.assertEqual({c[0] for c in self.old_docker.calls}, {"ps"})
        self.assertEqual((self.docker.calls, self.ran), ([], []))

    def test_running_old_projects_get_what_is_new_in_0_2(self):
        """Only when somebody typed hm update and there is nothing to install. The scripts of 0.2 do it."""
        self.release = "0.3.0"
        scripts = self.home / "v02"
        scripts.mkdir()
        (scripts / "VERSION").write_text("0.2.8\n")
        self.old_project()

        def state(word):
            self.old_docker.on("ps -a", out=f"hm-app\t{word}\thm-app\tUp 3 hours\t0.2.4\n")
        state("running")
        with mock.patch.object(old, "V02", scripts / "hm"), mock.patch.object(old, "runner") as runner:
            self.hm()
            runner.assert_not_called()   # not from the package
            (scripts / "hm").touch()
            for args in (["--check"], ["--plan", "0.2.4"], ["--finish", "0.2.4"], ["--finish"]):
                self.assertNotIn("hm 0.2.8", self.hm(*args)[0])
            state("exited")
            self.hm()
            runner.assert_not_called()
            state("running")
            text, end = self.hm("--yes")
            self.assertEqual(end, 0)
            self.assertIn("get what is new in hm 0.2.8 if it is missing, without a restart", text)
            runner.assert_called_once_with([str(scripts / "hm"), "update", "--finish", "0.2.8"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
            self.release = "0.5.0"   # an install, and then the new hm runs --finish
            self.hm("--yes")
            runner.assert_called_once()

    def test_a_newer_0_2_than_the_scripts_in_the_package(self):
        """Its projects would silently go back to older commands."""
        scripts = self.home / "v02"
        scripts.mkdir()
        (scripts / "VERSION").write_text("0.2.4\n")
        with mock.patch.object(old, "V02", scripts / "hm"):
            for have, good in (("0.2.2", True), ("0.2.4", True), ("0.2.5", False), ("0.2.10", False), ("0.3.0", True), ("0.3.1", True), ("odd", True)):
                text, end = self.hm("--plan", have)
                self.assertEqual(end == 0, good, (have, text, end))
                self.assertEqual(self.hm("--finish", have)[1], 0)
            self.assertIn("You have hm 0.2.5, and hm 0.3.0 brings the commands of 0.2.4", str(self.hm("--plan", "0.2.5")[1]))

    def test_a_project_goes_to_move(self):
        with mock.patch.object(update, "move") as move:
            move.move.return_value = move.undo.return_value = None
            self.hm("app", "--yes", "--stop-running")
            self.hm("--undo", "app")
        self.assertEqual(move.mock_calls, [mock.call.move("app", True, True), mock.call.undo("app", False)])
        self.assertEqual(self.urls, [])

    def test_options_that_do_not_go_together(self):
        for args in (["--check", "--undo", "app"], ["--plan", "0.2.2", "--finish"], ["--undo"], ["--dry-run"], ["app", "--check"], ["app", "--undo", "app"], ["app", "--finish", "0.2.2"]):
            with self.assertRaises(SystemExit):
                self.hm(*args)


class GuideTest(unittest.TestCase):
    def test_guide(self):
        """What hm help migrate prints."""
        text = (Path(update.__file__).resolve().parent.parent / "docs/migrating.md").read_text(encoding="utf-8")
        for words in ("hm setup --undo", "HM_INSTALL_VERSION=0.2.9", "v02/hm", "docker volume prune", "second clone", "hm ls"):
            self.assertIn(words, text)
        self.assertEqual([c for c in text if c != "\n" and not c.isprintable()], [])
