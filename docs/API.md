# API reference

The machine-readable schema is available at `/openapi.json`. Interactive Swagger/ReDoc pages are disabled so the application does not need external scripts or a weaker Content Security Policy. Public responses contain current visible data. Admin routes require the session cookie; a public OpenAPI definition does not grant access.

## Public routes

| Method and path | Behavior |
|---|---|
| `GET /` | Server-rendered searchable feed with global UTC arrival counts for today, last 7 and last 30 calendar days |
| `GET /topics/{slug}` | Server-rendered topic feed |
| `GET /articles/{id}-{slug}` | Article with metadata and source links; wrong slug → 301 |
| `GET /articles/{id}` | Redirect to canonical article URL |
| `GET /searches/` | Browser-local saved searches, noindex |
| `GET /compare/?ids=1,2` | Up to four unique visible papers; missing records omitted, noindex |
| `GET /rss.xml` | RSS 2.0 using q/keyword/category_id/source and controlled research filters; at most 50 ready-summary records, newest added first |
| `GET /topic-colors.css` | Validated category colors and contrasting text, noindex |
| `GET /library/` | Browser-local Library; `?view=read` opens explicit read history. Saved views support browser-side `collection` and `status=read|unread` filters; noindex |
| `GET /{slug}/` | Published CMS page; its old published slug redirects with 301; draft/trashed pages return 404. Five information pages are seeded during migration |
| `GET /sitemap-pages.xml` | Dynamic sitemap of published CMS pages; included in the generated sitemap index |
| `GET /page-media/{filename}` | Uploaded image, public only when referenced by a published page; otherwise requires an admin session and returns 404 to anonymous visitors |
| `GET /health` | Database schema readiness and application version |
| `GET /api/articles` | `{total, offset, limit, results}` |
| `POST /api/discovery` | Optional same-site semantic search and paper suggestions, described below |
| `GET /api/articles/{id}` | One visible article with plain citation |
| `GET /api/articles/count-today` | `{count}` of visible catalogue records first added today in UTC; legacy records fall back to stored addition date |
| `GET /api/categories` | Topics and visible canonical record counts |
| `GET /api/articles/{id}/citation?format=ris` | RIS, `bibtex`, or `text` attachment |
| `GET /api/export/csv`, `/api/export/json` | Filtered export, at most 1,000 rows from offset |
| `GET /api/export/weekly-pdf` | 410; unsafe legacy PDF renderer retired |
| `GET /robots.txt`, `/sitemap.xml` | Crawl guidance and prebuilt sitemap index |

Feed/API/export filters: `q` (up to 200 characters), `qv` (`1` for existing all-word URLs, `2` for words and quoted phrases with a 20-word limit), `keyword` (up to 100), `category_id`, `source` (`PubMed`/`arXiv`/empty), `order` (`asc`/`desc`), `sort_by` (`date`/`id`/`relevance`), controlled `study_design`, `study_system`, `method`, `condition` (IDs from `taxonomy.py`, empty means unrestricted), `offset` (0–1,000,000), `limit` (1–250; default 20). Relevance orders text matches best-first, ignoring `order`; date ordering remains the default for existing URLs. HTML highlights are separate from plain API/export content. See [Search](SEARCH.md). Export uses the same filters and offset but its own 1,000-row cap, returned in `X-Export-Limit`.

HTML feeds use the browser's `neuro-page-size` cookie (an integer from 1 to 250) only when the URL has no explicit `limit`. Invalid preference values are ignored. The page-size control starts at the first result and retains applied filters, sort order and the current topic route. Pagination and filter-removal links include the effective limit explicitly, so following them does not reinterpret the page size. API and RSS requests do not use this browser preference; the article API defaults to 20 and RSS keeps its fixed 50-record maximum. Load more requests the next ordinary HTML page and appends its cards; ordinary previous/next links remain available.

Article JSON exposes generated `title`, `summary`, `seo_title`, `seo_description`, `keywords`, nullable `study_type`/`limitations` and `research_question`/`population`/`sample_size`/`comparator`/`key_result`, plus nullable `primary_outcome`/`follow_up`, controlled `study_design`/`study_systems`/`methods`/`conditions`, application-assigned `content_version`, display `facet_labels`, `original_title`, source-derived `source_types` (possibly empty), source bibliography, category, local `path`, safe source `url`, `date_label` and `is_legacy`. Raw abstracts and internal generation/error state are not public API fields. Dates may be null; use `date_label` for precision-aware display. `publication_date` is an eligible publication anchor, accompanied by `date_precision` and `publication_date_kind`; `display_date`/`display_date_kind` describe a separately labelled fallback. `date_details` preserves date meanings and `exact_publication_date` is null unless a nonfuture exact publication day is known. The admin API retains the stored date/precision in its editable fields and accepts optional `date_precision` (`day`, `month`, `year`). See [Publication dates](PUBLICATION_DATES.md).

RSS ignores pagination, limit and sort values, using a fixed maximum of 50 ready-summary records ordered by descending ID. Its item title is the original scientific title; GUID is the stable bare article URL. XML is serialized safely; descriptions escape embedded source text as HTML. Saved searches are browser state, not a server-side subscription or email service.

Hidden and unknown articles return 404, including citation routes. Alias IDs resolve to the canonical record in the API and redirect in HTML. CSV neutralizes spreadsheet formula prefixes. Citation exports always use original scientific titles and strip line breaks from bibliographic values.

CSV includes all seven research-fact fields, controlled tags and `content_version`. Array cells contain JSON arrays of stable IDs; null facts are empty cells and legacy version 0 remains the literal `0`.

## Semantic discovery

Send JSON in a POST body of up to 8 KiB. This UI endpoint is excluded
from the generated schema. It accepts one of the following requests.

```json
{"mode":"search","q":"Can we predict when someone will have a seizure?","filters":{"source":"PubMed"}}
```

```json
{"mode":"related","ids":[88484]}
```

```json
{"mode":"library","ids":[88484,83104]}
```

Search accepts up to 200 characters and 20 words. Related takes one public ID.
Library takes one to three distinct public IDs selected by the reader.
Optional filters are `source`, `keyword`, `category_id`, `method`, `condition`,
`study_design` and `study_system`. Responses contain `mode`, `papers` and
`exact_url`. Search returns up to 10 public papers, related up to 3, and Library
up to 20 candidates before local exclusions. Each entry includes a short
`reason`. A recognized identifier or quoted query returns an empty list
and a relative URL for standard search. Otherwise `exact_url` is null.

Responses use `private, no-store`. Disabled discovery returns 404, cross-site
browser calls 403, oversized requests 413 and invalid input 422. The web
process allows 45 requests per minute per client address (429) and six
concurrent ranking requests. Saturation, ranking failures or a changed
catalogue during hydration return 503. Retry later or use standard search.

## Authentication

1. POST JSON `{username, password}` to `/api/admin/login`, with `X-Requested-With: NeuroReadout` and same-origin credentials.
2. The response sets a 12-hour HttpOnly, SameSite=Strict cookie (`Secure` on HTTPS) and returns `{username, csrf_token}`.
3. Keep the CSRF token in memory. Send it as `X-CSRF-Token` on every admin mutation.
4. `GET /api/admin/session` restores the CSRF token after a page refresh.
5. `POST /api/admin/logout` revokes the session and clears the cookie.

Cross-site requests are rejected. There are no bearer/JWT tokens or tokens in localStorage. Login attempts are bounded to ten per client IP per 15-minute window. Password reset via CLI revokes all sessions. Session validity also requires the administrator record to still exist.

## Admin routes

| Method and path | Payload/result |
|---|---|
| `GET /api/admin/articles?q=&status=&offset=0` | 20 canonical records; status: empty, pending, ready, failed, hidden |
| `GET /api/admin/articles/{id}` | Public fields plus editable content, abstract, revision, prompt_version and processing/protection state |
| `PUT /api/admin/articles/{id}` | Required `revision`; optional `content` JSON and source fields |
| `POST /api/admin/articles/{id}/action` | `{revision, action}` |
| `GET /api/admin/categories` | Topic settings and counts |
| `POST /api/admin/categories` | Create validated topic |
| `PUT /api/admin/categories/{id}` | Replace settings; slug cannot change |
| `GET /api/admin/stats` | Canonical total/status/hidden counts, separate aliases/exhausted counts, worker lock state, model/limit and latest ten runs |
| `GET /api/admin/updates?category_id=&source=` | Corpus contract counts, filtered eligible count, worker availability and latest ten durable jobs with progress/diagnostics |
| `POST /api/admin/updates` | `{count, request_key, category_id: null, source: ""}`; 202 creates a fixed selection, no model call; repeated request_key returns the original job |
| `POST /api/admin/updates/{id}` | `{action: "pause" / "resume" / "cancel"}`; affects the remainder of a job |
| `POST /api/admin/run` | `{fetch: false}` processes pending papers; `true` also collects; 202 only after reserving the worker lock; busy returns 409 |

Editable source fields: `original_title`, `authors`, `journal`, `doi`, `publication_date` (ISO date or null), `abstract`, `category_id` (existing ID or null). Only explicitly submitted fields change. Bibliography changes set `manual_metadata`; category-only changes do not. Title/abstract changes queue eligible automatic content; bibliography-only changes do not. `needs_source_refresh` explains legacy source refresh in the editor. Normalized stored/public `content` must match `docs/article-content.schema.json`; compatible manual payloads may omit newer nullable/array fields, which receive null/empty defaults without upgrading the stored contract version.

Actions: `hide`, `restore`, `retry`, `regenerate`, `automatic`, `automatic_metadata`, `rollback`. Model requests are queued for the next ordinary pipeline run, not executed inside an article-save request. A failed replacement preserves existing content.

Topic fields: `name` (lowercase slug), `display_name`, `search_queries` (comma-separated, at most 20 queries/2,000 characters), `color` (`#RRGGBB`), `is_active`. The editor exposes a color picker. Saved colors apply to labels in the feed, detail, reading list and comparison through an external stylesheet; black or white label text is selected for contrast. Disabling collection retains the topic and its papers. There is no normal hard-delete endpoint for articles/topics.

Durable jobs permit one queued/running/waiting/paused job at a time (409 otherwise). Count is a positive integer up to 1,000,000 and must not exceed matching eligible rows (422). The current corpus is smaller. Request keys contain 8–100 alphanumeric/underscore/hyphen characters. One job selects exactly count IDs, regardless of the ordinary BATCH_LIMIT. See `BULK_UPDATES.md` for state and billing semantics.

Job responses include the fixed selection's `filters` (topic ID, source and topic-policy hash), target contract/prompt and model. Resume rejects a changed contract, prompt, model or topic policy with 409; cancel the remainder and create a new job with the current configuration.

Errors: 401 for expired/missing sessions; 403 for CSRF/origin; 404 for unavailable records; 409 for stale revisions/duplicate slugs/inapplicable actions/busy worker; 413 for bodies over 128 KiB (5 MiB for the page-image upload route); 422 for invalid payloads; 429 for rate limits. Admin responses are `Cache-Control: no-store` and noindex.

## Page management

All `/api/admin/pages` endpoints require the existing admin session. Mutations, including preview and media upload, require the same origin and `X-CSRF-Token`. Page operations do not call the model or start a worker.

| Method and path | Payload/result |
| --- | --- |
| `GET /api/admin/pages?q=&status=all&offset=0` | `{results,total,offset,limit}`; 30 per page, newest updated first. Status is `all`, `draft`, `published` or `trash`; `all` excludes trash. Search matches draft title or slug |
| `POST /api/admin/pages` | Draft fields below; 201 returns the new draft page |
| `GET /api/admin/pages/{id}` | Full page object with draft and published snapshot |
| `PUT /api/admin/pages/{id}` | Full draft fields plus required `revision`; saves draft only |
| `POST /api/admin/pages/preview` | Draft fields; returns `{html}` containing the escaped title and safely rendered document; does not save |
| `POST /api/admin/pages/{id}/publish` | `{revision}`; publishes the saved draft |
| `POST /api/admin/pages/{id}/unpublish` | `{revision}`; removes the live snapshot, retaining draft/history |
| `POST /api/admin/pages/{id}/trash` | `{revision}`; removes publication and moves the page to trash |
| `POST /api/admin/pages/{id}/restore` | `{revision}`; restores a trashed page as a draft |
| `GET /api/admin/pages/{id}/history?offset=0` | `{results,total,offset,limit}`; 50 entries newest first. Entries contain `id`, `action`, `title`, `created_at` |
| `POST /api/admin/pages/{id}/history/{history_id}/restore` | `{revision}`; restores that page's historical content into its current draft |
| `POST /api/admin/pages/media` | Raw image bytes, not multipart/JSON; `Content-Type: image/png`, `image/jpeg` or `image/webp`; returns `{url,width,height}` |

Draft fields: `title` (1–160 characters, not blank), `slug` (1–80 lowercase letters/digits with separating hyphens), `description` (0–320 characters), `document` (rich JSON), `nav_label` (0–80 characters), `nav_order` (integer -1000–1000), `show_in_footer` (boolean). Unknown fields are rejected. An empty navigation label falls back to the title. The SEO title uses the page title and site name. Saving requires the full draft, not a partial patch.

A page response contains `id`, `revision`, `draft`, `published` (snapshot or null), `status` (`draft`, `published`, `trash`), `has_unpublished_changes`, `created_at`, `updated_at` and `published_at`. Draft saves never alter live content, navigation, metadata or URL. Publish requires text or an image. Slug conflicts include application routes and other pages' draft, published and historical paths. Stale revisions and URL conflicts return 409. Renaming a published page creates a 301 alias; aliases do not expose unpublished or trashed content.

The document schema accepts the locally bundled editor's restricted Tiptap node/mark set. Both input and normalized document are limited to 100 KiB, with 3,000 nodes, depth 16 and 80,000 text characters. Arbitrary HTML, unknown attributes and unsafe link schemes are rejected with 422. Image nodes accept only generated `/page-media/<32-hex-id>.png|jpg|webp` paths. See [Page management](STATIC_PAGES.md) for node types and editing behavior.

Image inputs are limited to 5 MiB, 20 megapixels and 10,000 pixels per side. The MIME type must match the decoded single-frame image. Images are re-encoded without metadata; output above 10 MiB is rejected. Draft images require an administrator to read them, and page trash does not delete their stored files.

Homepage arrival totals use first discovery time, falling back to the stored addition date only for legacy records. Seven- and thirty-day periods include today in UTC. Future timestamps are excluded; publication changes and regeneration do not create new arrivals. The counts follow public visibility and are independent of search filters.

## Topic assessment (contracts 5–6)

Public articles expose `topic_status`, `primary_topic`, `topic_ids`, `topic_reason` and `in_collection`. Secondary topic membership is included in `category_id` filters. Collection endpoints exclude newly pending, out-of-scope and inconclusive records; retained direct pages/citations remain accessible with noindex. Legacy unassessed records remain outside public collections.

`GET /api/admin/articles` accepts `topic_status` (`unassessed`, `matched`, `out_of_scope`, `insufficient_information`). Article detail adds `topic_override`, `topic_policy_version`, `topic_pending` and `discovery_queries`. `PUT /api/admin/articles/{id}` accepts a `topic_override` object containing the four thematic fields; null releases the override. Revision checks apply, and topic IDs must exist. The override is independent of generated-content protection.

Saving the `content` object edits prose/facts while retaining the stored generated thematic fields, including when an old client omits them. Use `topic_override` to change a thematic decision explicitly.

Category forms expose `scope_definition`, `pubmed_queries` and `arxiv_queries`. Queries are one per line for each source; blank selects the documented shared/default fallback. Admin category responses also include `effective_pubmed_queries` and `effective_arxiv_queries`. Stats add `topics` counters and `topic_policy_version`. See TOPIC_RELEVANCE.md for policy hashes and job invalidation.

Source input provenance: public article JSON additionally exposes `source_text_type`, `source_text_label`, `source_text_notice` and `summary_basis`; CSV includes `source_text_type`. The admin editor shows the same basis and labels its editable input as Source text. See [Source inputs](SOURCE_INPUTS.md).


The model wire schema is `docs/article-generation.schema.json`: its `conditions`
object contains a support phrase or null for each existing condition ID. The
application normalizes this into the same condition-ID arrays used by public
responses, exports, filters and admin edits. Clients do not submit evidence maps.

`GET /api/admin/updates` and `POST /api/admin/updates` accept optional `before_id`
(integer 1–2147483647). Only article IDs strictly below this boundary are eligible;
preview and job creation use the same filter. The value is retained in job filters.
Omit it to consider all eligible papers. Corpus totals still describe the full
archive, while `eligible` describes the filtered selection. No job starts from GET.


## Routine publishing options

`GET /api/admin/automation` returns persisted options (or initial defaults).
`PUT /api/admin/automation` replaces them with an object containing `enabled`
(boolean), `daily_limit` (0–100000), `update_daily_limit` (0–daily_limit),
`batch_limit` (1–500) and `concurrency` (1–32). All numbers must be integers;
unknown keys are rejected. Authentication, origin and CSRF protections apply.
Saving does not start processing or install a schedule. Budget/pause changes
are read before each request; batch/concurrency changes apply next tick.

`GET /api/admin/stats` includes `automation`: `options`, `budget` (UTC day,
total/update usage, limits and remaining reservations), `new_queue`,
`update_queue`, `linked`, `ambiguous_doi_groups`, `public`, `sources` (per-lane watermark, missing and
unfinished query counts), `last_run` and `warnings`. Source watermarks represent
window coverage, not the time the host last invoked the timer. Schema 8 lanes are
`new` (daily arrivals), `bootstrap` (finite catch-up), and `updates`. Each source
includes `windows` with topic/query, inclusive searched calendar dates (`since`,
`until`), snapshot capture time, imported/total/remaining IDs, cumulative new count
and last-completed progress. Null totals mean unknown; `pinned_remaining` excludes
uncaptured lists. The source-level `through` watermark is exclusive. No model calls
are made by these endpoints. See [Automatic publishing](AUTOMATIC_PUBLISHING.md).

Public discovery selects one qualifying record per unambiguous cross-source DOI; groups with multiple canonical IDs within a source remain separate. Linked
source-version direct URLs remain accessible with their own content and noindex
when not the representative. Existing PMID/arXiv alias redirects are unchanged.
`/api/admin/updates` corpus counters add `linked`, separating DOI-covered records
from records without usable source text.

Public article JSON includes nullable `discovered_at` (first local insertion),
`source_created_at` (PubMed CRDT or arXiv initial posting) and
`source_created_precision` (`day` for PubMed, `second` for arXiv). These are separate
from publication/display dates and do not supply RSS or JSON-LD publication dates.
