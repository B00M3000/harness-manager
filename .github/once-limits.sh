#!/bin/bash
# TEMPORARY: the process limits that containers really have, seen from outside.
echo "LIMITS threads-max $(cat /proc/sys/kernel/threads-max), pid_max $(cat /proc/sys/kernel/pid_max), systemd's default $(systemctl show -p DefaultTasksMax --value), $(docker info -f '{{.CgroupDriver}} cgroup v{{.CgroupVersion}}')"
docker ps --format '{{.Names}} {{.ID}}' | while read -r n id; do
  pid="$(docker inspect -f '{{.State.Pid}}' "$id" </dev/null)"; c="/sys/fs/cgroup$(cut -d: -f3 "/proc/$pid/cgroup" | head -1)"
  while [ "$c" != /sys/fs/cgroup ]; do [ ! -f "$c/pids.max" ] || echo "LIMITS $n $(docker inspect -f '{{.HostConfig.PidsLimit}}' "$id" </dev/null) $c max=$(cat "$c/pids.max") now=$(cat "$c/pids.current")"; c="$(dirname "$c")"; done
done; true
