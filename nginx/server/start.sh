#!/bin/sh
set -eu

sh /etc/nginx/server/render.sh

# Reload keeps open connections and picks up renewed certificates.
(
    while sleep 6h; do
        sh /etc/nginx/server/render.sh && nginx -c /tmp/nginx.conf -s reload || echo "nginx reload failed" >&2
    done
) &

exec nginx -c /tmp/nginx.conf -g 'daemon off;'
