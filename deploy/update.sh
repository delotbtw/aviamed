#!/usr/bin/env bash
# Owner's machine: send the current commit to the server and switch to it. SERVER=user@host
set -euo pipefail
cd "$(dirname "$0")/.."

server=${SERVER:-root@5.129.197.92}
sha=$(git rev-parse HEAD)
[ -z "$(git status --porcelain)" ] || echo "Внимание: незакоммиченные изменения не попадут на сервер." >&2

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git bundle create "$tmp/aviamed.bundle" HEAD
scp -q "$tmp/aviamed.bundle" "$server:/root/aviamed.bundle"
ssh "$server" "cd /opt/aviamed && git fetch -q /root/aviamed.bundle HEAD && deploy/apply.sh $sha"
