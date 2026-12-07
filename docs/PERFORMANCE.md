# Catalogue performance

The home page, topic pages, article-list API and RSS share a bounded in-process
catalogue cache. Article bodies and HTML are always read/rendered for the current
request. No migration, Redis service or content regeneration is required.

## Connection ownership

HTML rendering reuses the route's database session for navigation and analytics
settings. It does not check out a second connection while holding the first.
Before calling the catalogue cache, a topic route releases its lookup session.
The cache acquires its admission lock **before** opening a database session.
Waiting requests therefore do not consume the SQLAlchemy connection pool.

## Cached data and freshness

- Ordered article IDs are selected using the existing visibility, DOI, topic,
  date and search rules. Pagination slices that sequence; only the selected
  articles are hydrated. The live visibility predicate is checked again when
  loading those article bodies.
- Totals come from the exact ID sequence. Topic membership counts use the
  existing grouped query. Arrival counters retain UTC discovery semantics.
- Every cache lookup reads `sitemap_state.requested_revision`. Existing schema-12
  triggers change this revision with public article edits, visibility changes,
  relevant DOI peer changes and category changes, including commits by another
  process. A new revision or UTC date invalidates cached results immediately on
  the next lookup. Rebuilds spanning different revisions are not retained.
- ID sequences and topic counts expire after five minutes; arrival counts after
  30 seconds, retaining their actual `as_of` timestamp. Time-based arrival changes
  without a write can therefore take up to 30 seconds to appear.
- Relevance ordering is not cached: BM25 depends on the complete FTS corpus,
  including nonpublic records that need not increment the public revision.
- Each app/database owns its own cache. Each process rebuilds independently.
  Database restore/replacement requires restarting the application, as before.

At most 128 entries and 500,000 IDs are retained (roughly tens of MiB rather than
article texts). A single full result is capped at 100,000 IDs. Larger results
use bounded per-page entries and a cached overflow marker; offsets and page sizes
remain part of those page keys. Empty results also consume an entry/weight.

Cold work is serialized within each process to avoid duplicate rebuilds and
CPU saturation. Waiting for admission is capped at five seconds; excess demand
receives HTTP 503 with `Retry-After: 5` and `Cache-Control: no-store`. This bounds
admission waiting, not SQL execution time. A process restart, publication batch,
new search or expiry can still cause a cold SQL scan. This change does not claim
that every unique query executes in constant time.

## Crawl limits

Both MainServer nginx templates allow 30 **filtered catalogue** requests per
minute per client IP, with a burst of 10. The shared bucket applies only to
nonempty search/filter parameters (`q`, `keyword`, `source`, `study_design`,
`study_system`, `method`, `condition`, `category_id`) or nondefault sorting
(`order` other than `desc`, `sort_by` other than `date`) on `/`, `/topics/{slug}`,
the article-list API and `/rss.xml`. A topic path overrides `category_id` in the
application, so that redundant parameter alone does not trigger its limit.

Home, topic landing pages, ordinary `offset`/`limit` pagination, default sort,
empty filter controls, tracking parameters and unfiltered RSS/API requests do
not consume the bucket and remain accessible even after it is exhausted.
Article details, sitemaps, robots, citation endpoints and assets are outside it.
Excess filtered requests receive HTTP 429; login limits remain separate.

Google common crawlers, including Googlebot, are exempt from this catalogue
bucket even on filtered URLs. The nginx `geo` lookup uses the actual client IP
and Google's official `common-crawlers.json` CIDRs, never User-Agent or an
untrusted forwarded header. This avoids slowing the whole site's Google crawl
because of 429 responses on filtered URLs. It does not exempt login or bypass
authentication, and cannot prevent application overload/errors by itself.

`update_google_crawlers.py` updates the dedicated geo include daily through
`neuroreadout-google-crawlers.timer`. It validates CIDRs, installs atomically,
runs `nginx -t`, and gracefully reloads only when the list changes. Failed
downloads leave the last good list intact; failed validation/reload restores it.
Monitor failed updater units and list age: a stale list can miss newly added IPs.
Bootstrap the include before installing either template; see [MainServer](MAIN_SERVER.md).

Multiple readers behind a shared NAT still share the filtered-query allowance.
The current direct-to-nginx deployment supplies the real client address. If a
CDN is introduced, configure trusted proxy addresses before using these limits.
Robots.txt, canonical URLs and the existing `noindex,follow` policy for filtered
results are unchanged; Google can still fetch those results to read `noindex`.

## Header logo

The shared header uses lossless WebP variants at 46/92/138 pixels with 1x/2x/3x
`srcset` and explicit 46x46 dimensions. They are 2,164 / 5,500 / 9,626 bytes,
instead of the 573,903-byte, 1254x1254 PNG. The approved master remains unchanged
for larger artwork and favicon generation. Rebuild variants with
`python tools/build_header_logo.py`; no image library is needed at request time.

## Validation and rollout

Regression tests cover exact SQL parity, secondary topics, DOI ambiguity,
independent-writer invalidation, midnight, cache expiry and bounded memory,
concurrent misses, admission failures and HTML routes with a one-connection pool.

Run the benchmark against a private **offline snapshot**, never by directing a
load test at production:

```bash
python tools/backup_db.py /path/to/source.db test-results/performance-snapshot.db
python tools/benchmark_catalogue.py --database test-results/performance-snapshot.db --output test-results/catalogue-performance.json
```

The benchmark opens SQLite in read-only/query-only mode. It compares previous
uncached query results with cold/warm cached results, then measures server-side
HTML requests with six concurrent clients. It does not start the application
lifespan, sitemap builder, workers, collectors or model requests. Report timings
with corpus size and host context; these are not mobile Lighthouse scores.

Deploy code and templates together. Schema remains 12. Restart only the web
service to load the code. Install the reviewed nginx vhost template, run
`nginx -t`, and gracefully reload nginx to activate crawl limits. No changes to
worker scheduling, model budgets, CPU quota or pool size are required. Retain the
previous release and vhost for rollback; there is no data migration to reverse.

After rollout, measure cold/warm TTFB for home and all topics, check normal search,
article and RSS behavior, then inspect pool timeouts, HTTP 429/503 rates and CPU
throttling. Repeat mobile PageSpeed after the server behavior is stable.

## Local acceptance, 7 December 2026

The offline suite passed 625 tests, with five optional tests skipped. All 20
cache regression cases passed again after the oversized-result fallback change.
The 11 pagination browser scenarios and full Chromium/WebKit flows passed.
Both nginx templates passed `nginx -t` using memory-only configurations; neither
was installed or reloaded on production.

An isolated local snapshot contained 53,106 records, of which 33,593 were public.
It was upgraded to the existing schema 12 only for the offline HTML benchmark.
Original SQL and cached paths agreed on totals, ordered page IDs, topic counts
and arrival counts. On this Windows host, the warmed original home query stages
took 6.58 seconds, the first cached pass 5.15 seconds, and subsequent cached
queries 0.024 seconds. Warm complete HTML responses for home and four topics
took 27–30 ms. Eighteen requests with six concurrent clients all returned 200,
in 112–247 ms. These are local ASGI/server measurements, not network TTFB or
production/mobile scores; cold catalogue work remains material.

## Production acceptance, 7 December 2026

Commit `9d979ef` was activated at 11:19 UTC after all three CI jobs passed.
Public HTTPS probes measured home TTFB falling from 4.377 s to a repeat median
of 0.177 s, and topic medians of 0.165–0.210 s versus 4.082–6.231 s before.
First observed responses after activation were 1.271–1.558 s. All 20 probes
returned 200. See [MainServer](MAIN_SERVER.md) for the full table, methodology,
backup location and rollback. Production traffic may warm or invalidate caches;
these measurements do not replace a fresh mobile PageSpeed run.
