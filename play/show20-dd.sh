#!/usr/bin/env bash
# Diamond Dynasty (experimental): start the local Show 20 server, then the game in local mode.
# Usage: bash play/show20-dd.sh <game folder>
# First time only, in the server folder: python -m pip install --target .deps -r requirements.txt
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
game=${1:?usage: bash play/show20-dd.sh <game folder>}
server="$here/../server"
data="$here/data"
mkdir -p "$data/server"
[[ -d $server/.deps ]] || { echo "Install the server dependency first (see the comment at the top)." >&2; exit 1; }
port=${SHOW20_PORT:-10200}
# The card catalogue is built once from the game folder (add --archive <folder> for saved
# official card pages, if you have them).
[[ -f $server/catalogue-local.json ]] || python -B "$server/cards.py" --game "$game"
[[ -f $data/server/keys/trust-public.pem ]] ||
    PYTHONPATH="$server/.deps" python -B "$server/server.py" --keys "$data/server/keys" --generate-keys
PYTHONPATH="$server/.deps" python -B "$server/server.py" --port "$port" --keys "$data/server/keys" \
    --profile player --collection all --starting-stubs 1000 --roster-source "$game/FRONTEND/STATS" \
    > "$data/server/server.log" 2>&1 &
srv=$!
trap 'kill $srv 2>/dev/null' EXIT
sleep 2
export BB_SHOW20_LOCAL=1 BB_SHOW20_PORT=$port
export BB_SHOW20_PUBLIC_KEY="$data/server/keys/trust-public.pem"
export BB_SHOW20_CONTENT_DIR="$server/content"
bash "$here/show20.sh" "$game"
