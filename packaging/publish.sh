#!/usr/bin/env bash
# Publishes the number in VERSION as a GitHub release. Only CI runs this:
#   packaging/publish.sh --check   are there notes for it, and is it new? Changes nothing
#   packaging/publish.sh DIR       publish the tested files in DIR, made by build-deb.sh
# On main it becomes the latest release, which install.sh and hm update take. On the branch
# trial it becomes a pre-release: only who asks for its number gets it, and "latest" stays.
# Only the newest commit on that branch is published. The release stays a draft until it has
# all its files. GitHub makes the tag when the draft is published, so neither a tag nor
# "latest" can exist without them. After a failure, run it again: it starts a new draft.
set -euo pipefail
cd "$(dirname "$0")/.."
die() { echo "$*" >&2; exit 1; }
[ $# = 1 ] || { sed -n '2,10s/^# \{0,1\}//p' "$0" >&2; exit 1; }
repo="${GITHUB_REPOSITORY:?is not set. Only CI publishes; see docs/development.md}"
version="$(cat VERSION)"; tag="v$version" api="repos/$repo/releases"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || die "VERSION must be MAJOR.MINOR.PATCH, not $version"
# Every other branch only checks, and what it says is about main.
branch=main trial=false; if [ "${GITHUB_REF_NAME:-}" = trial ]; then branch=trial trial=true; fi
[ "$1" = --check ] || [ "${GITHUB_REF_NAME:?is not set}" = "$branch" ] || die "Only main and trial are published, not $GITHUB_REF_NAME."
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

awk -v v="$version" '$1=="##"{on=($2==v)} on && $1!="##"' CHANGELOG.md > "$tmp/notes"
grep -q '[^[:space:]]' "$tmp/notes" || die "CHANGELOG.md has nothing under '## $version', the number in VERSION."

# All releases in one request, as "TAG DRAFT ID TRIAL". Any error stops here. Do not use
# 'gh release view': when half of its lookup fails, it says "release not found", and
# "GitHub is down" must not pass for "not released yet". Only writers see drafts.
gh api --paginate "$api?per_page=100" --jq '.[] | "\(.tag_name) \(.draft) \(.id) \(.prerelease)"' > "$tmp/releases" \
  || die "Could not ask GitHub about its releases. Nothing was changed."
released="$(awk -v t="$tag" '$1==t && $2=="false"' "$tmp/releases")"
drafts="$(awk -v t="$tag" '$1==t && $2=="true" {print $3}' "$tmp/releases")"
# A normal release does not wait for a trial with a higher number: 0.2.7 can come after the
# trial 0.3.0. GitHub calls a trial a pre-release and never makes it "latest".
if $trial; then counts='(true|false)'; else counts=false; fi
newest="$({ echo "$version"; sed -nE "s/^v([0-9]+\.[0-9]+\.[0-9]+) false [^ ]+ $counts\$/\1/p" "$tmp/releases"; } | sort -V | tail -n1)"

# The package has the scripts of the newest 0.2. Before that 0.2 is released, build-deb.sh takes them from a commit, for
# the tests. Published, it would claim to have a release that can still change.
v02="$(sed -n 's/^v02=\(.*\)=.*/\1/p' packaging/build-deb.sh)"
need_02() { [ -z "$v02" ] || die "$tag has the scripts of $v02 from a commit, not from its release. Release $v02 first. Then write v02=$v02 in packaging/build-deb.sh and push that."; }
# The token of a workflow may not release a commit with other workflow files than the default branch: GitHub says 403. Only
# trials come from another branch. Without this, that would show after all the tests.
need_workflows() {
  $trial || return 0
  git fetch -q origin main || die "Could not look at main on GitHub. Nothing was changed."
  git diff --quiet FETCH_HEAD HEAD -- .github/workflows \
    || die "GitHub publishes a trial only if its workflow files are those of main, and they differ. Make .github/workflows the same on both, push main, then trial."
}

if [ "$1" = --check ]; then
  new=false
  if [ -n "$released" ]; then echo "$tag is already released. This commit is only tested."
  elif [ "$newest" != "$version" ]; then echo "$tag is older than v$newest, which is released. This commit is only tested."
  else need_02; need_workflows; new=true; echo "$tag is not released yet. If this is the newest commit on $branch, it is published when every test passes."; fi
  echo "new=$new" >> "${GITHUB_OUTPUT:-/dev/null}"
  exit
fi

tag_commit() { git ls-remote origin "refs/tags/$tag" "refs/tags/$tag^{}" | awk '{c=$1} END{print c}'; }
dir="$1"; commit="$(git rev-parse HEAD)"; at="$(tag_commit)"
if [ -n "$released" ] && [ "$at" = "$commit" ]; then
  echo "$tag is already released, from this commit. Nothing to publish."   # by an earlier attempt
  exit
fi
# A later commit can fix this one, or take the number back to stop the release. So this
# one is not published, although it passed. GitHub would also refuse it if the later
# commit changes a workflow.
head="$(git ls-remote origin "refs/heads/$branch" | cut -f1)"
if [ "$head" != "$commit" ]; then
  echo "::notice::$tag is not published from $commit, because it is not the newest commit on $branch. That is ${head:-unknown}, and its own run publishes $tag if VERSION still says so."
  echo "published=false" >> "${GITHUB_OUTPUT:-/dev/null}"
  exit
fi
# Only if this commit was pushed in the seconds in which the earlier one was published.
[ -z "$released" ] || die "$tag is already released, from ${at:-a commit without a tag}. This commit, $commit, is NOT in it. Move its notes back under '## Unreleased' and release it with a new number."
need_02; need_workflows
[ "$newest" = "$version" ] || die "v$newest came out while $tag was being tested, so $tag is not published."
[ -z "$at" ] || [ "$at" = "$commit" ] \
  || die "The tag $tag already exists, at $at. The tests passed for $commit. Remove the tag if it is a mistake, or use a new number."
files=("$dir/harness-manager_${version}_all.deb" "$dir/latest/harness-manager.deb" "$dir/harness-manager-$version-1.noarch.rpm" "$dir/latest/harness-manager.rpm" "$dir/latest/SHA256SUMS")
for f in "${files[@]}"; do [ -s "$f" ] || die "$f is missing."; done
for f in "${files[@]:0:4}"; do   # only the line of harness-manager.deb is not a comment; see build-deb.sh
  sed 's/^# //' "$dir/latest/SHA256SUMS" | grep -xF "$(sha256sum < "$f" | cut -d' ' -f1)  $(basename "$f")" >/dev/null || die "The files in $dir do not belong together."
done
cmp "${files[0]}" "${files[1]}" && cmp "${files[2]}" "${files[3]}" || die "The files in $dir do not belong together."

# GitHub can need a moment before it shows what was just done.
wait_for() { for _ in 1 2 3 4 5 6; do "$@" && return; sleep "${HM_PUBLISH_WAIT:-5}"; done; return 1; }   # shorter in the tests
has_files() { have="$(gh api "$api/$id" --jq '.assets[] | "\(.name) \(.digest)"' | sort)" && [ "$have" = "$want" ]; }
is_out() { at="$(tag_commit)" && latest="$(gh api "$api/latest" --jq .tag_name)" && [ "$at" = "$commit" ] && [ "$latest" = "$want_latest" ]; }
want_latest="$tag"; if $trial; then want_latest="$(gh api "$api/latest" --jq .tag_name)" || die "Could not ask GitHub for the latest release. Nothing was changed."; fi

for id in $drafts; do echo "Removing the unfinished draft $id of an earlier attempt"; gh api -X DELETE "$api/$id"; done
# From here on use the draft's own number: two drafts can have the same tag.
id="$(gh api "$api" -f tag_name="$tag" -f target_commitish="$commit" -f name="$tag" -F body=@"$tmp/notes" -F draft=true -F prerelease=$trial --jq .id)"
gh release upload "$tag" "${files[@]}" --repo "$repo"
want="$(for f in "${files[@]}"; do echo "$(basename "$f") sha256:$(sha256sum < "$f" | cut -d' ' -f1)"; done | sort)"
wait_for has_files || die "The draft does not have the right files, so it is not published. It has: $have"
# Without tag_name, GitHub would take the tag off the draft.
gh api -X PATCH "$api/$id" -f tag_name="$tag" -f target_commitish="$commit" -F draft=false -F prerelease=$trial -f make_latest="$($trial && echo false || echo true)" --jq .html_url
wait_for is_out || die "$tag is published, but its tag is at ${at:-no commit} instead of $commit, or the latest release is ${latest:-unknown} instead of $want_latest. Check the releases page."
echo "$tag is published, from commit $commit.$(! $trial || echo " It is a trial version: $want_latest is still the latest release.")"
