"""Git logins. guest/git-login runs here for real, with the real git and a home folder of its own. gh, gt,
fj and curl are stand-ins that write down what they were asked. packaging/git-login-test.sh tests more of it."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from hmlib import config, gitauth
from hmlib.errors import HmError

from tests.fake import HmTest

TOKEN = "tok-123_secret"
STANDINS = {
    # Accepts one token only. Its answer can be changed through $ANSWER.
    "bin/curl": """given="$(cat)"; echo "curl $*" >> "$LOG"
[ "$given" = 'header = "Authorization: token tok-123_secret"' ] || { printf '{}\\n401'; exit; }
case "$*" in *repos/search*) printf '{"data": []}\\n200'; exit ;; esac
printf '%s\\n200' "${ANSWER:-{\\"login\\":\\"someone\\"\\}}" """,
    "tools/gh/current/gh": """echo "gh $*" >> "$LOG"; keys="$XDG_CONFIG_HOME/gh/hosts.yml"
case "$*" in
  *--with-token*) [ "$(cat)" = tok-123_secret ] || { echo "bad token" >&2; exit 1; }
    mkdir -p "${keys%/*}"; printf 'github.com:\\n' > "$keys" ;;
  "auth git-credential get") printf 'username=octo\\npassword=tok-123_secret\\n' ;;
  "api user"*) [ -z "${NO_USER:-}" ] && echo octo ;;
esac""",
    "bin/gh": """case "$*" in "auth token"*) echo tok-123_secret ;; esac""",
    "tools/gt/current/gt": """echo "gt $*" >> "$LOG"; [ "$(cat)" = tok-123_secret ] && [ -z "${BROKEN:-}" ] || { echo "too old" >&2; exit 1; }""",
    "tools/fj/current/fj": """echo "fj $*" >> "$LOG"; [ "$1" != auth ] || exit 0; [ "$(cat)" = tok-123_secret ] && [ -z "${BROKEN:-}" ] || { echo "too old" >&2; exit 1; }""",
}
LOGIN = Path(gitauth.__file__).resolve().parent.parent / "guest/git-login"


@unittest.skipUnless(shutil.which("git") and shutil.which("jq"), "needs git and jq")
class GitAuth(HmTest):
    def setUp(self):
        super().setUp()
        self.dev, self.log, root = self.home.parent / "dev", self.home.parent / "log", self.home.parent
        self.dev.mkdir()
        self.log.touch()
        for name, text in STANDINS.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text("#!/bin/bash\n" + text)
            (root / name).chmod(0o755)
        (root / "system").write_text(f"[credential]\n\thelper = {LOGIN}\n")   # as setup.sh does
        self.env = {"HOME": str(self.dev), "PATH": f"{root}/bin:{os.environ['PATH']}", "LOG": str(self.log), "GIT_CONFIG_SYSTEM": str(root / "system"),
                    "GIT_TERMINAL_PROMPT": "0", "HM_GIT_CONF": str(self.dev / ".config"), "HM_TOOLS": str(root / "tools")}
        self.p = config.Project("app", self.folder(), "node:24-trixie")
        config.save(self.p)
        self.docker.containers["hm-app"] = {"State": "running", "Labels": {"hm.project": "app"}}
        real = self.docker._answer

        def answer(args):
            if args[0] != "exec":
                return real(args)
            at = args.index("hm-app")
            env = dict(args[i + 1].split("=", 1) for i in range(at) if args[i] == "-e")
            done = subprocess.run(args[at + 1:], input=self.docker.inputs[-1] or b"", capture_output=True, env={**self.env, **env})
            self.messages = done.stderr.decode()
            return done.stdout, self.messages, done.returncode
        self.messages = ""
        for patch in (mock.patch.object(self.docker, "_answer", answer), mock.patch.object(gitauth, "LOGIN", str(LOGIN)),
                      mock.patch.object(gitauth, "GIT_CONFIG", str(self.dev / ".config/git/config"))):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ["HM_GIT_TOKEN"] = TOKEN

    def auth(self, *args, **kw):
        self.out = io.StringIO()
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            gitauth.auth(self.p, *args, **kw)
        return self.out.getvalue()

    def git(self, *args, input="", **env):
        done = subprocess.run(["git", *args], input=input, capture_output=True, text=True, env={**self.env, **env}, cwd=self.dev)
        return done.stdout.strip()

    def login_for(self, url, **env):
        scheme, _, host = url.partition("://")
        found = self.git("credential", "fill", input=f"protocol={scheme}\nhost={host}\n\n", **env)
        return dict(line.split("=", 1) for line in found.splitlines()).get("password")

    def no_token_seen(self):
        for text in [" ".join(c) for c in self.docker.calls] + [self.out.getvalue(), self.log.read_text(), self.messages]:
            self.assertNotIn(TOKEN, text)

    # --- logging in

    def test_gitea_and_forgejo(self):
        for kind, tool in (("gitea", "gt auth login --host https://git.example.com:3000 --with-token --credential-store file"),
                           ("forgejo", "fj --host https://git.example.com:3000 auth add-token")):
            with self.subTest(kind):
                self.assertIn("as someone", self.auth(kind, "https://git.example.com:3000/"))
                self.assertEqual(self.login_for("https://git.example.com:3000"), TOKEN)
                self.assertIsNone(self.login_for("https://git.example.com"))     # another server
                self.assertIsNone(self.login_for("http://git.example.com:3000"))  # not without encryption
                self.assertIn(tool, self.log.read_text())
                self.no_token_seen()
        store = self.dev / ".config/git/credentials"
        self.assertEqual(store.stat().st_mode & 0o777, 0o600)
        self.assertEqual(store.read_text().count(TOKEN), 1)

    def test_github(self):
        self.assertIn("https://github.com as octo", self.auth("github"))
        self.assertEqual(self.login_for("https://github.com"), TOKEN)
        self.assertIn("gh auth login --hostname github.com --git-protocol https --with-token", self.log.read_text())
        self.no_token_seen()
        self.env["NO_USER"] = "1"   # the token of a GitHub action
        self.assertIn("as x-access-token", self.auth("github"))

    def test_login_with_another_home_folder(self):
        """Antigravity runs with its account folder as HOME."""
        self.auth("gitea", "https://git.example.com")
        other = {"HOME": str(self.home), "GIT_CONFIG_GLOBAL": gitauth.GIT_CONFIG}
        self.assertEqual(self.login_for("https://git.example.com", **other), TOKEN)
        self.assertEqual(self.git("ls-remote", "--get-url", "git@git.example.com:me/x.git", **other), "https://git.example.com/me/x.git")

    def test_replaces_the_helper_of_0_2(self):
        file = self.dev / ".config/git/config"
        file.parent.mkdir(parents=True)
        file.write_text('[user]\n\tname = Me\n[credential "https://github.com"]\n\thelper =\n\thelper = !gh auth git-credential\n')
        self.auth("github")
        self.assertEqual(self.login_for("https://github.com"), TOKEN)
        self.assertEqual(self.git("config", "--global", "user.name"), "Me")

    def test_token_is_refused(self):
        os.environ["HM_GIT_TOKEN"] = "wrong"
        for args in (("gitea", "https://git.example.com"), ("github",)):
            with self.assertRaises(HmError):
                self.auth(*args)
        self.assertFalse((self.dev / ".config").exists())

    def test_hostile_server(self):
        """A user name with a line break would write a login for another server."""
        for answer in ('{"login":"x\\nhost=github.com"}', '{"login":""}', '{"login":null}', "not json", '{"login":"a b"}', '{"login":"\\u001b[2J"}'):
            with self.subTest(answer), self.assertRaises(HmError):
                self.env["ANSWER"] = answer
                self.auth("gitea", "https://git.example.com")
        self.assertFalse((self.dev / ".config").exists())

    def test_git_works_without_the_other_tool(self):
        self.env["BROKEN"] = "1"
        for kind in ("gitea", "forgejo"):
            self.auth(kind, "https://git.example.com")
            self.assertIn("git works, but", self.messages)
        self.assertEqual(self.login_for("https://git.example.com"), TOKEN)

    # --- SSH addresses

    def test_ssh_addresses_become_https(self):
        for url in ("https://git.example.com", "https://git.example.com:3000", "https://git.example.com/gitea", "http://10.0.0.1:3000"):
            with self.subTest(url):
                shutil.rmtree(self.dev / ".config", ignore_errors=True)
                for _ in range(2):   # again: nothing twice
                    self.auth("gitea", url)
                host = url.split("//")[1].split("/")[0].split(":")[0]
                for ssh in (f"git@{host}:me/x.git", f"ssh://git@{host}/me/x.git"):
                    self.assertEqual(self.git("ls-remote", "--get-url", ssh), f"{url}/me/x.git")
                self.assertEqual(self.git("ls-remote", "--get-url", "git@elsewhere.example:me/x.git"), "git@elsewhere.example:me/x.git")
                lines = self.git("config", "--global", "--list").splitlines()
                self.assertEqual(len(lines), len(set(lines)))
                self.assertEqual(len([line for line in lines if "insteadof" in line]), 2)

    def test_push_through_an_ssh_address(self):
        """All the way: the remote is an SSH address, and git asks the HTTPS server with the stored login."""
        self.auth("github")
        self.git("init", "-q", ".")
        self.git("remote", "add", "origin", "git@github.com:me/x.git")
        self.assertEqual(self.git("remote", "get-url", "--push", "origin"), "https://github.com/me/x.git")

    # --- checks before anything happens

    def test_bad_server(self):
        for kind, url, why in (("gitea", "", "server address"), ("gitea", None, "server address"), ("forgejo", "git.example.com", "server address"),
                               ("gitea", "https://u:p@h", "server address"), ("gitea", "https://h/a b", "server address"), ("gitea", "file:///etc", "server address"),
                               ("gitea", "https://h/$(id)", "server address"), ("gitea", "https://h\nhost=x", "server address"),
                               ("gitea", "https://--config", None), ("github", "https://ghe.example.com", "leave out"), ("gitlab", "https://h", "Unknown")):
            with self.subTest(url=url):
                if why is None:
                    gitauth.check_server(kind, url)   # harmless: it is never an argument that starts with a dash
                    continue
                with self.assertRaisesRegex(HmError, why):
                    self.auth(kind, url)
        self.assertEqual(self.docker.calls, [])
        self.assertEqual(gitauth.check_server("github", None), "https://github.com")
        self.assertEqual(gitauth.check_server("github", "https://github.com/"), "https://github.com")

    def test_bad_token(self):
        for token in ("a b", "x\ny", "$(id)", "é", "a'"):
            os.environ["HM_GIT_TOKEN"] = token
            with self.assertRaisesRegex(HmError, "does not look like a token") as caught:
                self.auth("gitea", "https://h")
            self.assertNotIn(token, str(caught.exception))
        self.assertEqual(self.docker.calls, [])

    def test_asks_for_the_token(self):
        del os.environ["HM_GIT_TOKEN"]
        with mock.patch("sys.stdin", io.StringIO()), self.assertRaisesRegex(HmError, "HM_GIT_TOKEN"):
            self.auth("gitea", "https://git.example.com")
        with mock.patch("sys.stdin", mock.Mock(isatty=lambda: True)), mock.patch("getpass.getpass", lambda *a: TOKEN):
            self.assertIn("https://git.example.com/user/settings/applications", self.auth("gitea", "https://git.example.com"))
        self.assertEqual(self.login_for("https://git.example.com"), TOKEN)

    def test_github_in_the_browser(self):
        del os.environ["HM_GIT_TOKEN"]
        with mock.patch("sys.stdin", mock.Mock(isatty=lambda: True, read=lambda: b"")):
            self.auth("github", label="hub")
        first = next(c for c in self.docker.calls if "--web" in c)
        self.assertIn("-t", first)
        self.assertEqual(self.login_for("https://github.com"), TOKEN)   # the token that gh got
        self.assertEqual(gitauth.saved("hub")["token"], TOKEN)
        self.no_token_seen()

    # --- saved logins

    def test_save_and_use(self):
        self.auth("gitea", "https://git.example.com", "work")
        file = config.paths().data_dir / "git/work.json"
        self.assertEqual(json.loads(file.read_text()), {"kind": "gitea", "url": "https://git.example.com", "user": "someone", "token": TOKEN})
        self.assertEqual((file.stat().st_mode & 0o777, file.parent.stat().st_mode & 0o777), (0o600, 0o700))
        self.no_token_seen()
        self.assertEqual(gitauth.labels(), ["work"])
        shutil.rmtree(self.dev / ".config")
        del os.environ["HM_GIT_TOKEN"]
        self.auth(None, label="work")   # hm auth app --use work
        self.assertEqual(self.login_for("https://git.example.com"), TOKEN)
        self.no_token_seen()

    def test_unknown_or_damaged_label(self):
        with self.assertRaisesRegex(HmError, "Say which Git server"):
            self.auth(None)
        with self.assertRaisesRegex(HmError, "No saved login called 'nope'. Saved: none"):
            self.auth(None, label="nope")
        for label in ("../accounts/x", "a/b", "", "-x", ".x", "a" * 60):
            with self.assertRaises(HmError):
                self.auth("gitea", "https://h", label) if label else self.auth(None, label=label)
        folder = config.private_dir(config.paths().data_dir / "git")
        for text in ("{", "[]", '{"kind": "gitea"}', '{"kind": "gitea", "url": "https://h", "token": 5}'):
            (folder / "bad.json").write_text(text)
            with self.assertRaisesRegex(HmError, "is damaged"):
                self.auth(None, label="bad")
        self.assertEqual(self.docker.calls, [])

    def test_never_saved_where_a_project_can_read_it(self):
        config.save(config.Project("link", self.folder("ws/link"), "x"))
        os.rmdir(self.home / "ws/link")
        (self.home / "ws/link").symlink_to(self.home / "elsewhere")
        for inside in ("ws/app/data", "elsewhere/data"):
            with self.subTest(inside), mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(self.home / inside)}):
                with self.assertRaisesRegex(HmError, "cannot be saved.*inside the folder of (app|link).*Nothing was changed"):
                    self.auth("gitea", "https://git.example.com", "work")
                self.assertFalse((self.home / inside).exists())
        self.assertEqual(self.docker.calls, [])
