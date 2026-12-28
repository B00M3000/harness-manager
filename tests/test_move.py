"""The move from hm 0.2. Volumes are real folders here and tar is the real tar, so the copies are real."""
import contextlib
import io
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path
from unittest import mock

from hmlib import config, docker, move
from hmlib.errors import HmError

from tests.fake import FakeDocker, HmTest

LOGIN = '{"claudeAiOauth":{"accessToken":"a","refreshToken":"r"}}'
GIT_CONFIG = """[user]
\tname = Someone
[credential "https://github.com"]
\thelper =
\thelper = !/opt/hm/bin/gh auth git-credential
[credential "https://git.example.com"]
\thelper = store --file=/home/dev/.config/git/credentials
"""


class Killed(BaseException):
    """hm dies here, without any cleanup."""


class OldDocker(FakeDocker):
    """Docker as hm 0.2 left it. A volume is a folder below `root`."""

    def __init__(self, root):
        super().__init__()
        self.root, self.break_copy, self.tops = Path(root), None, {}
        self.info["SecurityOptions"] = ["name=apparmor"]

    def volume(self, name, files):
        self.volumes[name] = {}
        for path, text in files.items():
            file = self.root / name / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)
            file.chmod(0o600)
        return self.root / name

    def project(self, name, folder, state="running", sidecar=True, image="harness-manager:latest"):
        for service in ("", "-docker") if sidecar else ("",):
            self.containers[f"hm-{name}{service}"] = {
                "State": state, "Labels": {"com.docker.compose.project": f"hm-{name}"}, "Dir": folder, "Image": image}

    def _inspect(self, name):
        data = super()._inspect(name)
        data["Config"] |= {"WorkingDir": self.containers[name].get("Dir", ""), "Image": self.containers[name].get("Image", "")}
        return data

    def _answer(self, args):
        if args[0] == "top":
            return "PID COMMAND\n1 sleep infinity\n" + self.tops.get(args[1], ""), "", 0
        if args[0] == "run" and "-v" in args and ":/from:ro" in args[args.index("-v") + 1]:
            assert args[args.index("--network") + 1] == "none"
            volume = args[args.index("-v") + 1].removesuffix(":/from:ro")
            assert volume in self.volumes, "docker run would make an empty volume"
            assert not any(c["State"] == "running" and c["Labels"].get("com.docker.compose.project") for c in self.containers.values()), \
                "copied while the old tools could still write"
            done = subprocess.run(args[args.index(move.IMAGE) + 1:], cwd=self.root / volume, capture_output=True)
            out = self.break_copy(volume, args, done.stdout) if self.break_copy else done.stdout
            return (out, "", done.returncode) if isinstance(out, bytes) else ("", "", out)
        return super()._answer(args)


class MoveTest(HmTest):
    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.docker = OldDocker(temp.name)
        patch = mock.patch.object(docker, "runner", self.docker.runner)
        patch.start()
        self.addCleanup(patch.stop)
        self.out = io.StringIO()
        self.conf, self.data = config.paths()[:2]
        self.accounts, self.old = self.data / "accounts", self.conf / "projects/old-0.2"

    def env(self, name, folder=None, **values):
        values = {"PROJECT_DIR": folder if folder is not None else self.folder(f"ws/{name}"), "HM_BASE_IMAGE": "node:24-trixie",
                  "HM_PACKAGES": "", "HM_MEM": "none", "DOCKER_MEM": "none", "HM_DOCKER": "1", "HM_PORTS": "", **values}
        self.conf.mkdir(parents=True, exist_ok=True)
        (self.conf / f"{name}.env").write_text("".join(f"{k}={v}\n" for k, v in values.items()))
        return values["PROJECT_DIR"]

    def typical(self):
        """Two projects with settings, one made by "hm up DIR", two logins."""
        app = self.env("app", HM_PORTS="127.0.0.1:3000:3000 0.0.0.0:8080:80", HM_PACKAGES="redis-server ffmpeg", HM_MEM="8g", DOCKER_MEM="4g")
        (self.conf / "app.ports.yaml").write_text("services:\n")
        self.env("web", HM_BASE_IMAGE="python:3.14-trixie", HM_DOCKER="0")
        self.docker.project("app", app)
        self.docker.project("web", "x", state="exited", sidecar=False)
        self.docker.project("plain", self.folder("ws/plain"), sidecar=False)
        root = self.docker.volume("hm-accounts", {
            "claude/default/.credentials.json": LOGIN, "claude/default/projects/-ws-app/1.jsonl": "history\n",
            "claude/work/.credentials.json": LOGIN + " ", "qwen/default/settings.json": "{}",
            "agy/default/.gemini/antigravity-cli/antigravity-oauth-token": "t"})
        # Claude Code makes a link like this. In a new container it points to the same file.
        (root / "claude/default/debug").mkdir()
        (root / "claude/default/debug/latest").symlink_to("/home/dev/.accounts/claude/default/debug/1.txt")
        os.link(root / "qwen/default/settings.json", root / "qwen/default/settings.json.orig")
        self.docker.volume("hm-app_git-auth", {"git/config": GIT_CONFIG, "git/credentials": "https://me:tok@git.example.com\n",
                                               "gh/hosts.yml": "github.com:\n"})
        self.docker.volume("hm-web_git-auth", {"git/config": "[user]\n\tname = W\n"})
        return app

    def run_move(self):
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            print("\n".join(move.preview()[0]))
            return move.carry()

    def tree(self, folder):
        found = {}
        for path in sorted(Path(folder).rglob("*")):
            name = str(path.relative_to(folder))
            if path.is_symlink():
                found[name] = "-> " + os.readlink(path)
            elif path.is_file():
                found[name] = path.read_text()
        return found

    def everything(self):
        """All that the move is about, to compare two outcomes."""
        tars = {}
        for tar in sorted((self.data / "moving").iterdir()):
            with tarfile.open(tar) as t:
                tars[tar.name] = {os.path.normpath(m.name): t.extractfile(m).read().decode() for m in t if m.isreg()}
        return {"accounts": self.tree(self.accounts), "tars": tars, "config": self.tree(self.conf)}

    # --- the normal case

    def test_carries_projects_logins_and_git(self):
        app = self.typical()
        volumes = self.tree(self.docker.root)
        self.assertTrue(move.needed())
        self.assertEqual(self.run_move(), ["app", "web", "plain"])

        p = config.load("app")
        self.assertEqual((p.dir, p.image, p.docker, p.memory, p.ports, p.packages, p.isolated),
                         (app, "node:24-trixie", True, "12g", [3000, "0.0.0.0:8080:80"], ["redis-server", "ffmpeg"], False))
        p = config.load("web")
        self.assertEqual((p.image, p.docker, p.memory, p.ports), ("python:3.14-trixie", False, "none", []))
        p = config.load("plain")
        self.assertEqual((p.dir, p.image, p.docker), (str(self.home / "ws/plain"), "node:24-trixie", False))

        self.assertEqual(self.tree(self.accounts), self.tree(self.docker.root / "hm-accounts"))
        for path in (self.accounts, self.accounts / "claude", self.data / "moving", self.old):
            self.assertEqual(path.stat().st_mode & 0o77, 0, path)
        self.assertEqual((self.accounts / "claude/work/.credentials.json").stat().st_mode & 0o777, 0o600)

        tar = move.git_tar("app")
        self.assertEqual(tar.stat().st_mode & 0o777, 0o600)
        with tarfile.open(tar) as t:
            git = t.extractfile("./git/config").read().decode()
            self.assertEqual(t.extractfile("./git/credentials").read(), b"https://me:tok@git.example.com\n")
        self.assertEqual(git, GIT_CONFIG.replace("/opt/hm/bin/gh", "gh"))
        unpacked = self.home / "unpacked"   # as project.create does it, with the real tar
        unpacked.mkdir()
        with open(tar, "rb") as f:
            subprocess.run(["tar", "-xf", "-", "-C", unpacked], stdin=f, check=True)
        self.assertEqual(self.tree(unpacked), {**self.tree(self.docker.root / "hm-app_git-auth"), "git/config": git})
        self.assertEqual(sorted(f.name for f in (self.data / "moving").iterdir()), ["app.tar", "web.tar"])

        # Nothing old is gone, and nothing old runs.
        self.assertEqual(self.tree(self.docker.root), volumes)
        self.assertEqual({c["State"] for c in self.docker.containers.values()}, {"exited"})
        self.assertEqual(sorted(f.name for f in self.old.iterdir()), ["app.env", "app.ports.yaml", "web.env"])
        self.assertFalse([c for c in self.docker.calls if c[0] == "rm" or c[:2] in (["volume", "rm"], ["volume", "create"])])
        self.assertFalse(config.old_settings())
        self.assertFalse(move.needed())
        self.assertNotIn("refreshToken", self.out.getvalue())

    def test_a_port_that_0_2_opened_to_the_network(self):
        self.env("app", HM_PORTS="8080:3000 4000")
        self.docker.volume("hm-accounts", {"claude/default/x": "1"})
        self.run_move()
        self.assertEqual(config.load("app").ports, ["0.0.0.0:8080:3000", 4000])
        self.assertRegex(self.out.getvalue(), "8080.*(network|every address)")

    def test_says_what_is_not_carried(self):
        self.typical()
        self.docker.volume("hm-gone_git-auth", {"git/config": ""})
        self.run_move()
        for text in ("Databases, images and containers", "packages you installed by hand", "gone"):
            self.assertIn(text, self.out.getvalue())

    def test_copies_are_locked_down(self):
        self.typical()
        self.run_move()
        copies = [c for c in self.docker.find("run")]
        self.assertEqual(len(copies), 6)   # a list and a tar for each of three volumes
        for c in copies:
            text = " ".join(c)
            for part in ("--rm", "--log-driver none", "--network none", "--cap-drop ALL", "no-new-privileges", ":/from:ro"):
                self.assertIn(part, text)
            for part in ("--privileged", "docker.sock", str(self.home)):
                self.assertNotIn(part, text)

    def test_nothing_old(self):
        self.assertFalse(move.needed())

    def test_logins_without_projects(self):
        self.docker.volume("hm-accounts", {"claude/default/.credentials.json": LOGIN})
        self.assertTrue(move.needed())
        self.assertEqual(self.run_move(), [])
        self.assertEqual((self.accounts / "claude/default/.credentials.json").read_text(), LOGIN)
        self.assertFalse(move.needed())

    # --- before asking

    def test_preview_changes_nothing(self):
        self.typical()
        before, volumes = self.tree(self.home), self.tree(self.docker.root)
        lines, busy = move.preview()
        self.assertEqual(busy, [])
        self.assertIn("  Git logins and settings of app, web", lines)
        self.assertEqual((self.tree(self.home), self.tree(self.docker.root)), (before, volumes))
        self.assertFalse(self.data.exists())
        self.assertEqual({c[0] for c in self.docker.calls}, {"ps", "volume", "container", "top"})
        self.assertTrue(all(c[1] in ("ls", "inspect") for c in self.docker.calls if c[0] in ("volume", "container")))

    def test_running_tools(self):
        self.typical()
        self.docker.tops["hm-app"] = "40 claude\n41 /opt/hm/node/bin/node /opt/hm/node/bin/qwen --acp\n42 vim claude.md\n"
        self.assertEqual(move.preview()[1], ["claude in app", "qwen in app"])

    def test_a_container_that_cannot_be_checked_counts_as_busy(self):
        self.typical()
        self.docker.on("top hm-app", err="cannot", code=1)
        self.assertEqual(move.preview()[1], ["something in app"])

    # --- failures

    def test_failed_copies_change_nothing(self):
        def exit_code(volume, args, out):
            return 1 if volume == "hm-web_git-auth" and "tar" in args else out

        def cut_off(volume, args, out):
            return out[:len(out) // 2] if volume == "hm-accounts" and "tar" in args else out

        def file_missing(volume, args, out):
            return out + b"f 5 ./git/more\0" if volume == "hm-app_git-auth" and "find" in args else out

        def other_size(volume, args, out):
            return out.replace(b"f %d ./claude/work" % (len(LOGIN) + 1), b"f 9 ./claude/work") if "find" in args else out

        self.typical()
        before = self.tree(self.conf)
        states = {n: c["State"] for n, c in self.docker.containers.items()}
        for broken in (exit_code, cut_off, file_missing, other_size):
            with self.subTest(broken.__name__):
                self.docker.break_copy = broken
                with self.assertRaisesRegex(HmError, "Nothing was moved"):
                    self.run_move()
                self.assertEqual(self.tree(self.conf), before)
                self.assertFalse(self.accounts.exists())
                self.assertFalse(list((self.data / "moving").glob(".*")))
                self.assertEqual({n: c["State"] for n, c in self.docker.containers.items()}, states)   # running again
                self.assertTrue(move.needed())
        self.docker.break_copy = None
        self.run_move()
        self.assertEqual(self.tree(self.accounts), self.tree(self.docker.root / "hm-accounts"))

    def test_full_disk(self):
        self.typical()
        with mock.patch.object(move.os, "fsync", side_effect=OSError(28, "No space left on device")):
            with self.assertRaisesRegex(HmError, "No space left.*Nothing was moved"):
                self.run_move()
        self.assertFalse(self.accounts.exists())
        self.assertEqual(self.docker.containers["hm-app"]["State"], "running")

    def test_killed_at_any_step(self):
        """Dies at the first step, then at the second, and so on. The second run must always give the same result."""
        def attempt(limit):
            """limit: how many steps are allowed. Returns the number of steps that were made."""
            steps = 0

            def step(real):
                def inner(*args, **kw):
                    nonlocal steps
                    if steps == limit:
                        raise Killed
                    steps += 1
                    return real(*args, **kw)
                return inner
            changing = lambda argv, **kw: (step(runner) if argv[1] in ("stop", "run") else runner)(argv, **kw)   # noqa: E731
            runner = self.docker.runner
            with mock.patch.object(docker, "runner", changing), \
                    mock.patch.object(os, "rename", step(os.rename)), mock.patch.object(os, "replace", step(os.replace)), \
                    mock.patch.object(Path, "unlink", step(Path.unlink)), mock.patch.object(Path, "mkdir", step(Path.mkdir)), \
                    mock.patch.object(move, "_clean", step(move._clean)), mock.patch.object(tarfile.TarFile, "extract", step(tarfile.TarFile.extract)), \
                    mock.patch.object(tarfile.TarFile, "_extract_one", step(tarfile.TarFile._extract_one)):
                self.run_move()
            return steps

        def reset():
            for folder in (self.conf, self.data, self.docker.root):
                shutil.rmtree(folder, ignore_errors=True)
            self.docker.root.mkdir()
            self.docker.containers.clear()
            self.docker.volumes.clear()
            self.typical()

        reset()
        volumes = self.tree(self.docker.root)
        total = attempt(None)
        self.assertGreater(total, 30)
        wanted = self.everything()
        for limit in range(total):
            with self.subTest(step=limit):
                reset()
                with self.assertRaises(Killed):
                    attempt(limit)
                self.assertEqual(self.tree(self.docker.root), volumes)
                if move.needed():
                    self.run_move()
                self.assertEqual(self.everything(), wanted)
                self.assertFalse(move.needed())

    # --- what is there already

    def test_existing_files_are_kept(self):
        self.typical()
        mine = self.accounts / "claude/default"
        mine.mkdir(parents=True)
        (mine / ".credentials.json").write_text("new login")
        (self.accounts / "qwen").symlink_to(self.home)   # never followed
        self.run_move()
        self.assertEqual((mine / ".credentials.json").read_text(), "new login")
        self.assertEqual((mine / "projects/-ws-app/1.jsonl").read_text(), "history\n")
        self.assertEqual((self.accounts / "claude/work/.credentials.json").read_text(), LOGIN + " ")
        self.assertFalse((self.home / "default").exists())

    def test_new_project_with_the_same_name(self):
        self.typical()
        config.save(config.Project("web", self.folder("ws/other"), "ubuntu:24.04"))
        self.assertEqual(self.run_move(), ["app", "plain"])
        self.assertEqual(config.load("web").image, "ubuntu:24.04")
        self.assertIn("a new project with this name exists", self.out.getvalue())
        self.assertFalse(move.git_tar("web").exists())   # that login is not for the new project

    def test_put_back_and_again(self):
        self.typical()
        before = {k: v for k, v in self.tree(self.conf).items()}
        self.run_move()
        move.put_back()
        self.assertEqual({k: v for k, v in self.tree(self.conf).items() if not k.startswith("projects/")}, before)
        self.assertFalse(self.old.exists())
        self.assertTrue(move.needed())
        # app was started in the meantime and took its Git settings; web was not.
        move.git_tar("app").unlink()
        config.save(config.Project("app", config.load("app").dir, "ubuntu:24.04"))
        self.run_move()
        self.assertEqual(config.load("app").image, "ubuntu:24.04")
        self.assertFalse(move.git_tar("app").exists())
        self.assertTrue(move.git_tar("web").exists())

    def test_a_project_in_another_one_is_kept_with_a_warning(self):
        self.env("outer", folder=self.folder("ws/outer"))
        self.env("inner", folder=self.folder("ws/outer/inner"))
        notes = {o.name: " ".join(o.notes) for o in move.find_old({})}
        self.assertIn("inside the folder of outer", notes["inner"])
        self.assertNotIn("inside the folder", notes["outer"])
        self.assertEqual(sorted(self.run_move()), ["inner", "outer"])

    # --- old settings can hold anything

    def test_hostile_values(self):
        inside = str(self.data)
        for name, values, problem in (
                ("root", {"folder": "/"}, "Pick a project folder"),
                ("homedir", {"folder": str(self.home)}, "Pick a project folder"),
                ("above", {"folder": str(self.home.parent)}, "Pick a project folder"),
                ("logins", {"folder": inside}, "hm's own"),
                ("empty", {"folder": ""}, "do not name a project folder"),
                ("relative", {"folder": "ws/x"}, "do not name a project folder"),
                ("mount", {"folder": "/srv/a:/etc"}, "cannot mount"),
                ("dollar", {"folder": "/srv/$(id)"}, "cannot mount"),
                ("image", {"HM_BASE_IMAGE": "--privileged"}, "Bad image"),
                ("image2", {"HM_BASE_IMAGE": "a b;id"}, "Bad image"),
                ("tools", {}, "reserved"),
                ("a-port-b", {}, "reserved"),
                ("Bad Name", {}, "Bad project name"),
                ("x" * 60, {}, "Bad project name"),
                ("esc\x1b[2J", {}, "Bad project name")):
            with self.subTest(name):
                self.env(name, **values)
                self.assertEqual(self.run_move(), [])
                self.assertRegex(self.out.getvalue(), problem)
                self.assertNotIn("\x1b", self.out.getvalue())
                self.assertFalse(list((self.conf / "projects").glob("*.json")))
                self.assertTrue((self.old / f"{name}.env").exists())
                self.assertFalse(config.old_settings())
                self.out.truncate(0)
                self.out.seek(0)

    def test_bad_details_are_left_out(self):
        self.env("app", HM_PORTS="3000 3000 0 99999 5000/udp 4000/tcp 3000-3010:3000-3010 ;id [::]:1:1", HM_PACKAGES="git -y;id $(id) jq ../x",
                 HM_MEM="lots", HM_DOCKER="yes", EVIL="1", PATH="/evil")
        self.assertEqual(self.run_move(), ["app"])
        p = config.load("app")
        self.assertEqual((p.ports, p.packages, p.memory, p.docker, p.extra), ([3000, 4000], ["git", "jq"], "none", False, {}))
        self.assertEqual(self.out.getvalue().count("port left out"), 6)
        self.assertEqual(self.out.getvalue().count("package left out"), 3)
        self.assertNotEqual(os.environ["PATH"], "/evil")

    def test_settings_are_never_executed(self):
        folder = self.folder("ws/app")
        self.conf.mkdir(parents=True)
        (self.conf / "app.env").write_bytes(
            f"# comment\nPROJECT_DIR=/wrong\nPROJECT_DIR={folder}\n$(touch {self.home}/pwned)\n`touch {self.home}/pwned`\nHM_DOCKER\n=x\n".encode() + b"\xff\xfe=\n")
        self.assertEqual(self.run_move(), ["app"])
        self.assertEqual(config.load("app").dir, folder)   # the last one wins, as in 0.2
        self.assertFalse((self.home / "pwned").exists())

    def test_memory(self):
        for project, inner, with_docker, wanted in (
                ("8g", "4g", "1", "12g"), ("8g", "512m", "1", "8704m"), ("8g", "none", "1", "none"), ("none", "4g", "1", "none"),
                ("", "", "1", "none"), ("0g", "4g", "1", "none"), ("8g", "8g", "0", "8g")):
            with self.subTest(project=project, inner=inner, docker=with_docker):
                p, _ = move.convert("app", {"PROJECT_DIR": self.folder(), "HM_MEM": project, "DOCKER_MEM": inner, "HM_DOCKER": with_docker})
                self.assertEqual(p.memory, wanted)

    def test_folder_that_became_a_link(self):
        real = self.folder("ws/real")
        (self.home / "ws/link").symlink_to(real)
        p, notes = move.convert("app", {"PROJECT_DIR": str(self.home / "ws/link")})
        self.assertEqual(p.dir, real)
        self.assertIn("is now", notes[0])
        self.assertIn("does not exist", move.convert("app", {"PROJECT_DIR": "/srv/gone"})[1][0])

    def test_only_containers_of_0_2_count(self):
        self.docker.containers["hm-new"] = {"State": "running", "Labels": {"hm.project": "new"}}
        self.docker.containers["hm-other"] = {"State": "running", "Labels": {"com.docker.compose.project": "shop"}}
        self.assertEqual(move.old_containers(), {})
        self.docker.project("a-docker", self.folder("ws/a-docker"), sidecar=False)   # not the Docker of a project "a"
        self.assertEqual(self.run_move(), ["a-docker"])
        self.assertEqual(self.docker.containers["hm-new"]["State"], "running")

    def test_volume_with_strange_files(self):
        root = self.docker.volume("hm-accounts", {"claude/default/a b\nc": "x", "-rf": "y"})
        os.mkfifo(root / "claude/default/pipe")
        with open(os.fsencode(root) + b"/claude/\xff\xfe", "w") as f:
            f.write("z")
        (root / "out").symlink_to("/etc")
        (root / "claude/default/up").symlink_to("../../../../../../etc/passwd")
        self.run_move()
        self.assertEqual((self.accounts / "claude/default/a b\nc").read_text(), "x")
        self.assertEqual((self.accounts / "-rf").read_text(), "y")
        self.assertEqual(os.readlink(self.accounts / "claude/default/up"), "../../../../../../etc/passwd")
        with open(os.fsencode(self.accounts) + b"/claude/\xff\xfe") as f:
            self.assertEqual(f.read(), "z")
        self.assertFalse((self.accounts / "claude/default/pipe").exists())

    def test_git_volume_with_strange_files(self):
        self.env("app")
        root = self.docker.volume("hm-app_git-auth", {"gh/hosts.yml": "x", "a b\nc": "y"})
        (root / "gh/link").symlink_to("/nowhere")
        os.link(root / "gh/link", root / "gh/second", follow_symlinks=False)
        os.link(root / "gh/hosts.yml", root / "gh/copy")
        os.mkfifo(root / "pipe")
        self.run_move()
        with tarfile.open(move.git_tar("app")) as t:
            self.assertIn("./gh/second", t.getnames())
            self.assertIn("./a b\nc", t.getnames())
