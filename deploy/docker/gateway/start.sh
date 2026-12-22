#!/bin/sh
set -eu

resolver=$(awk '$1 == "nameserver" { print $2; exit }' /etc/resolv.conf)
case "$resolver" in
    ""|*[!0-9a-fA-F:.]*)
        echo "No supported DNS resolver is configured for the UI gateway." >&2
        exit 1
        ;;
    *:*) resolver="[$resolver]" ;;
esac
port=${APP_PORT:-8501}
case "$port" in
    ""|*[!0-9]*|0*|??????*) echo "Invalid APP_PORT." >&2; exit 1 ;;
esac
if [ "$port" -gt 65535 ]; then
    echo "Invalid APP_PORT." >&2
    exit 1
fi
sed -e "s/@DNS_RESOLVER@/$resolver/g" -e "s/@APP_PORT@/$port/g" /etc/nginx/nginx.conf > /tmp/nginx.conf
exec nginx -c /tmp/nginx.conf "$@"
