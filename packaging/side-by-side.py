"""Watches the old projects while side-by-side.sh works on the new side. Every line in a log is
"TIME NAME ok|fail". The parts:
  probe LOG NAME=URL...        asks every URL again and again, each time with a new connection
  hold LOG NAME HOST PORT      opens one connection, uses it all the time, and never connects again
  serve PORT                   what the two above talk to: a web server that also answers line by line
  inside LOG                   runs in the old project: its private Docker, and the internet
  terminal hangup|ctrl-c TEXT... -- COMMAND...
                               runs it on a terminal. When TEXT appears, the terminal goes away or gets a Ctrl-C,
                               and from the second TEXT on hundreds of them, for most of a second.
                               Ends when the command has ended, with its exit code
  summary FOLDER               failures by phase, from *.probe and the file phases. Exit code 1 if there are any"""
import collections
import contextlib
import os
import pathlib
import pty
import socket
import socketserver
import subprocess
import sys
import termios
import threading
import time
import urllib.request

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def log(file, start, name, ok):
    with open(file, "a") as f:
        f.write(f"{start:.2f} {name} {'ok' if ok else 'fail'}\n")


def fetch(url, seconds=3):
    """A whole answer: docker-proxy accepts a connection also when nothing is behind it."""
    try:
        return opener.open(url, timeout=seconds).status == 200
    except OSError:
        return False


def probe(file, *items):
    def ask(name, url):
        start = time.time()
        log(file, start, name, fetch(url))
    while True:
        for item in items:
            threading.Thread(target=ask, args=item.split("=", 1), daemon=True).start()
        time.sleep(0.4)


def hold(file, name, host, port):
    connection = socket.create_connection((host, int(port)), timeout=5)
    answers, good, n = connection.makefile("rb"), True, 0
    while True:
        start, n = time.time(), n + 1
        try:
            connection.sendall(b"%d\n" % n)
            good = good and answers.readline() == b"%d\n" % n
        except OSError:
            good = False   # and it stays that way
        log(file, start, name, good)
        time.sleep(0.4)


class Serve(socketserver.StreamRequestHandler):
    def handle(self):
        for line in self.rfile:
            if line.startswith(b"GET "):
                while self.rfile.readline().strip():   # with unread data, close() would reset the connection
                    pass
                self.wfile.write(b"HTTP/1.0 200 OK\r\nContent-Length: 3\r\n\r\nold")
                return
            self.wfile.write(line)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = daemon_threads = True


def serve(port):
    Server(("0.0.0.0", int(port)), Serve).serve_forever()


def inside(file):
    while True:
        start = time.time()
        done = subprocess.run(["timeout", "8", "docker", "version"], capture_output=True)
        log(file, start, "old-private-docker", done.returncode == 0)
        start, url = time.time(), "http://deb.debian.org/"
        log(file, start, "old-internet", fetch(url, 5) or fetch(url, 5))   # a server far away may fail once
        time.sleep(2)


def terminal(do, *words):
    at = words.index("--")
    pid, screen = pty.fork()
    if pid == 0:
        os.execvp(words[at + 1], words[at + 1:])
    shown, seen = b"", 0
    how = termios.tcgetattr(screen)
    how[3] |= termios.NOFLSH   # a Ctrl-C does not throw away what is not read yet
    termios.tcsetattr(screen, termios.TCSANOW, how)

    def press(times):
        with contextlib.suppress(OSError):   # it has ended by itself
            for _ in range(times):
                os.write(screen, b"\x03")
                time.sleep(0.002)

    def more():
        nonlocal shown
        try:
            new = os.read(screen, 1 << 16)
        except OSError:   # it has ended
            new = b""
        shown += new
        return new
    for text in words[:at]:
        while (found := shown.find(text.encode(), seen)) < 0 and more():
            pass
        if found < 0:
            break
        seen = found + 1
        if text == words[0]:
            time.sleep(1)   # so it is in the middle of what it said. The second one must not come too late
        if do == "hangup":
            os.close(screen)
        elif text == words[0]:
            press(1)
        else:   # some come at the moment in which hm starts a command. Once, one of those kept the old project from starting again
            threading.Thread(target=press, args=[300], daemon=True).start()
    while do != "hangup" and more():
        pass
    code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    print(shown.decode(errors="replace").replace("\r", "").replace("^C", ""))
    return 2 if found < 0 else code


def summary(folder):
    folder = pathlib.Path(folder)
    phases = [(float(line.split()[0]), line.split()[1]) for line in (folder / "phases").read_text().splitlines()]
    count = collections.Counter()
    for file in folder.glob("*.probe"):
        for line in file.read_text(errors="replace").splitlines():
            start, name, result = line.split()
            phase = next((p for begin, p in reversed(phases) if begin <= float(start)), None)
            if phase:
                count[phase, name, result] += 1
    names = sorted({name for _, name, _ in count})
    bad = 0
    print("failed/all".ljust(20), *names)
    for _, phase in phases:
        row = [(count[phase, n, "fail"], count[phase, n, "fail"] + count[phase, n, "ok"]) for n in names]
        bad += sum(fails for fails, _ in row)
        print(phase.ljust(20), *(f"{fails}/{every}".ljust(len(n)) for n, (fails, every) in zip(names, row)))
    total = sum(count.values())
    print(f"{bad} of {total} failed, {len(names)} kinds")
    return bad or not total


sys.exit({"probe": probe, "hold": hold, "serve": serve, "inside": inside, "terminal": terminal, "summary": summary}[sys.argv[1]](*sys.argv[2:]))
