"""hm run, hm enter and hm acp: a tool, a command or a shell in a project, on this terminal or for an editor."""
import contextlib
import os
import sys

from . import config, docker, plan, project, ui
from .cli import version
from .errors import HmError

LAUNCH = "/opt/hm/launch"


@contextlib.contextmanager
def messages_on_stderr():
    """Until the command itself starts, nothing may reach stdout: an editor or a pipe reads it."""
    sys.stdout.flush()
    saved = os.dup(1)
    os.dup2(2, 1)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            yield
    finally:
        os.dup2(saved, 1)
        os.close(saved)


def execute(p, cmd, acp=False):
    """Becomes `docker exec`, so the exit code, keys and signals are those of the command."""
    with messages_on_stderr():
        project.ensure_running(p)
    tty = not acp and sys.stdin.isatty() and sys.stdout.isatty()
    env = plan.terminal_env(os.environ) if tty else {}
    docker.replace(plan.exec_args(p, cmd, tty=tty, cwd=project.workdir(p), env=env))


def project_and_tool(args, command="hm run"):
    """Reads [PROJECT] TOOL[@ACCOUNT] [ARGS]. PROJECT can be left out inside a project folder."""
    if not args:
        raise HmError(f"Say which tool to start, such as: {command} PROJECT claude")
    # Only a project from hm 0.2 can be called like a tool.
    if config.is_tool(args[0]) and not (len(args) > 1 and config.is_tool(args[1]) and config.is_project(args[0])):
        p, rest = project.find(), args
    else:
        p, rest = project.find(args[0]), args[1:]
    if not rest:
        raise HmError(f"Say which tool to start, such as: {command} {p.name} claude")
    if not config.is_tool(rest[0]) and command == "hm run":
        raise HmError(f"Unknown tool '{rest[0]}': use {', '.join(config.TOOLS)}, plus an optional account such as claude@work.\n"
                      f"To run a command, put -- in front of it: hm run {p.name} -- {rest[0]}")
    config.check_account(rest[0])
    return p, rest


def _helped(argv, make):
    """Only the first word can ask for help: what follows can belong to the tool."""
    if argv[:1] in (["-h"], ["--help"]):
        make().print_help()
        return True
    return False


def run_parser():
    p = ui.Parser(prog="hm run", description="Starts a tool, or any command, in the project and in this terminal. It starts the project if needed, keeps "
                  "your subfolder, works in scripts, and ends with the exit code of what ran.",
                  usage=("hm run [--new] [PROJECT] TOOL[@ACCOUNT] [ARGS...]", "hm run [PROJECT] -- COMMAND..."),
                  examples=(("hm run app claude", "Claude Code, with the account 'default'"), ("hm run --new app claude@work", "makes the account 'work' first"),
                            ("hm run app claude -p 'What is new?'", "the rest of the line is for the tool"), ("hm run app -- npm test", "any command")),
                  epilog="TOOL is claude, qwen or agy. Inside the project's folder, leave out PROJECT. Over SSH, use hm window instead: if the "
                  "connection breaks during hm run, the tool goes on in the project, but you cannot get back to it.")
    p.add_argument("--new", action="store_true", help="make the account if it does not exist yet")
    return p


def run(argv):
    if _helped(argv, run_parser):
        return
    new = argv[:1] == ["--new"]
    argv = argv[1:] if new else argv
    alone = argv[:1] == ["--"]
    if alone or (argv[1:2] == ["--"] and not config.is_tool(argv[0])):   # after a tool, -- is for the tool
        name, command = (None, argv[1:]) if alone else (argv[0], argv[2:])
        if new:
            raise HmError("--new makes an account, so it needs a tool, such as: hm run --new PROJECT claude@work")
        if not command:
            raise HmError(f"Say what to run, such as: hm run {name or 'PROJECT'} -- npm test")
        return execute(project.find(name), command)
    p, rest = project_and_tool(argv)
    execute(p, [LAUNCH, *(["--new"] if new else []), *rest])


def acp_parser():
    return ui.Parser(prog="hm acp", usage="hm acp [PROJECT] TOOL[@ACCOUNT]", description="For editors: connects one to a tool in the project, over ACP "
                     "(Agent Client Protocol) on stdin and stdout.", epilog=f"How to set up an editor: https://github.com/B00M3000/harness-manager/blob/v{version()}/docs/editors.md")


def acp(argv):
    if _helped(argv, acp_parser):
        return
    p, rest = project_and_tool(argv, "hm acp")
    execute(p, [LAUNCH, "--acp", *rest], acp=True)


def enter_parser():
    p = ui.Parser(prog="hm enter", usage="hm enter [PROJECT]", description="Opens a shell in the project, in the same folder as here. It starts the project if needed.",
                  epilog="To run one command: hm run PROJECT -- COMMAND")
    p.add_argument("project", nargs="?", metavar="PROJECT", help="default: the project of this folder")
    return p


def enter(argv):
    name = argv[0] if argv and argv[0] != "--" else None
    command = argv[1:] if name else argv
    command = command[1:] if command[:1] == ["--"] else command
    if command:   # as in hm 0.2
        ui.renamed("hm enter with a command", f"hm run {name or 'PROJECT'} -- COMMAND")
    else:
        name = enter_parser().parse_args(argv[:1] if name else []).project
    # Not a login shell: Debian's /etc/profile would drop the PATH of images such as golang.
    execute(project.find(name), command or ["bash"])
