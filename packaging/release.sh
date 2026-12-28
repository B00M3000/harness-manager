#!/usr/bin/env bash
# Publishes a release, numbered with semantic versioning (https://semver.org):
#   packaging/release.sh patch     bug fixes only            0.1.0 -> 0.1.1
#   packaging/release.sh minor     new, compatible features  0.1.0 -> 0.2.0
#   packaging/release.sh major     breaking changes          0.1.0 -> 1.0.0
#   packaging/release.sh current   the number already in VERSION, if unreleased
# Before 1.0.0, breaking changes go in a minor release.
# It updates VERSION and CHANGELOG.md, commits, tags and pushes. GitHub Actions
# then tests the tag and publishes the .deb.
set -euo pipefail
cd "$(dirname "$0")/.."
die() { echo "$*" >&2; exit 1; }
IFS=. read -r major minor patch < VERSION
case "${1:-}" in
  major) major=$((major + 1)) minor=0 patch=0 ;;
  minor) minor=$((minor + 1)) patch=0 ;;
  patch) patch=$((patch + 1)) ;;
  current) ;;
  *) sed -n '2,9s/^# \{0,1\}//p' "$0" >&2; exit 1 ;;
esac
new="$major.$minor.$patch"

[ "$(git branch --show-current)" = main ] || die "Switch to main first."
[ -z "$(git status --porcelain)" ] || die "Commit or stash your changes first."
git fetch -q --tags origin main
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || die "main differs from GitHub. Pull or push first."
! git rev-parse -q --verify "refs/tags/v$new" >/dev/null || die "v$new is already released."
notes="$(sed -n '/^## Unreleased/,/^## [0-9]/p' CHANGELOG.md | sed '/^## /d')"
grep -q '[^[:space:]]' <<<"$notes" || die "Describe the changes under '## Unreleased' in CHANGELOG.md first."

echo "Release v$new:"; echo "$notes"
if [ -z "${YES:-}" ]; then read -rp "Publish it? [y/N]: " reply; [[ "$reply" = [Yy]* ]] || die "Nothing was changed."; fi
echo "$new" > VERSION
sed -i "s/^## Unreleased\$/## Unreleased\n\n## $new - $(date +%F)/" CHANGELOG.md
git commit -qam "Release v$new"
git tag -a "v$new" -m "v$new"
git push --atomic origin main "v$new"
