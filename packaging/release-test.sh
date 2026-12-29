#!/usr/bin/env bash
# Tests release.sh and publish.sh with throwaway repositories and a stand-in for gh.
# Needs only git. Nothing reaches GitHub.
set -euo pipefail
cd "$(dirname "$0")/.."
src="$PWD" t="$(mktemp -d)"; trap 'rm -rf "$t"' EXIT
fail() { echo "FAILED: $1" >&2; [ ! -s "$t/out" ] || sed 's/^/  /' "$t/out" >&2; exit 1; }
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.com
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.com GITHUB_REPOSITORY=example/repo GITHUB_REF_NAME=main HM_PUBLISH_WAIT=0 YES=1
export PATH="$t/bin:$PATH" GH_STATE="$t/github" ORIGIN="$t/origin.git"
unset GITHUB_OUTPUT GH_FAIL GH_READ_ONLY

# The stand-in keeps GitHub's rules: a draft has no tag and only writers see it, two drafts
# can have the same tag, publishing makes the tag at the draft's commit unless the tag
# exists, and "latest" is never a draft. Every release is a folder, named by its number.
# It does not run the --jq filters. It answers what they make of GitHub's reply, and says
# whether a release is a trial (a pre-release) only if the filter asks.
mkdir "$t/bin"; cat > "$t/bin/gh" <<'S'
#!/usr/bin/env bash
set -euo pipefail
fail() { echo "$1" >&2; exit 1; }
broken() { [ "${GH_FAIL:-}" = "$1" ]; }
g="$GH_STATE" api=repos/example/repo/releases method='' path='' fields='' tag='' filter='' files=()
visible() { [ -d "$g/$1" ] && { [ -z "${GH_READ_ONLY:-}" ] || [ "$(cat "$g/$1/draft")" = false ]; }; }
field() { sed -n "s/^$1=//p" <<<"$fields"; }
case "$1 ${2:-}" in
"release upload")   # finds the release by its tag; if there are two, the oldest
  shift 2; while [ $# -gt 0 ]; do case "$1" in --repo) shift ;; -*) fail "unexpected: $1" ;; *) if [ -z "$tag" ]; then tag="$1"; else files+=("$1"); fi ;; esac; shift; done
  echo upload >> "$g/calls"
  ! broken lookup || fail "release not found"
  id="$(grep -lx "$tag" "$g"/*/tag | sort -V | sed -n 1p)"; [ -n "$id" ] || fail "release not found"; id="$(dirname "$id")"
  for f in "${files[@]}"; do cp "$f" "$id/files/"; ! broken upload || fail "HTTP 502"; done
  ! broken swap || for f in "$id"/files/*.deb; do tr a-f b-g < "$f" > "$g/x"; mv "$g/x" "$f"; done   # other content, same size
  exit ;;
"api "*) shift ;;
*) fail "unexpected: gh $*" ;;
esac
while [ $# -gt 0 ]; do
  case "$1" in
    --paginate) ;;
    --jq) filter="$2"; shift ;;
    -X) method="$2"; shift ;;
    -F) case "$2" in draft=*|prerelease=*) fields+="$2"$'\n' ;; body=@*) cp "${2#body=@}" "$g/body" ;; *) fail "should be text: $2" ;; esac; shift ;;
    -f) case "$2" in draft=*|prerelease=*) fail "should not be text: $2" ;; *) fields+="$2"$'\n' ;; esac; shift ;;
    -*) fail "unexpected: gh api $1" ;;
    *) path="$1" ;;
  esac
  shift
done
[ -n "$method" ] || { method=GET; [ -z "$fields" ] || method=POST; }
[ "$method" = GET ] || echo "$method" >> "$g/calls"
id="${path#"$api/"}"
case "$method $path" in
"GET $api?per_page=100")
  ! broken list || { echo '{"message":"Bad Gateway"}'; fail "HTTP 502"; }
  for r in $(cd "$g" && ls -d [0-9]* | sort -rn); do ! visible "$r" || echo "$(cat "$g/$r/tag") $(cat "$g/$r/draft") $r$([[ "$filter" != *'(.prerelease)'* ]] || echo " $(cat "$g/$r/trial")")"; done ;;
"GET $api/latest") cat "$g/latest" ;;
"GET $api/"*) visible "$id" || fail "HTTP 404"; for f in "$g/$id"/files/*; do echo "$(basename "$f") sha256:$(sha256sum < "$f" | cut -d' ' -f1)"; done ;;
"POST $api")
  ! broken create || fail "HTTP 502"
  [ "$(field draft)" = true ] || fail "not made as a draft"
  may-release "$(field target_commitish)"
  id="$(($(cd "$g" && ls -d [0-9]* | sort -n | tail -n1) + 1))"; mkdir -p "$g/$id/files"; mv "$g/body" "$g/$id/notes"
  field tag_name > "$g/$id/tag"; echo true > "$g/$id/draft"; field prerelease > "$g/$id/trial"; echo "$id" ;;
"PATCH $api/"*)
  ! broken publish || fail "HTTP 502"
  visible "$id" || fail "HTTP 404"; case "$(field draft) $(field prerelease) $(field make_latest)" in "false false true"|"false true false") ;; *) fail "odd fields: $fields" ;; esac
  tag="$(field tag_name)"; [ -n "$tag" ] || fail "the draft lost its tag"
  may-release "$(field target_commitish)"
  echo "$tag" > "$g/$id/tag"; echo false > "$g/$id/draft"; field prerelease > "$g/$id/trial"
  [ "$(field make_latest)" = false ] || echo "$tag" > "$g/latest"
  git -C "$ORIGIN" rev-parse -q --verify "refs/tags/$tag" >/dev/null || git -C "$ORIGIN" tag "$tag" "$(field target_commitish)"
  ! broken answer || fail "connection lost" ;;
"DELETE $api/"*) visible "$id" || fail "HTTP 404"; rm -r "${g:?}/$id" ;;
*) fail "unexpected: gh api $method $path" ;;
esac
S
chmod +x "$t/bin/gh"
# GitHub's rule for the token of a workflow, from its description of "Create a release" and "Update a release": the commit
# may not add or change a workflow file, compared with the default branch.
cat > "$t/bin/may-release" <<'S'
#!/usr/bin/env bash
git -C "$ORIGIN" diff --quiet --diff-filter=AM main "$1" -- .github/workflows || { echo "HTTP 403: Resource not accessible by integration" >&2; exit 1; }
S
chmod +x "$t/bin/may-release"

on_gh() { mkdir -p "$GH_STATE/$1/files"; echo "$2" > "$GH_STATE/$1/tag"; echo "$3" > "$GH_STATE/$1/draft"; echo "${4:-false}" > "$GH_STATE/$1/trial"; }   # NUMBER TAG DRAFT [TRIAL]
fresh() {   # a repository on GitHub with 0.1.0 released, and a clone of it, which is the current folder
  cd "$t"; rm -rf origin.git work github; on_gh 1 v0.1.0 false; echo v0.1.0 > github/latest
  git init -q --bare -b main origin.git; git clone -q origin.git work 2>/dev/null; cd work; git checkout -q -B main
  mkdir packaging; cp "$src"/packaging/{release,publish}.sh packaging/; echo v02=v0.0.9 > packaging/build-deb.sh; echo dist > .gitignore; echo 0.1.0 > VERSION
  printf '# Changelog\n\nIntro.\n\n## Unreleased\n\n## 0.1.0 - 2020-01-01\n\n- first\n' > CHANGELOG.md
  git add .; git commit -qm start; git tag -a v0.1.0 -m v0.1.0; git push -q origin main v0.1.0
}
note() { sed -i "s/^## Unreleased\$/## Unreleased\n\n- $1/" CHANGELOG.md; git commit -qam "$1"; }
build() {   # what build-deb.sh leaves, different for every commit
  local v; v="$(cat VERSION)"; rm -rf dist; mkdir -p dist/latest
  echo "$v from $(git rev-parse HEAD)" > "dist/harness-manager_${v}_all.deb"; cp "dist/harness-manager_${v}_all.deb" dist/latest/harness-manager.deb
  echo "rpm $v from $(git rev-parse HEAD)" > "dist/harness-manager-$v-1.noarch.rpm"; cp "dist/harness-manager-$v-1.noarch.rpm" dist/latest/harness-manager.rpm
  (cd dist/latest && sha256sum harness-manager.deb && sha256sum harness-manager.rpm | sed 's/^/# /') > dist/latest/SHA256SUMS
  (cd dist && sha256sum ./*.deb ./*.rpm | sed 's/^/# /; s/ \.\// /') >> dist/latest/SHA256SUMS
}
works() { local text="$1"; shift; "$@" > "$t/out" 2>&1 </dev/null || fail "'$*' failed"; grep -qF -- "$text" "$t/out" || fail "'$*' did not say: $text"; }
refuses() { local text="$1"; shift; if "$@" > "$t/out" 2>&1 </dev/null; then fail "'$*' should have failed"; fi; grep -qF -- "$text" "$t/out" || fail "'$*' did not say: $text"; }
is() { : > "$t/out"; [ "$2" = "$3" ] || fail "$1: '$2' instead of '$3'"; }
on_github() { git -C "$ORIGIN" rev-parse -q --verify "$1^{commit}" || echo none; }
new() { : > "$t/gho"; GITHUB_OUTPUT="$t/gho" GH_READ_ONLY=1 packaging/publish.sh --check > "$t/out" 2>&1 || fail "publish.sh --check"; cat "$t/gho"; }
nothing_published() { is "tag $1" "$(on_github "$1")" none; is latest "$(cat "$GH_STATE/latest")" v0.1.0; }
published() {   # TAG COMMIT: from this commit, with exactly its own files, and nothing else has this tag
  r="$(dirname "$(grep -lx "$1" "$GH_STATE"/*/tag)")"; is "releases and drafts for $1" "$(wc -l <<<"$r")" 1
  is "$1 draft" "$(cat "$r/draft")" false; is "$1 commit" "$(on_github "$1")" "$2"; is latest "$(cat "$GH_STATE/latest")" "$1"
  is "$1 files" "$(LC_ALL=C ls "$r/files" | tr '\n' ' ')" "SHA256SUMS harness-manager-${1#v}-1.noarch.rpm harness-manager.deb harness-manager.rpm harness-manager_${1#v}_all.deb "
  (cd "$r/files" && sha256sum --check --quiet SHA256SUMS && grep -q "$2" harness-manager.deb && cmp harness-manager.deb harness-manager_*) || fail "$1 has mixed files"
}

# release.sh: the change and the number go out in one push, without a tag.
fresh; note "a change"; start="$(on_github main)"
works "not released yet" packaging/release.sh patch
grep -q 'a change$' "$t/out" || fail "the commits that go out were not listed"
is VERSION "$(cat VERSION)" 0.1.1; is "main on GitHub" "$(on_github main)" "$(git rev-parse HEAD)"
is commits "$(git rev-list --count "$start..HEAD")" 2; is tags "$(git tag; git -C "$ORIGIN" tag)" "$(printf 'v0.1.0\nv0.1.0')"
is changelog "$(sed -n '5,9p' CHANGELOG.md)" "$(printf '## Unreleased\n\n## 0.1.1 - %s\n\n- a change' "$(date +%F)")"
refuses "on GitHub already, but not released" packaging/release.sh current
# A test failed: the fix goes under the same number and heading.
note "a fix"; works "v0.1.1 is not released yet" packaging/release.sh current
is headings "$(grep '^## ' CHANGELOG.md | cut -d' ' -f2 | tr '\n' ' ')" "Unreleased 0.1.1 0.1.0 "
is notes "$(grep '^- ' CHANGELOG.md | tr '\n' ' ')" "- a fix - a change - first "
note "a feature"; works "Careful: v0.1.1 is not released" packaging/release.sh minor; is VERSION "$(cat VERSION)" 0.2.0
# The number is released from an earlier commit while the question waits for an answer.
fresh; note "a change"; packaging/release.sh patch >/dev/null 2>&1; note "a fix"; before="$(git rev-parse HEAD)"; : > "$t/out"
if YES='' packaging/release.sh current > "$t/out" 2>&1 < <(
  for _ in {1..100}; do ! grep -q '^Release v' "$t/out" || break; sleep 0.1; done
  git -C "$ORIGIN" tag v0.1.1 main; echo y); then fail "pushed a fix for a number that is out"; fi
grep -q 'released just now' "$t/out" || fail "did not see that the number is out"
is "commit after that" "$(git rev-parse HEAD) $(cat VERSION)" "$before 0.1.1"
fresh; refuses "Describe the changes" packaging/release.sh patch
refuses "already released" packaging/release.sh current
note "a change"; echo x > stray; refuses "Commit or stash" packaging/release.sh patch; rm stray
git checkout -q -b other; refuses "Switch to main" packaging/release.sh patch; git checkout -q main
before="$(git rev-parse HEAD)"; YES='' refuses "" packaging/release.sh patch; is "commit without a yes" "$(git rev-parse HEAD)" "$before"
printf '#!/bin/sh\nexit 1\n' > "$ORIGIN/hooks/pre-receive"; chmod +x "$ORIGIN/hooks/pre-receive"
refuses "git reset --keep $before" packaging/release.sh patch; git reset -q --keep "$before"; rm "$ORIGIN/hooks/pre-receive"
git clone -q "$ORIGIN" "$t/else"; (cd "$t/else"; note "someone else's"; git push -q origin main); rm -rf "$t/else"
refuses "Pull first" packaging/release.sh patch   # diverged
git reset -q --hard origin/main~1; refuses "Pull first" packaging/release.sh patch   # behind
is VERSION "$(cat VERSION)" 0.1.0

# hm ls has to know what projects need for a new version. 0.2 has no such file.
fresh; mkdir hmlib; printf 'CHANGES = {\n    "0.1.0": Change(LIVE),\n}\n' > hmlib/changes.py; git add .; note "a change"
refuses "does not say what projects need for 0.1.1" packaging/release.sh patch; is VERSION "$(cat VERSION)" 0.1.0
sed -i 's/^}/    "0.1.1": Change(LIVE),\n}/' hmlib/changes.py; git commit -qam line; works "not released yet" packaging/release.sh patch

# The workflow publishes from main and trial only, and only that job can write.
yml="$src/.github/workflows/next.yml"
is "jobs limited to these" "$(grep -cF "    if: github.event_name == 'push' && (github.ref == 'refs/heads/main' || github.ref == 'refs/heads/trial') &&" "$yml")" 1; is "jobs that can write" "$(grep -c ': write' "$yml")" 1
# It waits for every other job.
is "jobs before release" "$(sed -n 's/^    needs: \[\(.*\)\]$/\1/p' "$yml" | tr -d ' ' | tr , '\n' | sort)" \
  "$(sed -n '/^jobs:/,$s/^  \([a-z][a-z-]*\):$/\1/p' "$yml" | grep -vx release | sort)"

# publish.sh --check
fresh; is "new for a released number" "$(new)" new=false
echo 0.1.1 > VERSION; refuses "nothing under '## 0.1.1'" packaging/publish.sh --check
git checkout -q VERSION; note "a change"; packaging/release.sh patch >/dev/null 2>&1
is "new for a new number" "$(new)" new=true
GH_FAIL=list refuses "Could not ask GitHub" packaging/publish.sh --check
on_gh 2 v0.10.0 true; works "is not released yet" packaging/publish.sh --check   # a newer number, but only a draft
on_gh 2 v0.10.0 false; is "new for an old number" "$(new)" new=false
build; refuses "v0.10.0 came out while" packaging/publish.sh dist; is "tag" "$(on_github v0.1.1)" none

# A trial with a higher number, made from another branch, is on GitHub. main goes on with lower
# numbers, and they become the latest release. Only the trial's own number is taken.
fresh; git tag v0.2.0; git push -q origin v0.2.0; git tag -d v0.2.0 >/dev/null; on_gh 2 v0.2.0 false true; on_gh 3 v0.3.0 true true
is "new for a released number next to a trial" "$(new)" new=false
note "a change"; works "v0.1.1 is not released yet" packaging/release.sh patch; is "new next to a trial" "$(new)" new=true
build; works "is published" packaging/publish.sh dist; published v0.1.1 "$(git rev-parse HEAD)"; is "new once released" "$(new)" new=false
note "more"; packaging/release.sh patch >/dev/null 2>&1; build; on_gh 5 v0.2.1 false true   # another trial during the tests
works "is published" packaging/publish.sh dist; published v0.1.2 "$(git rev-parse HEAD)"
note "a feature"; before="$(git rev-parse HEAD)"; refuses "v0.2.0 is already released" packaging/release.sh minor
is "commit after that" "$(git rev-parse HEAD) $(cat VERSION)" "$before 0.1.2"
printf '\n## 0.2.0 - 2020-01-01\n\n- by hand\n' >> CHANGELOG.md; echo 0.2.0 > VERSION; git commit -qam "by hand"; git push -q origin main; build
is "new for a trial's number" "$(new)" new=false; refuses "v0.2.0 is already released" packaging/publish.sh dist; is latest "$(cat "$GH_STATE/latest")" v0.1.2
# A normal release with a higher number still counts, also with trials around it.
on_gh 9 v0.10.0 false; echo 0.1.3 > VERSION; sed -i 's/^## 0.2.0 /## 0.1.3 /' CHANGELOG.md; git commit -qam "by hand"; git push -q origin main; build
works "v0.1.3 is older than v0.10.0" packaging/publish.sh --check; refuses "v0.10.0 came out while" packaging/publish.sh dist

# publish.sh DIR, and again after each kind of failure
start_release() { fresh; note "a change"; packaging/release.sh patch >/dev/null 2>&1; build; commit="$(git rev-parse HEAD)"; }
start_release; works "is published" packaging/publish.sh dist; published v0.1.1 "$commit"
is "release notes" "$(grep . "$r/notes")" "- a change"
is "steps" "$(tr '\n' ' ' < "$GH_STATE/calls")" "POST upload PATCH "
grep -q '^## 0.1.1 ' <<<"$(git -C "$ORIGIN" show v0.1.1:CHANGELOG.md)" || fail "no changelog entry at the tag"
is "new once released" "$(new)" new=false
works "already released, from this commit" packaging/publish.sh dist   # run again after it was published
# The next commit was pushed while that happened. It must not look released, and it
# does not touch what the first one published. The first can still run again.
first="$commit"; note "too late"; git push -q origin main; build
refuses "is NOT in it" packaging/publish.sh dist; published v0.1.1 "$first"
git checkout -q "$first"; build; works "already released, from this commit" packaging/publish.sh dist; git checkout -q main

# A trial version comes from its own branch. It never becomes the latest release, and main goes on with lower numbers.
on_trial() { git checkout -q "$1"; export GITHUB_REF_NAME="$1"; }
fresh; git checkout -q -b trial; git push -q origin trial; on_trial trial; note "a trial"
works "Trial version v0.2.0" packaging/release.sh minor; build; commit="$(git rev-parse HEAD)"
is "main on GitHub" "$(on_github main)" "$(git rev-parse v0.1.0^{commit})"; is "new on trial" "$(new)" new=true
works "It is a trial version: v0.1.0 is still the latest" packaging/publish.sh dist
r="$(dirname "$(grep -lx v0.2.0 "$GH_STATE"/*/tag)")"
is "trial" "$(cat "$r/draft" "$r/trial" "$GH_STATE/latest" | xargs) $(on_github v0.2.0)" "false true v0.1.0 $commit"
works "already released, from this commit" packaging/publish.sh dist
note "more"; packaging/release.sh patch >/dev/null 2>&1; is "a second trial" "$(cat VERSION) $(new)" "0.2.1 new=true"
on_trial main; note "a fix"; packaging/release.sh patch >/dev/null 2>&1; is "main after a trial" "$(cat VERSION) $(new)" "0.1.1 new=true"
build; works "v0.1.1 is published" packaging/publish.sh dist; is latest "$(cat "$GH_STATE/latest")" v0.1.1
on_trial trial; build; works "v0.1.1 is still the latest" packaging/publish.sh dist; is latest "$(cat "$GH_STATE/latest")" v0.1.1
on_trial main; GITHUB_REF_NAME=redesign refuses "Only main and trial" packaging/publish.sh dist

# GitHub refuses a trial whose workflow files are not those of main. That is said before the tests, not after them.
workflow() { mkdir -p .github/workflows; echo "$2" > ".github/workflows/$1.yml"; git add .github; git commit -qm "workflow $1: $2"; }
fresh; git checkout -q -b trial; git push -q origin trial; on_trial trial; workflow next "tests of 0.3"; note "a trial"; before="$(git rev-parse HEAD)"
refuses "GitHub publishes a trial only if its workflow files are those of main" packaging/release.sh minor
is "commit after that" "$(git rev-parse HEAD) $(cat VERSION) $(on_github trial)" "$before 0.1.0 $(git rev-parse v0.1.0^{commit})"
sed -i 's/^## Unreleased$/&\n\n## 0.2.0 - 2030-01-01/' CHANGELOG.md; echo 0.2.0 > VERSION; git commit -qam "by hand"; git push -q origin trial; build
refuses "only if its workflow files are those of main" packaging/publish.sh --check
refuses "only if its workflow files are those of main" packaging/publish.sh dist; nothing_published v0.2.0
is "drafts" "$(ls "$GH_STATE" | grep -c '^[0-9]')" 1; git reset -q --hard "$before"; git push -q -f origin trial
on_trial main; workflow next "tests of 0.3"; git push -q origin main; on_trial trial
works "Trial version v0.2.0" packaging/release.sh minor; is "new with the same files" "$(new)" new=true; build
# As in CI: a clone with only this commit. And main changes while the tests run.
git clone -q --depth 1 -b trial "file://$ORIGIN" "$t/ci"; cp -r dist "$t/ci/"; git -C "$t/work" checkout -q main; workflow next "changed"; git push -q origin main
cd "$t/ci"; refuses "only if its workflow files are those of main" packaging/publish.sh dist; nothing_published v0.2.0
cd "$t/work"; git revert --no-edit HEAD >/dev/null; git push -q origin main; cd "$t/ci"; works "It is a trial version" packaging/publish.sh dist
cd "$t/work"; rm -rf "$t/ci"; on_trial main

# The first trial, with its real numbers: the branch is from before 0.2.5 and 0.2.6 came out on main.
fresh; echo 0.2.4 > VERSION; sed -i 's/^## 0.1.0 /## 0.2.4 /' CHANGELOG.md; git commit -qam "0.2.4"; git push -q origin main; on_gh 2 v0.2.4 false; git checkout -q -b trial; note "all new"; git push -q origin trial; git checkout -q main
for v in 0.2.5 0.2.6; do note "in $v"; packaging/release.sh patch >/dev/null 2>&1; build; works "v$v is published" packaging/publish.sh dist; done; published v0.2.6 "$(git rev-parse HEAD)"
on_trial trial
# It took the scripts of 0.2.6 from a commit until now. The number does not even go out like that, and CI stops before its tests.
echo "v02=v0.2.6=$(git rev-parse main)" > packaging/build-deb.sh; git commit -qam "scripts from a commit"; before="$(git rev-parse HEAD)"
refuses "Write v02=v0.2.6 in packaging/build-deb.sh" packaging/release.sh minor; is "commit after that" "$(git rev-parse HEAD) $(cat VERSION)" "$before 0.2.4"
is "new, but only tested" "$(new)" new=false
echo "v02=v0.2.9=$before" > packaging/build-deb.sh; git commit -qam "one that is not out"; refuses "v0.2.9, which is not released yet" packaging/release.sh minor
sed -i 's/^## Unreleased$/&\n\n## 0.3.0 - 2030-01-01/' CHANGELOG.md; echo 0.3.0 > VERSION; git commit -qam "by hand"; build
refuses "Release v0.2.9 first" packaging/publish.sh --check; git push -q origin trial
refuses "Release v0.2.9 first" packaging/publish.sh dist; is "tag" "$(on_github v0.3.0)" none; git reset -q --hard "$before"; git push -q -f origin trial
echo v02=v0.2.6 > packaging/build-deb.sh; git commit -qam "the released scripts"
works "Trial version v0.3.0" packaging/release.sh minor; build; commit="$(git rev-parse HEAD)"; is "new" "$(new)" new=true
works "It is a trial version: v0.2.6 is still the latest" packaging/publish.sh dist
r="$(dirname "$(grep -lx v0.3.0 "$GH_STATE"/*/tag)")"; is "the trial 0.3.0" "$(cat "$r/draft" "$r/trial" "$GH_STATE/latest" | xargs) $(on_github v0.3.0)" "false true v0.2.6 $commit"
is "its files" "$(LC_ALL=C ls "$r/files" | xargs)" "SHA256SUMS harness-manager-0.3.0-1.noarch.rpm harness-manager.deb harness-manager.rpm harness-manager_0.3.0_all.deb"
# Normal releases go on, also with fixes for 0.2, and later with 0.3 itself under a number that no trial had.
on_trial main; note "a fix"; packaging/release.sh patch >/dev/null 2>&1; build; works "v0.2.7 is published" packaging/publish.sh dist; published v0.2.7 "$(git rev-parse HEAD)"
note "more"; refuses "v0.3.0 is already released" packaging/release.sh minor
git merge -q -s ours trial -m "Merge the trial"; git checkout -q trial -- VERSION packaging; git commit -qm "0.3"
works "v0.3.1 is not released yet" packaging/release.sh patch; build; works "v0.3.1 is published" packaging/publish.sh dist; published v0.3.1 "$(git rev-parse HEAD)"

# Only the newest commit on main is published: a fix under the same number is not left
# out, also if the first commit passes before it, or is run again after it.
skips() {   # COMMIT: passes its tests, but is not published, and CI does not try to install it
  git checkout -q "$1"; build; : > "$t/gho"; : > "$GH_STATE/calls"
  GITHUB_OUTPUT="$t/gho" works "::notice::v0.1.1 is not published from $1" packaging/publish.sh dist
  is output "$(cat "$t/gho")" published=false; is "changes on GitHub" "$(cat "$GH_STATE/calls")" ''; git checkout -q main
}
start_release; first="$commit"; note "a fix"; packaging/release.sh current >/dev/null 2>&1; second="$(git rev-parse HEAD)"
skips "$first"; nothing_published v0.1.1
build; works "is published" packaging/publish.sh dist; published v0.1.1 "$second"
is "release notes with the fix" "$(grep . "$r/notes" | tr '\n' ' ')" "- a fix - a change "
skips "$first"; published v0.1.1 "$second"
# Taking the number back stops the release, and the same number can be used later.
start_release; note "a fix"; packaging/release.sh current >/dev/null 2>&1; commit="$(git rev-parse HEAD)"
echo 0.1.0 > VERSION; git commit -qam "Not yet"; git push -q origin main; skips "$commit"; nothing_published v0.1.1
is "new after taking it back" "$(new)" new=false; works "v0.1.1 is not released yet" packaging/release.sh patch
is headings "$(grep '^## ' CHANGELOG.md | cut -d' ' -f2 | tr '\n' ' ')" "Unreleased 0.1.1 0.1.0 "
# A commit on another branch is never published.
start_release; git reset -q --hard HEAD~1; git push -q -f origin main; skips "$commit"; nothing_published v0.1.1
# Not being able to ask for the newest commit is an error, not a reason to skip.
start_release; mv "$ORIGIN" "$t/gone"; refuses "does not appear to be a git repository" packaging/publish.sh dist; mv "$t/gone" "$ORIGIN"; nothing_published v0.1.1

for broken in create upload lookup swap publish; do
  start_release; GH_FAIL="$broken" refuses "" packaging/publish.sh dist; nothing_published v0.1.1
  is "new after a failed $broken" "$(new)" new=true
  works "is published" packaging/publish.sh dist; published v0.1.1 "$commit"
done
start_release; GH_FAIL=answer refuses "connection lost" packaging/publish.sh dist   # published, but the job did not hear it
works "already released" packaging/publish.sh dist; published v0.1.1 "$commit"
# A draft left by one commit, finished by the next one: no files of the first remain.
start_release; GH_FAIL=upload refuses "" packaging/publish.sh dist; echo old > "$GH_STATE/2/files/left-over"
note "a fix"; packaging/release.sh current >/dev/null 2>&1; build
works "Removing the unfinished draft" packaging/publish.sh dist; published v0.1.1 "$(git rev-parse HEAD)"
# Two complete drafts from other commits. A failed request must not hide them.
start_release; for i in 2 3; do on_gh "$i" v0.1.1 true; cp dist/*.deb dist/latest/* "$GH_STATE/$i/files/"; done
note "a fix"; packaging/release.sh current >/dev/null 2>&1; build
GH_FAIL=list refuses "Could not ask GitHub" packaging/publish.sh dist; nothing_published v0.1.1
works "Removing the unfinished draft" packaging/publish.sh dist; published v0.1.1 "$(git rev-parse HEAD)"
# Files with the right size and other content are not published.
start_release; GH_FAIL=swap refuses "does not have the right files" packaging/publish.sh dist; nothing_published v0.1.1

# Nothing is published if the tag marks something else, or if the files are wrong.
start_release; git push -q origin "$commit~1:refs/tags/v0.1.1"
refuses "already exists" packaging/publish.sh dist; is latest "$(cat "$GH_STATE/latest")" v0.1.0
start_release; echo x >> dist/latest/harness-manager.deb; refuses "do not belong together" packaging/publish.sh dist; nothing_published v0.1.1
start_release; echo x | tee -a dist/harness-manager_0.1.1_all.deb >> dist/latest/harness-manager.deb; refuses "do not belong together" packaging/publish.sh dist; nothing_published v0.1.1
start_release; echo x >> dist/harness-manager_0.1.1_all.deb; refuses "do not belong together" packaging/publish.sh dist; nothing_published v0.1.1
start_release; echo x | tee -a dist/harness-manager-0.1.1-1.noarch.rpm >> dist/latest/harness-manager.rpm; refuses "do not belong together" packaging/publish.sh dist; nothing_published v0.1.1
start_release; rm dist/latest/harness-manager.rpm; refuses "is missing" packaging/publish.sh dist; nothing_published v0.1.1
start_release; mv dist/harness-manager_0.1.1_all.deb dist/harness-manager_0.1.0_all.deb; refuses "is missing" packaging/publish.sh dist; nothing_published v0.1.1
(unset GITHUB_REPOSITORY; refuses "Only CI publishes" packaging/publish.sh dist)
echo "release test passed"
