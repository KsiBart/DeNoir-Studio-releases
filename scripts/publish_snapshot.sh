#!/bin/zsh
# Put one release's files into the public releases repository (brand.json `releases_repo`) as a single commit with the
# same tag. That repository never gets this one's history, branches or unreleased work: only what the DMG ships
# anyway (`git archive <tag>`). Installed copies read its releases and download its tag tarball (atelier/updates.py).
#
#   scripts/publish_snapshot.sh <tag>      e.g. scripts/publish_snapshot.sh v0.9.0 (release.sh does this)
#
# Safe to run again for the same tag: it stops when the tag is already there. It does not create the GitHub release.
set -e
cd "$(dirname "$0")/.."
fail() { echo "publish_snapshot: $1" >&2; exit 1; }
TAG=$1
[[ -n $TAG ]] || fail "usage: scripts/publish_snapshot.sh <tag>"
git rev-parse -q --verify "refs/tags/$TAG^{commit}" > /dev/null || fail "no tag $TAG here"
REPO=$(git show "$TAG:atelier/ui/brand/brand.json" 2> /dev/null | sed -n 's/.*"releases_repo": *"\(.*\)".*/\1/p')
[[ -n $REPO ]] || REPO=$(sed -n 's/.*"releases_repo": *"\(.*\)".*/\1/p' atelier/ui/brand/brand.json)
[[ -n $REPO ]] || fail "brand.json has no releases_repo"
NAME=$(sed -n 's/.*"name": *"\(.*\)".*/\1/p' atelier/ui/brand/brand.json)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
gh repo clone "$REPO" "$WORK/r" -- -q 2> /dev/null || fail "cannot clone $REPO (create it first: gh repo create $REPO --public)"
cd "$WORK/r"
[[ -z $(git tag -l "$TAG") ]] || { echo "publish_snapshot: $REPO already has $TAG"; exit 0; }
git checkout -q main 2> /dev/null || git checkout -q --orphan main
git rm -rqf . 2> /dev/null || true
git -C "$OLDPWD" archive "$TAG" | tar -x -C .
git add -A
git commit -qm "$NAME ${TAG#v}"
git tag "$TAG"
git push -q --atomic origin main "$TAG"  # both or neither, so a push that failed can simply be run again
echo "publish_snapshot: $REPO now has $TAG ($(git ls-files | wc -l | tr -d ' ') files)"
