"""How hm looks. Every command prints, asks and shows its help through this file.

On a terminal there is colour, a sign in front of each message, and lines break between words. In a
pipe, with NO_COLOR or with TERM=dumb it is the same text with nothing added, so scripts keep working.
Results go to stdout, and everything else to stderr."""
import argparse
import contextlib
import getpass
import os
import re
import sys
import textwrap
import threading
import time

from .errors import HmError

NARROW = 60    # with fewer columns, an explanation in the help has its own line
WIDE = 100     # longer lines are hard to read
STYLES = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "blue": "34", "cyan": "36"}
SIGNS = {"done": ("\u2713", "+", "green"), "fail": ("\u2717", "x", "red"), "warn": ("!", "!", "yellow"), "step": ("\u203a", ">", "blue"),
         "note": ("\u2022", "-", "blue"), "ask": ("?", "?", "cyan"), "on": ("\u25cf", "*", "green"), "off": ("\u25cb", "o", "dim"), "half": ("\u25d0", "!", "yellow")}
# A command in a message: after a colon, after "see", or alone on an indented line.
COMMAND = re.compile(r"(?m)(: |\b[Ss]ee |^ +)(hm(?: [^\s,;()]*[^\s,;().:])+)")


# --- what the terminal can do

def terminal(stream):
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


def fancy(stream):
    return terminal(stream) and not os.environ.get("NO_COLOR") and (os.environ.get("TERM") or "dumb") != "dumb"


def width(stream):
    try:
        return os.get_terminal_size(stream.fileno()).columns or 80
    except (AttributeError, ValueError, OSError):
        return 80


def paint(text, style, stream):
    return f"\x1b[{STYLES[style]}m{text}\x1b[0m" if style and text and fancy(stream) else text


def sign(name, stream):
    """Nothing where there is no colour, else for example a green check mark."""
    if not fancy(stream):
        return ""
    pretty, plain, style = SIGNS[name]
    return paint(pretty if _unicode(stream) else plain, style, stream)


def _unicode(stream):
    return (getattr(stream, "encoding", None) or "utf-8").lower().replace("-", "") == "utf8"


# --- text

def clean(text):
    """Text from a project or the network can hold codes that control a terminal. Only what can be printed stays."""
    return "".join(c for c in text.expandtabs(4) if c == "\n" or c.isprintable())


def _fold(text, stream, start="", indent=""):
    """The text for this stream. On a terminal lines break between words, but never in a command or in a line that begins
    with four spaces, because those are copied. start comes before the first line, and indent before all others."""
    text = clean(text)
    if not terminal(stream):
        return text
    if text.startswith("\n"):
        return "\n" + _fold(text[1:], stream, start, indent)
    room, lines = max(20, min(width(stream), WIDE)), []
    text = COMMAND.sub(lambda m: f"{m[1]}\1{m[2].replace(' ', chr(0))}\2", text)
    for line in text.split("\n"):
        inner = line[:len(line) - len(line.lstrip(" "))]
        lines += textwrap.wrap(line.strip(" "), room - 2, initial_indent=indent + inner, subsequent_indent=indent + inner,
                               break_long_words=False, break_on_hyphens=False) if "   " not in line.strip() and len(inner) < 4 else [indent + line]
        lines += [] if line.strip() else [""]
    text = "\n".join(lines).replace("\0", " ")
    text = re.sub("\1(.*?)\2", lambda m: paint(m[1], "cyan", stream), text)
    return start + text[len(indent):] if start else text


def _write(text, stream):
    """The only place that writes. A line that is still moving goes away first."""
    with _lock:
        if _moving:
            _erase()
        print(text, file=stream, flush=True)


def _erase():
    with contextlib.suppress(OSError):
        sys.stderr.write("\r\x1b[K")
        sys.stderr.flush()


def out(text=""):
    """A result."""
    _write(_fold(text, sys.stdout), sys.stdout)


def _message(text, name=""):
    """Never fails: the terminal can be gone, and what hm is doing then has to go on. Going back to an old project
    after a lost connection depends on it."""
    mark = sign(name, sys.stderr) if name else ""
    with contextlib.suppress(OSError):
        _write(_fold(text, sys.stderr, f"{mark} " if mark else "", "  " if fancy(sys.stderr) else ""), sys.stderr)


def say(text):
    _message(text)


# Ends what tmux and its programs switch on in a terminal: a part that scrolls, the second screen, the mouse, special keys, a hidden cursor.
CLEAN = "\x1b[r\x1b(B\x1b[?1049l\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1004l\x1b[?2004l\x1b[>4;0m\x1b[<u\x1b[?1l\x1b>\x1b[?25h\x1b[0m"


def end_screen():
    """For a program that was ended before it could clean up the terminal."""
    with contextlib.suppress(OSError):
        sys.stdout.write(CLEAN)
        sys.stdout.flush()


def step(text):
    """What hm does now."""
    _message(text, "step")


def done(text):
    _message(text, "done")


def note(text):
    _message(text, "note")


def warn(text):
    _message(text, "warn")


def fail(text):
    _message(text, "fail")


def renamed(old, new):
    """For commands of hm 0.2. Not in scripts: their output must not change."""
    if terminal(sys.stderr):
        note(f"{old} is now: {new}")


def title(text, stream=None):
    stream = stream or sys.stdout
    _write(paint(clean(text), "bold", stream), stream)


def home(path, stream=None):
    """Shorter for people. Scripts get the whole path."""
    own = os.path.expanduser("~")
    return "~" + path[len(own):] if terminal(stream or sys.stdout) and (path + "/").startswith(own + "/") else path


# --- tables

def _cell(cell):
    text, style = cell if isinstance(cell, tuple) else (cell, "")
    return clean(str(text)), style


def table(head, rows, signs=None, beside=()):
    """rows of texts, or (text, style). signs has one name for each row. When it does not fit, a list.
    beside: the rows of another table that this one has to line up with."""
    stream = sys.stdout
    rows, beside = ([[_cell(c) for c in row] for row in these] for these in (rows, beside))
    marks = [sign(s, stream) + " " if fancy(stream) else "" for s in signs or []] or [""] * len(rows)
    left = "  " if any(marks) else ""
    wide = [max(len(row[i][0]) for row in [[(h, "") for h in head], *rows, *beside]) for i in range(len(head))]
    if terminal(stream) and len(left) + sum(wide) + 2 * (len(wide) - 1) > width(stream):
        names = max(len(h) for h in head[1:])
        for mark, row in zip(marks, rows):
            _write(mark + paint(row[0][0], "bold", stream), stream)
            for h, (text, style) in zip(head[1:], row[1:]):
                if text:
                    _write(f"  {paint(h.lower().ljust(names), 'dim', stream)}  {paint(text, style, stream)}", stream)
        return

    def line(cells, mark):
        padded = [text.ljust(n) for (text, _), n in zip(cells, wide)]
        padded[-1] = cells[-1][0]
        while len(padded) > 1 and not padded[-1].strip():
            padded.pop()
        padded[-1] = padded[-1].rstrip()
        return mark + "  ".join(paint(text, style, stream) for text, (_, style) in zip(padded, cells))
    _write(line([(h, "dim") for h in head], left), stream)
    for mark, row in zip(marks, rows):
        _write(line([(row[0][0], row[0][1] or "bold"), *row[1:]], mark), stream)


def fields(pairs, stream=None):
    """Names and values, one below the other. A value can be (text, style)."""
    stream = stream or sys.stdout
    names = max(len(name) for name, _ in pairs)
    room = max(width(stream) - names - 5, 16) if terminal(stream) else 0
    for name, value in pairs:
        text, style = _cell(value)
        lines = textwrap.wrap(text, room, break_long_words=False, break_on_hyphens=False) if room else [text]
        for n, line in enumerate(lines or [""]):
            _write(f"  {paint((name if n == 0 else '').ljust(names), 'dim', stream)}  {paint(line, style, stream)}".rstrip(), stream)


def checked(good, text, fix=""):
    """One line of a list of checks. good None is only worth a note."""
    name, plain = {True: ("done", "ok       "), False: ("fail", "PROBLEM  "), None: ("note", "note     ")}[good]
    mark = sign(name, sys.stdout)
    out_text = f"{text}: {fix}" if fix else text
    _write(_fold(out_text, sys.stdout, mark + " ", "  ") if mark else plain + clean(out_text), sys.stdout)


def guide(text):
    """A document with # headings, lists and indented commands. On a terminal its paragraphs are broken again where
    the screen ends: they come with the line breaks of an editor."""
    stream, lines = sys.stdout, []
    for line in clean(text).splitlines():
        alone = r"\s*$|    |[#|]"
        if terminal(stream) and lines and not re.match(alone, lines[-1]) and not re.match(alone + r"|\s*(-|\d+\.) ", line):
            lines[-1] += " " + line.strip()
        else:
            lines.append(line)
    for line in lines:
        if line.startswith(("#", "    ")):
            _write(paint(line, "bold" if line[0] == "#" else "cyan", stream), stream)
        else:
            sign = (re.match(r"\s*(- |\d+\. )", line) or [""])[0]
            _write(_fold(line[len(sign):], stream, sign, " " * len(sign)) if terminal(stream) else line, stream)


# --- while something takes long

_lock = threading.RLock()
_moving = False
calm = False   # True: nothing moves. setup.finishing() sets it, as its own messages come at any moment


@contextlib.contextmanager
def busy(text):
    """Says what takes long. On a terminal with a moving sign and the time, which go away at the end."""
    global _moving
    if not fancy(sys.stderr) or _moving or calm:
        step(text)
        yield
        return
    stream, text, start, stop = sys.stderr, clean(text), time.monotonic(), threading.Event()
    frames = "\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2807\u280f" if _unicode(stream) else "|/-\\"

    def move():
        n = 0
        while not stop.is_set():
            seconds = int(time.monotonic() - start)
            clock = f"  {seconds // 60}:{seconds % 60:02}" if seconds >= 3 else ""
            shown = text[:max(10, width(stream) - 4 - len(clock))]
            with _lock, contextlib.suppress(OSError):
                if not stop.is_set():
                    stream.write(f"\r\x1b[K{paint(frames[n % len(frames)], 'blue', stream)} {shown}{paint(clock, 'dim', stream)}")
                    stream.flush()
            n += 1
            stop.wait(0.1)
    thread = threading.Thread(target=move, daemon=True)
    _moving = True
    thread.start()
    try:
        yield
    finally:
        with _lock:
            stop.set()
            _erase()
            _moving = False
        thread.join()


@contextlib.contextmanager
def lines():
    """A file for a program to write to. Every line of it appears like one of hm's own."""
    read, write = os.pipe()

    def show():
        with open(read, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.strip():
                    step(line.rstrip())
    thread = threading.Thread(target=show, daemon=True)
    thread.start()
    try:
        with open(write, "wb") as f:
            yield f
    finally:
        thread.join()


# --- questions. They are on stderr, so stdout has only results.

NOTHING = "Nothing was changed."


@contextlib.contextmanager
def _asking(no=NOTHING):
    """Ctrl-C at a question says what a no says. Commands ask before they change something."""
    try:
        yield
    except KeyboardInterrupt:
        raise KeyboardInterrupt(f"\nCancelled. {no}") from None


def _question(text, default="", end=": "):
    mark = sign("ask", sys.stderr)
    indent, default = "  " if mark else "", f"[{clean(default)}]" if default else ""
    text = _fold(f"{text} {default}".rstrip() + end.rstrip(), sys.stderr, indent=indent)[len(indent):]
    before, found, after = text.rpartition(default) if default else (text, "", "")   # not found when it is on two lines
    with _lock:
        sys.stderr.write((mark + " " if mark else "") + paint(before or after, "bold", sys.stderr) + paint(found, "dim", sys.stderr)
                         + (after if before else "") + end[len(end.rstrip()):])
        sys.stderr.flush()


def line(question, default=""):
    """default is only shown."""
    _question(question, default)
    with _asking():
        answer = sys.stdin.readline()
    if not answer:
        raise HmError(f"\nCancelled. {NOTHING}")
    return answer.strip()


def ask(question, default="", check=None):
    """Asks until check accepts the answer. check returns the value to use, or raises HmError."""
    while True:
        answer = line(question, default) or default
        try:
            return check(answer) if check else answer
        except HmError as e:
            warn(str(e))


def yes_no(question, default):
    while True:
        answer = (line(question, "Y/n" if default else "y/N") or ("y" if default else "n")).lower()
        if answer in ("y", "yes", "n", "no"):
            return answer[0] == "y"
        warn("Answer y or n.")


def menu(question, items):
    """items: [(value, label)]; the first is the default. The answer is a number, or the value itself."""
    _question(question, end="\n")
    for n, (_, label) in enumerate(items, 1):
        _write(f"  {paint(f'{n})', 'cyan', sys.stderr)} {_fold(label, sys.stderr, indent='     ').strip()}", sys.stderr)
    known = {value.lstrip("="): value for value, _ in reversed(items) if value} | {str(n): value for n, (value, _) in enumerate(items, 1)}
    while True:
        answer = line("Choose", "1") or "1"
        for word in (answer, answer.lower()):
            if word in known:
                return known[word]
        warn(f"Enter a number from 1 to {len(items)}.")


def hidden(question):
    """What is typed does not show."""
    with _asking():
        return getpass.getpass(f"{question} (hidden): ")


def confirm(text, yes, no=NOTHING):
    """Shows what will happen (a list of lines) and asks, default No. Raises unless the answer is yes.
    no is for a question that comes after a change: what a no leaves as it is."""
    _message("\n".join(text), "warn")
    if yes:
        return True
    if not sys.stdin.isatty():
        raise HmError("There is no terminal to ask on, so nothing was changed. Add --yes to go on.")
    _question("Continue?", "y/N")
    with _asking(no):
        answer = sys.stdin.readline()
    if answer.strip().lower() not in ("y", "yes"):
        raise HmError(no)
    return True


# --- help

class Parser(argparse.ArgumentParser):
    """argparse with hm's own help. usage is a list of lines, examples a list of (command, what it does)."""

    def __init__(self, *args, usage=(), examples=(), **kw):
        super().__init__(*args, **kw)
        self.lines, self.examples = [usage] if isinstance(usage, str) else usage, examples

    def print_help(self, file=None):
        stream = file or sys.stdout
        _write(self._help(stream), stream)

    def format_help(self):
        return self._help(None) + "\n"

    def _help(self, stream):
        parts, options = [], []
        given = [a for a in self._actions if a.help != argparse.SUPPRESS]
        for a in (a for a in given if a.option_strings):
            value = "" if a.nargs == 0 else f" {a.metavar or (a.dest.upper() if not a.choices else '|'.join(a.choices))}"
            options.append((", ".join(a.option_strings) + value, "show this help" if isinstance(a, argparse._HelpAction) else a.help or ""))
        if self.description:
            parts.append(folded(self.description, stream))
        parts.append(block("Usage", [(u, "") for u in self.lines or [self.prog]], stream))
        for a in given:
            if isinstance(a, argparse._SubParsersAction):
                parts.append(block("Commands", [(c.dest, c.help or "") for c in a._choices_actions], stream))
        words = [(a.metavar, a.help) for a in given if not a.option_strings and a.help and isinstance(a.metavar, str) and not isinstance(a, argparse._SubParsersAction)]
        for name, rows in (("Words", words), ("Options", options), ("Examples", self.examples)):
            if rows:
                parts.append(block(name, rows, stream))
        if self.epilog:
            parts.append(folded(self.epilog, stream))
        return "\n\n".join(parts)

    def error(self, message):
        fail(f"{message[:1].upper()}{message[1:]}. See: {self.prog} --help")
        sys.exit(2)


def folded(text, stream):
    return "\n".join(textwrap.wrap(text, _help_width(stream), break_long_words=False, break_on_hyphens=False))


def _help_width(stream):
    return min(width(stream), WIDE) - 1 if terminal(stream) else 80


def block(name, rows, stream, column=0):
    """A heading, and below it (word, explanation). On a small screen the explanation has its own line."""
    room, lines = _help_width(stream), [paint(name, "bold", stream)]
    column = column or max((len(word) for word, text in rows if text and len(word) <= 36), default=0)
    for word, text in rows:
        first = f"  {paint(word, 'cyan', stream)}"
        if not text:
            lines.append(first)
            continue
        small = room < NARROW or len(word) > column
        indent = " " * (6 if room < NARROW else column + 4)
        told = textwrap.wrap(text, room - len(indent), break_long_words=False, break_on_hyphens=False)
        lines += [first] if small else [first + " " * (column - len(word) + 2) + told.pop(0)]
        lines += [indent + t for t in told]
    return "\n".join(lines)
