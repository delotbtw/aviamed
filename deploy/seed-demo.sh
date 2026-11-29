#!/usr/bin/env bash
# Demo data with the owner's own password. Run on the server in a terminal.
set -euo pipefail
. "$(dirname "$0")/lib.sh"

[ -t 0 ] || die "запустите в терминале (ssh -t)"
read -r -s -p "Пароль демо-аккаунтов: " DEMO_PASSWORD
echo
read -r -s -p "Повторите пароль: " repeat
echo
[ -n "$DEMO_PASSWORD" ] || die "пустой пароль"
[ "$DEMO_PASSWORD" = "$repeat" ] || die "пароли не совпадают"
[ "$DEMO_PASSWORD" != 'Demo12345!' ] || die "этот пароль опубликован в репозитории, задайте другой"
export DEMO_PASSWORD

dc exec -e ALLOW_DEMO_SEED=1 -e DEMO_PASSWORD app python -m app.cli seed-demo --force
