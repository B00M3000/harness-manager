import json
import os
import stat

from hmlib import config
from hmlib.config import Project
from hmlib.errors import HmError
from tests.fake import HmTest


class Checks(HmTest):
    def refuses(self, check, *values):
        for value in values:
            with self.subTest(value=value), self.assertRaises(HmError):
                check(value)

    def test_name(self):
        for good in ("a", "app", "my_app-2", "a" * 41, "toolsy"):
            self.assertEqual(config.check_name(good), good)
        self.refuses(config.check_name, "", "A", "-a", "_a", "a b", "a/b", "../a", "a;id", "a\n", "a" * 42, "a.b", None, 3,
                     "tools", "remap", "update", "x-port-80")

    def test_slug(self):
        self.assertEqual(config.slug("/w/My App.js"), "my-app-js")
        self.assertEqual(config.slug("/w/.dot"), "dot")

    def test_memory(self):
        for good in ("8g", "512m", "none"):
            self.assertEqual(config.check_memory(good), good)
        self.assertEqual([config.check_memory(m) for m in ("8G", "8gb", "512MB", "None")], ["8g", "8g", "512m", "none"])
        self.assertEqual(config.memory_bytes("8GB"), 8 << 30)
        self.refuses(config.check_memory, "", "8", "8b", "0g", "-1g", "8g ", "8g\n", "1.5g", 8, None)
        self.assertEqual(config.memory_bytes("8g"), 8 << 30)
        self.assertEqual(config.memory_bytes("512m"), 512 << 20)
        self.assertIsNone(config.memory_bytes("none"))

    def test_port(self):
        self.assertEqual(config.check_port("3000"), 3000)
        self.assertEqual(config.check_port(3000), 3000)
        self.assertEqual(config.check_port("8080:3000"), "8080:3000")
        self.assertEqual(config.check_port("0.0.0.0:8080:3000"), "0.0.0.0:8080:3000")
        self.refuses(config.check_port, "", "0", "65536", "a", "1:2:3:4", "x:1:2", "999.1.1.1:1:2", ":80", "80:", "3000\n",
                     "3000/udp", "-1", "3000 3001", True, None, 1.5, "19999", "80:19999", "$(id):1:2")

    def test_ports_are_local_unless_an_address_is_given(self):
        self.assertEqual(config.port_parts(3000), ("127.0.0.1", 3000, 3000))
        self.assertEqual(config.port_parts("8080:3000"), ("127.0.0.1", 8080, 3000))
        self.assertEqual(config.port_parts("0.0.0.0:8080:3000"), ("0.0.0.0", 8080, 3000))

    def test_account(self):
        self.assertEqual(config.check_account("claude"), ("claude", "default"))
        self.assertEqual(config.check_account("qwen@Work-2"), ("qwen", "Work-2"))
        self.refuses(config.check_account, "", "bash", "gh@work", "claude@", "claude@..", "claude@a/b", "claude@-x", "claude@a@b", "claude@a\n", None)

    def test_package(self):
        for good in ("redis-server", "g++", "libstdc++6", "python3.13", "NetworkManager", "java_x", "libc6:i386"):
            self.assertEqual(config.check_package(good), good)
        self.refuses(config.check_package, "", "-y", "--force", "a b", "a;id", "$(id)", "../a.deb", "a/b", "a:", "http://x", "a\n", None)

    def test_image(self):
        self.assertEqual(config.check_image("python"), config.PRESETS["python"])
        self.assertEqual(config.check_image("ghcr.io/a/b:1@sha256:00"), "ghcr.io/a/b:1@sha256:00")
        self.refuses(config.check_image, "", "--privileged", "a b", "a;id", "a\n", None)

    def test_folder(self):
        folder = self.folder()
        self.assertEqual(config.check_folder(folder), folder)
        self.assertEqual(config.check_folder("~/ws/new"), str(self.home / "ws/new"))
        self.refuses(config.check_folder, "/", str(self.home), str(self.home.parent), "~", "/a:b", "/a\nb", '/a"b', "/a$b", "/a\\b", None)

    def test_folder_that_is_a_link_to_home(self):
        link = self.home.parent / "link"
        link.symlink_to(self.home)
        self.refuses(config.check_folder, str(link))

    def test_folder_of_the_machine(self):
        """There are sockets in them: of tmux, the ssh agent, and Docker."""
        self.refuses(config.check_folder, "/tmp", "/var/tmp", "/dev/shm", "/run", "/run/user/1000", "/var/run", "/proc/1", "/sys", "/dev", "/dev/x",
                     "/etc", "/etc/x", "/usr/share/x", "/var", "/var/lib", "/var/lib/docker/x")
        for good in ("/tmp/app", "/var/tmp/app", "/dev/shm/app", "/srv/app", "/opt/app", "/var/www", "/mnt/disk/app", "/etcetera", "/running"):
            self.assertEqual(config.check_folder(good), os.path.realpath(good))

    def test_no_project_in_another_one(self):
        config.save(Project("app", self.folder("ws/app"), "node"))
        config.save(Project("iso", "", "node", isolated=True))
        for other in ("ws/app/sub", "ws"):
            with self.assertRaisesRegex(HmError, "the project app"):
                config.check_apart(self.folder(other))
        for fine in ("ws/app", "ws/app2", "ws/ap", "other"):
            config.check_apart(self.folder(fine))

    def test_folder_never_holds_logins(self):
        where = config.paths()
        self.refuses(config.check_folder, str(where.data_dir), str(where.data_dir / "git"), str(where.config_dir), "~/.config", "~/.local")


class Saved(HmTest):
    def project(self, name="app", **kw):
        return Project(name, self.folder(f"ws/{name}"), "node:24-trixie", **kw)

    def test_paths_follow_xdg(self):
        self.assertEqual(config.paths().config_dir, self.home / ".config/harness-manager")
        self.assertEqual(config.paths().data_dir, self.home / ".local/share/harness-manager")
        os.environ.update(XDG_CONFIG_HOME="/c", XDG_DATA_HOME="/d")
        self.assertEqual([str(x) for x in config.paths()[:2]], ["/c/harness-manager", "/d/harness-manager"])
        self.assertEqual(config.paths().guest_dir.name, "guest")

    def test_round_trip(self):
        p = self.project(docker=False, memory="8g", ports=[3000, "0.0.0.0:80:80"], packages=["redis-server"])
        config.save(p)
        self.assertEqual(config.load("app"), p)
        self.assertTrue(config.exists("app"))
        config.delete("app")
        config.delete("app")
        self.assertFalse(config.exists("app"))

    def test_files_are_private(self):
        config.save(self.project())
        file = config.settings_file("app")
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        for folder in (file.parent, file.parent.parent):
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        self.assertEqual([f.name for f in file.parent.iterdir()], ["app.json"])

    def test_unknown_keys_and_schema_are_kept(self):
        config.save(self.project())
        file = config.settings_file("app")
        data = json.loads(file.read_text())
        self.assertEqual(data["schema"], 1)
        file.write_text(json.dumps({**data, "future": {"a": 1}}))
        p = config.load("app")
        p.memory = "2g"
        config.save(p)
        data = json.loads(file.read_text())
        self.assertEqual((data["future"], data["memory"], data["schema"]), ({"a": 1}, "2g", 1))

    def test_missing_keys_get_defaults(self):
        self.write({"dir": self.folder(), "image": "node"})
        p = config.load("app")
        self.assertEqual((p.isolated, p.docker, p.memory, p.ports, p.packages, p.image), (False, True, "none", [], [], config.PRESETS["node"]))

    def write(self, data):
        file = config.settings_file("app")
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(data if isinstance(data, str) else json.dumps(data))

    def test_bad_files_are_refused(self):
        good = {"name": "app", "dir": self.folder(), "image": "node:24"}
        for bad in ("", "[]", "PROJECT_DIR=/x", {**good, "schema": 2}, {**good, "name": "b"}, {**good, "dir": ""}, {**good, "dir": "ws"},
                    {**good, "dir": str(self.home)}, {**good, "dir": 1}, {**good, "isolated": True}, {**good, "isolated": "no"}, {**good, "docker": 1},
                    {**good, "image": "--privileged"}, {**good, "image": None}, {**good, "memory": 8}, {**good, "ports": "80"},
                    {**good, "ports": ["a"]}, {**good, "packages": ["-y"]}):
            with self.subTest(bad=bad):
                self.write(bad)
                with self.assertRaises(HmError) as e:
                    config.load("app")
                self.assertIn("app.json", str(e.exception))

    def test_save_refuses_what_load_would_refuse(self):
        with self.assertRaises(HmError):
            config.save(self.project(memory="lots"))
        self.assertFalse(config.exists("app"))

    def test_load_unknown(self):
        with self.assertRaisesRegex(HmError, "hm init"):
            config.load("nope")
        with self.assertRaises(HmError):
            config.load("../../etc/passwd")

    def test_isolated(self):
        config.save(Project("iso", "", "node:24", isolated=True))
        p = config.load("iso")
        self.assertEqual((p.code_dir, p.dev_uid, p.container, p.network), ("/isolated/iso", 1001, "hm-iso", "hm-iso"))
        p = self.project()
        self.assertEqual((p.code_dir, p.dev_uid), (p.dir, 1000))

    def test_find_here(self):
        outer, inner = self.project("outer"), Project("inner", self.folder("ws/outer/sub"), "node")
        for p in (outer, inner, Project("iso", "", "node", isolated=True)):
            config.save(p)
        self.assertEqual([p.name for p in config.all_projects()], ["inner", "iso", "outer"])
        self.assertEqual(config.find_here(outer.dir).name, "outer")
        self.assertEqual(config.find_here(self.folder("ws/outer/sub/deep")).name, "inner")
        self.assertEqual(config.find_here(self.folder("ws/outer/other")).name, "outer")
        for elsewhere in (self.folder("ws/outer2"), "/isolated/iso", "/"):
            self.assertIsNone(config.find_here(elsewhere))

    def test_one_bad_file_does_not_hide_the_others(self):
        self.write("{")
        config.save(self.project("good"))
        self.assertEqual([p.name for p in config.all_projects()], ["good"])

    def test_old_settings(self):
        self.assertEqual(config.old_settings(), [])
        folder = config.private_dir(config.paths().config_dir)
        (folder / "app.env").write_text("PROJECT_DIR=/x\n")
        self.assertEqual([f.name for f in config.old_settings()], ["app.env"])
