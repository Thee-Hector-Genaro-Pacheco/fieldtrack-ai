#!/usr/bin/env bash
# Build the web dashboard and put it where the Pi agent serves it.
#
#   deploy/build-web.sh           build, copy to apps/pi-agent/web_dist (this machine)
#   deploy/build-web.sh pi        build here, then rsync to the Pi over ssh
#
# The Pi has no Node.js, so build on the Mac and pass the ssh host. The agent
# reads web_dist per request: no restart needed after copying.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
HOST="${1:-}"
REMOTE_REPO="${REMOTE_REPO:-Projects/fieldtrack-ai}"   # relative to the Pi user's home

cd "$REPO/apps/web"
if [ ! -d node_modules ] || [ package-lock.json -nt node_modules ]; then
  npm ci
fi
npm run build

if [ -z "$HOST" ]; then
  mkdir -p "$REPO/apps/pi-agent/web_dist"
  rsync -a --delete dist/ "$REPO/apps/pi-agent/web_dist/"
  echo "Copied build to $REPO/apps/pi-agent/web_dist"
else
  rsync -az --delete dist/ "$HOST:$REMOTE_REPO/apps/pi-agent/web_dist/"
  echo "Copied build to $HOST:~/$REMOTE_REPO/apps/pi-agent/web_dist"
fi
