# Operations and runbook

For catalogue connection ownership, caching, nginx crawl limits and offline
performance validation, see [Catalogue performance](PERFORMANCE.md).

NeuroReadout source: [ivanslavinskyi/NeuroReadout](https://github.com/ivanslavinskyi/NeuroReadout).
The production origin is `https://neuroreadout.com`; development uses loopback.
For a move from the previous installation, follow [Repository and domain migration](MIGRATION.md) as well as the database upgrade procedure below.

## Configuration

The application reads `.env` beside `config.py`. Existing process environment variables take precedence. Database paths do not depend on the shell's working directory unless you explicitly supply a relative path.

| Variable | Default / meaning |
|---|---|
| `OPENAI_API_KEY` | Required only when generation actually has eligible work |
| `OPENAI_MODEL` | `gpt-6-luna`; changing models also requires checking JSON/reasoning compatibility |
| `SITE_URL` | `http://127.0.0.1:8000`; exact canonical origin, no credentials, query, fragment or path; HTTPS required outside loopback |
| `DATABASE_PATH` | `<app>/database/articles.db` |
| `SITEMAP_DIR` | `<app>/database/sitemaps` |
| `BATCH_LIMIT` | 50; legacy batch default, also bounds the initial routine batch default to at most 25; saved admin settings take precedence |
| `AUTO_DAILY_LIMIT` | 200 routine model requests per UTC day before admin overrides |
| `AUTO_CONCURRENCY` | 4 routine generation threads before admin overrides, range 1–32 |
| `SOURCE_LIMIT` | 100 results per topic/query/source per run, clamped to 1–1,000 |
| `MAX_ABSTRACT_CHARS` | 32,000; accepted range 1,000–100,000 |
| `MAX_OUTPUT_TOKENS` | 8,000; accepted range 600–8,000 |
| `OPENAI_TIMEOUT` | 60 seconds per request; accepted range 10–180 |
| `ADMIN_USERNAME` | `admin`; used only by `init_db.py --admin` |
| `ADMIN_PASSWORD` | No default; interactive prompt if omitted during explicit initialization |

`JWT_SECRET` is no longer used. Sessions use random opaque identifiers and database-backed revocation. With HTTPS `SITE_URL`, session cookies are Secure. For local development use the exact HTTP host/port shown in the browser; `localhost` and `127.0.0.1` are different origins.

Protect `.env`, the database and snapshots with host filesystem permissions. The local implementation's `.env` is ignored by Git and may contain a separate generated admin password. Never paste its contents into logs, issues or screenshots.

## First deployment or upgrade

1. Stop the existing web process, durable update worker and scheduled collectors. Keep the previous code/environment for rollback.
2. Create a consistent timestamped database snapshot with `tools/backup_db.py`. Include the `page-media/` directory beside the database in the same protected backup set.
3. Check out the reviewed `main` revision from `https://github.com/ivanslavinskyi/NeuroReadout.git`. Install the pinned requirements in a fresh virtual environment using Python 3.12.
4. Set the production `SITE_URL` to `https://neuroreadout.com`, API key and database/sitemap paths.
5. Run `python init_db.py`. Schema 12 adds disabled-by-default analytics settings; schema 11 added the split FTS index, summary provenance and durable sitemap state. Earlier migrations preserve page storage/history/aliases and arrival indexes. It does not recreate topics, reset passwords or regenerate articles.
6. For a new installation only, run `python init_db.py --seed --admin`. To intentionally reset an existing password, run `python init_db.py --admin`.
7. Run `python sitemap.py`, the offline tests, and a small paid synthetic `python summarize_articles.py --check-model` if checking provider access.
8. Start one Uvicorn worker behind an HTTPS reverse proxy. Confirm `/health`, an article, a search, admin login, a seeded page, `/sitemap.xml` and `/sitemap-pages.xml`.
9. Start collection/generation timers. Inspect the first bounded run's status; no corpus-wide regeneration is necessary.

Example web command:

```bash
.venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
```

Configure the reverse proxy with HTTPS, a default mutation-body limit of 128 KiB, request timeouts and login endpoint rate limiting. Allow up to **5 MiB only for `POST /api/admin/pages/media`** so the page editor can upload images; do not raise every route's limit. Forward client IPs only from trusted proxy addresses. Do not expose Uvicorn directly to the internet or trust arbitrary forwarded headers. Keep backups outside the web root.

Provision DNS and a TLS certificate for `neuroreadout.com` before switching traffic. If `www.neuroreadout.com` is served, redirect it to the canonical apex origin. Provision `contact@neuroreadout.com` (including mail routing) before launch; it is the address published on contact/privacy pages and in `SECURITY.md`. Git configuration and `.env` edits do not provision these services.

The application caps mutation bodies at 128 KiB before JSON parsing, including chunked bodies, with the same explicit 5 MiB image-upload exception. It rejects malformed Content-Length. Keep the proxy limit as an additional boundary. An OS/service manager must restart failed web processes. The project does not install services or modify a user's scheduler automatically.

## Page editor and media

Admin → Pages manages drafts and published pages; see [Page management](STATIC_PAGES.md). The production editor bundle is shipped in `static/`. Node.js is not a production runtime dependency. To rebuild it after changing `frontend/` sources:

```bash
cd frontend
npm ci
npm run build
```

Deploy the rebuilt bundle with the backend, templates and styles. Keep the existing authentication, CSRF and Content Security Policy protections; the editor loads locally and does not require a CDN or inline-script exception.

Uploaded PNG, JPEG and WebP files are stored under `DATABASE_PATH.parent/page-media/`. The service account needs write access there. Inputs are limited to 5 MiB, 20 megapixels and 10,000 pixels per side; decoded pixels are re-encoded without metadata. SVG and animated images are rejected. Uploaded assets remain available to administrators while in drafts; anonymous visitors can read an image only while a published page references it. Route `/page-media/` through the application, not an unauthenticated static-file alias, to preserve that check.

Trashing a page does not delete its media files. Preserve these files for history restoration; no automatic orphan-file cleanup is performed. `/sitemap-pages.xml` reads current publication state directly, so publishing or unpublishing pages does not require regenerating the article sitemap. Run `python sitemap.py` during this upgrade to add the page sitemap to the sitemap index.

## Optional reviewed query upgrade

After deploying the research-tools update, preview `python tools/update_topic_queries.py`, then use `--apply` to intentionally replace recognized original topic query defaults. Custom queries are preserved. The command saves prior values under `database/query-backups/` and is idempotent. It does not fetch papers, reclassify articles or call the model. Source cursor keys include query-construction version 3; the next scheduled collection starts independent daily-arrival, finite seven-day catch-up and 30-day update windows for the refined searches. Retain the JSON snapshot to restore previous queries manually if needed. See `RESEARCH_TOOLS.md` for matching semantics and tradeoffs.

## Scheduling and routine budgets

Use one host timer to invoke `python automation.py` every 15 minutes. It runs daily arrivals, finite initial catch-up, weekly source-update searches and continuation of incomplete windows, followed by a bounded generation queue. Replace older collection/generation cron entries when enabling it.

Admin **Status → Automatic publishing and budget** persists total and existing-paper daily request limits, pause, batch size and concurrency. Defaults are 200 total requests per UTC day, at most 10 for already summarized papers, 25 candidates per tick and 4 concurrent requests. New papers are processed first. Set the update limit to 0 to preserve new publishing while stopping paid refreshes. These limits also apply to ordinary manual pipeline runs, but not explicitly requested archive jobs or model diagnostics.

Status splits **Pending** into three non-overlapping groups. **New arrivals** are
records first discovered by daily-arrival collection that have no generated
content. **Archive** contains other pending records without generated content,
including older imports and records found during source-update collection.
**Updates** contains pending records with existing content, regardless of how
they were first discovered. Each card opens the matching article filter. The
three counts include the same canonical pending records as the previous total;
they are not a count of publications released today or a promise that every
record is currently eligible for automatic generation. Hidden or protected
records can still have a pending status. Failed records have their own counter.

When raising a daily request allowance, check the batch size and timer interval
as well. A 25-candidate batch every 15 minutes permits at most 2,400 candidates
per day. Saved production overrides are documented in [MainServer](MAIN_SERVER.md).

See [Automatic publishing](AUTOMATIC_PUBLISHING.md) for cursor semantics, DOI version handling, request accounting, deployment templates and limitations. Saving options does not install a timer. The source/model calls in an actual tick use network access and may incur API charges.

```bash
python tools/check_status.py --automatic
```

This read-only command reports each configured source lane, queue, budget and observed timer heartbeat; nonzero means attention is needed. Hook it to your host monitor. No email/Slack sender is included. The older `--max-age-hours` check remains available for ordinary manual run diagnostics, but the automatic check is preferred for the new timer.

## Durable corpus updates

See `BULK_UPDATES.md`. The admin form queues a fixed job; an explicitly launched `python worker.py` processes it. `--once` limits execution to one selected item. These commands can incur API charges. Use one service-managed worker, retain existing ordinary schedules, and set provider spending controls. Queued jobs survive web/browser restarts; the worker reports offline while stopped. Do not start this service during a review that prohibits real corpus processing. Run the schema 12 migration before starting this release. Old articles retain content versions 0–5 and their stored content, but remain outside public discovery until updated under contract 6. See TOPIC_RELEVANCE.md for policy versioning and exclusions.

## Backups and restore drill

A live SQLite database may use WAL. Do not copy only the main `.db` file while the service is writing. The provided utility uses SQLite's backup API and runs a quick integrity check:

```bash
python tools/backup_db.py database/articles.db snapshots/articles-2026-11-26.db
```

It refuses to overwrite an existing destination. Schedule daily backups, retain several recent versions, and copy encrypted/protected snapshots off-host according to your own retention policy. Snapshots contain admin password hashes and session data and must not be public.

The SQLite snapshot includes page content, publication state, aliases and history, but **not uploaded image bytes**. Also copy the `page-media/` directory beside the source database. For a consistent backup set, stop web/editor writes while capturing both. Keep draft images private in backup storage. A database-only restore can leave page images missing.

To test or perform a restore:

1. Stop the web service and worker before switching databases.
2. Copy a chosen snapshot to a **new** path using `tools/backup_db.py`; keep the current database and its WAL sidecars intact for investigation.
3. Restore the corresponding `page-media/` directory beside the new database, then point `DATABASE_PATH` to that database. Run `python init_db.py` if restoring an older schema. Never open a current database with the legacy application's migration script.
4. Reset the admin password with `init_db.py --admin` to revoke restored sessions when appropriate.
5. Rebuild sitemap and verify counts, a known article, search, admin login, a published page and image, draft privacy and `PRAGMA quick_check`.
6. Restart the web service and timers. Only retire the previous database after the restored service is verified.

For code rollback, restore the pre-upgrade database snapshot alongside the matching old code. There is no destructive in-place down migration.

## Common incidents

| Symptom | Check / recovery |
|---|---|
| Startup says migrate first | Confirm `DATABASE_PATH`, take a backup, run `init_db.py` |
| Login succeeds but mutations return 403 | Check exact `SITE_URL`, HTTPS/Secure cookie and the frontend CSRF token |
| Login returns 429 | Wait 15 minutes; inspect proxy configuration and failed attempts rather than disabling limits |
| Missing API key | Add `OPENAI_API_KEY` to the worker's environment; restart the worker/service as needed |
| Provider AuthenticationError/PermissionDeniedError | Fix credentials/access; next run retries eligible records without consuming content attempts for provider failures |
| Provider RateLimitError | Check quota/rate limits and provider billing; generation stops for that run |
| Some records failed | Inspect exception class and source abstract; invalid content/source inputs stop after three attempts; provider/network outages do not use this allowance |
| Pipeline says busy | Another run holds the OS lock; do not delete lock files to bypass it |
| Process died during a run | Service manager restarts the process; next worker marks the old run interrupted |
| Sitemap pending/unavailable (503) | The web retry runs every 30 seconds; inspect sitemap state, permissions and disk space, or run `python sitemap.py`. See [Sitemap publication](SITEMAPS.md). |
| Old sitemap chunk returns 410 | The current release serves old generation URLs as 200 aliases of current chunks. Check that all sitemap writers/web processes run the stable-URL release; resubmit the same `/sitemap.xml` after repair. |
| PubMed query exceeds 10,000 results | The collector halves the date window and persists its new cutoff, resetting the page offset for safe replay. If even the minimum window (one day of forward progress plus the two-day overlap) exceeds the cap, it reports `SearchWindowTooLarge` without advancing the watermark; narrow the query or investigate the source update burst. |
| New papers accumulate pending | Increase bounded generation frequency/capacity within the provider budget |

Errors are intentionally logged as exception classes and record IDs, not raw provider responses, keys or complete source text. Use a controlled local reproduction for detailed debugging; do not enable sensitive payload logging in production.

## One audited archive batch

After taking a SQLite snapshot and queuing a fixed update job, run `python worker.py --job-id JOB_ID`. It processes only that job, excludes ordinary generation, and exits on completion/pause/cancellation. Do not enqueue the next thousand before the intermediate audit. See [Archive campaigns](ARCHIVE_CAMPAIGNS.md).

Parallel archive jobs may use `python worker.py --job-id JOB_ID --concurrency 32`. Keep only one worker process. Ordinary pipeline commands report busy while this mode owns the pipeline lock. Pause drains already dispatched work; wait for the worker to exit before replacing code or restoring a database. See BULK_UPDATES.md for request pacing and preservation checks.
