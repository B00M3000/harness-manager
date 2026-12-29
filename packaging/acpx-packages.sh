#!/usr/bin/env bash
# Writes the file acpx-packages again, after a change of ACPX_VERSION in the Dockerfile. Needs npm and network.
# It installs nothing: npm only says what belongs to that version of acpx, and which checksums it has.
set -euo pipefail
cd "$(dirname "$0")/.."
version="$(sed -n 's/^ARG ACPX_VERSION=//p' Dockerfile)"
t="$(mktemp -d)"; trap 'rm -rf "$t"' EXIT
(cd "$t" && npm install --package-lock-only --ignore-scripts --no-audit --no-fund --silent "acpx@$version")
python3 - "$t/package-lock.json" "$version" > "$t/list" <<'PY'
import base64, json, sys
print(f"# acpx {sys.argv[2]} and what it needs, for projects without npm. Made by packaging/acpx-packages.sh.")
print("# Folder, package, version, processor, and npm's own SHA-512 (its \"integrity\") in hex.")
for path, p in json.load(open(sys.argv[1]))["packages"].items():
    if not path or "linux" not in p.get("os", ["linux"]) or path.endswith("-musl"):
        continue   # musl is another C library, not that of Debian and Ubuntu
    name = path.rpartition("node_modules/")[2]
    if p["resolved"] != f"https://registry.npmjs.org/{name}/-/{name.rpartition('/')[2]}-{p['version']}.tgz":
        sys.exit(f"{name} is not from npm's registry")
    kind, _, digest = p["integrity"].partition("-")
    if kind != "sha512":
        sys.exit(f"{name} has no SHA-512")
    for cpu in p.get("cpu", ["any"]):
        if cpu in ("any", "x64", "arm64"):
            print(path, name, p["version"], cpu, base64.b64decode(digest).hex())
PY
mv "$t/list" acpx-packages; chmod 644 acpx-packages
echo "acpx-packages: $(grep -vc '^#' acpx-packages) packages"
