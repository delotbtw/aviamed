#!/usr/bin/env bash
# Server side of the automatic deployment. The CI key can run only this script (see ci-setup.sh);
# the commit arrives in SSH_ORIGINAL_COMMAND and must be a newer commit of the public master branch.
set -euo pipefail

REPO=https://github.com/delotbtw/aviamed.git

die() {
    echo "ОШИБКА: $*" >&2
    exit 1
}

main() {
    local sha=${SSH_ORIGINAL_COMMAND:-}
    [[ $sha =~ ^[0-9a-f]{40}$ ]] || die "ожидается полный номер коммита"

    exec 9> /run/lock/aviamed-deploy.lock
    flock -w 900 9 || die "другая выкладка ещё идёт"

    cd /opt/aviamed
    git fetch -q "$REPO" master
    git merge-base --is-ancestor "$sha" FETCH_HEAD || die "коммита нет в master"
    if git merge-base --is-ancestor "$sha" HEAD; then
        echo "На сервере уже эта версия или новее."
        return
    fi
    git merge-base --is-ancestor HEAD "$sha" || die "версия на сервере разошлась с master, выложите вручную"
    # The lock is not passed on: containers must not keep it.
    deploy/apply.sh "$sha" 9>&-
}

main "$@"; exit
