#!/usr/bin/env bash
# Starts an official Fedora Cloud image in a virtual machine and runs the parts of
# fedora-test.sh in it, one after the other, as an ordinary user with sudo. The part
# "old" installs hm 0.2 and must come first; "new" updates it to this checkout:
#   packaging/fedora-vm.sh RELEASE DOCKER PART...
# RELEASE is a release and compose, such as 45-1.4. DOCKER is ce (what "hm setup" installs),
# ce-selinux (the same, with Docker's SELinux support on) or moby (Fedora's own package).
# "reboot" as a PART restarts the machine. "it WORD..." as one PART runs packaging/it.sh there, and needs no "old".
# A failed part does not stop the later ones.
# Needs KVM, qemu, cloud-image-utils, gpgv and what build-deb.sh needs. Made for a throwaway CI machine.
set -euo pipefail
cd "$(dirname "$0")/.."
[ $# -ge 3 ] || { sed -n '2,10s/^# *//p' "$0" >&2; exit 1; }
release="$1" docker="$2"; shift 2
work="${VM_DIR:-$(mktemp -d)}"; mkdir -p "$work"
file="Fedora-Cloud-Base-Generic-$release.x86_64.qcow2" sums="Fedora-Cloud-$release-x86_64-CHECKSUM"
path="fedora/linux/releases/${release%%-*}/Cloud/x86_64/images"

packaging/install-test.sh --releases   # first, because it fails faster
echo "== the image, checked against Fedora's signed list"
get() { curl -fsSL --retry 5 --retry-all-errors --connect-timeout 20 "$@"; }
get -o "$work/fedora.gpg" https://fedoraproject.org/fedora.gpg
get -o "$work/$sums" "https://dl.fedoraproject.org/pub/$path/$sums"
gpgv --keyring "$work/fedora.gpg" "$work/$sums"
get -o "$work/$file" "https://download.fedoraproject.org/pub/$path/$file"
(cd "$work" && sha256sum --check --ignore-missing "$sums" 2>/dev/null | tee ok && grep -qxF "$file: OK" ok)

echo "== the machine"
ssh-keygen -q -t ed25519 -N '' -f "$work/key"
cat > "$work/user-data" <<S
#cloud-config
users:
  - name: tester
    groups: [wheel]
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    ssh_authorized_keys: ["$(cat "$work/key.pub")"]
S
printf 'instance-id: hm\nlocal-hostname: hm-test\n' > "$work/meta-data"
cloud-localds "$work/seed.img" "$work/user-data" "$work/meta-data"
qemu-img create -q -f qcow2 -b "$work/$file" -F qcow2 "$work/disk.qcow2" 60G
# cache=unsafe: do not wait for the disk, as the machine is thrown away.
# 3456 and 3457 show from outside what a port of a project looks like.
qemu-system-x86_64 -enable-kvm -cpu host -smp "$(nproc)" -m 11G -display none -serial "file:$work/console" \
  -drive "file=$work/disk.qcow2,if=virtio,discard=unmap,cache=unsafe" -drive "file=$work/seed.img,if=virtio,format=raw" \
  -nic user,model=virtio,hostfwd=tcp:127.0.0.1:2222-:22,hostfwd=tcp:127.0.0.1:3456-:3456,hostfwd=tcp:127.0.0.1:3457-:3457,hostfwd=tcp:127.0.0.1:8301-:8301 &
vm=$!; trap 'kill $vm 2>/dev/null || true' EXIT
vm() { ssh -q -i "$work/key" -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
  -o ConnectTimeout=5 -o ServerAliveInterval=15 -o ServerAliveCountMax=8 tester@127.0.0.1 "$@"; }
boot_id() { vm cat /proc/sys/kernel/random/boot_id </dev/null 2>/dev/null; }
wait_up() {   # OLD_BOOT_ID
  local now; for _ in $(seq 100); do
    now="$(boot_id || true)"; [ -n "$now" ] && [ "$now" != "$1" ] && return; sleep 3
  done
  echo "FAILED: the machine did not start"; tail -60 "$work/console"; exit 1
}
wait_up none
vm 'cloud-init status --wait' </dev/null || true
tar -c --exclude=./.git . | vm 'mkdir harness-manager && tar -x -C harness-manager'

results=() bad=0
part() {
  local rc=0; echo; echo "===== $1"
  vm env DOCKER_KIND="$docker" harness-manager/packaging/fedora-test.sh "$1" </dev/null || rc=$?   # ssh makes words of it
  if [ "$1" = port ] && [ $rc = 0 ]; then outside || rc=1; fi
  if [ "$1" = newport ] && [ $rc = 0 ]; then outside_new || rc=1; fi
  echo "--- SELinux denials during $1"
  vm harness-manager/packaging/fedora-test.sh denials </dev/null || rc=1
  [ $rc = 0 ] && results+=("ok      $1") || { results+=("FAILED  $1"); bad=1; }
}
outside() {
  [ "$(curl -fsS --max-time 10 http://127.0.0.1:3457/hello)" = "from the project" ] || { echo "FAILED: the open port is closed from outside"; return 1; }
  echo "from outside the machine: port 3457 answers"
  if curl -fsS --max-time 10 http://127.0.0.1:3456/hello 2>/dev/null; then echo "FAILED: the port for this machine only is open from outside"; return 1; fi
  echo "from outside the machine: port 3456 (this machine only) does not answer"
}
outside_new() {   # firewalld counts for a port of a new project. Docker's own rules, for the old ones, go around it
  if curl -fsS --max-time 10 http://127.0.0.1:8301/hello 2>/dev/null; then echo "FAILED: firewalld does not count for a new project"; return 1; fi
  echo "from outside the machine: port 8301 of the new project does not answer"
  vm sudo firewall-cmd --add-port=8301/tcp </dev/null
  [ "$(curl -fsS --max-time 10 http://127.0.0.1:8301/hello)" = "from the new project" ] || { echo "FAILED: also not when firewalld lets it through"; return 1; }
  echo "after firewall-cmd --add-port it answers"
  vm sudo firewall-cmd --remove-port=8301/tcp </dev/null
}
case "$1" in old) part prepare ;; *) part "prepare docker-group" ;; esac
for p in "$@"; do
  if [ "$p" = reboot ]; then
    echo; echo "===== reboot"; old="$(boot_id)"; vm sudo systemctl reboot </dev/null || true; wait_up "$old"
  else part "$p"; fi
done
echo; echo "Fedora $release, Docker: $docker"; printf '%s\n' "${results[@]}"
exit $bad
