#!/usr/bin/env bash
# Return to the commit and database that preceded the last update: deploy/rollback.sh [--yes]
set -euo pipefail
. "$(dirname "$0")/lib.sh"

# A function, so the script is read completely before checkout replaces it.
main() {
    local previous backup
    [ -s "$STATE_FILE" ] || die "нечего откатывать: обновлений не было"
    read -r previous backup < "$STATE_FILE"
    git cat-file -e "$previous^{commit}" || die "нет коммита $previous"
    [ -s "$backup" ] || die "нет копии базы $backup"
    [ -z "$(git status --porcelain --untracked-files=no)" ] || die "в /opt/aviamed есть правки вручную"
    if [ "${1:-}" != --yes ]; then
        confirm "Откат на ${previous:0:7}: данные, внесённые после обновления, пропадут из базы."
    fi

    git checkout -q --detach "$previous"
    dc build
    "$ROOT/deploy/restore.sh" --yes "$backup"
    dc up -d --no-deps --force-recreate nginx
    rm -f "$STATE_FILE"
    echo "Откат выполнен: $(git log -1 --format='%h %s')"
}

main "$@"; exit
