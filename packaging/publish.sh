#!/usr/bin/env bash
# Publishes the number in VERSION as a GitHub release. Only CI runs this:
#   packaging/publish.sh --check   are there notes for it, and is it new? Changes nothing
#   packaging/publish.sh DIR       publish the tested files in DIR, made by build-deb.sh
# The release stays a draft until it has all its files. GitHub makes the tag when the
# draft is published, so neither a tag nor "latest" can exist without them. After a
# failure, run it again: it replaces the draft that was left behind.
set -euo pipefail
cd "$(dirname "$0")/.."
die() { echo "$*" >&2; exit 1; }
[ $# = 1 ] || { sed -n '2,7s/^# \{0,1\}//p' "$0" >&2; exit 1; }
repo="${GITHUB_REPOSITORY:?is not set. Only CI publishes; see docs/development.md}"
version="$(cat VERSION)"; tag="v$version"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || die "VERSION must be MAJOR.MINOR.PATCH, not $version"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

awk -v v="$version" '$1=="##"{on=($2==v)} on && $1!="##"' CHANGELOG.md > "$tmp/notes"
grep -q '[^[:space:]]' "$tmp/notes" || die "CHANGELOG.md has nothing under '## $version', the number in VERSION."

# release JQ FIELD [TAG]: a value from that release, or from the latest one. Prints nothing
# if there is no such release. Any other error stops here, because "GitHub is down"
# must not pass for "not released yet".
release() {
  gh release view ${3:+"$3"} --repo "$repo" --json "$2" --jq "$1" 2>"$tmp/error" && return
  grep -q 'release not found' "$tmp/error" || die "Could not ask GitHub about its releases: $(cat "$tmp/error")"
}
tag_commit() { git ls-remote origin "refs/tags/$tag" "refs/tags/$tag^{}" | awk '{c=$1} END{print c}'; }

draft="$(release .isDraft isDraft "$tag")"   # true, false, or empty if there is none
latest="$(release .tagName tagName)"; latest="${latest#v}"
newest="$(printf '%s\n' "$version" "${latest:-0.0.0}" | sort -V | tail -n1)"

if [ "$1" = --check ]; then
  new=false
  if [ "$draft" = false ]; then echo "$tag is already released. This commit is only tested."
  elif [ "$newest" != "$version" ]; then echo "$tag is older than the latest release, v$latest. This commit is only tested."
  else new=true; echo "$tag is not released yet. On main, it is published if every test passes."; fi
  echo "new=$new" >> "${GITHUB_OUTPUT:-/dev/null}"
  exit
fi

dir="$1" commit="$(git rev-parse HEAD)" at="$(tag_commit)"
if [ "$draft" = false ]; then
  # An earlier attempt, or another commit with the same number, was first.
  echo "$tag is already released, from commit $at. Nothing to publish."
  exit
fi
[ "$newest" = "$version" ] || die "v$latest came out while $tag was being tested, so $tag is not published."
[ -z "$at" ] || [ "$at" = "$commit" ] \
  || die "The tag $tag already exists, at $at. The tests passed for $commit. Remove the tag if it is a mistake, or use a new number."
files=("$dir/harness-manager_${version}_all.deb" "$dir/latest/harness-manager.deb" "$dir/latest/SHA256SUMS")
for f in "${files[@]}"; do [ -s "$f" ] || die "$f is missing."; done
(cd "$dir/latest" && sha256sum --check --quiet SHA256SUMS) && cmp "${files[0]}" "${files[1]}" || die "The files in $dir do not belong together."

if [ "$draft" = true ]; then
  echo "Removing the unfinished draft of an earlier attempt"
  gh release delete "$tag" --repo "$repo" --yes
fi
gh release create "$tag" "${files[@]}" --repo "$repo" --draft --target "$commit" --title "$tag" --notes-file "$tmp/notes"
have="$(release '.assets[] | "\(.name) \(.size)"' assets "$tag" | sort)"
want="$(for f in "${files[@]}"; do echo "$(basename "$f") $(stat -c %s "$f")"; done | sort)"
[ "$have" = "$want" ] || die "The draft does not have the right files, so it is not published. It has: $have"
gh release edit "$tag" --repo "$repo" --target "$commit" --draft=false --latest

# GitHub can need a moment before everyone sees it.
for _ in 1 2 3 4 5 6; do
  at="$(tag_commit)"; latest="$(release .tagName tagName)"
  [ "$at" = "$commit" ] && [ "$latest" = "$tag" ] && { echo "$tag is published, from commit $commit."; exit; }
  sleep "${HM_PUBLISH_WAIT:-5}"   # shorter in the tests
done
die "$tag is published, but its tag is at ${at:-no commit} instead of $commit, or the latest release is $latest. Check the releases page."
