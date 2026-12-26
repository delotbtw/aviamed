#!/usr/bin/env bash
# Owner's machine, once: create the CI key, allow it to run only ci-deploy.sh on the server,
# put the private key into the clipboard for the DEPLOY_KEY secret on GitHub. SERVER=user@host
set -euo pipefail
cd "$(dirname "$0")/.."

server=${SERVER:-root@5.129.197.92}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

ssh-keygen -q -t ed25519 -N '' -C aviamed-ci -f "$tmp/key"
ssh "$server" 'install -m 755 /dev/stdin /usr/local/sbin/aviamed-ci-deploy' < deploy/ci-deploy.sh
# The previous CI key, if any, is replaced; the other keys stay.
ssh "$server" '
    set -e
    umask 077
    file=~/.ssh/authorized_keys
    cp "$file" "$file.before-ci"
    { sed "/ aviamed-ci\$/d" "$file.before-ci"; printf "restrict,command=\"/usr/local/sbin/aviamed-ci-deploy\" "; cat; } > "$file.new"
    mv "$file.new" "$file"
' < "$tmp/key.pub"
pbcopy < "$tmp/key"
echo "Готово. Ключ в буфере обмена: вставьте его на GitHub в секрет DEPLOY_KEY, затем скопируйте что-нибудь другое."
