# Operating NeuroReadout semantic discovery

The catalogue, ingestion, identity rules and visibility stay in SQLite. The
search projection is replaceable. It contains public IDs, metadata for filters,
fingerprints, model and catalogue revisions, and one 384-dimensional vector
per eligible paper. The ranker returns IDs for the web app to check again.
Neither service needs a model API key. The web app calls the ranker at
`127.0.0.1:3301`. Never add a public nginx location for the ranker.

## Installation layout on MainServer

| Component | Location or setting |
|---|---|
| Independent release link | `/opt/neuroreadout/semantic-current` |
| Dedicated Python 3.12 environment | `/opt/neuroreadout/semantic-venv`, installed from `requirements-semantic.txt` |
| Container launcher | `/opt/neuroreadout/semantic-postgres.sh`, owned by root |
| Private runtime settings | `/etc/neuroreadout-semantic/{index,service}.env`, root:neuroreadout 0640 |
| Model | `/var/lib/neuroreadout-semantic/model/{model.onnx,tokenizer.json}`, root:neuroreadout 0640 |
| PG data | `/var/lib/neuroreadout-semantic/postgres`, neuroreadout-pg 0700 |
| Private socket | `/run/neuroreadout-pg/socket` behind root:neuroreadout 0750 parent |
| PostgreSQL 17 + pgvector | `neuroreadout-semantic-pg.service`, pinned linux/amd64 image, no container network or TCP listeners |
| Ranker | `neuroreadout-semantic.service`, single Uvicorn process, no request access log |
| Refresh | `neuroreadout-semantic-index.service`, oneshot from matching timer 5 minutes after previous completion |

The launcher uses a dedicated system account `neuroreadout-pg` with no home
or login. The default UID in the image is already in use on the host. Keep
the explicit UID mapping and the isolated data mount. The database name is
`neuroreadout`. No host PostgreSQL cluster, port, network or extension is
required. Use the pinned digest from [the launcher](semantic-postgres.sh)
with `docker pull` before the first start or a planned image update. See
[the PostgreSQL image notes](https://github.com/docker-library/docs/blob/master/postgres/README.md#arbitrary---user-notes)
and [pgvector](https://github.com/pgvector/pgvector).

For a fresh installation create the private directories above. Set a strong,
unique password for the container's postgres user by mounting the
`/etc/neuroreadout-semantic/admin` file (owner neuroreadout-pg, mode 0400).
Keep the administrator's libpq passfile `admin.pass` in the same directory,
root-only 0600. Install the four `neuroreadout-semantic*` systemd files in
`/etc/systemd/system/`, copy the launcher, run `systemctl daemon-reload`
and start only the PG unit. Check that the private socket is accepting
connections. Run `CREATE EXTENSION IF NOT EXISTS vector` in this new database.

Provision independent SCRAM logins `semantic` (indexer) and `semantic_reader`
(ranker) with no administrative privileges. Revoke public access to this
database and public schema, grant CONNECT and schema USAGE to both, grant
TEMPORARY and public schema CREATE to the indexer, and grant SELECT on all
existing and future indexer tables to the reader. For future tables use
`ALTER DEFAULT PRIVILEGES FOR ROLE semantic IN SCHEMA public GRANT SELECT ON TABLES TO semantic_reader`.
Set the reader's default_transaction_read_only to on. Keep credentials in
`index.pass` and `service.pass`, owned by neuroreadout with mode 0600.
Use libpq passfile entries matching the socket, port 5432, database and role.
Do not place secrets in a unit file, release, repository or CLI arguments.

Use these settings in both environment files, replacing the role and passfile
in `index.env` with `semantic` and `index.pass`.

```ini
DATABASE_PATH=/var/lib/neuroreadout/articles.db
SEMANTIC_DSN="host=/run/neuroreadout-pg/socket dbname=neuroreadout user=semantic_reader connect_timeout=3"
SEMANTIC_MODEL_DIR=/var/lib/neuroreadout-semantic/model
PGPASSFILE=/etc/neuroreadout-semantic/service.pass
PYTHONDONTWRITEBYTECODE=1
PYTHON_DOTENV_DISABLED=1
OPENBLAS_NUM_THREADS=1
OMP_NUM_THREADS=1
TOKENIZERS_PARALLELISM=false
```

Use the [pinned model files](../../tools/search_study/README.md). The encoder
checks both hashes. The units block access to the web configuration directory
and ordinary internet connections. Never enable the publishing worker in the
ranking environment.

## Deploy or refresh

1. Record the existing targets of both release links. Save a consistent
   catalogue backup as in [operations](../../docs/OPERATIONS.md). Keep prior
   code, model, environment and release assets. Use a new versioned
   environment directory when changing dependencies.
2. Stop the index timer and let any current pass finish. Atomically point
   `semantic-current` at the new inspected release under
   `/opt/neuroreadout/releases`. Use a new symlink beside the current
   link and rename it into place. Keep the web release unchanged.
3. Verify the units with `systemd-analyze verify`, start PG and run
   `systemctl start neuroreadout-semantic-index.service`. With an empty
   projection the indexer computes all vectors locally. An optional initial
   `--import-dir` may supply trusted `ids.json`, `texts.json` and `docs.f32`
   produced with the same model and preprocessing. Run in the same sandbox
   and environment as the index unit. SQLite is opened read-only. The indexer
   matches ID and text hashes, refreshes missing vectors and publishes the
   revision atomically. Concurrent writers use a transaction advisory lock.
4. Restart the ranker and check the following before enabling the web flag.
   Confirm status ok, matching revision/indexed_revision, a nonzero document
   count and relevant candidates. Retest explicit source and study filters,
   a missing seed, a malformed request and the Library case.

```bash
systemctl restart neuroreadout-semantic.service
curl -fsS http://127.0.0.1:3301/health
curl -fsS -H 'Content-Type: application/json' --data '{"mode":"search","q":"Can we predict when someone will have a seizure","limit":5}' http://127.0.0.1:3301/rank
curl -fsS -H 'Content-Type: application/json' --data '{"mode":"related","ids":[88484],"limit":3}' http://127.0.0.1:3301/rank
systemctl enable neuroreadout-semantic-pg.service neuroreadout-semantic.service
systemctl enable --now neuroreadout-semantic-index.timer
```

Set `SEMANTIC_ENABLED=1` only in the web configuration after validation.
The web and worker virtual environment remains independent. Do not run a
catalogue migration for this feature. Confirm the reader-facing API, page
assets, methodology and fallback on the new web release.

## Monitoring and recovery

Inspect the timer with `systemctl list-timers neuroreadout-semantic-index.timer`
and the last pass with
`journalctl -u neuroreadout-semantic-index.service -n 20 --no-pager`.
A lagging revision can follow a publish. Check again after refresh.
Repeated lag, a failed pass, an unexpected count or a future indexed
revision after a restore calls for a manual index refresh and validation.
If restoring a historical catalogue that can reuse an existing revision
number, force the full comparison with a verified bootstrap directory or
rebuild in a fresh isolated projection. Restart the ranker to clear its
in-memory ID caches. The projection can always be regenerated from the
catalogue and pinned model. Catalogue/media backups remain essential.

## Rollback

First switch off `SEMANTIC_ENABLED` and restart only neuroreadout-web, or
restore its previous release and configuration. Validate the home page,
original search and health. Disable the optional services as follows.

```bash
systemctl disable --now neuroreadout-semantic-index.timer
systemctl stop neuroreadout-semantic-index.service
systemctl disable --now neuroreadout-semantic.service
systemctl disable --now neuroreadout-semantic-pg.service
```

The container stops and its writable data remains
on the private bind mount. Keep the database, roles, model, profiles and
release links for recovery. Do not revert SQLite for a feature-only rollback.
For a later ranking-only rollback, point the semantic link at the previously
recorded compatible release, restore its model and environment if changed,
rebuild the projection when the model version differs and repeat readiness
checks before re-enabling the web flag.
