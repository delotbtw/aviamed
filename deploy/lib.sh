# Shared by the server scripts (sourced, not executed).
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
BACKUP_DIR=${BACKUP_DIR:-/var/backups/aviamed}
STATE_FILE=$BACKUP_DIR/rollback.state
cd "$ROOT"

die() {
    echo "ОШИБКА: $*" >&2
    exit 1
}

dc() {
    docker compose -f "$ROOT/docker-compose.yml" -f "$ROOT/docker-compose.server.yml" "$@"
}

# psql_db <database> <sql>
psql_db() {
    dc exec -T postgres sh -c 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1" -At -c "$2"' sh "$1" "$2"
}

db_name() {
    dc exec -T postgres sh -c 'printf %s "$POSTGRES_DB"'
}

wait_app() {
    local id status
    for _ in $(seq 60); do
        id=$(dc ps -q app)
        status=$(docker inspect -f '{{.State.Health.Status}}' "$id" 2>/dev/null || true)
        [ "$status" = healthy ] && return 0
        sleep 3
    done
    die "приложение не стало healthy за 3 минуты, смотрите: docker compose logs app"
}

nginx_apply() {
    dc exec -T nginx sh -c 'sh /etc/nginx/server/render.sh && nginx -c /tmp/nginx.conf -s reload'
}

confirm() {
    local answer
    [ -t 0 ] || die "нужно подтверждение: запустите в терминале или добавьте --yes"
    read -r -p "$1 Введите yes: " answer
    [ "$answer" = yes ] || die "отменено"
}
