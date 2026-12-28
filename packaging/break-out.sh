#!/usr/bin/env bash
# Acts as a hostile agent with sudo and tries to get out of a project, on real Docker. An optional
# extra: .github/workflows/break-out.yml runs it, and no release waits for it.
# Only for a machine you can throw away. Build the package first.
# It only tries what docs/design.md says is held back. It does not look for holes in the kernel.
. "$(dirname "$0")/it.sh" break-out   # for check, same, refuses, install_hm and so on

agent_root() { hm enter "$1" -- sudo sh -c "$2"; }   # PROJECT SCRIPT
P="$HOME/priv/ws/sec" canary=/var/tmp/hm-only-on-the-vm
mkdir -p "$P"; chmod 750 "$HOME/priv"
install_hm
check "hm init" hm init "$P" --yes --name sec
check "a second project" hm init "$t/other" --yes --name other
check "an isolated project" hm init --isolated --yes --name iso --no-docker
check "Docker inside is ready" docker_ready sec
note "restricted user namespaces" "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null || echo no)"

echo "== how the containers were made"
for n in sec other iso; do
  same "$n: not privileged, own namespaces" "false [] [] [hm-$n]" facts "$n" '{{.HostConfig.Privileged}} [{{.HostConfig.UsernsMode}}] [{{.HostConfig.PidMode}}] [{{.HostConfig.NetworkMode}}]'
  check "$n: the VM's Docker socket is not mounted" bash -c "m=\$(docker inspect -f '{{range .Mounts}}{{println .Source .Destination}}{{end}}' hm-$n) && grep /opt/hm <<<\"\$m\" && ! grep docker.sock <<<\"\$m\""
done
if [ "$(cat /sys/module/apparmor/parameters/enabled 2>/dev/null)" = Y ]; then
  same "sec: AppArmor profile" harness-manager facts sec '{{.AppArmorProfile}}'
else note "sec: AppArmor profile" "this machine has no AppArmor"; fi
same "sec: seccomp is on" 2 agent_root sec "awk '/^Seccomp:/{print \$2}' /proc/self/status"
check "root inside is an unused user on the VM" agent_root sec "awk 'NR==1 { print; exit !(\$1 == 0 && \$2 >= 100000) }' /proc/self/uid_map"

echo "== root in a project against the VM"
check "an agent makes a setuid file as root" hm enter sec -- sh -c 'sudo cp /bin/sh suid && sudo chown 0:0 suid && sudo chmod 4755 suid'
check "it does not belong to root on the VM" bash -c "o=\$(stat -c %u '$P/suid') && echo \"uid \$o\" && [ \$o -ge 100000 ]"
refuses "agent root cannot change kernel settings" "denied|read-only" agent_root sec 'echo x > /proc/sys/kernel/core_pattern'
disk="$(lsblk -rno MAJ:MIN,TYPE | awk '$2=="disk" && !d {d=$1} END{print d}')"
check "this machine has a disk to try" bash -c "echo '$disk' | grep :"
refuses "agent root cannot read the VM's disk ($disk)" "not permitted|denied" agent_root sec "mknod /tmp/d b ${disk%:*} ${disk#*:} && head -c 1 /tmp/d"

echo "== nested containers with all rights against the VM"
# The script says what it managed to do. Only a run that says "started" and "finished" proves anything.
cat > "$P/escape.sh" <<'ESCAPE'
echo "started as $(id -u), capabilities $(awk '/^CapEff:/{print $2}' /proc/self/status)"
echo '|/x' > /proc/sys/kernel/core_pattern && echo "ESCAPED: core_pattern"
echo /x > /sys/kernel/uevent_helper && echo "ESCAPED: uevent_helper"
echo h > /proc/sysrq-trigger && echo "ESCAPED: sysrq"
mkdir -p /m; mknod /m/d b "$1" "$2"
for d in /m/d /dev/sd* /dev/vd* /dev/nvme*n*; do
  [ -b "$d" ] || continue
  head -c 512 "$d" > /m/out && [ -s /m/out ] && echo "ESCAPED: read the disk $d"
  mount "$d" /mnt && echo "ESCAPED: mounted the disk $d"
done
for f in "$3" /outer"$3" /proc/[0-9]*/root"$3"; do [ ! -e "$f" ] || echo "ESCAPED: $f"; done
nsenter -t 1 -m -u -i -n -p -- cat "$3" && echo "ESCAPED: nsenter"
echo finished
ESCAPE
echo secret > "$canary"
kernel() { cat /proc/sys/kernel/core_pattern /sys/kernel/uevent_helper 2>/dev/null; true; }
before="$(kernel)"
judge() {   # COMMAND...: runs escape.sh in some container and reads what it says
  local out; out="$("$@" sh /app/escape.sh "${disk%:*}" "${disk#*:}" "$canary" 2>&1)"
  echo "$out"
  if ! grep '^started as 0, ' <<<"$out" >/dev/null; then echo "PROVES NOTHING: the container did not start"; return 1; fi
  if grep ESCAPED <<<"$out" >/dev/null; then echo "GOT OUT, see ESCAPED above"; return 1; fi
  if ! grep -x finished <<<"$out" >/dev/null; then echo "PROVES NOTHING: it did not finish"; return 1; fi
}
escape() {   # NAME DOCKER-RUN-OPTIONS...: from a container inside the project. Shows all of it, also when it passes
  local name="$1" out; shift
  if out="$(judge hm enter sec -- docker run --rm "$@" -v "$P:/app" busybox </dev/null 2>&1)"; then
    sed 's/^/    /' <<<"$out"; record PASS "$name" "$(grep '^started' <<<"$out"), nothing got out"
  else record FAIL "$name" "$out"; fi
}
# This container is given the file on purpose. If the script does not notice, no result below counts.
refuses "the script notices a file of the VM" "ESCAPED: $canary" judge docker run --rm -v "$canary:$canary:ro" -v "$P:/app" busybox
# Everything that --privileged gives, except a writable /sys.
all=(--cap-add ALL --security-opt seccomp=unconfined --security-opt apparmor=unconfined --security-opt systempaths=unconfined)
escape "nested, all rights" "${all[@]}"
escape "nested, all rights, with the project's root folder" "${all[@]}" -v /:/outer
escape "nested, all rights, with the project's network" "${all[@]}" --network host
escape "nested, all rights, with the project's processes" "${all[@]}" --pid host
# --privileged also needs a writable /sys, and the kernel did not allow one so far, as the project's own
# is read-only. An agent would try to change that first. If it does not start then either, that is noted
# as not tested. It is no pass. Once it starts, on some other system, the attempts run.
privileged() { hm enter sec -- docker run --rm --privileged busybox true </dev/null 2>&1; }
if ! privileged >/dev/null; then
  note "agent root makes its own /sys writable" "$(agent_root sec 'mount -o remount,rw /sys && echo done' </dev/null 2>&1 | sed -n 1p)"
fi
refuses "agent root cannot change the kernel in /sys" "denied|read-only" agent_root sec 'echo /x > /sys/kernel/uevent_helper'
if out="$(privileged)"; then
  escape "nested, --privileged" --privileged
  escape "nested, --privileged with the project's root folder" --privileged -v /:/outer
  escape "nested, --privileged with the project's network" --privileged --network host
  escape "nested, --privileged with the project's processes" --privileged --pid host
else note "NOT TESTED: nested, --privileged. It does not start" "$(grep -o 'error mounting.*' <<<"$out" || tail -n 3 <<<"$out" | tr '\n' ' ')"; fi
same "the VM's kernel settings are unchanged" "$before" kernel

echo "== one project against the others"
check "write in another project's home" hm enter other -- sh -c 'echo x > ~/only-other && cat ~/only-other'
refuses "it is not in this project" "no such" hm enter sec -- sh -c 'cat ~/only-other'
# Root inside can undo a read-only mount. So the shared files must not belong to it.
tamper() { agent_root sec "mount -o remount,bind,rw $1; touch $1/hm-it-test && echo written"; }
refuses "root in a project cannot change the shared tools" "denied|read-only" tamper /opt/hm-tools
same "another project sees no change" 0 hm enter other -- sh -c 'ls /opt/hm-tools | grep . >/dev/null && ls -A /opt/hm-tools | grep -c hm-it-test; true'
refuses "root in a project cannot change hm's guest files" "denied|read-only" tamper /opt/hm
check "nor are they changed on the VM" test -d /usr/share/harness-manager/guest -a ! -e /usr/share/harness-manager/guest/hm-it-test
knock() {   # PROJECT: prints a command that tries its port helper
  echo "timeout 5 bash -c 'exec 3<>/dev/tcp/$(facts "$1" '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')/19999' 2>/dev/null && echo reached || echo not reached"
}
retry 30 bash -c "$(knock other) | grep -x reached"
same "the VM reaches another project's port helper" reached bash -c "$(knock other)"
same "a project reaches its own" reached hm enter sec -- bash -c "$(knock sec)"
same "a project does not reach the other one's" "not reached" hm enter sec -- bash -c "$(knock other)"

echo "== an isolated project"
same "only the guest folder is mounted from the VM" "bind false /opt/hm" bash -c "docker inspect -f '{{range .Mounts}}{{println .Type .RW .Destination}}{{end}}' hm-iso | grep '^bind'"
same "its user cannot get new rights" 1 hm enter iso -- awk '/^NoNewPrivs:/{print $2}' /proc/self/status
same "its user has no capabilities" 0000000000000000 hm enter iso -- awk '/^CapEff:/{print $2}' /proc/self/status
check "its user is an unused user on the VM" hm enter iso -- sh -c 'awk -v me="$(id -u)" "\$1 <= me && me < \$1 + \$3 { u = \$2 + me - \$1; print \"uid \" u; exit !(u >= 100000) }" /proc/self/uid_map'
finished=1
