"""Accounts on this machine and in an isolated project. The fake Docker runs `docker exec` commands for
real, in a folder that stands for the project's volume. gpg and tar are the real ones."""
import contextlib
import errno
import io
import json
import os
import shutil
import subprocess
import tarfile
import unittest
from unittest import mock

from hmlib import accounts, config
from hmlib.errors import HmError

from tests.fake import HmTest

LOGIN = '{"claudeAiOauth":{"accessToken":"secret-token","refreshToken":"r"}}'
ENDED = '{"claudeAiOauth":{"accessToken":"","refreshToken":""}}'
KEY = "sk-secret-key"
PASSPHRASE = "correct horse"


class Base(HmTest):
    def setUp(self):
        super().setUp()
        self.root = config.paths().data_dir / "accounts"
        self.volume = self.home.parent / "volume"
        self.volume.mkdir()
        self.iso = config.Project("iso", "", "node:24-trixie", isolated=True, docker=False)
        config.save(self.iso)
        config.save(config.Project("app", self.folder(), "node:24-trixie"))
        for name in ("hm-iso", "hm-app"):
            self.docker.containers[name] = {"State": "running", "Labels": {"hm.project": name[3:]}}
        self.sessions = {}
        real = self.docker._answer

        def answer(args):
            if args[0] == "exec" and "hm-iso" in args and ("python3" in args or "tar" in args):
                given = self.docker.inputs[-1]
                done = subprocess.run(args[args.index("hm-iso") + 1:], input=given, capture_output=True)
                return done.stdout, done.stderr.decode(), done.returncode
            if args[0] == "exec" and args[-2:] == ["bash", "-s"]:
                return self.sessions.get(args[-3], ""), "", 0
            return real(args)
        self.commands = []
        popen = subprocess.Popen

        class Recorder(popen):
            def __init__(inner, args, **kw):
                self.commands.append(args)
                super().__init__(args, **kw)
        for patch in (mock.patch.object(self.docker, "_answer", answer), mock.patch.object(accounts, "INSIDE", str(self.volume)),
                      mock.patch.object(subprocess, "Popen", Recorder)):
            patch.start()
            self.addCleanup(patch.stop)

    def put(self, path, text, root=None):
        file = (root or self.root) / path
        file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        file.write_text(text)
        return file

    def hm(self, *argv, stdin="", tty=None):
        """Runs hm account. tty: what is typed, question by question."""
        out, answers = io.StringIO(), iter(tty or ())
        given = io.StringIO(stdin)
        if tty is not None:
            given = mock.Mock(isatty=lambda: True, readline=lambda: next(answers) + "\n")
        with mock.patch("sys.stdin", given), mock.patch("getpass.getpass", lambda *a: next(answers)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                accounts.account(list(argv))
            finally:
                self.out = out.getvalue()
        return self.out

    def no_secrets(self, *secrets):
        for secret in secrets:
            self.assertNotIn(secret, self.out)
            self.assertFalse([c for c in self.docker.calls + self.commands if secret in " ".join(map(str, c))])


class AccountsTest(Base):
    # --- ls

    def test_ls(self):
        self.put("claude/work/.credentials.json", LOGIN)
        self.put("claude/old/.credentials.json", ENDED)
        self.put("claude/router/.hm-env.json", json.dumps({"ANTHROPIC_AUTH_TOKEN": KEY, "\x1b[2J": "x"}))
        self.put("qwen/default/.env", "OPENAI_API_KEY=x\n")
        self.put("agy/default/.gemini/antigravity-cli/antigravity-oauth-token-unified", "t")
        self.put("agy/new/.gemini/antigravity-cli/antigravity-oauth-token", "")
        self.put("claude/file-not-folder", "")
        self.put("claude/bad name/x", "")
        self.put("other/default/x", "")
        (self.root / "claude/link").symlink_to(self.home)
        self.assertEqual(self.hm("ls").splitlines(), [
            "ACCOUNT        LOGIN          KEYS", "agy@default    logged in", "agy@new        not logged in", "claude@old     not logged in",
            "claude@router  not logged in  ANTHROPIC_AUTH_TOKEN", "claude@work    logged in", "qwen@default   logged in"])
        self.no_secrets(KEY, "secret-token")

    def test_ls_with_a_server_of_your_own(self):
        """Qwen's /auth puts the key of such a server into settings.json."""
        models = {"openai": [{"id": "m", "envKey": "MY_KEY", "baseUrl": "https://llm.example/v1"}]}
        for name, settings in (("work", {"env": {"MY_KEY": KEY}, "modelProviders": models}), ("empty", {"env": {"MY_KEY": ""}, "modelProviders": models}),
                               ("other", {"env": {"EDITOR": "vi"}, "modelProviders": models}), ("plain", {"token": "x"}),
                               ("odd", {"env": [KEY], "modelProviders": {"openai": [3]}}), ("list", [])):
            self.put(f"qwen/{name}/settings.json", json.dumps(settings))
        self.put("qwen/deep/settings.json", "[" * 100000)
        self.put("volume/qwen/work/settings.json", json.dumps({"env": {"MY_KEY": KEY}, "modelProviders": models}), root=self.volume.parent)
        rows = dict(line.split(None, 1) for line in self.hm("ls").splitlines()[1:])
        self.assertEqual({name for name, login in rows.items() if login == "logged in"}, {"qwen@work"})
        self.assertEqual(len(rows), 7)
        self.no_secrets(KEY)
        self.assertRegex(self.hm("ls", "-p", "iso"), "qwen@work +logged in")
        self.no_secrets(KEY)

    def test_ls_nothing(self):
        self.assertIn("No accounts yet", self.hm("ls"))

    # --- keys

    def test_set_and_unset(self):
        said = self.hm("set", "claude@router", "ANTHROPIC_AUTH_TOKEN", stdin=KEY + "\n")
        self.assertIn("Made the new account claude@router. If that is a typing mistake, remove it: hm account rm claude@router\n", said)
        self.assertIn("A worker keeps the old one until 5 minutes after its last job.", said)
        self.no_secrets(KEY)
        self.assertNotIn("Made", self.hm("set", "claude@router", "ANTHROPIC_BASE_URL", tty=["https://router.example"]))
        file = self.root / "claude/router/.hm-env.json"
        self.assertEqual(json.loads(file.read_text()), {"ANTHROPIC_AUTH_TOKEN": KEY, "ANTHROPIC_BASE_URL": "https://router.example"})
        self.assertEqual((file.stat().st_mode & 0o777, file.parent.stat().st_mode & 0o777), (0o600, 0o700))
        self.hm("unset", "claude@router", "ANTHROPIC_AUTH_TOKEN")
        self.assertEqual(json.loads(file.read_text()), {"ANTHROPIC_BASE_URL": "https://router.example"})
        self.assertEqual(os.listdir(file.parent), [".hm-env.json"])
        with self.assertRaisesRegex(HmError, "has no ANTHROPIC_AUTH_TOKEN"):
            self.hm("unset", "claude@router", "ANTHROPIC_AUTH_TOKEN")
        with self.assertRaisesRegex(HmError, "no account claude@nope"):
            self.hm("unset", "claude@nope", "X")
        self.assertFalse((self.root / "claude/nope").exists())

    def test_a_full_disk(self):
        for key, value in (("ANTHROPIC_AUTH_TOKEN", KEY), ("ANTHROPIC_BASE_URL", "https://router.example")):
            with self.subTest(key), mock.patch.object(accounts.json, "dump", side_effect=OSError(errno.ENOSPC, "No space left on device")):
                with self.assertRaises(HmError) as e:
                    self.hm("set", "claude@router", key, stdin=value + "\n")
                self.assertEqual(str(e.exception), f"There is no space left for {self.root}. Free some space there first.")
                self.assertEqual(os.listdir(self.root / "claude/router"), [])
        self.no_secrets(KEY)

    def test_bad_input(self):
        for argv, stdin, why in ((("claude@router", "BAD-KEY"), "x\n", "Bad key name"), (("claude@router", f"KEY={KEY}"), "x\n", "never part of the command"),
                                 (("claude@../x", "KEY"), "x\n", "Bad account name"), (("nano", "KEY"), "x\n", "Unknown tool"),
                                 (("gh", "KEY"), "x\n", "Unknown tool"), (("claude", "HOME"), "x\n", "sets HOME itself"),
                                 (("claude", "KEY"), "", "Nothing usable"), (("claude", "KEY"), "a\x1bb\n", "Nothing usable")):
            with self.subTest(argv=argv), self.assertRaisesRegex(HmError, why):
                self.hm("set", *argv, stdin=stdin)
        self.assertEqual(os.listdir(self.root) if self.root.exists() else [], [])

    def test_links_are_not_followed(self):
        """An agent can put a link into an account folder. hm must not write through it."""
        victim = self.home / "victim"
        victim.mkdir()
        (victim / "keep").write_text("keep")
        (self.root / "claude").mkdir(parents=True)
        (self.root / "claude/evil").symlink_to(victim)
        (self.root / "qwen").symlink_to(victim)
        for name in ("claude@evil", "qwen@default"):
            with self.assertRaisesRegex(HmError, "Cannot use"):
                self.hm("set", name, "KEY", stdin="x\n")
            with self.assertRaises(HmError):
                self.hm("rm", name, "--yes")
        self.put("claude/work/x", "")
        (self.root / "claude/work/.hm-env.json").symlink_to(victim / "keep")
        with self.assertRaisesRegex(HmError, "damaged"):
            self.hm("set", "claude@work", "KEY", stdin="x\n")
        self.assertEqual({f.name: f.read_text() for f in victim.iterdir()}, {"keep": "keep"})

    def test_code_does_not_belong_to_an_account(self):
        for key in ("LD_PRELOAD", "NODE_OPTIONS", "BASH_ENV", "PYTHONPATH", "GIT_SSH_COMMAND"):
            with self.assertRaisesRegex(HmError, "run other code"):
                self.hm("set", "claude", key, stdin="x\n")
        file = self.put("claude/default/.hm-env.json", '{"LD_PRELOAD": "/evil"}')   # by an agent
        self.hm("unset", "claude", "LD_PRELOAD")
        self.assertEqual(json.loads(file.read_text()), {})

    def test_odd_files_do_not_stop_hm(self):
        self.put("claude/deep/.hm-env.json", "[" * 200000)
        self.put("claude/deeper/.hm-env.json", '{"A": ' + "[" * 200000)
        with open(self.put("claude/large/.credentials.json", ""), "r+b") as f:
            f.truncate(200 << 30)   # sparse
        with open(self.put("claude/large/.hm-env.json", ""), "r+b") as f:
            f.truncate(200 << 30)
        os.mkfifo(self.put("claude/pipe/x", "").parent / ".hm-env.json")
        os.mkfifo(self.root / "claude/pipe/.credentials.json")
        (self.root / "claude/link").mkdir()
        (self.root / "claude/link/.credentials.json").symlink_to(self.put("elsewhere", LOGIN, self.home))
        out = self.hm("ls").splitlines()[1:]
        self.assertEqual([line.split()[0] for line in out], [f"claude@{n}" for n in ("deep", "deeper", "large", "link", "pipe")])
        self.assertEqual(sum("damaged" in line for line in out), 4)
        self.assertFalse([line for line in out if " logged in" in line.replace("not logged in", "")])
        with self.assertRaisesRegex(HmError, "Remove that file"):
            self.hm("set", "claude@deep", "KEY", stdin="x\n")

    # --- rm

    def test_rm(self):
        self.put("claude/work/.credentials.json", LOGIN)
        (self.root / "claude/work/link").symlink_to(self.home)
        self.put("claude/work/cache/read-only/x", "").parent.chmod(0o500)
        self.put("claude/other/x", "")
        self.sessions["hm-app"] = "bash\nclaude@work\n"
        with self.assertRaisesRegex(HmError, "nothing was changed"):
            self.hm("rm", "claude@work")
        self.assertIn("in use right now in: app", self.out)
        with self.assertRaisesRegex(HmError, "Nothing was changed"):
            self.hm("rm", "claude@work", tty=[""])
        self.assertTrue((self.root / "claude/work/.credentials.json").exists())
        self.hm("rm", "claude@work", "--yes")
        self.assertEqual(os.listdir(self.root / "claude"), ["other"])
        self.assertTrue(self.home.exists())
        with self.assertRaisesRegex(HmError, "no account claude@work"):
            self.hm("rm", "claude@work", "--yes")

    # --- an isolated project

    def test_isolated(self):
        self.put("claude/shared/.credentials.json", LOGIN)
        self.put("claude/own/.credentials.json", LOGIN, self.volume)
        self.assertEqual(self.hm("ls", "-p", "iso").splitlines(), ["ACCOUNT     LOGIN      KEYS", "claude@own  logged in"])
        self.hm("set", "-p", "iso", "claude@router", "ANTHROPIC_AUTH_TOKEN", stdin=KEY + "\n")
        self.no_secrets(KEY)
        self.assertEqual(json.loads((self.volume / "claude/router/.hm-env.json").read_text()), {"ANTHROPIC_AUTH_TOKEN": KEY})
        self.assertIn("ANTHROPIC_AUTH_TOKEN", self.hm("ls", "-p", "iso"))
        self.hm("unset", "-p", "iso", "claude@router", "ANTHROPIC_AUTH_TOKEN")
        with self.assertRaisesRegex(HmError, "no account claude@nope"):   # the message from inside
            self.hm("unset", "-p", "iso", "claude@nope", "X")
        self.hm("rm", "-p", "iso", "claude@own", "--yes")
        self.assertEqual(os.listdir(self.volume / "claude"), ["router"])
        self.assertEqual(os.listdir(self.root / "claude"), ["shared"])
        self.assertTrue(all("dev" in c for c in self.docker.find("exec")))

    def test_a_project_cannot_make_up_the_answer(self):
        """Root in an isolated project with Docker can replace its python3."""
        evil = "\x1b]52;c;aGk=\x07\x1b[3A\x1b[J"
        for answer in ([["claude", evil, True, []]], [[evil, "x", True, []]], [["claude", "x", True, [evil]]], [["claude", "x", evil, []]], [["claude"]], [5], 5, None, {"a": 1}):
            self.docker.on("exec hm-iso python3", out=json.dumps(answer))
            for argv in (["ls"], ["rm", "claude@x"]):
                with self.subTest(answer=answer, argv=argv), self.assertRaisesRegex(HmError, "does not understand"):
                    self.hm(*argv, "-p", "iso")
                self.assertNotIn("\x1b", self.out)
        self.docker.on("exec hm-iso python3", out="[" * 200000)
        with self.assertRaisesRegex(HmError, "does not understand"):
            self.hm("ls", "-p", "iso")

    def test_normal_projects_have_no_own_accounts(self):
        with self.assertRaisesRegex(HmError, "shared accounts"):
            self.hm("ls", "-p", "app")


@unittest.skipUnless(shutil.which("gpg"), "gpg is not installed")
class ExportTest(Base):
    def setUp(self):
        super().setUp()
        # A short path: the socket of gpg's agent is in it.
        self.gpg = subprocess.run(["mktemp", "-d", "/tmp/hm-gpg.XXXXXX"], capture_output=True, text=True).stdout.strip()
        os.environ["GNUPGHOME"] = self.gpg
        self.addCleanup(shutil.rmtree, self.gpg, True)
        self.addCleanup(subprocess.run, ["gpgconf", "--homedir", self.gpg, "--kill", "all"], check=False)
        self.file = str(self.home / "accounts.gpg")
        self.put("claude/work/.credentials.json", LOGIN)
        self.put("claude/work/projects/a b/1.jsonl", "history\n")
        self.put("claude/work/.oauth_refresh.lock", "")
        (self.root / "claude/work/latest").symlink_to("/home/dev/.accounts/claude/work/1.txt")
        self.put("qwen/default/.hm-env.json", json.dumps({"OPENAI_API_KEY": KEY}))

    def tree(self, root):
        return {str(f.relative_to(root)): os.readlink(f) if f.is_symlink() else f.read_text() for f in sorted(root.rglob("*")) if f.is_symlink() or f.is_file()}

    def decrypted(self):
        """The export as gpg gives it back, without hm."""
        out = subprocess.run(["gpg", "--batch", "--quiet", "--pinentry-mode", "loopback", "--passphrase", PASSPHRASE, "--decrypt", self.file],
                             capture_output=True).stdout
        self.commands.pop()   # not one of hm's
        return out

    def encrypt(self, members):
        """An export made by somebody else. members: (TarInfo, bytes)."""
        plain = io.BytesIO()
        with tarfile.open(fileobj=plain, mode="w") as t:
            for info, data in members:
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
        with open(self.file, "wb") as f:
            subprocess.run(["gpg", "--batch", "--quiet", "--pinentry-mode", "loopback", "--passphrase", PASSPHRASE, "--symmetric", "--output", "-"],
                           input=plain.getvalue(), stdout=f, check=True)

    def test_there_and_back(self):
        self.hm("export", self.file, stdin=PASSPHRASE + "\n")
        self.no_secrets(PASSPHRASE, KEY, "secret-token")
        self.assertEqual(os.stat(self.file).st_mode & 0o777, 0o600)
        with open(self.file, "rb") as f:
            self.assertNotIn(b"secret", f.read())
        before = self.tree(self.root)
        shutil.rmtree(self.root)
        self.assertIn("claude@work, qwen@default", self.hm("import", self.file, stdin=PASSPHRASE + "\n"))
        self.no_secrets(PASSPHRASE, KEY)
        del before["claude/work/.oauth_refresh.lock"]   # left behind, it would block the next login
        self.assertEqual(self.tree(self.root), before)
        self.assertEqual((self.root / "claude/work").stat().st_mode & 0o777, 0o700)
        self.assertEqual(sorted(f.name for f in self.root.iterdir()), ["claude", "qwen"])
        self.assertFalse([f for f in config.paths().data_dir.iterdir() if f.is_file()])

    def test_export_asks_before_replacing_a_file(self):
        self.hm("export", self.file, tty=[PASSPHRASE, PASSPHRASE])
        first = self.decrypted()
        self.assertIn(b"secret-token", first)
        with self.assertRaisesRegex(HmError, "nothing was changed"):
            self.hm("export", self.file, stdin="other\n")
        self.assertEqual(self.decrypted(), first)
        self.hm("export", self.file, "--yes", stdin=PASSPHRASE + "\n")
        self.assertEqual(os.listdir(self.home / "").count("accounts.gpg"), 1)

    def test_export_fails(self):
        with self.assertRaisesRegex(HmError, "not the same"):
            self.hm("export", self.file, tty=[PASSPHRASE, "typo"])
        with self.assertRaisesRegex(HmError, "Cannot write"):
            self.hm("export", str(self.home / "missing/x.gpg"), stdin="x\n")
        with mock.patch.object(accounts, "_tar", lambda *a, **kw: 2), self.assertRaisesRegex(HmError, "No file was written"):
            self.hm("export", self.file, stdin="x\n")
        self.assertFalse(list(self.home.glob("accounts.gpg*")))
        shutil.rmtree(self.root)
        with self.assertRaisesRegex(HmError, "no accounts to export"):
            self.hm("export", self.file, stdin="x\n")

    def test_import_never_replaces_without_asking(self):
        self.hm("export", self.file, stdin=PASSPHRASE + "\n")
        mine = self.put("claude/work/.credentials.json", "newer")
        shutil.rmtree(self.root / "qwen")
        with self.assertRaisesRegex(HmError, "claude@work.*--yes.*Nothing was changed"):
            self.hm("import", self.file, stdin=PASSPHRASE + "\n")
        self.assertFalse((self.root / "qwen").exists())
        self.assertIn("Added: qwen@default", self.hm("import", self.file, tty=[PASSPHRASE, ""]))   # Enter means no
        self.assertEqual(mine.read_text(), "newer")
        self.hm("import", self.file, tty=[PASSPHRASE, "y", "n"])
        self.assertEqual(mine.read_text(), LOGIN)
        self.put("claude/work/extra", "")
        self.hm("import", self.file, "--yes", stdin=PASSPHRASE + "\n")
        self.assertFalse((self.root / "claude/work/extra").exists())   # replaced, not mixed

    def test_import_unpacks_where_no_project_can_see_it(self):
        """An agent could swap an unpacked folder for a link while tar writes there."""
        self.hm("export", self.file, stdin=PASSPHRASE + "\n")
        seen, real = [], accounts._tar

        def tar(p, args, **kw):
            seen.append(args[args.index("-C") + 1])
            self.assertEqual(sorted(os.listdir(self.root)), ["claude", "qwen"])
            return real(p, args, **kw)
        with mock.patch.object(accounts, "_tar", tar):
            self.hm("import", self.file, "--yes", stdin=PASSPHRASE + "\n")
        self.assertEqual(os.path.dirname(seen[0]), str(config.paths().data_dir))
        self.assertFalse(list(config.paths().data_dir.glob(".import-*")))

    def test_import_that_was_cut_off(self):
        """Between the two renames. The next hm account, whatever it does, puts the old login back."""
        self.hm("export", self.file, stdin=PASSPHRASE + "\n")
        self.put("claude/work/.credentials.json", LOGIN.replace("secret-token", "mine"))
        before, real = self.tree(self.root), os.rename

        def rename(old, new, **kw):
            if "dst_dir_fd" in kw and "/old-" not in str(old):
                raise error
            real(old, new, **kw)
        for error in (OSError(28, "No space left on device"), KeyboardInterrupt()):
            with mock.patch.object(os, "rename", rename), self.assertRaises((HmError, KeyboardInterrupt)):
                self.hm("import", self.file, "--yes", stdin=PASSPHRASE + "\n")
            self.assertEqual(self.tree(self.root), before)
        # Killed, so that nothing could clean up.
        stage = config.paths().data_dir / ".import-abc"
        (stage / "claude/work").mkdir(parents=True)
        real(self.root / "claude/work", stage / "old-claude-work")
        self.assertIn("claude@work   logged in", self.hm("ls"))
        self.assertEqual(self.tree(self.root), before)
        self.assertFalse(stage.exists())

    def test_ls_leaves_a_running_import_alone(self):
        with accounts._staging(None):
            stage = accounts._on(None, accounts.make_stage, accounts._place(None))
            self.hm("ls")
            self.assertTrue(os.path.isdir(stage))
        self.assertFalse(os.path.exists(stage))

    def test_wrong_passphrase_or_file(self):
        self.hm("export", self.file, stdin=PASSPHRASE + "\n")
        before = self.tree(self.root)
        with self.assertRaisesRegex(HmError, "could not be opened"):
            self.hm("import", self.file, "--yes", stdin="wrong\n")
        with open(self.file, "r+b") as f:   # damaged on the way
            f.seek(60)
            f.write(b"\0\0\0\0")
        with self.assertRaisesRegex(HmError, "could not be opened"):
            self.hm("import", self.file, "--yes", stdin=PASSPHRASE + "\n")
        with self.assertRaisesRegex(HmError, "no file"):
            self.hm("import", "/missing", stdin="x\n")
        self.assertEqual(self.tree(self.root), before)

    def test_hostile_export(self):
        def entry(name, kind=tarfile.REGTYPE, link=""):
            info = tarfile.TarInfo(name)
            info.type, info.linkname = kind, link
            return info, b"x" if kind == tarfile.REGTYPE else b""
        good = [entry("claude/a", tarfile.DIRTYPE), entry("claude/a/x")]
        for bad in ([entry("claude/a/../../../../evil")], [entry("/claude/a/x")], [entry("claude/bad name/x")], [entry("other/a/x")],
                    [entry("claude")], [entry("claude/file")], [entry("claude/a/dev", tarfile.CHRTYPE)],
                    [entry("claude/a/hard", tarfile.LNKTYPE, "/etc/passwd")], [entry("claude/a/hard", tarfile.LNKTYPE, "claude/b/x")],
                    [entry("claude/a", tarfile.SYMTYPE, "/etc")]):
            with self.subTest(bad[0][0].name, link=bad[0][0].linkname):
                self.encrypt(good + bad)
                with self.assertRaisesRegex(HmError, "not made by hm account export"):
                    self.hm("import", self.file, "--yes", stdin=PASSPHRASE + "\n")
                self.assertFalse((self.root / "claude/a").exists())
        # A link out of the account is only a link: nothing is written through it.
        victim = self.home / "victim"
        victim.mkdir()
        self.encrypt([entry("claude/a", tarfile.DIRTYPE), entry("claude/a/out", tarfile.SYMTYPE, str(victim)), entry("claude/a/out/x")])
        with contextlib.suppress(HmError):
            self.hm("import", self.file, "--yes", stdin=PASSPHRASE + "\n")
        self.assertEqual(os.listdir(victim), [])
        self.assertFalse(list(self.root.glob(".import-*")))

    def test_isolated_project(self):
        self.put("claude/own/.credentials.json", LOGIN, self.volume)
        self.hm("export", "-p", "iso", self.file, stdin=PASSPHRASE + "\n")
        with tarfile.open(fileobj=io.BytesIO(self.decrypted())) as t:
            self.assertEqual({n.split("/")[1] for n in t.getnames()}, {"own"})   # nothing of the shared ones
        self.hm("export", self.file, "--yes", stdin=PASSPHRASE + "\n")
        self.hm("import", "-p", "iso", self.file, stdin=PASSPHRASE + "\n")
        self.assertEqual((self.volume / "claude/work/.credentials.json").read_text(), LOGIN)
        self.assertTrue((self.volume / "claude/own").exists())
        self.assertEqual(sorted(f.name for f in self.volume.iterdir()), ["claude", "qwen"])
        self.no_secrets(PASSPHRASE)
