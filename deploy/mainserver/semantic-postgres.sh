#!/bin/bash
# A dedicated host UID owns only the projection. No ports or host DB mounts.
set -eu
image=pgvector/pgvector@sha256:daa6fb8da6420762abb3c120329cc5718851dc0eedff0e7cfbdbf88f0d3dd5a2
uid=$(id -u neuroreadout-pg)
gid=$(id -g neuroreadout)
install -d -o root -g neuroreadout -m 0750 /run/neuroreadout-pg
install -d -o "$uid" -g "$gid" -m 2770 /run/neuroreadout-pg/socket
exec /usr/bin/docker run --rm --pull=never --name neuroreadout-semantic-pg \
  --network none --cap-drop ALL --security-opt no-new-privileges \
  --user "$uid:$gid" --pids-limit 100 --cpus 1.5 --memory 1g --memory-swap 1g \
  --read-only --shm-size 128m --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m \
  --mount type=bind,src=/var/lib/neuroreadout-semantic/postgres,dst=/var/lib/postgresql/data \
  --mount type=bind,src=/run/neuroreadout-pg/socket,dst=/var/run/postgresql \
  --mount type=bind,src=/etc/neuroreadout-semantic/admin,dst=/run/secrets/admin,readonly \
  -e POSTGRES_PASSWORD_FILE=/run/secrets/admin -e POSTGRES_DB=neuroreadout \
  -e 'POSTGRES_INITDB_ARGS=--auth-host=scram-sha-256 --auth-local=scram-sha-256' \
  "$image" postgres -c listen_addresses= -c unix_socket_permissions=0770 \
  -c max_connections=20 -c shared_buffers=192MB -c work_mem=8MB \
  -c max_parallel_workers_per_gather=0 -c jit=off -c max_wal_size=512MB \
  -c log_parameter_max_length_on_error=0 -c log_min_error_statement=panic
