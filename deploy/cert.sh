#!/usr/bin/env bash
# deploy/cert.sh staging | issue | test-renew
set -euo pipefail
. "$(dirname "$0")/lib.sh"

mode=${1:-}
case $mode in staging | issue | test-renew) ;; *) die "использование: deploy/cert.sh staging|issue|test-renew" ;; esac

domain=$(sed -n 's/^DOMAIN=//p' .env | tail -n1)
[ -n "$domain" ] || die "в .env не задан DOMAIN"

dc up -d --build
wait_app
nginx_apply

certbot() {
    dc run --rm --no-deps -T --entrypoint certbot certbot "$@"
}

issue=(certonly --webroot -w /var/www/certbot -d "$domain"
    --register-unsafely-without-email --agree-tos --non-interactive)

case $mode in
    staging)
        certbot "${issue[@]}" --staging --cert-name aviamed-staging
        certbot delete --cert-name aviamed-staging --non-interactive
        echo "Проверка на staging прошла. Дальше: deploy/cert.sh issue"
        ;;
    issue)
        certbot "${issue[@]}" --cert-name aviamed --keep-until-expiring
        nginx_apply
        echo "Сертификат установлен: https://$domain"
        ;;
    test-renew)
        certbot renew --dry-run --no-random-sleep-on-renew --cert-name aviamed
        ;;
esac
