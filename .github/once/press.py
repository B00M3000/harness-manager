import os, pty, sys, time, select, signal
# press.py ctrl-c|ctrl-d|hangup COMMAND...: does that when the command asks [y/N]
how = sys.argv[1]; pid, fd = pty.fork()
if pid == 0: os.execvp(sys.argv[2], sys.argv[2:])
seen = b""; done = False; end = time.time() + 90
while time.time() < end:
    r, _, _ = select.select([fd], [], [], 1)
    if r:
        try: part = os.read(fd, 4096)
        except OSError: break
        if not part: break
        seen += part
    if b"[y/N]" in seen and not done:
        done = True; time.sleep(0.5)
        if how == "hangup": os.close(fd); break
        os.write(fd, b"\x03" if how == "ctrl-c" else b"\x04")
_, status = os.waitpid(pid, 0)
print(seen.decode(errors="replace")); print("ended with", os.waitstatus_to_exitcode(status))
