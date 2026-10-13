#!/bin/sh
# Render the nginx config from the template using values from /opt/onyx/.env
# (passed in by compose env_file), then run nginx in the foreground.
set -e

export DOMAIN="${DOMAIN:-_}"
export NGINX_PROXY_CONNECT_TIMEOUT="${NGINX_PROXY_CONNECT_TIMEOUT:-300}"
export NGINX_PROXY_SEND_TIMEOUT="${NGINX_PROXY_SEND_TIMEOUT:-300}"
export NGINX_PROXY_READ_TIMEOUT="${NGINX_PROXY_READ_TIMEOUT:-300}"

rm -f /etc/nginx/conf.d/default.conf
# shellcheck disable=SC2016
envsubst '$DOMAIN $NGINX_PROXY_CONNECT_TIMEOUT $NGINX_PROXY_SEND_TIMEOUT $NGINX_PROXY_READ_TIMEOUT' \
  < /nginx-templates/app.conf.template > /etc/nginx/conf.d/app.conf

exec nginx -g 'daemon off;'
