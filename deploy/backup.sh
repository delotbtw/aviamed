#!/usr/bin/env bash
# Database dump only: .env and the keys are deliberately not included. Prints the file path.
set -euo pipefail
. "$(dirname "$0")/lib.sh"

umask 077
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
file=$BACKUP_DIR/aviamed-$(date -u +%Y%m%dT%H%M%SZ)-$$.dump
trap 'rm -f "$file.part"' EXIT

dc exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$file.part"
[ -s "$file.part" ] || die "пустой дамп"
dc exec -T postgres pg_restore --list < "$file.part" > /dev/null || die "дамп не читается"
mv "$file.part" "$file"
echo "$file"
