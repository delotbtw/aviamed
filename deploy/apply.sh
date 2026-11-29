#!/usr/bin/env bash
# Server part of update.sh: deploy/apply.sh <commit already fetched>
set -euo pipefail
. "$(dirname "$0")/lib.sh"

# A function, so the script is read completely before checkout replaces it.
main() {
    local sha=${1:?commit} previous backup
    previous=$(git rev-parse HEAD)
    [ -z "$(git status --porcelain --untracked-files=no)" ] || die "в /opt/aviamed есть правки вручную"
    git cat-file -e "$sha^{commit}" || die "коммит не получен"

    backup=$("$ROOT/deploy/backup.sh")
    echo "Копия базы: $backup"
    if [ "$previous" != "$sha" ]; then
        printf '%s %s\n' "$previous" "$backup" > "$STATE_FILE"
    fi

    git checkout -q --detach "$sha"
    dc build
    dc up -d --remove-orphans
    # Recreated: a checkout replaces mounted files, the running container would keep the old ones.
    dc up -d --no-deps --force-recreate nginx
    wait_app
    echo "Обновлено: $(git log -1 --format='%h %s')"
}

main "$@"; exit
