#!/usr/bin/env bash
# deploy/restore.sh [--yes] <file>   replace the live database with the dump
# deploy/restore.sh verify <file>    restore into a temporary database and compare row counts
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
caller=$PWD
. "$here/lib.sh"

mode=restore
yes=0
while :; do
    case ${1:-} in
        verify) mode=verify ;;
        --yes) yes=1 ;;
        *) break ;;
    esac
    shift
done
file=${1:?использование: deploy/restore.sh [verify|--yes] <файл>}
[[ $file = /* ]] || file=$caller/$file
[ -s "$file" ] || die "нет файла или он пуст: $file"

db=$(db_name)
tmp=${db}_${mode}

load() {
    psql_db postgres "DROP DATABASE IF EXISTS \"$tmp\" WITH (FORCE)" > /dev/null
    psql_db postgres "CREATE DATABASE \"$tmp\"" > /dev/null
    dc exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$1" --no-owner --exit-on-error --single-transaction' \
        sh "$tmp" < "$file" || die "дамп не восстановился, рабочая база не менялась"
}

counts() {
    psql_db "$1" "SELECT table_name, (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM public.%I', table_name), false, true, '')))[1]::text FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"
}

if [ "$mode" = verify ]; then
    trap 'psql_db postgres "DROP DATABASE IF EXISTS \"$tmp\" WITH (FORCE)" > /dev/null' EXIT
    load
    restored=$(counts "$tmp")
    live=$(counts "$db")
    [ -n "$restored" ] || die "в восстановленной базе нет таблиц"
    echo "таблица|строк в копии"
    echo "$restored"
    if [ "$restored" != "$live" ]; then
        diff <(echo "$restored") <(echo "$live") || true
        die "число строк отличается от рабочей базы (< копия, > рабочая)"
    fi
    echo "Копия восстанавливается, число строк совпадает с рабочей базой."
    exit 0
fi

[ "$yes" = 1 ] || confirm "Рабочая база будет заменена содержимым $file."
echo "Страховочная копия: $("$here/backup.sh")"
load
[ -n "$(counts "$tmp")" ] || die "в дампе нет таблиц, рабочая база не менялась"
trap 'echo "ОШИБКА: восстановление не завершено, приложение может быть остановлено. Страховочная копия лежит в $BACKUP_DIR" >&2' ERR
dc stop app
psql_db postgres "DROP DATABASE \"$db\" WITH (FORCE)" > /dev/null
psql_db postgres "ALTER DATABASE \"$tmp\" RENAME TO \"$db\"" > /dev/null
dc run --rm -T migrate
dc up -d
wait_app
echo "таблица|строк"
counts "$db"
echo "База восстановлена из $file"
