"""A stand-in for Docker, so the tests need none.

    class MyTest(HmTest):              # own home folder, own fake Docker, for every test
        def test_x(self):
            self.docker.on("exec hm-p id", out="uid=1000")     # all these words are in the command
            ...
            self.assertIn(["start", "hm-p"], self.docker.calls)
"""
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import hmlib
from hmlib import disk, docker, firewall, setup


class Replaced(BaseException):
    """Raised where hm would become the docker command. args[0] is the list of arguments."""


class FakeDocker:
    """Remembers containers, volumes and networks well enough for hm. Everything else succeeds silently.
    self.old is another one: the machine's own Docker, that hm only looks into."""

    def __init__(self):
        self.old = None
        self.calls = []        # arguments of every call, without "docker" and -H
        self.inputs = []       # what each call got on stdin (bytes or None), same order
        self.containers = {}   # name -> {"State": "running"|"exited"|"created", "Status": "Up 3 hours", "Labels": {}, "Args": [...]}
        self.volumes = {}      # name -> labels
        self.networks = {}     # name -> labels
        self.images = {}       # name -> labels
        self.rules = []
        self.info = {"SecurityOptions": ["name=apparmor", "name=seccomp,profile=builtin", "name=cgroupns", "name=userns"],
                     "MemTotal": 16 << 30, "LiveRestoreEnabled": True, "ServerVersion": "29.4.2", "Driver": "overlay2"}

    def on(self, words, out="", err="", code=0):
        """Answer calls that contain all these words, in this order. The newest rule wins."""
        self.rules.insert(0, (words.split(), out, err, code))

    def find(self, *start):
        """The calls that begin with these words."""
        return [c for c in self.calls if c[:len(start)] == list(start)]

    # --- the two things hmlib.docker uses

    def runner(self, argv, input=None, stdin=None, stdout=None, stderr=None, **_):
        if self.old and tuple(argv[:3]) != docker.HM:
            return self.old.runner(argv, input, stdin, stdout, stderr)
        assert argv[0] == "docker", argv
        args = [str(a) for a in argv[3 if tuple(argv[:3]) == docker.HM else 1:]]
        if input is None and hasattr(stdin, "read"):
            input = stdin.read()
        self.calls.append(args)
        self.inputs.append(input)
        for words, out, err, code in self.rules:
            rest = iter(args)
            if all(w in rest for w in words):
                break
        else:
            out, err, code = self._answer(args)
        if hasattr(stdout, "write"):
            stdout.write(out if "b" not in getattr(stdout, "mode", "") else _bytes(out))
        return subprocess.CompletedProcess(argv, code, _bytes(out), _bytes(err))

    def execvp(self, file, argv):
        assert file == "docker" and tuple(argv[:3]) == docker.HM, argv
        self.calls.append(list(argv[3:]))
        self.inputs.append(None)
        raise Replaced(list(argv[3:]))

    # --- a very small Docker

    def _answer(self, args):
        ok, kinds = ("", "", 0), {"container": self.containers, "volume": self.volumes, "network": self.networks, "image": self.images}
        verb, rest = args[0], args[1:]
        if verb in kinds and rest:
            things, sub, name = kinds[verb], rest[0], rest[-1]
            if sub == "inspect":
                if name not in things:
                    return "[]", f"Error response from daemon: No such {verb}: {name}", 1
                return json.dumps([self._inspect(name) if verb == "container" else {"Name": name, "Labels": things[name]}]), "", 0
            if sub == "create" and verb != "container":
                things.setdefault(name, _labels(rest))
                return name, "", 0
            if sub == "ls":
                return self._list(things, rest)
            if sub == "rm":
                for n in [a for a in rest[1:] if not a.startswith("-")]:
                    if things.pop(n, None) is None:
                        return "", f"No such {verb}: {n}", 1
                return ok
        if verb == "pull":
            self.images[rest[-1]] = {}
        if verb == "info":
            return json.dumps(self.info), "", 0
        if verb == "stats":
            return "100.5MiB / 15.6GiB\n", "", 0
        if verb == "ps":
            return self._list(self.containers, rest)
        if verb in ("create", "run") and "--name" in rest:
            name = rest[rest.index("--name") + 1]
            if name in self.containers:
                return "", f'Conflict. The container name "/{name}" is already in use', 125
            if verb == "create" or "--rm" not in rest:
                self.containers[name] = {"State": "created" if verb == "create" else "running",
                                         "Labels": _labels(rest), "Args": list(rest)}
            return "0123456789ab\n", "", 0
        if verb in ("start", "stop", "restart", "rm", "kill"):
            for n in _names(rest):
                if n not in self.containers:
                    return "", f"Error response from daemon: No such container: {n}", 1
                if verb == "rm":
                    del self.containers[n]
                else:
                    self.containers[n]["State"] = "exited" if verb in ("stop", "kill") else "running"
            return ok
        if verb == "cp":   # only hm's link, see versions.py
            name = rest[-1].partition(":")[0]
            if rest != ["-", f"{name}:/"] or name not in self.containers:
                return "", f"Error response from daemon: No such container: {name}", 1
            with tarfile.open(fileobj=io.BytesIO(self.inputs[-1])) as tar:
                self.containers[name]["Links"] = {f"/{entry.name}": entry.linkname for entry in tar}
        if verb == "exec":
            name = next((a for a in rest if a in self.containers), None)
            if name is None or self.containers[name]["State"] != "running":
                return "", "Error response from daemon: container is not running", 1
        return ok

    def _inspect(self, name):
        c = self.containers[name]
        return {"Name": f"/{name}", "State": {"Status": c["State"], "Running": c["State"] == "running"},
                "Config": {"Labels": c["Labels"]}, "HostConfig": {}}

    def _list(self, things, rest):
        wanted = [a.removeprefix("label=") for a in rest if a.startswith("label=")]
        rows = []
        for name, thing in things.items():
            labels = thing["Labels"] if "Labels" in thing else thing
            if all(labels.get(w.partition("=")[0]) == w.partition("=")[2] for w in wanted):
                rows.append(f"{name}\t{thing['State']}\t{thing.get('Status', 'Up 3 hours')}" if "{{.State}}" in " ".join(rest) else name)
        return "".join(r + "\n" for r in rows), "", 0


def _no_setup(argv, **_):
    raise AssertionError(f"This test would run on the machine itself: {argv}")


def _bytes(text):
    return text if isinstance(text, bytes) else text.encode()


def _labels(args):
    return dict(b.partition("=")[::2] for a, b in zip(args, args[1:]) if a == "--label")


def _names(args):
    names, skip = [], False
    for a in args:
        if skip or a.startswith("-"):
            skip = not skip and a in ("-t", "--time", "--timeout", "-s", "--signal")
        else:
            names.append(a)
    return names


class HmTest(unittest.TestCase):
    """Every test gets an empty home folder in self.home, a FakeDocker in self.docker,
    and what hm prints in self.out and self.err (use .getvalue()). There is no terminal."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(os.path.realpath(temp.name)) / "home"
        self.home.mkdir()
        self.docker = FakeDocker()
        self.old_docker = self.docker.old = FakeDocker()
        self.out, self.err = io.StringIO(), io.StringIO()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "HM_", "DOCKER_"))}
        env.update(HOME=str(self.home), HM_REGROUPED="1")   # so that no test ever restarts itself with sg or sudo
        for patch in (mock.patch.dict(os.environ, env, clear=True),
                      mock.patch.object(sys, "stdin", io.StringIO()),
                      mock.patch.object(sys, "stdout", self.out),
                      mock.patch.object(sys, "stderr", self.err),
                      mock.patch.object(disk, "free", lambda *_: 100 << 30),
                      mock.patch.object(firewall, "FILE", str(self.home.parent / "hm-fw/firewall")),
                      mock.patch.object(docker, "runner", self.docker.runner),
                      mock.patch.object(docker, "execvp", self.docker.execvp),
                      mock.patch.object(setup, "runner", _no_setup)):   # sudo, systemctl and iptables
            patch.start()
            self.addCleanup(patch.stop)

    def stub(self, module):
        """Puts a Mock in place of hmlib.MODULE for this test, and returns it."""
        fake = mock.Mock(name=module)
        for patch in (mock.patch.dict(sys.modules, {f"hmlib.{module}": fake}),
                      mock.patch.object(hmlib, module, fake, create=True)):
            patch.start()
            self.addCleanup(patch.stop)
        return fake

    def terminal(self, typed=""):
        """Pretends to be on a terminal where the user types this."""
        for stream, new in (("stdin", io.StringIO(typed)), ("stdout", self.out)):
            new.isatty = lambda: True
            patch = mock.patch.object(sys, stream, new)
            patch.start()
            self.addCleanup(patch.stop)

    def folder(self, name="ws/app"):
        """Makes a project folder in the test's home folder and returns its path."""
        path = self.home / name
        path.mkdir(parents=True, exist_ok=True)
        return str(path)
