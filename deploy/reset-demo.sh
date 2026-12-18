#!/usr/bin/env bash
# Returns the demo data to its initial state: everything in the database is erased. Run on the server in a terminal.
set -euo pipefail
. "$(dirname "$0")/lib.sh"

[ -t 0 ] || die "запустите в терминале (ssh -t)"
backup=$("$ROOT/deploy/backup.sh" < /dev/null)
echo "Копия базы: $backup"

read -r -s -p "Пароль демо-аккаунтов: " DEMO_PASSWORD
echo
read -r -s -p "Повторите пароль: " repeat
echo
[ -n "$DEMO_PASSWORD" ] || die "пустой пароль"
[ "$DEMO_PASSWORD" = "$repeat" ] || die "пароли не совпадают"
[ "$DEMO_PASSWORD" != 'Demo12345!' ] || die "этот пароль опубликован в репозитории, задайте другой"
export DEMO_PASSWORD

flags=(--force --reset)
foreign=$(psql_db "$(db_name < /dev/null)" "SELECT count(*) FROM users WHERE email NOT LIKE '%@example.com'" < /dev/null)
if [ "$foreign" != 0 ]; then
    echo "Аккаунтов не из демо-набора: $foreign. Они будут удалены вместе со всеми их данными."
    read -r -p "Чтобы продолжить, введите DELETE: " answer
    [ "$answer" = DELETE ] || die "отменено"
    flags+=(--including-foreign)
fi

dc exec -e ALLOW_DEMO_SEED=1 -e DEMO_PASSWORD app python -m app.cli seed-demo "${flags[@]}"
