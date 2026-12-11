#!/bin/sh
# Picks the config by certificate presence; only ${DOMAIN} is substituted.
set -eu

: "${DOMAIN:?DOMAIN is not set}"
template=/etc/nginx/server/http.conf.template
if [ -s /etc/letsencrypt/live/aviamed/fullchain.pem ]; then
    template=/etc/nginx/server/https.conf.template
fi
envsubst '${DOMAIN}' < "$template" > /tmp/nginx.conf.new
nginx -t -q -c /tmp/nginx.conf.new
mv /tmp/nginx.conf.new /tmp/nginx.conf
