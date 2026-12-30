import contextlib
import io
import subprocess
from unittest import mock

from hmlib import tools, versions
from hmlib.errors import HmError
from tests.fake import HmTest

ALL = "".join(f"{n} 1.0 \n" for n in tools.NAMES)


class ToolsTest(HmTest):
    def quiet(self, function, *args):
        """(what went to stdout, what went to stderr)"""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            function(*args)
        return out.getvalue(), err.getvalue()

    def installs(self):
        """The calls that fill the volume, without the one that takes it over."""
        return [c for c in self.docker.find("run") if "--name" in c and tools.TAKE not in c]

    def test_names(self):
        self.assertEqual(tools.check_tool("claude@2.1.350"), "claude@2.1.350")
        for bad in ("codex", "claude@", "claude@-x", "claude;id", "claude@1 2", "", "claude\n"):
            with self.assertRaises(HmError, msg=bad):
                tools.check_tool(bad)

    def test_a_bad_name_changes_nothing(self):
        with self.assertRaises(HmError):
            tools.update(["claude", "nope"])
        self.assertEqual(self.docker.calls, [])

    def test_update_one(self):
        _, err = self.quiet(tools.update, ["claude@2.1.350"])
        call, = self.installs()
        self.assertEqual(call[-4:], ["bash", tools.IMAGE, "/opt/hm/update-tools.sh", "claude@2.1.350"])
        self.assertIn("Open sessions keep theirs", err)
        self.assertNotIn("Docker inside", err)

    def test_update_all(self):
        self.quiet(tools.update, [])
        copy, fill = self.installs()
        self.assertIn(tools.DOCKER_IMAGE, copy)
        self.assertEqual(copy[copy.index("--network") + 1], "none")
        self.assertEqual(fill[fill.index("/opt/hm/update-tools.sh") + 1:], list(tools.NAMES))

    def test_removes_the_images_that_were_replaced(self):
        """Only those without a name that nothing uses, and only in hm's own Docker."""
        for argv in ([], ["gh"]):
            self.docker.calls.clear()
            self.quiet(tools.update, argv)
            self.assertEqual(self.docker.calls[-1], ["image", "prune", "-f"])   # -a would take those with a name too
        self.assertEqual(self.old_docker.calls, [])
        self.docker.on("image prune", err="odd", code=1)
        self.quiet(tools.update, ["gh"])   # that does not matter

    def test_the_acpx_of_every_kept_hm_stays(self):
        kept = self.home / "kept"
        for name, text in (("0.3.0-a", '{"version": "1.0.0"}'), ("0.3.1-b", '{"version": "1.1.0"}'), ("0.3.2-c", '{"version": "1.1.0"}'), ("0.3.3-d", "{")):
            (kept / name / "guest/tools").mkdir(parents=True)
            (kept / name / "guest/tools/acpx.json").write_text(text)
        with mock.patch.object(versions, "KEPT", kept):
            self.quiet(tools.update, ["acpx"])
        call, = self.installs()
        self.assertEqual(call[call.index("-e", call.index("-e") + 1) + 1], "HM_KEEP=1.0.0 1.1.0")

    def test_copying_docker_out_of_its_image(self):
        for f in ("bin/docker", "bin/dockerd", "bin/dind", "libexec/docker/cli-plugins/docker-compose"):
            (self.home / "image" / f).parent.mkdir(parents=True, exist_ok=True)
            (self.home / "image" / f).write_text(f)
        code = tools.COPY_DOCKER.replace("/opt/hm-tools", f"{self.home}/tools").replace("/usr/local", f"{self.home}/image")
        for _ in range(2):   # a second time replaces what the first left
            subprocess.run(["sh", "-c", code], check=True)
        to = self.home / "tools/docker/.image"
        self.assertEqual(sorted(str(f.relative_to(to)) for f in to.rglob("*") if f.is_file()),
                         ["bin/docker", "bin/dockerd", "cli-plugins/docker-compose"])

    def test_docker_version(self):
        self.quiet(tools.update, ["docker@29.9.0"])
        self.assertIn("docker:29.9.0-dind", self.installs()[0])

    def test_the_containers_that_fill_the_volume_see_nothing_else(self):
        self.quiet(tools.update, [])
        calls = [c for c in self.docker.find("run") if "--name" in c]
        self.assertEqual(len(calls), 3)
        for i, call in enumerate(calls):
            # Root in a project must not own these files, so they belong to the VM's nobody.
            self.assertEqual(call[call.index("--userns") + 1], "host")
            self.assertEqual(call[call.index("--user") + 1], "65534:65534" if i else "0:0")
            self.assertEqual([b for a, b in zip(call, call[1:]) if a == "--cap-add"], [] if i else ["CHOWN"])
            mounts = [b for a, b in zip(call, call[1:]) if a == "-v"]
            self.assertEqual(mounts[0], "hm-tools:/opt/hm-tools")
            self.assertTrue(all(m.endswith("/guest:/opt/hm:ro") for m in mounts[1:]), mounts)
            self.assertIn("--rm", call)
            self.assertEqual(call[call.index("--cap-drop") + 1], "ALL")
            self.assertEqual(call[call.index("--security-opt") + 1], "no-new-privileges")
            self.assertFalse({"--privileged", "--pid"} & set(call))
        for first in calls[:2]:   # only the last one downloads anything
            self.assertEqual(first[first.index("--network") + 1], "none")

    def test_another_update_is_running(self):
        self.docker.containers[tools.UPDATER] = {"State": "running", "Labels": {}, "Args": []}
        with self.assertRaisesRegex(HmError, "Another update"):
            tools.update(["gh"])
        self.assertEqual(self.installs(), [])

    def test_what_a_crash_left_is_removed(self):
        self.docker.containers[tools.UPDATER] = {"State": "exited", "Labels": {}, "Args": []}
        self.quiet(tools.update, ["gh"])
        self.assertIn(["rm", tools.UPDATER], self.docker.calls)
        self.assertEqual(len(self.installs()), 1)

    def test_failures(self):
        self.docker.on("run /opt/hm/update-tools.sh", code=1)
        with self.assertRaisesRegex(HmError, "still have the version they had"):
            self.quiet(tools.update, ["gh"])
        self.docker.on("run --name", code=125)
        with self.assertRaisesRegex(HmError, "could not start"):
            self.quiet(tools.update, ["gh"])

    def test_no_network_uses_the_image_that_is_here(self):
        self.docker.on("pull", err="no route", code=1)
        _, err = self.quiet(tools.update, ["gh"])
        self.assertIn("Could not check for a newer", err)
        self.assertEqual(len(self.installs()), 1)

    def test_versions(self):
        self.docker.volumes["hm-tools"] = {}
        self.docker.on("run --rm --network none", out="claude 2.1.358_0.120.1 2.1.350_0.119.0\ngh 2.80.0 \nqwen  \nevil 1 2\n")
        self.assertEqual(tools.installed(), {"claude": ("2.1.358_0.120.1", "2.1.350_0.119.0"), "gh": ("2.80.0", "")})
        out, _ = self.quiet(tools.versions)
        self.assertRegex(out, r"(?m)^claude +2\.1\.358, ACP adapter 0\.120\.1 +2\.1\.350, ACP adapter 0\.119\.0$")
        self.assertRegex(out, r"(?m)^qwen +not installed$")

    def test_versions_before_the_first_init(self):
        self.assertEqual(tools.installed(), {})
        self.assertEqual(self.docker.find("run"), [])   # it would make the volume

    def test_ensure_tools_when_all_are_there(self):
        self.docker.volumes["hm-tools"] = {}
        self.docker.on("run --rm --network none", out=ALL)
        self.assertEqual(self.quiet(tools.ensure_tools), ("", ""))
        self.assertEqual(self.installs(), [])

    def test_ensure_tools_only_adds_what_is_missing(self):
        self.docker.volumes["hm-tools"] = {}
        self.docker.on("run --rm --network none", out=ALL.replace("fj 1.0 \n", ""))
        self.quiet(tools.ensure_tools)
        call, = self.installs()
        self.assertEqual(call[-2:], ["/opt/hm/update-tools.sh", "fj"])
        self.assertNotIn("Open sessions", self.err.getvalue())   # at the first project there are none

    def test_one_server_that_is_down_does_not_stop_a_project(self):
        self.docker.volumes["hm-tools"] = {}
        self.docker.on("run --rm --network none", out=ALL.replace("fj 1.0 \n", ""))
        self.docker.on("run /opt/hm/update-tools.sh", code=1)
        out, err = self.quiet(tools.ensure_tools)
        self.assertEqual(out, "")
        self.assertIn("hm update tools fj", err)

    def test_nothing_at_all_could_be_installed(self):
        self.docker.on("run --name", code=125)
        with self.assertRaises(HmError):
            self.quiet(tools.ensure_tools)
