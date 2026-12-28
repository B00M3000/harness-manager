"""summary.py DIR LOG...: failed/all probes per phase, and the longest time without an answer."""
import sys
marks = [(float(t), n) for t, n in (l.split() for l in open(sys.argv[1] + "/phases"))]
names = ["old-port", "other-port", "other-hostip", "other-lan", "old-docker", "old-inet", "old-nested-inet", "new-relay", "new-inet"]
seen = {}
for f in sys.argv[2:]:
    try: lines = open(f).read().splitlines()
    except OSError: continue
    for l in lines:
        t, n, r = l.split()
        phase = [i for i, m in enumerate(marks) if m[0] <= float(t)]
        if phase: seen.setdefault((phase[-1], n), []).append((float(t), r == "ok"))
print("failed/asked (longest run of failures in seconds)\n" + "phase".ljust(22) + "".join(n.rjust(17) for n in names))
for i, (start, phase) in enumerate(marks[:-1]):
    row = f"{phase} {marks[i+1][0]-start:.0f}s".ljust(22)
    for n in names:
        got = sorted(seen.get((i, n), [])); bad = sum(not ok for _, ok in got); longest = 0; since = None
        for t, ok in got:
            if ok: since = None
            else: since = t if since is None else since; longest = max(longest, t - since)
        row += (f"{bad}/{len(got)}" + (f" ({longest:.0f})" if bad else "")).rjust(17)
    print(row)
