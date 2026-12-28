"""The tools that all projects share, in the Docker volume hm-tools: hm tools, hm tools update.

Whoever can write to the volume decides what every project runs. Projects get it read-only, but
root in a project can undo that. So everything in it belongs to a user that no project has: the
VM's own "nobody". That takes --userns=host, which a project never gets; the short-lived containers
here run as nobody, without any capability, and see nothing of yours."""
import re
import sys

from . import config, disk, docker
from .errors import HmError

NAMES = ("docker", "node", "claude", "qwen", "agy", "gh", "gt", "fj")
VOLUME = "hm-tools"
IMAGE = "node:24-bookworm"        # an older system on purpose: what is made here also runs on newer ones
DOCKER_IMAGE = "docker:29-dind"
UPDATER = "hm-update"             # Docker allows a name once, so this is also the lock
NOBODY = "65534"

# That image has only a small sh, so this is not in guest/update-tools.sh. Newer ones have no containerd.
COPY_DOCKER = """
set -e
to=/opt/hm-tools/docker/.image
rm -rf "$to"; mkdir -p "$to/bin"
cd /usr/local/bin
for f in docker dockerd containerd containerd-shim-runc-v2 runc ctr docker-init docker-proxy; do
  [ ! -e "$f" ] || cp "$f" "$to/bin/"
done
cp -r /usr/local/libexec/docker/cli-plugins "$to/"
"""
# A new volume belongs to the projects' root.
TAKE = f'[ "$(stat -c %u /opt/hm-tools)" = {NOBODY} ] || chown -R {NOBODY}:{NOBODY} /opt/hm-tools'
INSTALLED = 'cd /opt/hm-tools; for t in "$@"; do echo "$t $(readlink "$t/current") $(readlink "$t/previous")"; done'


def say(text):
    print(text, file=sys.stderr, flush=True)


def check_tool(name):
    """claude, or claude@2.1.350 for one version"""
    if not re.fullmatch(rf"({'|'.join(NAMES)})(@[A-Za-z0-9][A-Za-z0-9._+-]*)?", name):
        raise HmError(f"Unknown tool '{name}'. hm updates: {', '.join(NAMES)}. For one version: hm tools update claude@2.1.350")
    return name


def update(names=()):
    """Installs the newest version, or the one asked for, of these tools or of all."""
    wanted = list(dict.fromkeys(check_tool(n) for n in names)) or list(NAMES)
    disk.check()
    _claim()
    docker.run(["volume", "create", VOLUME], quiet=True)
    _pull(IMAGE)
    if _container(IMAGE, "sh", "-c", TAKE, options=["--network", "none", "--cap-add", "CHOWN"], user="0") != 0:
        raise HmError("The update could not start, see above. If another one is running, wait for it.")
    for name in wanted:
        if name.partition("@")[0] == "docker":
            version = name.partition("@")[2]
            image = f"docker:{version}-dind" if version else DOCKER_IMAGE
            _pull(image)
            _container(image, "sh", "-c", COPY_DOCKER, options=["--network", "none"])
            # If that failed, the next step says so and still does the other tools.
    guest = config.paths().guest_dir
    code = _container(IMAGE, "bash", "/opt/hm/update-tools.sh", *wanted, options=["-v", f"{guest}:/opt/hm:ro"])
    if code != 0:
        raise HmError("Not every tool was updated, see above. Those that were not still have the version they had.")
    say("New sessions use these versions, in every project. Open sessions keep theirs until you close them.")
    if any(n.partition("@")[0] == "docker" for n in wanted):
        say("The Docker inside a project changes when that project restarts.")


def _claim():
    found = docker.inspect(UPDATER)
    if found and found["State"]["Running"]:
        raise HmError("Another update of the tools is running. Nothing was changed.")
    if found:   # left behind by a crash
        docker.run(["rm", UPDATER], quiet=True)


def _pull(image):
    say(f"Getting the image {image}")
    if docker.try_run(["pull", "-q", image])[0] != 0:
        say(f"Could not check for a newer {image}. Going on with the one that is here, if there is one.")


def _container(image, program, *args, options=(), user=NOBODY):
    return docker.call(["run", "--rm", "--init", "--name", UPDATER, "--userns", "host", "--user", f"{user}:{user}",
                        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "-e", "HOME=/tmp",
                        "-v", f"{VOLUME}:/opt/hm-tools", *options, "--entrypoint", program, image, *args],
                       stdin=docker.DEVNULL, stdout=sys.stderr)


def installed():
    """{tool: (version, previous version or "")} for the tools that are there"""
    if docker.inspect(VOLUME, "volume") is None:
        return {}
    out = docker.run(["run", "--rm", "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                      "-v", f"{VOLUME}:/opt/hm-tools:ro", "--entrypoint", "bash", IMAGE, "-c", INSTALLED, "bash", *NAMES], quiet=True)
    found = {}
    for line in out.splitlines():
        name, now, before = (line.split(" ") + ["", ""])[:3]
        if name in NAMES and now:
            found[name] = (now, before)
    return found


def versions():
    """hm tools"""
    found = installed()
    print(f"{'TOOL':<8} {'VERSION':<34} PREVIOUS")
    for name in NAMES:
        now, before = (_nice(v) for v in found.get(name, ("not installed", "")))
        print(f"{name:<8} {now:<34} {before}".rstrip())
    say("Get the newest: hm tools update. Go back to an older one: hm tools update TOOL@VERSION")


def _nice(version):
    return version.replace("_", ", ACP adapter ")   # Claude's comes with the adapter for editors


def ensure_tools():
    """Before a project is made: adds the tools that are not there yet."""
    found = installed()
    missing = [n for n in NAMES if n not in found]
    if not missing:
        return
    say(f"Installing the shared tools: {', '.join(missing)}. This takes a few minutes the first time.")
    try:
        update(missing)
    except HmError as e:
        found = installed()
        missing = [n for n in NAMES if n not in found]
        if not found:
            raise
        # One server that is down should not stop a project. The rest works without it.
        say(f"Note: {e}")
        if missing:
            say(f"Still missing: {', '.join(missing)}. To add them later: hm tools update {' '.join(missing)}")
