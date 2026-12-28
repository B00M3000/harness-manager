"""probe.py LOG NAME=URL...: asks every URL every 0.4 seconds and writes "start-time NAME ok|fail".
A reply is needed: docker-proxy accepts a connection even when nothing is behind it."""
import sys, threading, time, urllib.request
log = open(sys.argv[1], "a", buffering=1)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def ask(name, url):
    start = time.time()
    try:
        ok = opener.open(url, timeout=2).status == 200
    except Exception:
        ok = False
    log.write(f"{start:.2f} {name} {'ok' if ok else 'fail'}\n")
while True:
    for item in sys.argv[2:]:
        threading.Thread(target=ask, args=item.split("=", 1), daemon=True).start()
    time.sleep(0.4)
