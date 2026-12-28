"""What the Tab key suggests: "hm __complete LINE" prints one word per line for the line up to the cursor.
":dirs" and ":files" ask the shell for its own list. The shell files are in completion/.

It answers from files on this machine, so it never waits for Docker, asks, or starts anything, and it says
nothing when something is wrong."""
import contextlib
import os
import re
import sys

from . import config
from .commands import HELP, OLD

PLAIN = re.compile(r":dirs|:files|[A-Za-z0-9_@.=+:-]+")
ACCOUNT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
GIT = ("github", "gitea", "forgejo")
KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL", "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL", "GEMINI_API_KEY")
_GIT_OPTIONS = ("--git-host", "--git-url", "--use", "--save", "--git-name", "--git-email", "--repo", "--yes")
# A test compares these with the help of each command.
OPTIONS = {
    "init": ("--isolated", "--name", "--image", "--packages", *_GIT_OPTIONS, "--memory", "--ports", "--docker", "--no-docker"),
    "window": ("--name",), "run": ("--new",), "enter": (), "acp": (),
    "ls": ("--isolated", "--json", "--quiet"), "set": ("--yes",), "stop": ("--yes",), "rm": ("--yes",),
    "git": _GIT_OPTIONS, "account": ("--project", "--yes"),
    "setup": ("--check", "--undo", "--yes"), "update": ("--check", "--undo", "--stop-running", "--yes"),
}
ACCOUNT_COMMANDS = {"ls": (), "set": (), "unset": (), "rm": ("--yes",), "export": ("--yes",), "import": ("--yes",)}


# --- what there is

def projects(isolated=False):
    names = sorted(f.stem for f in (config.paths().config_dir / "projects").glob("[!.]*.json"))
    return [n for n in names if load(n).isolated] if isolated else names


def old_projects():
    """The projects of hm 0.2 that have settings. Those without need Docker to find, which takes too long here."""
    files = config.old_settings()
    if not files:
        return []
    from . import old   # only for those who need it: this answers at every press of Tab
    return [f.stem for f in files if old.is_name(f.stem) and not old.is_new(f.stem)]


def moved():
    return [n for n in projects() if load(n).extra.get("from")]


def load(name):
    """The project; an empty one if there is none."""
    try:
        return config.load(name)
    except Exception:
        return config.Project(name, "", "")


def old_here():
    """The project of hm 0.2 whose folder this is, or None."""
    from . import old
    with contextlib.suppress(OSError):
        cwd = os.path.realpath(os.getcwd())
        found = {name: values.get("PROJECT_DIR", "") for name, values in old.saved().items()}
        inner = [name for name, folder in found.items() if folder and config.inside(cwd, os.path.realpath(folder))]
        return max(inner, key=lambda name: len(found[name]), default=None)


def here():
    """The project of this folder, or None."""
    with contextlib.suppress(OSError):
        return config.find_here(os.getcwd())


def tools(p):
    """The tools and their accounts. Those of an isolated project are inside it, so they are not known here."""
    found = list(config.TOOLS)
    for tool in config.TOOLS if p is None or not p.isolated else ():
        with contextlib.suppress(OSError):
            found += [f"{tool}@{a.name}" for a in os.scandir(config.paths().data_dir / "accounts" / tool)
                      if ACCOUNT.fullmatch(a.name) and a.name != "default" and a.is_dir(follow_symlinks=False)]
    return found


def labels():
    return [f.stem for f in (config.paths().data_dir / "git").glob("[!.]*.json")]


# --- what fits

def value(option):
    """What can follow an option; None when it takes nothing."""
    return {"--image": list(config.PRESETS), "--git-host": [*GIT, "none"], "--memory": ["none", "4g", "8g", "16g"], "--use": labels(),
            **dict.fromkeys(("--repo", "--name", "-n", "--packages", "--git-url", "--save", "--git-name", "--git-email", "--ports"), [])}.get(option)


def settings(p, word):
    key = re.match(r"(memory=|port-=)?", word)[0]
    return {"memory=": [f"memory={v}" for v in ("4g", "8g", "16g", "none")],
            "port-=": [f"port-={config.port_parts(port)[2]}" for port in p.ports]}.get(key, ["memory=", "port+=", *(["port-="] if p.ports else [])])


def account(args, word):
    words = [a for n, a in enumerate(args) if not a.startswith("-") and (n == 0 or args[n - 1] not in ("-p", "--project"))]
    if args and args[-1] in ("-p", "--project"):
        return projects(isolated=True)
    if not words:
        return list(ACCOUNT_COMMANDS)
    if words[0] not in ACCOUNT_COMMANDS:
        return []
    if word.startswith("-"):
        return ["--project", *ACCOUNT_COMMANDS[words[0]], "--help"]
    if words[0] in ("export", "import"):
        return [":files"] if len(words) == 1 else []
    if words[0] in ("set", "unset", "rm") and len(words) == 1:
        return tools(None)
    return KEYS if words[0] in ("set", "unset") and len(words) == 2 else []


def suggest(words):
    """words come after hm. The last one is being typed, and may be empty."""
    *before, word = words
    if not before:
        return [*HELP, "help", *(["--help", "--version"] if word.startswith("-") else [])]
    command, args = "ls" if before[0] in ("accounts", "build") else OLD.get(before[0], before[0]), before[1:]
    if command == "help":
        return [*HELP, "migrate"] if not args else []
    if command == "--version":
        return ["--verbose"] if not args else []
    if command == "account":
        return account(args, word)
    if command == "update" and args[:1] == ["tools"]:
        return config.ALL_TOOLS
    if command not in OPTIONS:
        return []
    if before[0] == "up":   # from hm 0.2: a project or a folder
        return ["--no-docker", *(["--help"] if word.startswith("-") else [])] if word.startswith("-") or [a for a in args if a != "--no-docker"] else [*projects(), *old_projects(), ":dirs"]
    if args and command in ("init", "git", "window") and value(args[-1]) is not None:
        return value(args[-1])
    given = [a for n, a in enumerate(args) if not a.startswith("-") and not (n and command in ("init", "git", "window") and value(args[n - 1]) is not None)]
    p = load(given[0]) if given and config.is_project(given[0]) else None
    before_0_3 = bool(given) and given[0] in old_projects()
    if command in ("run", "acp", "window", "enter") and ("--" in args or any(config.is_tool(a) for a in given[1 if p or before_0_3 else 0:])):
        return []   # the rest belongs to the tool
    if word.startswith("-"):
        return [*OPTIONS[command], "--help"]
    if command == "init":
        return [":dirs"] if not given and "--isolated" not in args else []
    if command == "setup":
        return OPTIONS["setup"]
    if command == "update":
        if args[-1:] == ["--undo"]:
            return moved()
        return ["tools", *old_projects(), *OPTIONS["update"]] if not args else []
    own = None if before_0_3 else p or here()
    # hm set, stop and rm are only for new projects: hm 0.2 has nothing like them.
    names = [] if given else projects() + ([] if command in ("set", "stop", "rm") and before[0] != "down" else old_projects())
    if command in ("run", "acp", "window"):   # an old project keeps its accounts in Docker, so only the tools are known
        return names + (tools(own) if own else list(config.TOOLS) if before_0_3 or old_here() else [])
    if command == "set":
        return names + (settings(own, word) if own else [])
    if command == "git":
        return names + (list(GIT) if (own or before_0_3 or old_here()) and not set(given) & set(GIT) else [])
    return names


def main(argv):
    line = argv[0] if argv else ""
    words = line.split() + ([""] if line[-1:].isspace() else [])
    if len(words) < 2:
        return 0
    with contextlib.suppress(Exception), open(os.devnull, "w") as nothing, contextlib.redirect_stderr(nothing):
        found = [w for w in dict.fromkeys(suggest(words[1:])) if PLAIN.fullmatch(w) and (w[0] == ":" or w.startswith(words[-1]))]
        sys.stdout.write("".join(w + "\n" for w in found))
    return 0
