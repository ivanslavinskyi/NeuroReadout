#!/bin/sh
set -eu
if [ "${RENEWED_LINEAGE:-}" = /etc/letsencrypt/live/neuroreadout ]; then
    nginx -t
    systemctl reload nginx
fi
