"""hm account: the logins of the tools. Shows which there are, never what is in them.

Normal projects share the folder DATA/accounts on this machine. An isolated project has a volume of its
own, so for that one the same functions run inside its container."""
import contextlib
import fcntl
import glob
import inspect
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from contextlib import suppress

from . import config, docker, plan, project, ui
from .errors import HmError

INSIDE = "/home/dev/.accounts"
OWN = ("HOME", "PATH", "CLAUDE_CONFIG_DIR", "QWEN_HOME")   # hm sets these itself, for every account
# These make a program run other code. The same list is in guest/launch, which ignores them.
CODE = r"LD_.*|NODE_OPTIONS|NODE_PATH|BASH_ENV|ENV|PYTHON.*|GIT_.*"
ACCOUNT = r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"
DAMAGED = "damaged .hm-env.json"


# --- These run here, or inside an isolated project: see _on(). They raise ValueError with a message.
# Agents can write to the account folders, so a link in there is never followed to change something.

def open_account(root, tool, account, make=False):
    """The account's folder, opened. Without following links: one could lead to any folder of yours."""
    at = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    for name in (tool, account):
        try:
            if make and name not in os.listdir(at):
                os.mkdir(name, 0o700, dir_fd=at)
            inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=at)
        except FileNotFoundError:
            raise ValueError(f"There is no account {tool}@{account}.") from None
        except OSError as e:
            raise ValueError(f"Cannot use {root}/{tool}/{account}: {e.strerror}.") from None
        finally:
            os.close(at)
        at = inner
    return at


def read_some(name, at=None):
    """The start of a file, or None if it is not a plain file. An agent can put anything there: a link, a
    pipe that never answers, or a file larger than the memory."""
    try:
        file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=at)
    except FileNotFoundError:
        raise
    except OSError:
        return None
    with open(file, "rb") as f:
        return f.read((1 << 20) + 1) if stat.S_ISREG(os.fstat(file).st_mode) else None


def read_keys(at):
    try:
        text = read_some(".hm-env.json", at)
        keys = json.loads(text) if text is not None and len(text) <= 1 << 20 else None
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        keys = None
    if not isinstance(keys, dict) or not all(isinstance(v, str) for v in keys.values()):
        raise ValueError("The keys of this account cannot be read: its file .hm-env.json is damaged. Remove that file, then set them again.")
    return keys


def has_server_key(text):
    """Is this a settings.json of Qwen with the key of an own server? /auth puts it into "env", under a name that
    the server's models have as their envKey."""
    try:
        settings = json.loads(text)
        keys = {m.get("envKey") for models in settings["modelProviders"].values() for m in models}
        return any(isinstance(v, str) and v and k in keys for k, v in settings["env"].items())
    except (ValueError, RecursionError, KeyError, TypeError, AttributeError):
        return False


def has_login(folder, patterns):
    for file in (f for pattern in patterns for f in glob.glob(f"{glob.escape(folder)}/{pattern}")):
        with suppress(OSError):
            text = read_some(file)
            if file.endswith("/settings.json"):
                if text and has_server_key(text):
                    return True
                continue
            # Claude keeps this file when a login has ended, with empty tokens in it.
            if text and (not file.endswith(".json") or re.search(rb'"\w*[tT]oken"\s*:\s*"[^"]', text)):
                return True
    return False


def list_accounts(root, tools):
    """[[tool, account, logged in, names of its keys]]. tools is {tool: [files that hold a login]}."""
    found = []
    for tool in sorted(tools):
        folder = f"{root}/{tool}"
        if os.path.islink(folder) or not os.path.isdir(folder):
            continue
        for account in sorted(os.listdir(folder)):
            path = f"{folder}/{account}"
            if re.fullmatch(ACCOUNT, account) and os.path.isdir(path) and not os.path.islink(path):
                at = open_account(root, tool, account)
                try:
                    keys = [k for k in sorted(read_keys(at)) if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k)]
                except ValueError:
                    keys = [DAMAGED]
                os.close(at)
                found.append([tool, account, has_login(path, tools[tool]), keys])
    return found


def change_key(root, tool, account, key, value):
    """value None removes the key."""
    at = open_account(root, tool, account, make=value is not None)
    try:
        keys = read_keys(at)
        if value is None and key not in keys:
            raise ValueError(f"{tool}@{account} has no {key}.")
        keys[key] = value
        temp = f".hm-env.json.{os.getpid()}"
        try:
            with open(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=at), "w", encoding="utf-8") as f:
                json.dump({k: v for k, v in keys.items() if v is not None}, f, indent=2)
            os.replace(temp, ".hm-env.json", src_dir_fd=at, dst_dir_fd=at)
        except OSError:   # a full disk. The key must not stay there in a file that nobody knows
            with suppress(OSError):
                os.unlink(temp, dir_fd=at)
            raise
    finally:
        os.close(at)


def remove_tree(path):
    """Tools keep some folders read-only, and those cannot be emptied. An agent may still have this folder
    open, so the modes are changed without following a link."""
    os.chmod(path, 0o700)
    for _, inner, _, at in os.fwalk(path):
        for name in inner:
            with suppress(OSError):   # a link
                folder = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=at)
                try:
                    os.chmod(f"/proc/self/fd/{folder}", 0o700)
                finally:
                    os.close(folder)
    shutil.rmtree(path)


# What is unpacked or removed is in a "stage" meanwhile. For the shared accounts that is outside of the folder
# that projects see: an agent could swap a folder for a link while tar writes there. place is that folder;
# None is the accounts folder itself, for an isolated project.

def make_stage(root, place=None):
    return tempfile.mkdtemp(prefix=".import-", dir=place or root)   # its name cannot be a tool


def open_tool(root, tool):
    at = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with suppress(FileExistsError):
            os.mkdir(tool, 0o700, dir_fd=at)
        return os.open(tool, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=at)
    finally:
        os.close(at)


def finish_import(root, stage, names):
    """Puts unpacked accounts in their place, one rename each."""
    for tool, account in names:
        at, new, old = open_tool(root, tool), f"{stage}/{tool}/{account}", f"{stage}/old-{tool}-{account}"
        try:
            os.chmod(new, 0o700)
            with suppress(FileNotFoundError):
                os.rename(account, old, src_dir_fd=at)
            try:
                os.rename(new, account, dst_dir_fd=at)
            except OSError:
                if os.path.lexists(old):
                    os.rename(old, account, dst_dir_fd=at)
                raise
        finally:
            os.close(at)


def clean_stages(root, place=None):
    """Removes stages, also those of an hm that was cut off. An account whose new one did not arrive comes back."""
    for stage in glob.glob(f"{glob.escape(place or root)}/.import-*"):
        if os.path.islink(stage) or not os.path.isdir(stage):   # in an isolated project agents can make these too
            continue
        for name in os.listdir(stage):
            old = re.fullmatch(f"old-([a-z]+)-({ACCOUNT})", name)
            if old:
                tool, account = old.groups()
                at = open_tool(root, tool)
                try:
                    os.stat(account, dir_fd=at, follow_symlinks=False)
                except FileNotFoundError:
                    os.rename(f"{stage}/{name}", account, dst_dir_fd=at)
                finally:
                    os.close(at)
        remove_tree(stage)


def remove_account(root, tool, account, place=None):
    at = open_account(root, tool, account)   # refuses links
    os.fchmod(at, 0o700)   # or it could not be moved
    os.close(at)
    stage, at = make_stage(root, place), open_tool(root, tool)
    try:
        os.rename(account, f"{stage}/removed", src_dir_fd=at)
    finally:
        os.close(at)
        remove_tree(stage)


SENT = (open_account, read_some, read_keys, has_server_key, has_login, list_accounts, change_key, remove_tree, make_stage, open_tool,
        finish_import, clean_stages, remove_account)
MAIN = """
try:
    call = json.loads(sys.stdin.read())
    print(json.dumps(globals()[call[0]](*call[1:])))
except (OSError, ValueError) as e:
    sys.exit(str(e))
"""


def _root():
    return str(config.private_dir(config.paths().data_dir / "accounts"))


def _on(p, func, *args):
    """Runs one of the functions above on the shared accounts, or on those of an isolated project.
    There the arguments go through stdin, because one of them can be a key."""
    try:
        if p is None:
            return func(_root(), *args)
    except OSError as e:   # it names no file, or only the last part of it
        raise HmError(config.trouble(OSError(e.errno, e.strerror, str(config.paths().data_dir / "accounts")))) from None
    except ValueError as e:
        raise HmError(str(e)) from None
    source = "\n".join(["import glob, json, os, re, shutil, stat, sys, tempfile", "from contextlib import suppress", f"DAMAGED, ACCOUNT = {DAMAGED!r}, {ACCOUNT!r}",
                        *map(inspect.getsource, SENT), MAIN])
    out = docker.run(plan.exec_args(p, ["python3", "-I", "-c", source], tty=False, cwd="/"),
                     input=json.dumps([func.__name__, INSIDE, *args]), quiet=True)
    try:
        return json.loads(out)
    except (ValueError, RecursionError):
        raise HmError(f"{p.name} gave an answer that hm does not understand.") from None


def _accounts(p):
    """list_accounts(). Root in an isolated project decides what it answers, so all of it is checked."""
    found = _on(p, list_accounts, _tools())
    with suppress(TypeError, ValueError):
        if all(tool in config.TOOLS and re.fullmatch(ACCOUNT, name) and isinstance(login, bool)
               and all(k == DAMAGED or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k) for k in keys) for tool, name, login, keys in found):
            return found
    raise HmError(f"{p.name} gave a list of accounts that hm does not understand.")


def _place(p):
    return None if p else str(config.private_dir(config.paths().data_dir))


@contextlib.contextmanager
def _staging(p, wait=True):
    """One hm at a time imports or removes accounts. Before and after, nothing is left of an earlier one."""
    # A dot, as no project's own lock can be called that.
    with open(config.private_dir(config.paths().data_dir / "locks") / f".accounts-{p.name if p else 'shared'}.lock", "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            yield
            return
        _on(p, clean_stages, _place(p))
        try:
            yield
        finally:
            _on(p, clean_stages, _place(p))


# --- hm account

def _tools():
    """{tool: files that hold its login}"""
    folder = config.paths().guest_dir / "tools"
    return {tool: json.loads((folder / f"{tool}.json").read_text(encoding="utf-8"))["login_files"] for tool in config.TOOLS}


def _key(text, new=True):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", text):
        raise HmError("Bad key name: use letters, digits and _, such as ANTHROPIC_API_KEY. The value is asked for, never part of the command.")
    if not new:   # an agent can have added any name
        return text
    if text in OWN:
        raise HmError(f"hm sets {text} itself, so it cannot belong to an account.")
    if re.fullmatch(CODE, text):
        raise HmError(f"{text} can make a tool run other code, so hm does not keep it for an account.")
    return text


def _secret(question, twice=False):
    """Typed without showing it, or the first line of stdin."""
    if not sys.stdin.isatty():
        value = sys.stdin.readline().rstrip("\r\n")
    else:
        value = ui.hidden(question)
        if twice and ui.hidden("The same again") != value:
            raise HmError("Those two were not the same. Nothing was changed.")
    if not value or not value.isprintable():
        raise HmError("Nothing usable was given, so nothing was changed. Type it, or pass it on stdin.")
    return value


def parser():
    ap = ui.Parser(prog="hm account", usage="hm account COMMAND [-p PROJECT] ...", description="The accounts of the tools. Normal projects share them; an isolated project has its own.",
                   examples=(("hm account ls", "all accounts, and which are logged in"), ("hm account set claude@router ANTHROPIC_API_KEY", "asks for the value"),
                             ("hm account export accounts.gpg", "all of them in one encrypted file")),
                   epilog="A new account is made with: hm run --new PROJECT TOOL@ACCOUNT")
    sub = ap.add_subparsers(dest="do", metavar="COMMAND", required=True)
    common = ui.Parser(add_help=False)
    common.add_argument("-p", "--project", metavar="PROJECT", help="the accounts of this isolated project")
    ask = ui.Parser(add_help=False)
    ask.add_argument("-y", "--yes", action="store_true", help="do not ask")
    sub.add_parser("ls", parents=[common], usage="hm account ls [-p PROJECT]", help="list accounts, and which are logged in")
    for name, text in (("set", "keep an API key or endpoint for one account; the value is asked for, or read from stdin"),
                       ("unset", "remove such a key")):
        c = sub.add_parser(name, parents=[common], usage=f"hm account {name} TOOL@ACCOUNT KEY [-p PROJECT]", help=text, description=f"{text[:1].upper()}{text[1:]}.")
        c.add_argument("account", metavar="TOOL@ACCOUNT")
        c.add_argument("key", metavar="KEY")
    sub.add_parser("rm", parents=[common, ask], usage="hm account rm TOOL@ACCOUNT [-p PROJECT] [--yes]", help="remove an account").add_argument("account", metavar="TOOL@ACCOUNT")
    for name, text in (("export", "save all accounts in one encrypted file"), ("import", "add the accounts from such a file")):
        c = sub.add_parser(name, parents=[common, ask], usage=f"hm account {name} FILE [-p PROJECT] [--yes]", help=text, description=f"{text[:1].upper()}{text[1:]}. The passphrase is asked for, or is the first line of stdin.")
        c.add_argument("file", metavar="FILE")
    return ap


def account(argv):
    args = parser().parse_args(argv)

    p = None
    if args.project:
        p = config.load(args.project)
        if not p.isolated:
            raise HmError(f"{p.name} uses the shared accounts. Leave out -p {p.name}.")
        project.ensure_running(p)
    with _staging(p, wait=False):   # puts back what an import that was cut off has moved
        pass
    if args.do == "ls":
        ls(p)
    elif args.do == "set":
        tool, name, key = *config.check_account(args.account), _key(args.key)
        new = not any((tool, name) == (t, a) for t, a, *_ in _accounts(p))
        _on(p, change_key, tool, name, key, _secret(f"Value of {key}"))
        ui.done(f"{tool}@{name} has {key} now. A tool that is running gets it at its next start. A worker keeps the old one until 5 minutes after its last job.")
        if new:
            ui.warn(f"Made the new account {tool}@{name}. If that is a typing mistake, remove it: hm account rm {tool}@{name}{f' -p {p.name}' if p else ''}")
    elif args.do == "unset":
        tool, name = config.check_account(args.account)
        _on(p, change_key, tool, name, _key(args.key, new=False), None)
        ui.done(f"{tool}@{name} no longer has {args.key}.")
    elif args.do == "rm":
        remove(p, *config.check_account(args.account), args.yes)
    elif args.do == "export":
        export(p, args.file, args.yes)
    else:
        import_(p, args.file, args.yes)


def ls(p=None):
    found = _accounts(p)
    if not found:
        ui.say("No accounts yet. A tool makes one when you start it: hm run PROJECT claude")
        return
    ui.table(("ACCOUNT", "LOGIN", "KEYS"), [[f"{tool}@{name}", ("logged in", "green") if login else ("not logged in", "yellow" if not keys else "dim"), " ".join(keys)]
                                            for tool, name, login, keys in found], signs=["on" if login or keys else "off" for _, _, login, keys in found])


def names(p):
    """The accounts that this project can use."""
    if p.isolated:
        project.ensure_running(p)
    return [f"{tool}@{name}" for tool, name, *_ in _accounts(p if p.isolated else None)]


def remove(p, tool, name, yes):
    name_at = f"{tool}@{name}"
    if name_at not in {f"{t}@{a}" for t, a, *_ in _accounts(p)}:
        raise HmError(f"There is no account {name_at}. See: hm account ls")
    busy = []
    for q in [p] if p else [q for q in config.all_projects() if not q.isolated]:
        with suppress(HmError):   # without Docker nothing can be using it
            busy += [q.name] if name_at in project.sessions(q) else []
    ui.confirm([f"This removes {name_at} for good: its login, settings and conversations.",
                     *([f"It is in use right now in: {', '.join(busy)}"] if busy else [])], yes)
    with _staging(p):
        _on(p, remove_account, tool, name, _place(p))
    ui.done(f"{name_at} is removed.")


# --- one encrypted file with all accounts

def _gpg(args, passphrase, stdin, stdout):
    """Starts gpg. The passphrase goes through a pipe of its own."""
    read, write = os.pipe()
    try:
        os.write(write, passphrase.encode() + b"\n")
        os.close(write)
        return subprocess.Popen(["gpg", "--batch", "--quiet", "--no-symkey-cache", "--pinentry-mode", "loopback",
                                 "--passphrase-fd", str(read), *args], stdin=stdin, stdout=stdout, pass_fds=[read])
    except FileNotFoundError:
        raise HmError("gpg is not installed. Run: sudo apt install gpg") from None
    finally:
        os.close(read)


def _tar(p, args, stdin=None, stdout=None):
    """Runs tar in the accounts folder, here or in the isolated project. Returns its exit code."""
    if p:
        return docker.call(plan.exec_args(p, ["tar", "-C", INSIDE, *args], tty=False, cwd="/"), stdin=stdin, stdout=stdout)
    return subprocess.run(["tar", "-C", _root(), *args], stdin=stdin or subprocess.DEVNULL, stdout=stdout).returncode


def export(p, file, yes):
    names = [f"{tool}/{name}" for tool, name, *_ in _accounts(p)]
    if not names:
        raise HmError("There are no accounts to export.")
    file = os.path.abspath(os.path.expanduser(file))
    if os.path.lexists(file):
        ui.confirm([f"{file} exists. This replaces it."], yes)
    passphrase = _secret("Passphrase for the file", twice=True)
    temp = f"{file}.{os.getpid()}.part"
    try:
        with open(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
            gpg = _gpg(["--symmetric", "--cipher-algo", "AES256", "--output", "-"], passphrase, subprocess.PIPE, out)
            try:
                # tar's exit code 1 only means that a tool wrote to a file meanwhile.
                packed = _tar(p, ["-cf", "-", "--exclude=*.lock", *names], stdout=gpg.stdin) in (0, 1)
            finally:
                with suppress(BrokenPipeError):
                    gpg.stdin.close()
                encrypted = gpg.wait() == 0
        if not (packed and encrypted):
            raise HmError("The export failed, see above. No file was written.")
        os.replace(temp, file)
    except OSError as e:
        raise HmError(f"Cannot write {file}: {e.strerror}.") from None
    finally:
        with suppress(FileNotFoundError):
            os.unlink(temp)
    ui.done(f"Saved {len(names)} account{'s' * (len(names) != 1)}, encrypted, in {file}")
    ui.note("It has every login in it, so keep the passphrase somewhere else. A Claude login can stop working "
          "in one place when the other place renews it; then log in again there.")


def _accounts_in(file, tools):
    """The accounts in a decrypted export. Refuses everything that hm account export would not write."""
    names = set()
    try:
        with tarfile.open(fileobj=file, mode="r:") as t:
            for m in t:
                parts = m.name.split("/")
                fine = len(parts) >= 2 and parts[0] in tools and re.fullmatch(ACCOUNT, parts[1]) and ".." not in parts
                if m.islnk():   # a second name for a file: only within the same account
                    fine = fine and m.linkname.split("/")[:2] == parts[:2] and ".." not in m.linkname.split("/")
                if not fine or not (m.isreg() or m.isdir() or m.issym() or m.islnk()) or (len(parts) == 2 and not m.isdir()):
                    raise HmError("This file was not made by hm account export. Nothing was changed.")
                names.add((parts[0], parts[1]))
    except (tarfile.TarError, OSError):
        raise HmError("This file is damaged, or was not made by hm account export. Nothing was changed.") from None
    return sorted(names)


def import_(p, file, yes):
    if not os.path.isfile(os.path.expanduser(file)):
        raise HmError(f"There is no file {file}.")
    passphrase = _secret("Passphrase of the file")
    # Decrypted only in hm's own folder, where the logins are kept as well. Without a buffer, so that
    # seek() also counts for the tar program.
    with tempfile.TemporaryFile(dir=config.private_dir(config.paths().data_dir), buffering=0) as tar, open(os.path.expanduser(file), "rb") as source:
        if _gpg(["--decrypt"], passphrase, source, tar).wait() != 0:
            raise HmError("The file could not be opened. Is the passphrase right? Nothing was changed.")
        tar.seek(0)
        names = _accounts_in(tar, _tools())
        here = {(t, a) for t, a, *_ in _accounts(p)}
        if not yes and not sys.stdin.isatty() and here & set(names):
            raise HmError(f"These exist already: {', '.join('@'.join(n) for n in sorted(here & set(names)))}. "
                          "Add --yes to replace them. Nothing was changed.")
        chosen = [n for n in names if n not in here or yes or _replace(n)]
        if not chosen:
            raise HmError("Nothing was changed.")
        with _staging(p):
            stage = _on(p, make_stage, _place(p))
            if p and not re.fullmatch(re.escape(INSIDE) + r"/\.import-\w+", str(stage)):
                raise HmError(f"{p.name} gave an answer that hm does not understand.")
            tar.seek(0)
            if _tar(p, ["--no-same-owner", "--no-same-permissions", "-xf", "-", "-C", stage, *("/".join(n) for n in chosen)], stdin=tar) != 0:
                raise HmError("The accounts could not be unpacked, see above. Nothing was changed.")
            _on(p, finish_import, stage, chosen)
    ui.done(f"Added: {', '.join('@'.join(n) for n in chosen)}")


def _replace(name):
    return ui.yes_no(f"{'@'.join(name)} exists here. Replace its login, settings and conversations?", False)
