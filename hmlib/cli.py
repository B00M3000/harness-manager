"""Finds the command and starts it. The work is in the other modules, which are imported only when they are
needed, so a problem in one of them does not break the others."""
import contextlib
import errno
import importlib
import os
import sys
from pathlib import Path

from . import docker, ui
from .commands import GROUPS, HELP, OLD
from .errors import HmError

ROOT = Path(__file__).resolve().parent.parent
FUNCTIONS = {
    "init": "initcmd.init", "window": "window.window", "run": "run.run", "enter": "run.enter", "acp": "run.acp",
    "ls": "projects.ls", "set": "projects.set_", "stop": "projects.stop", "rm": "projects.rm",
    "git": "gitcmd.git", "account": "accounts.account", "setup": "setup.setup", "update": "update.update",
    "up": "oldcommands.up", "down": "oldcommands.down", "build": "oldcommands.build", "auth": "oldcommands.auth", "accounts": "oldcommands.accounts", "config": "oldcommands.config_", "shell": "oldcommands.shell",
}
PASS_ON = ("run", "acp", "enter", "shell")   # after the first word, --help can belong to the tool


def version():
    return (ROOT / "VERSION").read_text().strip()


def call(name, argv):
    module, _, function = FUNCTIONS[name].partition(".")
    return getattr(importlib.import_module(f"hmlib.{module}"), function)(argv)


def show_help(stream=None):
    stream = stream or sys.stdout
    parts = [ui.folded("hm runs Claude Code, Qwen Code and Antigravity in projects that are kept apart from the rest of this machine.", stream),
             ui.block("Usage", [("hm COMMAND [PROJECT] ...", "")], stream),
             *(ui.block(group, commands, stream, 17) for group, commands in GROUPS),
             ui.block("Help", [("hm COMMAND --help", "more about one command"), ("hm help migrate", "moving to a newer hm, step by step"),
                               ("hm --version", "add --verbose for the tools too")], stream, 17),
             ui.folded("Inside a project's folder, leave out PROJECT. Tools have accounts: claude@work.", stream)]
    ui._write("\n\n".join(parts), stream)


def show_version(argv):
    if argv[0] == "version":   # as in hm 0.2
        ui.renamed("hm version", "hm --version")
        ui.out(version())
        return 0
    if set(argv[1:]) - {"--verbose", "-v"}:
        raise HmError("Use: hm --version, or for the tools too: hm --version --verbose")
    ui.out(f"hm {version()}")
    if argv[1:]:
        not_root()
        docker.not_as_old()
        again(argv)
        from . import tools
        ui.out(f"Docker {docker.info().get('ServerVersion', 'unknown')}\n")
        tools.versions()
    return 0


def not_root():
    if os.getuid() == 0:
        raise HmError("Run hm as your normal user, not with sudo.")


def again(argv):
    """With the docker group, when this terminal does not have it yet."""
    docker.join_group([sys.executable, "-I", str(ROOT / "hm"), *argv])


def main(argv):
    for stream in (sys.stdout, sys.stderr):   # a file name with odd bytes must not end hm
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(errors="backslashreplace")
    try:
        return run(argv) or 0
    except HmError as e:
        ui.fail(str(e))
        return 1
    except KeyboardInterrupt as e:
        ui.fail(str(e) or "\nInterrupted.")
        return 130
    except BrokenPipeError:   # hm ls | head
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
        return 1
    except OSError as e:   # a full disk, or a file that belongs to root
        from .config import trouble
        if not (e.filename or e.errno in (errno.ENOSPC, errno.EDQUOT)):
            raise
        ui.fail(f"hm cannot go on. {trouble(e)}")
        return 1


def run(argv):
    if not argv:
        show_help(sys.stderr)
        return 1
    name, rest = argv[0], argv[1:]
    if name == "help" and rest == ["migrate"]:
        ui.guide((ROOT / "docs/migrating.md").read_text(encoding="utf-8").rstrip())
        return 0
    if name == "help" and rest:
        name, rest = rest[0], ["--help"]
    if name in ("help", "-h", "--help"):
        show_help()
        return 0
    if name in ("--version", "version"):
        return show_version([name, *rest])
    if name not in FUNCTIONS:
        import difflib
        near = difflib.get_close_matches(name, HELP, 1)
        ui.fail(f"hm has no command '{name}'." + (f" Did you mean: hm {near[0]}" if near else " See: hm --help"))
        return 2
    docker.not_as_old()
    asks = {"-h", "--help"} & set(rest[:1] if name in PASS_ON else rest)
    if not asks:
        if name != "setup":
            again(argv)
            from . import old
            old.route(argv)   # first: projects of hm 0.2 work also when the rest of this hm does not
        not_root()
        if name != "setup":   # that one looks itself
            from . import firewall
            firewall.tell(argv)
    return call(name, rest)


assert set(FUNCTIONS) == {*HELP, *OLD, "acp"} - {"version"}
