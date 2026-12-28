"""The only module that runs the docker command. Tests replace `runner` and `execvp`."""
import grp
import json
import os
import pwd
import re
import shlex
import subprocess
import sys

from .errors import HmError

DEVNULL = subprocess.DEVNULL
runner = subprocess.run
execvp = os.execvp


def _call(args, **kw):
    try:
        return runner(["docker", *args], **kw)
    except FileNotFoundError:
        raise HmError("Docker is not installed. Run: hm setup") from None


def _text(data):
    return data if isinstance(data, str) else (data or b"").decode("utf-8", "replace")


def reason(text):
    """What Docker said, without its prefixes and its advice about the docker command."""
    text = re.sub(r"(?m)^\s*(Run|See) 'docker .*$", "", text)
    text = re.sub(r"(?m)^(docker: |Error response from daemon: |Error: )+", "", text)
    return "\n".join(line.rstrip() for line in text.replace("[]", "").splitlines() if line.strip())


def run(args, input=None, check=True, quiet=False):
    """Runs docker and returns what it printed. Its messages go to the terminal, or with
    quiet only into the error. Pass secrets as input: arguments are visible to everyone."""
    if isinstance(input, str):
        input = input.encode()
    kw = {"input": input} if input is not None else {"stdin": subprocess.DEVNULL}
    done = _call(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE if quiet else None, **kw)
    if check and done.returncode != 0:
        raise HmError(f"Something went wrong in Docker: {reason(_text(done.stderr)) or f'exit code {done.returncode}'}")
    return _text(done.stdout)


def try_run(args, timeout=None):
    """(exit code, output). The output includes docker's messages when it failed. After timeout seconds it is (124, "")."""
    try:
        done = _call(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, ""
    out = _text(done.stdout)
    return done.returncode, out if done.returncode == 0 else out + _text(done.stderr)


def call(args, stdin=None, stdout=None, stderr=None):
    """Runs docker on the terminal, or with open files in place of it. Returns the exit code."""
    return _call(args, stdin=stdin, stdout=stdout, stderr=stderr).returncode


def replace(args):
    """Becomes the docker command, so keys, signals and the exit code go straight through."""
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        execvp("docker", ["docker", *args])
    except FileNotFoundError:
        raise HmError("Docker is not installed. Run: hm setup") from None


def inspect(name, kind="container"):
    """What Docker knows about a container, volume or network; None if it does not exist."""
    code, out = try_run([kind, "inspect", name])
    if code == 0:
        return json.loads(out)[0]
    if "no such" in out.lower() or "not found" in out.lower():
        return None
    info()   # says what to do when Docker cannot be reached at all
    raise HmError(f"Docker does not answer a question about {name}: {reason(out)}")


def info():
    """docker info as a dict. Fails with advice when Docker cannot be reached."""
    code, out = try_run(["info", "--format", "{{json .}}"])
    data = json.loads(out) if code == 0 and out.strip() else {}
    if not data or data.get("ServerErrors"):
        raise HmError("Cannot reach Docker. Run: hm setup\nIf that does not help, check that the Docker "
                      "service is running, or log out and back in.")
    return data


def remapped(info):
    """True when root in a container is not root on this machine."""
    return any(o == "name=userns" or o.startswith("name=userns,") for o in info.get("SecurityOptions") or [])


def join_group(command):
    """Restarts hm with the docker group when this terminal is older than hm setup: a program
    cannot give a new group to the shell that started it. Does nothing when that is not the problem."""
    if os.environ.get("HM_REGROUPED") or os.getuid() == 0:
        return
    try:
        user, own, group = pwd.getpwuid(os.getuid()).pw_name, grp.getgrgid(os.getgid()).gr_name, grp.getgrnam("docker")
    except KeyError:
        return
    if group.gr_gid in (os.getegid(), *os.getgroups()) or user not in group.gr_mem:
        return
    os.environ["HM_REGROUPED"] = "1"
    # The second sg puts your own group back first, so new files do not belong to docker.
    # Some versions of sg (Debian 13) lose the docker group there, so try it first.
    def regroup(text):
        return ["sg", "docker", "-c", "exec sg " + shlex.join([own, "-c", text])]
    try:
        groups = subprocess.run(regroup("id -nG"), stdin=DEVNULL, stdout=subprocess.PIPE, stderr=DEVNULL).stdout
        if b"docker" in groups.split():
            os.execvp("sg", regroup("exec " + shlex.join(command)))
    except FileNotFoundError:
        pass
    # Ubuntu 26.04 may have no sg. sudo to yourself also starts with your current groups,
    # but may ask for your password. Only names here: values would be visible to everyone.
    keep = "HM_REGROUPED,HM_GIT_TOKEN,DOCKER_HOST,DOCKER_CONTEXT,DOCKER_CONFIG,HOME,PATH,TERM,COLORTERM,XDG_CONFIG_HOME,XDG_DATA_HOME"
    try:
        os.execvp("sudo", ["sudo", f"--preserve-env={keep}", "-u", user, "--", *command])
    except FileNotFoundError:
        pass
