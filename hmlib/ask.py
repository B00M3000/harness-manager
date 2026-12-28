"""Questions on the terminal."""
from .errors import HmError


def line(question):
    try:
        return input(question).strip()
    except EOFError:
        raise HmError("\nCancelled. Nothing was changed.") from None


def ask(question, default="", check=None):
    """Asks until check accepts the answer. check returns the value to use, or raises HmError."""
    while True:
        answer = line(f"{question}{f' [{default}]' if default else ''}: ") or default
        try:
            return check(answer) if check else answer
        except HmError as e:
            print(e)


def yes_no(question, default):
    return (line(f"{question} [{'Y/n' if default else 'y/N'}]: ") or ("y" if default else "n")).lower() in ("y", "yes")


def menu(question, items):
    """items: [(value, label)]; the first is the default."""
    print(question)
    for n, (_, label) in enumerate(items, 1):
        print(f"  {n}) {label}")
    while True:
        answer = line("Choose [1]: ") or "1"
        if answer.isascii() and answer.isdigit() and 1 <= int(answer) <= len(items):
            return items[int(answer) - 1][0]
        print(f"Enter a number from 1 to {len(items)}.")
