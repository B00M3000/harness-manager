"""Every project has its own version of hm: which one, its files, and what it takes to get a newer one."""
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import unittest
from pathlib import Path
from unittest import mock

from hmlib import changes, config, project, projects, ui, versions
from hmlib.changes import LIVE, MOVE, RESTART, Change
from hmlib.config import Project
from hmlib.errors import HmError
from tests.fake import HmTest

REPO = Path(__file__).resolve().parent.parent
KEEP = REPO / "packaging/hm-keep"
A, B = "0.3.1-aaaaaaaaaaaa", "0.3.2-bbbbbbbbbbbb"


class VersionTest(HmTest):
    """The copies are in a folder of the test, and self.runs(VERSION) says which one of them the hm of now is."""

    def setUp(self):
        super().setUp()
        self.kept = self.home / "kept"
        for version in (A, B):
            guest = self.kept / version / "guest"
            guest.mkdir(parents=True)
            shutil.copytree(REPO / "guest", guest, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
            (self.kept / version / "VERSION").write_text(version.partition("-")[0] + "\n")
        self.now = A
        for patch in (mock.patch.object(versions, "KEPT", self.kept), mock.patch.object(versions, "own", lambda: self.now),
                      mock.patch.object(project, "APPARMOR_PROFILE", "/")):
            patch.start()
            self.addCleanup(patch.stop)
        self.p = Project("app", self.folder(), "node:24-trixie")
        config.save(self.p)

    def saved(self):
        p = config.load("app")
        return p.made_by, p.version

    def link(self):
        return self.docker.containers["hm-app"]["Links"]

    def ls(self, *argv):
        self.out.seek(0)
        self.out.truncate()
        projects.ls(list(argv))
        return self.out.getvalue()


class Projects(VersionTest):
    def test_a_new_project_has_the_version_of_its_hm(self):
        project.create(self.p)
        self.assertEqual(self.saved(), (A, A))
        self.assertEqual(self.docker.containers["hm-app"]["Labels"]["hm.version"], A)
        self.assertEqual(self.link(), {"/opt/hm": f"/opt/hm-versions/{A}/guest"})
        order = [c[0] for c in self.docker.calls if c[0] in ("create", "cp", "start") and "hm-app" in " ".join(c)]
        self.assertEqual(order, ["create", "cp", "start"])   # boot.sh is behind the link

    def test_a_later_hm_leaves_it_at_its_version(self):
        project.create(self.p)
        self.now = B
        file = config.settings_file("app").read_bytes()
        project.ensure_running(self.p)
        project.add_port(self.p, 3000)
        project.remove_port(self.p, 3000)
        project.stop(self.p)
        self.docker.containers["hm-app"]["Links"] = {}   # root in the project removed it
        project.ensure_running(config.load("app"))
        self.assertEqual(self.link(), {"/opt/hm": f"/opt/hm-versions/{A}/guest"})
        self.assertEqual(config.settings_file("app").read_bytes(), file)
        self.assertEqual(self.err.getvalue().count("not on this machine"), 0)
        new = Project("new", self.folder("ws/new"), "node:24-trixie")
        config.save(new)
        project.create(new)
        self.assertEqual(config.load("new").version, B)

    def test_a_new_container_has_the_version_of_the_hm_that_makes_it(self):
        project.create(self.p)
        self.now = B
        del self.docker.containers["hm-app"]
        project.ensure_running(config.load("app"))
        self.assertEqual(self.saved(), (B, B))
        self.assertEqual(self.link(), {"/opt/hm": f"/opt/hm-versions/{B}/guest"})

    def test_hm_was_cut_off_before_it_saved_the_version(self):
        project.create(self.p)
        self.docker.containers["hm-app"]["State"] = "created"
        p = config.load("app")
        p.made_by = p.version = ""
        config.save(p)
        self.now = B
        project.ensure_running(p)
        self.assertEqual(self.saved(), (A, A))   # what the label says

    def test_the_version_that_it_was_given_later_stays(self):
        """A later hm changes only the version, and never which one made the container."""
        project.create(self.p)
        p = config.load("app")
        p.version = B
        config.save(p)
        project.stop(p)
        project.ensure_running(self.p)   # read before that
        self.assertEqual(self.saved(), (A, B))
        self.assertEqual(self.link(), {"/opt/hm": f"/opt/hm-versions/{B}/guest"})
        self.assertRegex(self.ls("app"), r"Version +0\.3\.2, newer than hm 0\.3\.1, made by 0\.3\.1\n")

    def test_without_a_settings_file_nothing_is_saved(self):
        """hm update PROJECT saves it when the move is done, and until then it is an old project."""
        config.delete("app")
        project.create(self.p)
        self.assertFalse(config.exists("app"))
        self.assertEqual((self.p.made_by, self.p.version), (A, A))

    def test_its_files_are_gone(self):
        project.create(self.p)
        project.stop(self.p)
        shutil.rmtree(self.kept / A)
        self.now = B
        project.ensure_running(self.p)
        self.assertEqual(self.link(), {"/opt/hm": f"/opt/hm-versions/{B}/guest"})
        self.assertIn("The files of hm 0.3.1, which app had, are not on this machine any more. It starts with those of hm 0.3.2.", self.err.getvalue().replace("\n", " "))
        self.assertEqual(self.saved(), (A, A))   # it goes back to them when they are there again

    def test_an_hm_that_is_not_installed_completely(self):
        project.create(self.p)
        shutil.rmtree(self.kept / B)
        self.now = B
        project.stop(self.p)
        project.ensure_running(self.p)   # does not need the new one
        self.docker.calls.clear()
        with self.assertRaisesRegex(HmError, "not installed completely"):
            project.create(Project("new", self.folder("ws/new"), "node:24-trixie"))
        self.assertEqual(self.docker.find("create"), [])

    def test_bad_versions_are_refused(self):
        for bad in ("0.3.1", "../../etc-aaaaaaaaaaaa", "0.3.1-AAAAAAAAAAAA", "0.3.1-aaaaaaaaaaaa/..", "0.3.1-aaaaaaaaaaaa\n", 3, ["x"]):
            with self.subTest(bad=bad), self.assertRaisesRegex(HmError, "not a version"):
                self.p.version = bad
                config.save(self.p)

    def test_trouble(self):
        self.assertEqual(versions.trouble(A), "do not belong to root alone")
        self.assertEqual(versions.trouble("0.3.9-cccccccccccc"), "are missing")
        self.assertEqual(versions.trouble("0.3.9-checkout"), "")


class Words(VersionTest):
    def says(self, version, to, table):
        self.now = to
        with mock.patch.dict(changes.CHANGES, table, clear=True):
            return versions.words("app", version)

    def test_what_it_takes(self):
        table = {"0.3.1": Change(MOVE), "0.3.2": Change(LIVE), "0.3.3": Change(RESTART), "0.3.4": Change(LIVE, security=True), "0.4.0": Change(MOVE)}
        to = "{}-bbbbbbbbbbbb".format
        for number, wanted in (("0.3.1", "0.3.1, another build"), ("0.3.2", "0.3.1, no restart for 0.3.2"), ("0.3.3", "0.3.1, restart for 0.3.3"),
                               ("0.3.4", "0.3.1, restart for 0.3.4 (security fix)"), ("0.4.0", "0.3.1, move with hm update app (security fix)"),
                               ("0.3.0", "0.3.1, newer than hm 0.3.0"), ("0.3.10", "0.3.1, restart for 0.3.10 (security fix)")):
            with self.subTest(number):
                self.assertEqual(self.says(A, to(number), table), wanted)
        self.assertEqual(self.says(A, A, table), "0.3.1")
        self.assertEqual(self.says("0.3.4-aaaaaaaaaaaa", to("0.4.0"), table), "0.3.4, move with hm update app")   # it has the fix
        self.assertEqual(self.says("0.3.4-aaaaaaaaaaaa", to("0.3.10"), table), "0.3.4, restart for 0.3.10")       # a version that says nothing
        self.assertEqual(self.says("", A, table), "")

    def test_ls(self):
        project.create(self.p)
        self.assertRegex(self.ls(), r"PROJECT +STATE +DOCKER +VERSION +FOLDER\napp .* 0\.3\.1  +/")
        self.now = B
        self.err.seek(0)
        self.err.truncate()
        with mock.patch.dict(changes.CHANGES, {"0.3.2": Change(RESTART)}):
            self.assertIn(" 0.3.1, restart for 0.3.2  /", self.ls())
            self.assertEqual(self.err.getvalue(), "")
            facts = json.loads(self.ls("--json"))[0]
            self.assertEqual((facts["version"], facts["build"], facts["made_by"], facts["needs"], facts["security_fix"]), ("0.3.1", A, "0.3.1", "restart", False))
        with mock.patch.dict(changes.CHANGES, {"0.3.2": Change(RESTART, security=True)}):
            self.assertIn(" 0.3.1, restart for 0.3.2 (security fix)  /", self.ls())
            self.assertIn("hm 0.3.2 closes a security hole that is still open in app.", self.err.getvalue())
            self.assertTrue(json.loads(self.ls("app", "--json"))["security_fix"])
        self.assertEqual(self.docker.find("cp")[1:], [])   # looking changes nothing

    def test_a_narrow_terminal(self):
        project.create(self.p)
        self.now = B
        with mock.patch.object(ui, "terminal", lambda stream: True), mock.patch.object(ui, "width", lambda stream: 60), \
                mock.patch.object(ui, "fancy", lambda stream: False), \
                mock.patch.dict(changes.CHANGES, {"0.3.2": Change(RESTART)}):
            lines = [line.rstrip() for line in self.ls().splitlines()]
        self.assertEqual(lines[0].split()[-1], "app")
        self.assertIn("  version  0.3.1, restart for 0.3.2", lines)
        self.assertLess(max(map(len, lines)), 61 + len(str(self.home)))   # the folder is the test's

    def test_before_the_first_start(self):
        self.assertRegex(self.ls("app"), "Version +gets the one of this hm at its first start")
        self.assertIsNone(json.loads(self.ls("app", "--json"))["version"])


class Declared(unittest.TestCase):
    def test_this_version_says_what_it_needs(self):
        """docs/development.md, "How a version says what projects need"."""
        now = (REPO / "VERSION").read_text().strip()
        if tuple(map(int, now.split("."))) >= (0, 3, 0):
            self.assertIn(now, changes.CHANGES, "hmlib/changes.py has no line for this version")
        for number, change in changes.CHANGES.items():
            self.assertRegex(number, r"^\d+\.\d+\.\d+$")
            self.assertIn(change.kind, changes.KINDS)


class Link(unittest.TestCase):
    def test_link(self):
        with tarfile.open(fileobj=io.BytesIO(versions.link(A))) as tar:
            entries = tar.getmembers()
        self.assertEqual([(e.name, e.linkname, e.issym(), e.uid, e.gid) for e in entries], [("opt/hm", f"/opt/hm-versions/{A}/guest", True, 0, 0)])

    def test_what_containers_are_made_with_never_changes(self):
        self.assertEqual((str(versions.KEPT), versions.INSIDE, versions.LINK, versions.LABEL),
                         ("/var/lib/harness-manager/versions", "/opt/hm-versions", "/opt/hm", "hm.version"))


class Keep(HmTest):
    """packaging/hm-keep, which the packages run after they are installed"""

    def setUp(self):
        super().setUp()
        self.share, self.kept = self.home / "share", self.home / "lib/versions"
        self.share.mkdir()
        for name in ("hmlib", "guest"):
            shutil.copytree(REPO / name, self.share / name)
        for name in ("hm", "VERSION"):
            shutil.copy(REPO / name, self.share / name)
        (self.share / "docs").mkdir()
        shutil.copy(REPO / "docs/migrating.md", self.share / "docs")
        (self.share / "v02").mkdir()

    def keep(self, code=0):
        (self.share / "ID").write_text(self.name())
        return self.run_keep(code)

    def name(self):
        return subprocess.run([KEEP, "--id", self.share], check=True, capture_output=True, text=True).stdout

    def run_keep(self, code=0):
        done = subprocess.run([KEEP, self.share, self.kept], capture_output=True, text=True)
        self.assertEqual(done.returncode, code, done.stderr)
        return sorted(path.name for path in self.kept.glob("*")) + sorted(path.name for path in self.kept.glob(".*"))

    def files(self, folder):
        return {str(path.relative_to(folder)): (path.stat().st_ino, path.stat().st_mtime_ns, path.read_bytes()) for path in folder.rglob("*") if path.is_file()}

    def test_a_copy_never_changes(self):
        name, = self.keep()
        self.assertRegex(name, versions.FORM)
        self.assertEqual({path.name for path in (self.kept / name).iterdir()}, {"ID", "VERSION", "docs", "guest", "hm", "hmlib"})
        before = self.files(self.kept / name)
        self.assertEqual(self.keep(), [name])                      # the same again
        (self.share / "guest/launch").write_text("other\n")        # the same number, other content
        both = self.keep()
        self.assertEqual(len(both), 2)
        self.assertEqual({n.partition("-")[0] for n in both}, {(REPO / "VERSION").read_text().strip()})
        (self.share / "VERSION").write_text("0.3.98\n")
        self.assertEqual(len(self.keep()), 3)
        self.assertEqual(self.files(self.kept / name), before)

    def test_the_mode_of_a_file_counts(self):
        name = self.name()
        (self.share / "guest/launch").chmod(0o644)
        self.assertNotEqual(self.name(), name)

    def test_it_was_cut_off_or_damaged(self):
        name, = self.keep()
        (self.kept / ".new.123").mkdir()
        (self.kept / name / "guest/launch").write_text("damaged\n")
        self.assertEqual(self.keep(), [name])
        self.assertEqual((self.kept / name / "guest/launch").read_bytes(), (REPO / "guest/launch").read_bytes())

    def test_files_that_are_not_those_of_the_id(self):
        self.keep()
        before = self.files(self.kept)
        (self.share / "guest/launch").write_text("other\n")
        self.run_keep(code=1)
        self.assertEqual(self.files(self.kept), before)

    def test_the_older_hm_of_a_copy_works(self):
        """The complete older version, for a project that cannot move."""
        name, = self.keep()
        code = f"import sys; sys.path.insert(0, {str(self.kept / name)!r}); from pathlib import Path; from hmlib import versions; versions.KEPT = Path({str(self.kept)!r}); print(versions.own(), versions.own_guest())"
        said = subprocess.run(["python3", "-I", "-c", code], capture_output=True, text=True, check=True).stdout
        self.assertEqual(said, f"{name} {self.kept / name / 'guest'}\n")
        self.assertIn("hm ls", subprocess.run([self.kept / name / "hm", "--help"], capture_output=True, text=True, check=True).stdout.replace("  ls", "hm ls"))


if __name__ == "__main__":
    unittest.main()
