#!/usr/bin/env bash
# Starts a release, numbered with semantic versioning (https://semver.org):
#   packaging/release.sh patch     bug fixes only            0.1.0 -> 0.1.1
#   packaging/release.sh minor     new, compatible features  0.1.0 -> 0.2.0
#   packaging/release.sh major     breaking changes          0.1.0 -> 1.0.0
#   packaging/release.sh current   the number already in VERSION, if unreleased
# Before 1.0.0, breaking changes go in a minor release.
# It updates VERSION and CHANGELOG.md, commits, and pushes main with any commits you
# have not pushed yet. GitHub Actions tests that commit. If everything passes, it
# publishes the packages it tested and makes the tag. Do not make the tag yourself.
# Only the newest commit on main is published, so a later push starts the tests over.
# On the branch trial it does the same, and the result is a trial version: hm update and
# the installer do not offer it.
set -euo pipefail
cd "$(dirname "$0")/.."
die() { echo "$*" >&2; exit 1; }
IFS=. read -r major minor patch < VERSION
case "${1:-}" in
  major) major=$((major + 1)) minor=0 patch=0 ;;
  minor) minor=$((minor + 1)) patch=0 ;;
  patch) patch=$((patch + 1)) ;;
  current) ;;
  *) sed -n '2,13s/^# \{0,1\}//p' "$0" >&2; exit 1 ;;
esac
old="$(cat VERSION)" new="$major.$minor.$patch"
actions=https://github.com/B00M3000/harness-manager/actions

branch="$(git branch --show-current)"
case "$branch" in main|trial) ;; *) die "Switch to main first, or to trial for a trial version." ;; esac
[ -z "$(git status --porcelain)" ] || die "Commit or stash your changes first."
git fetch -q --tags origin "$branch"
git merge-base --is-ancestor "origin/$branch" HEAD || die "GitHub has commits that your $branch does not. Pull first."
released() { git rev-parse -q --verify "refs/tags/v$1" >/dev/null; }
! released "$new" || die "v$new is already released. Use patch, minor or major for a new number."
if [ "$branch" = trial ]; then   # the same check as in publish.sh, before the push
  git fetch -q origin main
  git diff --quiet origin/main HEAD -- .github/workflows \
    || die "GitHub publishes a trial only if its workflow files are those of main. Make .github/workflows the same on both, push main, and try again."
fi
# hm ls has to know what projects need for it.
[ ! -f hmlib/changes.py ] || grep -q "^    \"$new\": Change(" hmlib/changes.py \
  || die "hmlib/changes.py does not say what projects need for $new. See \"How a version says what projects need\" in docs/development.md."
v02="$(sed -n 's/^v02=\(.*\)=.*/\1/p' packaging/build-deb.sh)"
if [ -n "$v02" ]; then   # publish.sh would refuse it too, but only after the push
  if released "${v02#v}"; then die "$v02 is released. Write v02=$v02 in packaging/build-deb.sh, commit, and try again."; fi
  die "The package has the scripts of $v02, which is not released yet. Release that first."
fi

# After failed tests, the number has its heading already. Take that out, so that its
# notes and any new ones end up under one heading.
log="$(mktemp)"; trap 'rm -f "$log"' EXIT
awk -v v="$new" '$1=="##" && $2==v {skip=1; next} skip && !NF {skip=0; next} {skip=0} 1' CHANGELOG.md > "$log"
notes="$(sed -n '/^## Unreleased/,/^## [0-9]/p' "$log" | sed '/^## /d')"
grep -q '[^[:space:]]' <<<"$notes" || die "Describe the changes under '## Unreleased' in CHANGELOG.md first."
sed -i "s/^## Unreleased\$/## Unreleased\n\n## $new - $(date +%F)/" "$log"

before="$(git rev-parse HEAD)"
if [ "$old" = "$new" ] && cmp -s "$log" CHANGELOG.md && [ "$before" = "$(git rev-parse "origin/$branch")" ]; then
  die "v$new is on GitHub already, but not released: its tests are running, or one failed. See $actions. Run the failed jobs again there, or push a fix."
fi
if [ "$branch" = trial ]; then echo "Trial version v$new:"; else echo "Release v$new:"; fi; echo "$notes"
if [ "$before" != "$(git rev-parse "origin/$branch")" ]; then echo "Commits that go out with it:"; git --no-pager log --oneline "origin/$branch..HEAD"; echo; fi
[ "$old" = "$new" ] || released "$old" || echo "Careful: v$old is not released. Its tests are running, or one failed. If you go on, it never will be, and its notes are not in those of v$new. To finish that one instead, use: current"
if [ -z "${YES:-}" ]; then read -rp "Push it, and publish it if the tests pass? [y/N]: " reply; [[ "$reply" = [Yy]* ]] || die "Nothing was changed."; fi
# While the question waited, an earlier commit with this number can have been published.
git fetch -q --tags origin "$branch"
! released "$new" || die "v$new was released just now, from an earlier commit. Nothing was changed. Use patch, minor or major for a new number."
echo "$new" > VERSION
cat "$log" > CHANGELOG.md
git diff --quiet || git commit -qam "Release v$new"
git push --no-follow-tags origin "$branch" || die "The push failed, so nothing will be published. To take the release commit back: git reset --keep $before"
cat <<END

v$new is not released yet. GitHub now tests commit $(git rev-parse --short HEAD), and publishes it by itself if every test passes.
Follow it at $actions, or with: gh run list --commit $(git rev-parse HEAD)
If a test fails, nothing is published and there is no tag. Push a fix to $branch; the number stays the same.
Until it is out, any other push to $branch starts the tests over: only the newest commit is published.
To stop it, put the last released number back in VERSION and push $branch before the tests are done.
END
