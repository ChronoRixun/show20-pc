#!/usr/bin/env bash
# Fetch the engine at the commit in engine/BASE, apply engine/patches and build it.
# Run in the MSYS2 CLANG64 shell. Result: engine/work/mlb_pc/out/bb-probe.exe
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(awk '$1=="repository"{print $2}' "$here/BASE")
tag=$(awk '$1=="tag"{print $2}' "$here/BASE")
commit=$(awk '$1=="commit"{print $2}' "$here/BASE")
work="$here/work/mlb_pc"

if [[ ! -d $work/.git ]]; then
    mkdir -p "$here/work"
    git clone --branch "$tag" "$repo" "$work"
fi
cd "$work"
if [[ $(git rev-parse "$tag^{commit}") != "$commit" ]]; then
    echo "Tag $tag is not commit $commit: stopping." >&2
    exit 1
fi
git submodule update --init --recursive

# Patches go on a fresh branch from the pinned commit, so a rebuild after an update starts clean.
git checkout -q -B show20 "$commit"
git -c user.name=build -c user.email=build@localhost am -q --keep-cr "$here"/patches/*.patch
echo "Applied $(ls "$here"/patches/*.patch | wc -l) patches on $tag"

bash build.sh
echo "Engine: $work/out/bb-probe.exe"
