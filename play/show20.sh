#!/usr/bin/env bash
# Start MLB The Show 20 on the patched engine.
# Usage: bash play/show20.sh <game folder>   (the folder with eboot.bin, PS4/, sce_module/, sce_sys/)
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
game=${1:?usage: bash play/show20.sh <game folder>}
engine="$here/../engine/work/mlb_pc"
[[ -f $engine/out/bb-probe.exe ]] || { echo "Build the engine first: bash engine/build.sh" >&2; exit 1; }
[[ -f $game/eboot.bin ]] || { echo "No eboot.bin in $game" >&2; exit 1; }
grep -q CUSA17357 "$game/sce_sys/param.sfo" 2>/dev/null ||
    echo "Warning: $game does not look like MLB The Show 20 (CUSA17357)." >&2

export BB_GAME_DIR=$game
export BB_DATA_DIR="$here/data"
export BB_PROBE="$engine/out/bb-probe.exe"
mkdir -p "$BB_DATA_DIR"
# Show 20 settings: compute packets do not drain the draw pipeline, and buffer range checks are
# cached (both measured faster at bat; see docs/NOTES.md).
export BB_SHOW20_COMPUTE_PIPE=${BB_SHOW20_COMPUTE_PIPE:-1}
export BB_SHOW20_CLAMP_CACHE=${BB_SHOW20_CLAMP_CACHE:-1}
export BB_LOG_BUFFER=${BB_LOG_BUFFER:-1}
exec python "$engine/run.py"
