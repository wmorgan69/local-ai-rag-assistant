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
sed "s/@DNS_RESOLVER@/$resolver/" /etc/nginx/nginx.conf > /tmp/nginx.conf
exec nginx -c /tmp/nginx.conf "$@"
