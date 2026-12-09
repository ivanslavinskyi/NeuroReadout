# Architecture

## Design

Keep one FastAPI application, one SQLite database and one worker process with bounded network concurrency. Jinja renders public content before JavaScript runs. Vanilla JavaScript adds bookmarks, theme switching and administrative actions. There is no Redis, Celery, SPA build step or second model reviewing the first model.

```mermaid
flowchart LR
    Sources[PubMed / arXiv] --> Ingestion[Parse and upsert source record]
    Ingestion --> SQLite[(SQLite + FTS5)]
    SQLite --> Worker[Bounded update worker]
    Worker --> Luna[GPT-6 Luna: one strict JSON]
    Luna --> SQLite
    SQLite --> HTML[FastAPI + Jinja public pages]
    SQLite --> Admin[Optional admin editing]
    Admin --> SQLite
    SQLite --> Sitemap[Immutable sitemap chunks]
```

## Module map

| Module | Responsibility |
|---|---|
| `config.py` | Environment configuration and absolute application paths |
| `database.py` | ORM models, connections, explicit schema v12 migration |
| `automation.py`, `automation_config.py`, `automation_budget.py` | Due discovery, operator limits, durable UTC-day reservations and status |
| `work_identity.py` | Exact DOI links, generation preference and public representative selection |
| `init_db.py` | Migration and explicitly requested topic/admin initialization |
| `ingestion.py` | Upsert by source identity, source snapshots, edit protection |
| `fetch_pubmed.py`, `fetch_arxiv.py` | Source parsing and bounded incremental collection |
| `collectors.py` | Shared fixed-window cursors, bounded HTTP retries and per-query isolation |
| `source_refresh.py` | Refresh legacy source records before explicit regeneration |
| `middleware.py` | Bounded request-body reads, including chunked requests |
| `source_queries.py` | Reviewed phrases and source-specific title/abstract query construction |
| `rss.py`, `topic_colors.py` | RSS serialization and validated label stylesheet |
| `content.py` | Shared content model, legacy fallback, public representation |
| `summarize_articles.py` | Prompt, strict JSON generation, conditional persistence |
| `pipeline.py`, `locking.py` | One locked run, bounded generation concurrency, limits and status records |
| `bulk.py`, `worker.py` | Fixed-membership durable jobs, recovery, progress, one separate worker process |
| `taxonomy.py` | Bounded controlled IDs/labels/semantic definitions, generated schema descriptions and filter mapping |
| `queries.py` | Shared visibility/search/filtering and bibliographic exports |
| `sitemap.py` | Chunk generation and atomic index publication |
| `auth.py` | Opaque sessions, CSRF and login attempt limits |
| `main.py` | Application factory, HTML routes and public/admin API |
| `templates/`, `static/` | Autoescaped HTML, shared styles and progressive enhancement |

## Article model

Original `title`, `authors`, `abstract`, `summary`, source URL/date and category remain readable. The original title is never replaced by the AI headline. `ai_content` stores the single JSON object; `summary` and `keywords` are mirrored for search and compatibility.

New fields include source ID, DOI, journal, source status, date precision, source JSON snapshot, stable slug, duplicate alias, generation status/model/prompt version/input digest, attempts/error, previous JSON, timestamps and edit/visibility flags.

- `ai_status`: `pending`, `ready`, or `failed`; this is processing state, not an editorial approval workflow.
- `is_hidden`: independent visibility switch used by every public content endpoint.
- `manual_edit`: protects the whole generated JSON from scheduled replacement.
- `manual_metadata`: independently protects bibliography and abstract from source replacement.
- `regenerate_requested`: explicit replacement request, retaining the protection until success.
- `revision`: optimistic concurrency guard against stale admin saves and model results arriving after edits.
- `duplicate_of`: preserved old record ID pointing to the canonical source-identity record.

Failed regeneration keeps an existing usable summary visible. A new pending record may expose source metadata and a preparation message, but is excluded from the sitemap until it has a nonempty summary. Legacy summaries use a deterministic fallback title/description without extra model calls.

## Migration

`Database.migrate()` runs explicitly, under `BEGIN IMMEDIATE`, and records `PRAGMA user_version=11`. Startup only checks this version. It does not create topics, administrator accounts or reassign uncategorized articles.

The migration adds fields and indexes, initializes existing nonempty summaries as ready, generates stable slugs and builds FTS5. Source IDs are extracted from recognized PubMed/arXiv URLs. arXiv version suffixes are normalized. For a repeated source identity, the earliest ID remains canonical and every other record is retained as an alias; no title similarity matching or row deletion occurs. Future ingestion updates the canonical record from the source.

Upgrading an existing v2 database adds the collection window boundary and rebuilds only the search index/triggers. It preserves article content, protection flags, visibility and revisions.

Schema v4 adds `content_version`, previous provenance, `update_jobs` and `update_items`. Job creation and item commits are transactional; the successful content write and item completion share one transaction. A partial unique index permits one active update job. No model request runs inside those transactions.

A partial unique index enforces `(source, source_id)` for canonical records. Foreign keys are enabled on every connection. Unknown legacy category references are cleared. WAL and a 30-second busy timeout support short web writes alongside the single worker. Do not run DDL/migrations while the service is accepting traffic.

## Search and rendering

FTS5 indexes the original title and generated headline, abstract, summary and keywords through insert/update/delete triggers. Separate external-content columns keep the original and generated titles distinct, and also index authors and journals. AI/manual changes update the index through triggers. Bounded NFC-normalized search expressions are bound parameters. New forms use qv=2 for all words and quoted phrases; omitted qv keeps older all-word query semantics. Date/ID ordering and BM25 relevance have stable tie-breakers. Structured, escaped match segments and contextual snippets are rendered by Jinja; API/export/citation fields remain plain text. See [Search](SEARCH.md).

Public feed, topics, details and information pages are rendered on the server. Untrusted text is autoescaped; JavaScript builds dynamic nodes with `textContent`. JSON-LD uses Jinja's safe JSON serializer, not model-authored markup. Source links are restricted to HTTP(S) schemes. The API serves current database state; there is no public HTML cache requiring invalidation.

Topic counts use one grouped public-membership query rather than repeating the complete visibility query per category. Schema 9 adds indexes for canonical DOI groups and public visibility, including a DOI-leading index for correlated peer checks. `catalogue_cache.py` retains bounded ordered ID lists and shared counters, checking the transactional public revision on every lookup. Full article bodies and HTML are not cached. Rendering reuses the request session; cache admission never holds a pooled connection while waiting. See [Catalogue performance](PERFORMANCE.md) for invalidation, bounds and cold-query behavior. Topic updates, like article updates, use `BEGIN IMMEDIATE` plus a client revision; stale or missing revisions receive HTTP 409.

The browser workspace uses one versioned `neuro-workspace-v1` value for the library, searches and collections. `workspace.js` reads legacy `neuro-library-v2` and `neuro-searches-v1` values when no new workspace exists; legacy keys are retained. Successful edits commit the complete validated workspace in one local-storage write. JSON imports validate limits and merge before writing. Comparison, theme and feed display preferences remain separate. See `AUDIT_IMPLEMENTATION.md` for limits and merge rules.

Feed filter chips are server-rendered links. Removing one filter preserves the other conditions, sorting and page size while dropping the offset. Removing a topic on its topic route moves to the main feed; other removals stay on that route. Clear all filters returns to the unfiltered feed with default ordering/page size. Keyword text is visible in the advanced filter form and is preserved on submission.

`neuro-feed-view-v1` stores only the cards/compact display preference. Compact rows keep complete headlines and source notices visible and initially hide summary paragraphs; a per-paper button reveals the existing text. Save, read, source and comparison controls remain available. Without JavaScript, the feed uses expanded cards and filter links continue to work.

The comparison page renders stored facts as a semantic table, one row per characteristic and one column per available paper, with explicit row/column headers. Its bounded scroll region keeps horizontal overflow within the table, supports keyboard focus and uses sticky column headings. Row headings also stay visible on wider screens; narrow cells repeat their characteristic label while the separate row-header column is visually collapsed, retaining semantic header associations. Paper details above retain full headings and source notices. Missing scalar facts and empty controlled-tag lists have neutral placeholders. Previously selected records that become unavailable can be removed individually without exposing their hidden content. No browsing action invokes generation.

## URLs and sitemap

Article paths use `/articles/{id}-{slug}`. The initial slug persists through AI/manual headline changes. Wrong slugs and preserved duplicate IDs redirect with 301; missing or hidden records return 404. Topic slugs are immutable in the editor. Ordinary feed/topic pagination is indexable with a self-canonical URL. Search, filter combinations, alternative sorting, reading lists, saved searches, comparisons and administration use noindex. RSS also sends an X-Robots-Tag noindex header. These routes are excluded from sitemap. Public noindex pages remain crawlable so crawlers can read the directive.

Sitemap chunks contain at most 10,000 URLs and are checked against the 50 MB limit. Public URLs are stable (`/sitemap-catalogue-N.xml`); immutable generation files are private storage selected by an atomic DB pointer. Historical generation URLs alias current chunks with HTTP 200, including valid empty maps for retired slices. Compatible last-complete snapshots remain readable while an update is pending or fails. Origin/policy mismatches or missing active files still return 503 with Retry-After. Unchanged complete publications skip rebuilding. Database triggers persist revisions in the source transaction; a cross-process lock serializes builders and the web retries pending/missing publications every 30 seconds. See [Sitemap publication](SITEMAPS.md).

## Deliberate limits

Single-host storage and locking are intentional. Use one Uvicorn worker initially. The durable update worker runs separately. Sequential mode releases the shared pipeline lock between items; parallel archive mode holds it until all dispatched items have drained and recovers interrupted items only at startup. Run the ordinary pipeline through one timer; the admin's bounded trigger shares the same lock. A process crash releases the OS lock; its run is marked interrupted when the next run starts. No automatic job recovery claim is made between those runs.

The app does not perform a complete historical metadata backfill, infer absent scientific facts, provide synced accounts, or send notifications itself. These can be added when there is evidence of need. Operations exposes status and exit codes for an external monitor.

`topics.py` owns the topic policy fingerprint, effective manual/generated decision and shared collection visibility/category matching. `source_queries.py` supplies source-specific discovery queries. The flat v5 response contains thematic decisions; no separate model or queue is introduced. See TOPIC_RELEVANCE.md.

`relevance.py` provides the shared substantive-connection boundary for topics and condition tags. Its text participates in the policy hash, so changing global semantics also invalidates pinned jobs. Contract 6 changes interpretation, not storage shape or SQLite schema.


Parallel archive execution uses `parallel_worker.py` and `pacing.py`: one owner, up to 32 threads, separate database sessions and short SQLite `BEGIN IMMEDIATE` transactions. No database transaction spans a source or LLM request. The existing per-item revision, policy, manual-edit, atomic-commit and retry rules are shared with sequential processing. Source starts are paced per service across threads. The owner excludes ordinary pipeline runs for the duration of a parallel archive campaign.


PubMed collection windows exceeding the ESearch 10,000-result limit are reduced
by calendar days, preserving the lower watermark and the two-day overlap. The
new cutoff and reset page offset are persisted before retrying. Later runs resume
the same smaller window; only completion advances the watermark. A dense minimum
window remains an explicit error rather than silently dropping results. Query
syntax errors are not treated as volume errors. No schema migration or queue
service is needed. See the [NLM ESearch documentation](https://www.ncbi.nlm.nih.gov/sites/books/NBK25499/)
for the source limit.


Routine discovery and publishing use independent daily/catch-up/update cursors, a persistent ordinary article queue and SQLite budget reservations. New papers have priority; existing summaries have a separate sub-limit. The host timer is external. Schema 8 preserves existing content and budgets, adds arrival dates and frozen PubMed ID lists, and resets legacy live-search offsets for safe replay. See [Automatic publishing](AUTOMATIC_PUBLISHING.md).
