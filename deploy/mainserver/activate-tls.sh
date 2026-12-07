#!/bin/bash
# Run as root after both public A records resolve to MainServer.
set -euo pipefail
for host in neuroreadout.com www.neuroreadout.com; do
    for resolver in 1.1.1.1 8.8.8.8; do
        answers=$(dig +short A "$host" @"$resolver" | grep -E '^[0-9.]+$' | sort -u)
        if [[ "$answers" != "91.98.167.23" ]]; then
            printf '%s DNS is not ready on %s\n' "$host" "$resolver" >&2
            exit 1
        fi
        if [[ -n "$(dig +short AAAA "$host" @"$resolver" | grep ':' || true)" ]]; then
            printf '%s still has AAAA records; review IPv6 routing before issuance\n' "$host" >&2
            exit 1
        fi
    done
done
certbot certonly --webroot -w /var/lib/neuroreadout-acme \
    --cert-name neuroreadout -d neuroreadout.com -d www.neuroreadout.com \
    --non-interactive --agree-tos --register-unsafely-without-email --keep-until-expiring
config=/etc/nginx/sites-available/neuroreadout
# Both vhost templates require the verified-crawler list before nginx validation.
if [[ ! -f /etc/nginx/snippets/neuroreadout-google-crawlers.geo ]]; then
    python3 -B /opt/neuroreadout/current/deploy/mainserver/update_google_crawlers.py --bootstrap
fi
previous=$(mktemp /etc/nginx/neuroreadout-before-tls.XXXXXX)
cp -a "$config" "$previous"
install -m 644 /opt/neuroreadout/current/deploy/mainserver/nginx-tls.conf "$config"
if ! nginx -t; then
    cp -a "$previous" "$config"
    exit 1
fi
if ! systemctl reload nginx; then
    cp -a "$previous" "$config"
    exit 1
fi
install -m 755 /opt/neuroreadout/current/deploy/mainserver/renew-tls.sh /etc/letsencrypt/renewal-hooks/deploy/neuroreadout
# Reload is asynchronous and the host resolver may retain the old DNS answer.
curl --fail --silent --show-error --max-time 20 --retry 5 --retry-all-errors \
    --retry-delay 1 --resolve neuroreadout.com:443:127.0.0.1 https://neuroreadout.com/health
