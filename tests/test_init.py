"""hm init: questions, options, checks before anything is made, and what it says when a step fails."""
import contextlib
import io
import os
import socket
from unittest import mock

from hmlib import config, gitauth, gitcmd, initcmd, project
from hmlib.errors import HmError

from tests.fake import HmTest


class HttpsUrl(HmTest):
    def test_https_url(self):
        for url, wanted in (("git@github.com:me/x.git", "https://github.com/me/x.git"),
                            ("ssh://git@git.example.com:2222/me/x.git", "https://git.example.com/me/x.git"),
                            ("ssh://git.example.com/me/x", "https://git.example.com/me/x"),
                            ("gitea@10.0.0.1:me/x.git", "https://10.0.0.1/me/x.git"),
                            ("git@h.example:/me/x.git", "https://h.example/me/x.git"),
                            ("https://github.com/me/x", "https://github.com/me/x"),
                            ("http://10.0.0.1:3000/me/x", "http://10.0.0.1:3000/me/x"), ("", "")):
            self.assertEqual(gitcmd.https_url(url), wanted)
        # The web port and the path are only in the address of the login.
        for url, server, wanted in (("ssh://git@g.example:2222/me/x.git", "https://g.example:3000", "https://g.example:3000/me/x.git"),
                                    ("git@G.example:me/x.git", "http://g.example/git", "http://g.example/git/me/x.git"),
                                    ("git@other.example:me/x", "https://g.example:3000", "https://other.example/me/x"),
                                    ("https://g.example/me/x", "https://g.example:3000", "https://g.example/me/x")):
            self.assertEqual(gitcmd.https_url(url, server), wanted)

    def test_check_repo(self):
        for bad in ("https://u:p@h/r", "https://u@h/r", "/srv/repo", "../x", "file:///etc", "ext::sh -c id", "--upload-pack=x", "https://h/a b", "https://h/\x1b[2J", "me/x"):
            with self.subTest(bad), self.assertRaisesRegex(HmError, "repository address"):
                gitcmd.check_repo(bad)


class InitTest(HmTest):
    def setUp(self):
        super().setUp()
        self.steps, self.fail = [], None
        self.dir = str(self.home / "ws/app")
        (self.home / ".gitconfig").write_text("[user]\n\tname = Me\n\temail = me@example.com\n")

        def step(name):
            def run(*args, **kw):
                self.steps.append((name, *args[1:], *([kw] if kw else [])))
                if self.fail == name:
                    raise HmError(f"{name} went wrong.")
                if name == "create":
                    self.docker.containers[args[0].container] = {"State": "running", "Labels": {}}
            return run
        # Other programs may use these ports where the tests run.
        self.any_port = mock.patch.object(project.socket, "socket", mock.MagicMock())
        self.any_port.start()
        self.addCleanup(self.any_port.stop)
        for target, name in ((project, "create"), (gitauth, "auth"), (gitauth, "git_config")):
            patch = mock.patch.object(target, name, step(name))
            patch.start()
            self.addCleanup(patch.stop)

    def init(self, *argv, answers=None):
        out = io.StringIO()
        given = io.StringIO("".join(a + "\n" for a in answers or []))
        given.isatty = lambda: answers is not None
        with mock.patch("sys.stdin", given), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                initcmd.init(list(argv))
            finally:
                self.out = out.getvalue()
        return self.out

    def nothing_made(self):
        self.assertFalse(list((config.paths().config_dir / "projects").glob("*")))
        self.assertFalse(os.path.exists(self.dir))
        self.assertEqual(self.steps, [])
        self.assertFalse([c for c in self.docker.calls if c[0] not in ("info", "container", "volume")])

    # --- with options

    def test_defaults(self):
        self.init(self.dir, "--yes")
        self.assertEqual(config.load("app"), config.Project("app", self.dir, "node:24-trixie"))
        self.assertTrue(os.path.isdir(self.dir))
        self.assertEqual(self.steps, [("create",), ("git_config", "user.name", "Me"), ("git_config", "user.email", "me@example.com")])
        self.assertIn("app is ready", self.out)

    def test_everything(self):
        os.environ["HM_GIT_TOKEN"] = "tok"
        self.init(self.dir, "--yes", "--repo", "git@git.example.com:me/demo.git", "--name", "demo", "--image", "python", "--packages", " redis-server  file ",
                  "--git-host", "gitea", "--git-url", "https://git.example.com/", "--save", "work", "--git-name", "T", "--git-email", "t@example.com",
                  "--memory", "8g", "--ports", "3000 8080:80", "--no-docker")
        self.assertEqual(config.load("demo"), config.Project("demo", self.dir, "python:3.14-trixie", docker=False, memory="8g",
                                                             ports=[3000, "8080:80"], packages=["redis-server", "file"]))
        self.assertEqual(self.steps[1:], [("git_config", "user.name", "T"), ("git_config", "user.email", "t@example.com"),
                                          ("auth", "gitea", "https://git.example.com", "work", {"token": "tok"})])
        clone = self.docker.calls[-1]
        self.assertEqual(clone[-5:], ["git", "clone", "--", "https://git.example.com/me/demo.git", "."])
        self.assertEqual(clone[clone.index("-w") + 1], self.dir)
        self.assertNotIn("-t", clone)
        self.assertNotIn("tok\n", self.out)

    def test_folder_from_the_repository(self):
        self.init("--yes", "--repo", "https://github.com/me/Some.Repo.git")
        self.assertEqual(config.load("some-repo").dir, str(self.home / "ws/Some.Repo"))
        self.assertNotIn("auth", [s[0] for s in self.steps])   # no token, so no login

    def test_github_token_is_used_for_a_github_repository(self):
        os.environ["HM_GIT_TOKEN"] = "tok"
        self.init(self.dir, "--yes", "--repo", "https://github.com/me/x")
        self.assertIn(("auth", "github", "https://github.com", None, {"token": "tok"}), self.steps)

    def test_saved_login(self):
        config.write_private(config.paths().data_dir / "git/work.json", '{"kind": "gitea", "url": "https://h", "user": "u", "token": "tok"}')
        self.init(self.dir, "--yes", "--use", "work")
        self.assertIn(("auth", None, None, "work", {"token": None}), self.steps)
        for argv in (("--use", "nope"), ("--use", "work", "--git-host", "github"), ("--use", "work", "--save", "x")):
            with self.assertRaises(HmError):
                self.init(self.dir + "2", "--yes", *argv)

    def test_this_folder(self):
        folder = self.folder("ws/here")
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(folder)
        self.init("--yes")
        self.assertEqual(config.load("here").dir, folder)

    # --- isolated

    def test_isolated(self):
        self.init("--isolated", "--yes", "--repo", "https://github.com/me/x")
        self.assertEqual(config.load("x"), config.Project("x", "", "node:24-trixie", isolated=True, docker=False))
        self.assertFalse((self.home / "ws").exists())
        self.assertFalse(os.path.exists("/isolated"))
        self.assertEqual(self.docker.calls[-1][self.docker.calls[-1].index("-w") + 1], "/isolated/x")
        self.assertIn("hm rm deletes it", self.out)
        self.init("--isolated", "--docker", "--yes", "--name", "y")
        self.assertTrue(config.load("y").docker)

    def test_isolated_refuses(self):
        with self.assertRaisesRegex(HmError, "not in a folder"):
            self.init(self.dir, "--isolated", "--yes")
        with self.assertRaisesRegex(HmError, "needs --name or --repo"):
            self.init("--isolated", "--yes")
        self.nothing_made()

    def test_volumes_of_an_earlier_project(self):
        self.docker.volumes |= {"hm-was-home": {}, "hm-was-code": {}, "hm-app-home": {}}
        with self.assertRaisesRegex(HmError, "left its data behind"):   # untrusted code had that home folder
            self.init(self.folder("ws/was"), "--yes")
        with self.assertRaisesRegex(HmError, "left its data behind"):   # and this one has your Git login
            self.init("--isolated", "--name", "app", "--yes")
        self.init("--isolated", "--name", "was", "--yes")
        self.init(self.dir, "--yes")

    def test_isolated_does_not_clone_over_code(self):
        self.docker.containers["hm-x"] = {"State": "running", "Labels": {}}
        self.docker.on("exec hm-x ls -A", out="README\n")
        with mock.patch.object(initcmd, "check_new_name", lambda name, isolated: name), self.assertRaisesRegex(HmError, "nothing was cloned"):
            self.init("--isolated", "--yes", "--repo", "https://github.com/me/x")

    # --- checks before anything is made

    def test_refusals_leave_nothing(self):
        for argv, why in ((("--image", "bad;image"), "Bad image"), (("--image=--privileged",), "Bad image"), (("--packages", "a;id"), "Bad package"),
                          (("--packages=-y",), "Bad package"), (("--name", "Bad Name"), "Bad project name"), (("--name", "tools"), "reserved"),
                          (("--name", "a-port-1"), "reserved"), (("--memory", "lots"), "Bad memory"), (("--ports", "x"), "Bad port"),
                          (("--ports", "3000 8080:3000"), "twice"),
                          (("--repo", "https://u:p@h.example/r"), "repository address"), (("--git-host", "gitea"), "--git-url"),
                          (("--git-host", "gitea", "--git-url", "https://g.example"), "token in the environment variable HM_GIT_TOKEN"),
                          (("--git-host", "gitea", "--git-url", "https://u:p@h"), "server address"), (("--git-host", "github",), "HM_GIT_TOKEN"),
                          (("--git-url", "https://g.example"), "--git-host"), (("--save", "x"), "--git-host"), (("--git-name", "a\nb"), "cannot be printed")):
            with self.subTest(argv=argv):
                with self.assertRaisesRegex(HmError, why):
                    self.init(self.dir, "--yes", *argv)
                self.nothing_made()

    def test_bad_token_is_not_shown(self):
        os.environ["HM_GIT_TOKEN"] = "se cret"
        with self.assertRaisesRegex(HmError, "does not look like a token") as caught:
            self.init(self.dir, "--yes", "--git-host", "github")
        self.assertNotIn("se cret", str(caught.exception) + self.out)
        self.nothing_made()

    def test_bad_folders(self):
        data = config.paths().data_dir
        (self.home / "file").write_text("")
        (self.home / "full").mkdir()
        (self.home / "full/x").write_text("")
        for folder, argv, why in (("/", (), "Pick a project folder"), (str(self.home), (), "Pick a project folder"), ("~", (), "Pick a project folder"),
                                  (str(data / "git"), (), "hm's own"), (str(data.parent), (), "hm's own"), (str(self.home / "a:b"), (), "cannot mount"),
                                  (str(self.home / "file"), (), "is a file"), (str(self.home / "full"), ("--repo", "https://h/r"), "is not empty")):
            with self.subTest(folder), self.assertRaisesRegex(HmError, why):
                self.init(folder, "--yes", *argv)
        self.nothing_made()

    def test_a_project_in_another_one(self):
        self.init(self.dir, "--yes")
        self.steps.clear()
        for folder, why in ((self.dir + "/sub", "inside the project app"), (os.path.dirname(self.dir), "around the project app")):
            with self.assertRaisesRegex(HmError, why):
                self.init(folder, "--yes", "--name", "other")
        self.assertEqual(self.steps, [])
        self.assertFalse(os.path.exists(self.dir + "/sub"))

    def test_existing_project(self):
        self.init(self.dir, "--yes")
        self.steps.clear()
        with self.assertRaisesRegex(HmError, "already the project app"):
            self.init(self.dir, "--yes", "--name", "other")
        with self.assertRaisesRegex(HmError, "already a project 'app'"):
            self.init(self.dir + "2", "--yes", "--name", "app")
        self.docker.containers["hm-taken"] = {"State": "exited", "Labels": {}}
        with self.assertRaisesRegex(HmError, "uses the name 'taken' already"):
            self.init(self.dir + "2", "--yes", "--name", "taken")
        with mock.patch.object(project, "lost", return_value="taken is still there"), self.assertRaisesRegex(HmError, "^taken is still there\n.*pick another name"):
            self.init(self.dir + "2", "--yes", "--name", "taken")
        self.assertEqual(self.steps, [])

    def test_ports_must_be_free(self):
        self.any_port.stop()
        with self.assertRaisesRegex(HmError, "does not have the address"):
            self.init(self.dir, "--yes", "--ports", "203.0.113.9:3000:3000")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            taken = s.getsockname()[1]
            for port in (str(taken), f"{taken}:80", f"0.0.0.0:{taken}:80"):
                with self.subTest(port), self.assertRaisesRegex(HmError, f"Port {taken} of this machine is in use"):
                    self.init(self.dir, "--yes", "--ports", port)
            self.nothing_made()
        config.save(config.Project("stopped", self.folder("ws/stopped"), "x", ports=[3999]))
        with self.assertRaisesRegex(HmError, "belongs to the project stopped"):
            self.init(self.dir, "--yes", "--ports", "3999")

    def test_docker_must_be_ready(self):
        self.docker.info["SecurityOptions"] = []
        with self.assertRaisesRegex(HmError, "hm setup"):
            self.init(self.dir, "--yes")
        self.nothing_made()

    def test_no_terminal(self):
        with self.assertRaisesRegex(HmError, "no terminal.*--yes.*Nothing was changed"):
            self.init(self.dir)
        self.nothing_made()

    # --- questions

    def test_questions(self):
        os.environ["HM_GIT_TOKEN"] = "tok"
        self.init(answers=["git@git.example.com:me/x.git", "n", self.dir, "2", "ffmpeg", "3", "", "Test Person", "t@example.com", "n", "2g", "3456", "y"])
        self.assertIn("Using https://git.example.com/me/x.git", self.out)
        self.assertEqual(config.load("app"), config.Project("app", self.dir, "python:3.14-trixie", docker=False, memory="2g", ports=[3456], packages=["ffmpeg"]))
        self.assertIn(("git_config", "user.name", "Test Person"), self.steps)
        self.assertIn(("auth", "gitea", "https://git.example.com", None, {"token": "tok"}), self.steps)

    def test_only_enter(self):
        self.init(self.dir, answers=[""] * 12)
        self.assertEqual(config.load("app"), config.Project("app", self.dir, "node:24-trixie"))
        self.assertIn(("git_config", "user.name", "Me"), self.steps)

    def test_never_offers_a_folder_that_it_refuses(self):
        """In the home folder, Enter gave the same question again and again."""
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.home)
        self.init(answers=[""] * 14)
        self.assertEqual(config.load("myproject").dir, str(self.home / "ws/myproject"))
        self.assertNotIn("Pick a project folder", self.out)
        self.init(answers=[""] * 14)
        self.assertEqual(config.load("myproject-2").dir, str(self.home / "ws/myproject-2"))
        os.chdir(self.home / "ws/myproject")   # here it says why
        self.init(answers=[""] * 14)
        self.assertIn("is already the project myproject. Open it with: hm window myproject", self.out)
        self.assertEqual(config.load("myproject-3").dir, str(self.home / "ws/myproject-3"))
        self.folder("ws/lib/src")
        self.init(answers=["https://github.com/me/lib", *[""] * 14])
        self.assertIn("is not empty", self.out)
        self.assertEqual(config.load("lib-2").dir, str(self.home / "ws/lib-2"))
        os.chdir(self.home)
        with self.assertRaisesRegex(HmError, "Pick a project folder"):   # a script gets no other folder than it asked for
            self.init("--yes")

    def test_wrong_answers_are_asked_again(self):
        self.init(answers=["https://u:p@h/r", "", "", "/", self.dir, "9", "8", "bad;image", "debian:13", "a;b", "", "", "", "", "", "lots", "", "99999", "", ""])
        self.assertEqual(config.load("app").image, "debian:13")
        for text in ("without a login in it", "Pick a project folder", "from 1 to 8", "Bad image", "Bad package", "Bad memory", "Bad port"):
            self.assertIn(text, self.out)

    def test_no_at_the_end(self):
        with self.assertRaisesRegex(HmError, "Nothing was changed"):
            self.init(self.dir, answers=[""] * 9 + ["n"])
        self.nothing_made()
        with self.assertRaisesRegex(HmError, "Cancelled"):   # Ctrl-D
            self.init(self.dir, answers=["", ""])
        self.nothing_made()

    def test_isolated_question(self):
        self.init(answers=["https://github.com/me/lib", "y", "", "", "", "n", "", "", "", "", "", ""])
        p = config.load("lib")
        self.assertEqual((p.isolated, p.docker), (True, False))

    def test_two_folders_with_the_same_name(self):
        self.init(self.dir, "--yes")
        other = self.folder("other/app")
        self.init(other, answers=["", "app", "app2", *[""] * 12])
        self.assertEqual(config.load("app2").dir, other)

    def test_saved_login_in_the_menu(self):
        config.write_private(config.paths().data_dir / "git/work.json", '{"kind": "gitea", "url": "https://h", "user": "u", "token": "tok"}')
        self.init(self.dir, answers=["", "", "", "5", *[""] * 12])
        self.assertIn(("auth", None, None, "work", {"token": None}), self.steps)

    def test_names_commas_and_mistakes_in_answers(self):
        self.init(self.dir, answers=["", "Python", "jq, ripgrep", "none", "", "", "what", "n", "8G", "3000,3001", ""])
        self.assertEqual(config.load("app"), config.Project("app", self.dir, "python:3.14-trixie", docker=False, memory="8g", ports=[3000, 3001], packages=["jq", "ripgrep"]))
        self.assertIn("Answer y or n.", self.out)

    # --- a step fails

    def test_an_image_that_does_not_exist_leaves_nothing(self):
        self.docker.on("image inspect", err="No such image", code=1)
        self.docker.on("pull", err="manifest unknown", code=1)
        with self.assertRaisesRegex(HmError, "Check its name.*manifest unknown\nNothing was changed"):
            self.init(self.dir + "/new", "--yes", "--image", "debain:13")
        self.assertFalse(config.all_projects() or os.path.exists(self.dir + "/new") or self.docker.find("create") or self.steps)

    def test_says_how_to_finish(self):
        os.environ["HM_GIT_TOKEN"] = "tok"
        argv = (self.dir, "--yes", "--repo", "https://git.example.com/me/x", "--git-host", "gitea", "--git-url", "https://git.example.com", "--git-name", "A B's")
        for step, done, left in (("create", "Done: settings.", ["hm run app -- true", "hm run app -- git config --global user.name 'A B'\"'\"'s'",
                                                                    "hm git app gitea https://git.example.com",
                                                                    "hm run app -- git clone https://git.example.com/me/x ."]),
                                 ("auth", "Done: settings, project, user.name, user.email.", ["hm git app gitea https://git.example.com",
                                                                    "hm run app -- git clone https://git.example.com/me/x ."])):
            with self.subTest(step):
                self.fail = step
                with self.assertRaises(HmError) as caught:
                    self.init(*argv)
                text = str(caught.exception)
                self.assertIn(f"{step} went wrong.", text)
                self.assertIn(done, text)
                for command in left:
                    self.assertIn(f"  {command}\n", text)
                self.assertEqual("-- true" in text, step == "create")
                self.assertNotIn("tok\n", text)
                self.assertTrue(config.exists("app"))
                config.delete("app")
                self.docker.containers.clear()
        self.fail = None
        self.docker.on("exec git clone", code=128)
        with self.assertRaisesRegex(HmError, r"could not be cloned(.|\n)*Git login\.(.|\n)*hm run app -- git clone"):
            self.init(*argv)
