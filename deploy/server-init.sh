#!/usr/bin/env bash
# First-time .env on the server: deploy/server-init.sh <domain>. Safe to repeat; prints no values.
set -euo pipefail
cd "$(dirname "$0")/.."

domain=${1:?использование: deploy/server-init.sh <домен>}
[[ $domain =~ ^[a-z0-9.-]+$ ]] || { echo "ОШИБКА: неверный домен" >&2; exit 1; }

umask 077
created=0
if [ ! -f .env ]; then
    created=1
    cp .env.example .env
fi
chmod 600 .env
make env >/dev/null

set_var() {
    if grep -q "^$1=" .env; then
        sed -i "s|^$1=.*|$1=$2|" .env
    else
        printf '%s=%s\n' "$1" "$2" >> .env
    fi
}

if [ "$created" = 1 ]; then
    set_var POSTGRES_PASSWORD "$(openssl rand -hex 32)"
elif grep -q '^POSTGRES_PASSWORD=change-me' .env; then
    echo "ОШИБКА: в .env пароль базы из примера. Если базы ещё нет, удалите .env и запустите снова." >&2
    exit 1
fi
set_var DEBUG false
set_var MAI_LOGIN demo
set_var GUEST_VIEW demo
set_var DOMAIN "$domain"
set_var COMPOSE_FILE docker-compose.yml:docker-compose.server.yml

echo ".env готов. Сохраните его копию вне сервера, отдельно от копий базы."
