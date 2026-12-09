# Sitemap publication

Article and topic sitemaps have stable public URLs backed by immutable generations
on disk. A singleton SQLite
`sitemap_state` row records the requested and published revisions, configured and
published origin/directory, active generation, chunk count, first pending request,
last attempt, last success and safe exception-class diagnostic. A fingerprint of
the public SELECT policy also invalidates a previous generation when a deployment
changes the content contract or catalogue selection rules.

The article selection uses the same `topics.visibility()` policy as the public
catalogue, plus a nonblank summary. Every eligible article is included, regardless
of age or processing batch. A pending retry does not remove an otherwise valid
published summary. DOI representative selection and explicit topic overrides are
preserved. Article chunks contain at most 10,000 URLs and 50 MB of XML.

## Transactional invalidation

Schema 11 installs SQLite triggers, so ORM writes, source refresh, collectors and
metadata repair commands all invalidate publication within the content write's
transaction. Rolled-back edits roll back their sitemap request. Public fields,
topic decisions, visibility, relevant DOI-group changes and category creation,
deletion or visible edits are covered. Even an unassessed source can change a DOI
group's ambiguity and therefore invalidate it. Unrelated new pending records do
not invalidate the catalogue before publication.

`articles.public_modified_at` changes with rendered content, bibliographic
metadata, source text type/publication types/structured authors, provenance,
editor/source-unavailable captions or publication state.
Queue status, attempts, retry bookkeeping, `updated_at` alone and private source
snapshot/parser changes do not advance it. Existing rows retain their previous
recorded timestamp during migration; the earlier history cannot be reconstructed
more precisely. Sitemap `lastmod` uses this public timestamp.

## Build and retry

`python sitemap.py` ensures a complete, current publication. All callers acquire the
separate OS `.sitemap.lock`; no nested pipeline lock is required. The builder
returns the existing chunk count without writing XML or changing generation/build
timestamps when revision, origin, directory and policy match and all active files
exist. This also applies to the automatic pipeline's 15-minute calls. Missing
files force a repair even when the revision has not changed. Bulk-job diagnostics
can be settled by a no-op when their content is already published.

When rebuilding, the builder
reads a consistent SQLite snapshot, writes immutable chunks and an immutable
`index-GENERATION.xml`, then acquires a short write transaction. It publishes the
DB pointer only if the requested revision and origin/directory still match.
Concurrent edits leave the request pending. A concurrent builder reports busy.

The `sitemap.xml` file is an operational/export copy. HTTP reads the immutable
index selected by the committed DB state. This prevents a process interruption
between a filesystem replacement and DB commit from serving the wrong generation.
Errors retain the publication request and prior files; successful independent
retries also clear old bulk-job sitemap errors.

The web application performs one retry during startup, then a background tick
every 30 seconds. It checks only sitemap state/files and never invokes collection
or AI generation. The OS lock coordinates multiple processes. A paused or ended
bounded worker is not needed for subsequent retries. Sequential and parallel
workers also force a final flush on pause, completion or cancellation, bypassing
their ordinary five-minute bulk throttle. An automatic pipeline continues to
attempt publication at the end of its run.

## HTTP contract and retained files

- `/sitemap.xml`: latest complete index, containing `/sitemap-pages.xml` and
  `/sitemap-catalogue-N.xml`. Storage generation IDs never appear in this index.
- `/sitemap-catalogue-N.xml`: the corresponding chunk of the latest complete
  publication, **200**. Chunk zero contains home/topics; subsequent chunks contain
  articles (a very large topic list can occupy more than one initial chunk).
- `/sitemap-GENERATION-N.xml`: backward-compatible **200** alias for the current
  chunk N. No redirect or archived XML is required. This works after historical
  files are cleaned up and never restores lists from an old generation.
- If a previously listed chunk disappears because the catalogue shrinks, stable
  and legacy URLs return an empty valid URL set with **200**. Chunk numbers outside
  0–10000 or malformed generation IDs return **404**.
- While a newer revision is pending or its build fails, compatible requests keep
  receiving the last complete snapshot. A newly hidden article may briefly remain
  listed until publication, but its article endpoint already enforces live visibility.
  After publication, aliases also exclude it. Initial missing publication,
  origin/directory/policy mismatch or a missing active file still returns **503**
  with `Retry-After: 30`; these are genuine availability/configuration failures.
- `/sitemap-pages.xml`: dynamic published CMS page snapshots, independent of
  article generation and draft changes.

Successful XML responses use `Cache-Control: no-cache`. Older generated files
may remain on disk for seven days for operational rollback; historical bytes are
not publicly served. Proxy configuration must route sitemap URLs through the
application, not expose the sitemap directory directly. A crawler can fetch an
index and request its children after many rebuilds without receiving 410.

Submit only `https://neuroreadout.com/sitemap.xml` in Search Console. It lists all
child maps; submitting each child separately is unnecessary. After repairing the
old generation-URL failures, resubmit this same index so Google can revisit it.

## Operations and monitoring

Use one consistent `SITE_URL`, database and sitemap directory across processes.
Changing the origin or output directory invalidates publication; old local XML
must not be deployed as a production sitemap. Migration initially requests a
fresh generation. Startup or `python sitemap.py` creates it without model calls.

Admin automatic status and `python tools/check_status.py` expose the durable
sitemap state. Missing initial publication, failed attempts and requests pending
for more than five minutes are unhealthy. The pending age is not reset by later
edits. The retry tick also repairs missing active generation files. For a persistent
503, inspect state/error, directory permissions, disk space and the web process;
do not remove lock files to bypass a running builder.

Acceptance compares the article URL set obtained by following the active index
with the current catalogue/indexable query. Do not concatenate all retained XML
files. Offline lifecycle tests cover transactional rollback, DOI groups, current
and legacy URLs across rebuilds and file cleanup, catalogue shrinkage, no-op
builds, origin changes, interrupted publication, independent retries,
cross-process locking and terminal worker flushes.

## Large-response transport verification

Sitemap responses retain the validated immutable bytes and their complete
`Content-Length`, then use Starlette `StreamingResponse` with a synchronous
64 KiB iterator. Its thread-pool iteration supplies an event-loop checkpoint
between frames and before EOF, and uses the framework's disconnect handling.
No pathname is reopened after validation. Deterministic tests check the exact
bytes, bounded ASGI frames, checkpoints, background tasks and the application
middleware with a large `Connection: close` response.

Native TCP stress is separately opt-in because the local Windows environment
intermittently times out even with an unmodified Starlette `FileResponse`.
Observed runtime: Python 3.12.9, Uvicorn 0.54.0, default httptools/Proactor.
Differential five-server runs (up to 20 requests of roughly 2 MB per server,
10-second timeout, no retries) passed 0/5 for plain `Response`, 4/5 for
`FileResponse`, and 5/5 for the final streaming response. An earlier streaming
run passed 3/5. Explicit Selector and h11 probes each passed 4/5, so neither is
claimed as a proven remedy. These local results do not establish Linux or
production transport behavior.

The [Uvicorn event-loop documentation](https://uvicorn.dev/concepts/event-loop/)
explains that Windows single-process mode uses Proactor and reload/multiple-worker
mode uses Selector; changing launch mode changes this runtime variable. It does
not establish the cause of the observed timeouts. Keep normal Linux loop/protocol
selection, and verify the actual deployment rather than treating a local override
as a universal fix.

To run the same native stress on the target Windows environment:

```powershell
$env:NEUROREADOUT_TRANSPORT_TESTS = '1'
python -m pytest tests/test_sitemap_transport.py -q
Remove-Item Env:\NEUROREADOUT_TRANSPORT_TESTS
```

The command makes every timeout a test failure. It does not retry failed requests,
increase the timeout or change event-loop/protocol selection. The normal suite
reports these five opt-in cases as skipped, alongside the deterministic checks.
