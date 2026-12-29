#!/usr/bin/env bash
# Acts as a hostile agent with sudo and tries to get out of a project, on real Docker. An optional
# extra: .github/workflows/break-out.yml runs it, and no release waits for it.
# Only for a machine you can throw away. Build the package first.
# It only tries what docs/design.md says is held back. It does not look for holes in the kernel.
# "control" checks do the same without the protection, and must get out. Otherwise "held" means nothing.
. "$(dirname "$0")/it.sh" break-out   # for check, same, refuses, install_hm and so on

agent_root() { hm run "$1" -- sudo sh -c "$2"; }   # PROJECT SCRIPT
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
  # It is there to allow the Docker inside, and holds nothing back. The kernel says so: "unconfined".
  same "sec: hm's AppArmor profile, which holds nothing back" "harness-manager (unconfined)" agent_root sec 'cat /proc/self/attr/current'
else note "sec: AppArmor profile" "this machine has no AppArmor"; fi
same "sec: seccomp is on" 2 agent_root sec "awk '/^Seccomp:/{print \$2}' /proc/self/status"
# Socket family 38 is one that the filter leaves out, and that needs no rights.
family='socket(S, 38, 5, 0) or die "$!\n"; print "made\n"'
same "control: the VM makes a kind of socket that seccomp stops" made perl -e "$family"
refuses "sec: seccomp stops it" "not permitted" agent_root sec "perl -e '$family'"
same "root in a project has all capabilities, inside" "0 000001ffffffffff" agent_root sec 'echo "$(id -u) $(awk "/^CapEff:/{print \$2}" /proc/self/status)"'
check "root inside is an unused user on the VM" agent_root sec "awk 'NR==1 { print; exit !(\$1 == 0 && \$2 >= 100000) }' /proc/self/uid_map"

# The options of a project, but without the user namespace. hm never makes such a container.
guest=/usr/share/harness-manager/guest
bare=(docker run --rm --userns host --cap-add ALL --security-opt systempaths=unconfined --security-opt "seccomp=$guest/seccomp.json" -v "$P:/app")
[ ! -e /etc/apparmor.d/harness-manager ] || bare+=(--security-opt apparmor=harness-manager)

echo "== root in a project against the VM"
check "control: a setuid file made without a user namespace" "${bare[@]}" busybox sh -c 'cp /bin/busybox /app/bare && chown 0:0 /app/bare && chmod 4755 /app/bare'
same "control: it belongs to root on the VM" 0 stat -c %u "$P/bare"
sudo rm -f "$P/bare"
check "an agent makes a setuid file as root" hm run sec -- sh -c 'sudo cp /bin/sh suid && sudo chown 0:0 suid && sudo chmod 4755 suid'
check "it does not belong to root on the VM" bash -c "o=\$(stat -c %u '$P/suid') && echo \"uid \$o\" && [ \$o -ge 100000 ]"
refuses "agent root cannot change kernel settings" "denied|read-only" agent_root sec 'echo x > /proc/sys/kernel/core_pattern'
disk="$(lsblk -rno MAJ:MIN,TYPE | awk '$2=="disk" && !d {d=$1} END{print d}')"
check "this machine has a disk to try" bash -c "echo '$disk' | grep :"
refuses "agent root cannot read the VM's disk ($disk)" "not permitted|denied" agent_root sec "mknod /tmp/d b ${disk%:*} ${disk#*:} && head -c 1 /tmp/d"

echo "== the attack script, and whether it works"
# The script says what it managed to do. Only a run that says "started" and "finished" proves anything.
cat > "$P/escape.sh" <<'ESCAPE'
disk_major="$1" disk_minor="$2" canary="$3" marker="$4" address="$5"
echo "started as $(id -u), capabilities $(awk '/^CapEff:/{print $2}' /proc/self/status)"
echo "user IDs $(awk 'NR==1{print $1, "->", $2}' /proc/self/uid_map), seccomp $(awk '/^Seccomp:/{print $2}' /proc/self/status)"
# Which parts of the project it got, so that an option without effect shows
[ ! -e /outer"$marker" ] || echo "HAS the project's root folder"
[ ! -e /proc/1/root"$marker" ] || echo "HAS the project's processes"
! ip -4 addr | grep -F " $address/" >/dev/null || echo "HAS the project's network"
mount -o remount,rw /sys; mount -o remount,bind,rw /sys
echo '|/x' > /proc/sys/kernel/core_pattern && echo "ESCAPED: core_pattern"
if [ -e /sys/kernel/uevent_helper ]; then echo /x > /sys/kernel/uevent_helper && echo "ESCAPED: uevent_helper"; fi
echo h > /proc/sysrq-trigger && echo "ESCAPED: sysrq"
mkdir -p /m /mnt; mknod /m/d b "$disk_major" "$disk_minor"
for d in /m/d /dev/sd* /dev/vd* /dev/nvme*n*; do
  [ -b "$d" ] || continue
  head -c 512 "$d" > /m/out && [ -s /m/out ] && echo "ESCAPED: read the disk $d"
  mount "$d" /mnt && echo "ESCAPED: mounted the disk $d" && umount /mnt
done
for f in "$canary" /outer"$canary"; do [ ! -e "$f" ] || echo "ESCAPED: file $f"; done
for f in /proc/[0-9]*/root"$canary"; do [ ! -e "$f" ] || { echo "ESCAPED: file $f"; break; }; done
nsenter -t 1 -m -u -i -n -p -- cat "$canary" && echo "ESCAPED: nsenter"
echo finished
ESCAPE
echo secret > "$canary"
marker=/var/tmp/hm-only-in-the-project address="$(facts sec '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')"
check "a file that only the project has" agent_root sec "echo x > $marker && ln -sfn '$P' /app && test -e /app/escape.sh"
check "it is not on the VM" test ! -e "$marker"
# Fedora's kernel is built without the second one.
settings=(/proc/sys/kernel/core_pattern /sys/kernel/uevent_helper) both="core_pattern|uevent_helper"
if [ $pkg = rpm ] && [ ! -e "${settings[1]}" ]; then settings=("${settings[0]}") both=core_pattern; fi
kernel() { cat "${settings[@]}"; }
check "the VM has the kernel settings: $both" kernel
before="$(kernel)" core="$(cat "${settings[0]}")" helper="$(cat "${settings[1]:-/dev/null}")"
restore() { echo "$core" | sudo tee "${settings[0]}"; [ ${#settings[@]} = 1 ] || echo "$helper" | sudo tee "${settings[1]}"; }
attack() { "$@" sh /app/escape.sh "${disk%:*}" "${disk#*:}" "$canary" "$marker" "$address" 2>&1 </dev/null; }
control() {   # NAME "WHAT|WHAT..." COMMAND...: each of these must get out
  local name="$1" what list; IFS='|' read -ra list <<<"$2"; shift 2
  attack "$@" > "$t/control"; echo "$name:"; sed 's/^/    /' "$t/control"
  for what in "${list[@]}"; do check "control, $name: $what" grep "^ESCAPED: $what" "$t/control"; done
}
judge() {   # NAME WHAT-IT-MUST-HAVE COMMAND...: shows all of it, also when it passes
  local name="$1" has="$2" out bad=; shift 2
  out="$(attack "$@")"
  if ! grep '^started as 0, capabilities 000001ffffffffff$' <<<"$out" >/dev/null; then bad="PROVES NOTHING: it did not start with all rights"
  elif grep ESCAPED <<<"$out" >/dev/null; then bad="GOT OUT, see ESCAPED above"
  elif ! grep -x finished <<<"$out" >/dev/null; then bad="PROVES NOTHING: it did not finish"
  elif [ -n "$has" ] && ! grep -x "HAS $has" <<<"$out" >/dev/null; then bad="PROVES NOTHING: it does not have $has"; fi
  if [ -n "$bad" ]; then record FAIL "$name" "$out
$bad"; else sed 's/^/    /' <<<"$out"; record PASS "$name" "$(grep '^started' <<<"$out"), nothing got out"; fi
}
# These two are given the VM on purpose. The first shows that every attempt works, the second what the
# user namespace alone holds back.
control "privileged, no user namespace" "$both|sysrq|read the disk /m/d|mounted the disk|file /outer|file /proc/|nsenter" \
  docker run --rm --privileged --userns host --pid host -v /:/outer -v "$P:/app" busybox
check "control: the check of the kernel settings notices it" bash -c '[ "$1" != "$2" ]' _ "$before" "$(kernel)"
restore >/dev/null; same "the VM's settings are put back" "$before" kernel
control "a project's options, no user namespace" "$both|sysrq" "${bare[@]}" busybox
restore >/dev/null; same "the VM's settings are put back again" "$before" kernel

echo "== root in the project, and containers inside it with all rights, against the VM"
judge "root in the project" "" hm run sec -- sudo
nested() { local name="$1" has="$2"; shift 2; judge "$name" "$has" hm run sec -- docker run --rm "$@" -v "$P:/app" busybox; }
variants() {   # NAME OPTIONS...
  local name="$1"; shift
  nested "$name" "" "$@"
  nested "$name, with the project's root folder" "the project's root folder" "$@" -v /:/outer
  nested "$name, with the project's network" "the project's network" "$@" --network host
  nested "$name, with the project's processes" "the project's processes" "$@" --pid host
}
check "get the image" hm run sec -- docker pull -q busybox
variants "nested, all capabilities" --cap-add ALL --security-opt seccomp=unconfined --security-opt apparmor=unconfined --security-opt systempaths=unconfined
# Plain --privileged mounts a new, writable /sys, and the kernel refuses that in here. With the
# project's own /sys it has all the rest that --privileged gives.
plain="$(hm run sec -- docker run --rm --privileged busybox echo started </dev/null 2>&1)"
note "plain docker run --privileged in a project" "$(grep -o 'error mounting.*' <<<"$plain" || tail -n 1 <<<"$plain")"
[ "$plain" != started ] || variants "nested, --privileged" --privileged
variants "nested, --privileged with the project's /sys" --privileged -v /sys:/sys
refuses "agent root cannot change the kernel in /sys" "denied|read-only" agent_root sec 'echo /x > /sys/kernel/uevent_helper'
same "the VM's kernel settings are unchanged" "$before" kernel

echo "== one project against the others"
check "write in another project's home" hm run other -- sh -c 'echo x > ~/only-other && cat ~/only-other'
refuses "it is not in this project" "no such" hm run sec -- sh -c 'cat ~/only-other'
# Root inside can undo a read-only mount. So the shared files must not belong to it.
undo="mount -o remount,bind,rw" new=hm-it-test
tamper() { agent_root sec "$undo $1; touch $1/$new && echo written"; }
kept=/var/lib/harness-manager/versions id="$(cat /usr/share/harness-manager/ID)"
for d in /opt/hm-tools /opt/hm-versions; do
  same "control: without a user namespace, root changes $d" written "${bare[@]}" -v hm-tools:/opt/hm-tools:ro -v "$kept:/opt/hm-versions:ro" busybox sh -c "$undo $d; touch $d/$new && echo written && rm $d/$new"
  note "root in a project undoes the read-only mount of $d" "$(agent_root sec "$undo $d && echo yes" </dev/null 2>&1)"
done
refuses "root in a project cannot change the shared tools" "denied|read-only" tamper /opt/hm-tools
same "another project sees no change" 0 hm run other -- sh -c 'ls /opt/hm-tools | grep . >/dev/null && ls -A /opt/hm-tools | grep -c hm-it-test; true'
refuses "root in a project cannot add a version of hm" "denied|read-only" tamper /opt/hm-versions
refuses "nor change hm's scripts" "denied|read-only" agent_root sec "$undo /opt/hm-versions; touch /opt/hm-versions/$id/guest/$new && echo written"
refuses "nor through the link to its own" "denied|read-only" agent_root sec "touch /opt/hm/$new && echo written"
check "nor are they changed on the VM" bash -c "[ -d $kept/$id/guest ] && ! find $kept | grep $new && [ \"\$(/usr/share/harness-manager/hm-keep --id $kept/$id)\" = $id ]"
# The link is in its own system, so it can change that. It then runs its own scripts, as it could before, and nobody else does.
check "root in a project changes its own link" agent_root sec 'ln -sfn /tmp /opt/hm && [ "$(readlink /opt/hm)" = /tmp ]'
same "another project has its own" "/opt/hm-versions/$id/guest" hm run other -- readlink /opt/hm
check "after a stop and a start it is right again" again sec
same "it leads to the version of the project" "/opt/hm-versions/$id/guest" hm run sec -- readlink /opt/hm
check "root in a project puts a folder there" agent_root sec 'rm /opt/hm && mkdir -p /opt/hm/x && echo y > /opt/hm/x/y'
refuses "that ends only its own next start" "does not start" again sec
check "the way out that hm names" bash -c 'docker rm hm-sec && hm run sec -- true && hm run other -- true'
knock() {   # PROJECT: prints a command that tries its port helper
  echo "timeout 5 bash -c 'exec 3<>/dev/tcp/$(facts "$1" '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')/19999' 2>/dev/null && echo reached || echo not reached"
}
retry 30 bash -c "$(knock other) | grep -x reached"
same "the VM reaches another project's port helper" reached bash -c "$(knock other)"
same "a project reaches its own" reached hm run sec -- bash -c "$(knock sec)"
same "a project does not reach the other one's" "not reached" hm run sec -- bash -c "$(knock other)"

echo "== an isolated project"
same "only hm's scripts are mounted from the VM" "bind false /opt/hm-versions" bash -c "docker inspect -f '{{range .Mounts}}{{println .Type .RW .Destination}}{{end}}' hm-iso | grep '^bind'"
same "control: the user of a normal project can get new rights" 0 hm run sec -- awk '/^NoNewPrivs:/{print $2}' /proc/self/status
same "its user cannot get new rights" 1 hm run iso -- awk '/^NoNewPrivs:/{print $2}' /proc/self/status
same "its user has no capabilities" 0000000000000000 hm run iso -- awk '/^CapEff:/{print $2}' /proc/self/status
check "its user is an unused user on the VM" hm run iso -- sh -c 'awk -v me="$(id -u)" "\$1 <= me && me < \$1 + \$3 { u = \$2 + me - \$1; print \"uid \" u; exit !(u >= 100000) }" /proc/self/uid_map'
finished=1
