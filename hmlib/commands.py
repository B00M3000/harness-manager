"""The commands of hm, for the help and for the Tab key. No other module is needed to read this, so it is quick."""

GROUPS = (
    ("Work", (
        ("init", "make a project, step by step"),
        ("window", "open the project's windows, which keep running when you leave"),
        ("run", "start a tool or a command in this terminal"),
        ("enter", "open a shell in the project"))),
    ("Projects", (
        ("ls", "list your projects, or show one in full"),
        ("set", "change memory and ports, without a restart"),
        ("stop", "stop a project"),
        ("rm", "remove a project; your own folder with the code stays"))),
    ("Logins", (
        ("git", "set up Git in a project: login, commit name, repository"),
        ("account", "list, change, export and import the accounts of the tools"))),
    ("hm itself", (
        ("setup", "prepare this machine, or check it"),
        ("update", "get the newest hm, or the newest tools"))),
)
HELP = {name: text for _, group in GROUPS for name, text in group}
# Commands of hm 0.2 that still work, and what replaces them. The help does not show them.
OLD = {"up": "enter", "down": "stop", "build": "update", "auth": "git", "accounts": "account", "config": "ls", "shell": "enter", "version": "--version"}
