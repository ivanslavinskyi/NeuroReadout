# Development and verification

## Repository

The current application lives at the root of [ivanslavinskyi/NeuroReadout](https://github.com/ivanslavinskyi/NeuroReadout), with `main` as the default branch. Clone that repository and run commands from its root. In the original local workspace the same root is the `app/` directory; sibling backup and legacy directories are not part of the repository.

Use NeuroReadout in public UI, metadata, exports and documentation, and `https://neuroreadout.com` as the production origin. Keep the loopback default for local development. Admin clients send `X-Requested-With: NeuroReadout`; update client and server together. The [migration guide](MIGRATION.md) covers domain changes and existing browser data.

## Environment

Use Python 3.12 and install `requirements-dev.txt` in an isolated virtual environment. Runtime dependencies are pinned in `requirements.txt`; changes to FastAPI/Starlette, OpenAI or Pydantic should be verified together. `create_app(settings, db_store)` supports isolated integration tests. Importing model modules does not create or seed the database.

Run:

```bash
python -m pytest -q
python -m pip check
node --check static/app.js
node --check static/admin.js
node --check static/research.js
```

The tests never call the real model or data sources. Fixtures create temporary SQLite databases with real migrations, FTS5 and foreign keys. Test credentials are synthetic. The application factory avoids pointing tests at a real server database.

## What the suite covers

- Strict JSON request parameters, required keys/types, refusal, truncation, empty/oversized inputs.
- Legacy preservation, bounded work, manual protection, explicit replacement and concurrent source/manual/visibility changes.
- PubMed structured abstracts, dates and source status; arXiv normalization and HTTPS links.
- Idempotent ingestion, source snapshots, changed-input queueing and hiding persistence.
- Repeatable legacy migration preserving IDs/summaries and duplicate aliases.
- FTS queries, SSR titles/metadata, canonical redirects, validation and information pages.
- Login, HttpOnly cookie, CSRF/origin checks, rate limits, logout and deleted-user revocation.
- Manual editing, revision conflicts, rollback, category validation and XSS-safe rendering.
- Consistent hiding across feed, detail, API, exports and sitemap.
- CSV formula protection, retired PDF endpoint, worker lock and sitemap failure preservation.
- Pipeline continuation when a source fails.

CI runs offline tests and dependency consistency checks on Linux and Windows. A separate Ubuntu 24.04 browser job runs the isolated acceptance flow in Chromium and WebKit. Its OS image is pinned for compatibility with Playwright 1.58; update them together rather than relying on `ubuntu-latest`. CI does not deploy or make paid API calls.

## Browser checks

```bash
python -m playwright install chromium
python tools/ui_smoke.py --base-url http://127.0.0.1:8000 --channel chromium
```

Installed Chrome is used when `--channel` is omitted. Set `SITE_URL` to the same origin used by the browser. The script checks 320, 375, 390, 768, 1280 and 1440 px, an unbroken long title, detail pages, bookmarks and reading-list persistence. If local admin credentials are available in `.env`, it also checks login, article/topic editors, status and logout without saving changes to source articles. It saves screenshots under ignored `test-results/` and fails on page/console errors or horizontal document/card overflow. Inspect screenshots as well as the numeric checks: a control can technically fit while being unusably narrow.

### Complete isolated acceptance flow

```bash
python -m playwright install chromium webkit
# Linux/macOS; omit BROWSER_CHANNEL to use installed Chrome locally
BROWSER_CHANNEL=chromium python tools/review_browser.py
# PowerShell: $env:BROWSER_CHANNEL="chromium"; python tools/review_browser.py
```

This creates a temporary fixture database and local server. It covers public search/back navigation, reading list/RIS, login, empty admin search, status filters, unchanged saves, comma-bearing keywords, unsaved edits, manual save, rollback, stale revision recovery, hiding/restoration, topic editing/colors, worker status, dark theme and logout, followed by saved-search persistence/removal, RSS filtering, comparison selection/removal and mobile topic navigation. Model generation is mocked. Both engines check widths 320, 375, 390, 768 and 1440 px; screenshots and results are in `test-results/review/`. WebKit emulation is not a substitute for a physical iPhone check. Browser downloads must use trusted TLS; in managed Windows environments Node can use the system CA via `NODE_OPTIONS=--use-system-ca`. Do not disable certificate verification.

## Verified local baseline (2026-11-26)

The local migration was exercised against a **copy** of the current server snapshot:

The extended offline suite passed 101 tests, including RSS visibility/XML escaping/bounds, structured JSON backward compatibility, comparison limits, color validation and safe query-default updates, alongside provider-outage recovery, legacy source refresh, fixed collection windows, v2-to-v3 preservation, generated-headline search, chunked-body limits and operational freshness checks. Runtime dependency audit resolved 35 packages and reported no known vulnerabilities at the time of verification; this result is not a guarantee against undisclosed or later vulnerabilities. Browser smoke checks passed at all six listed widths without JavaScript errors. A single live PubMed record and a single arXiv record parsed successfully without being written to the application database.

- 51,233 records retained with original IDs, titles, abstracts and summaries unchanged.
- 392 repeated normalized source identities retained as aliases, including arXiv versions.
- SQLite quick check passed; no foreign-key violations.
- FTS5 search worked against the migrated corpus.
- Source snapshot SHA-256 remained `ae8f5673ae797170b41dfa03f6fb528edb3a70faa5d657700ef0d44e9cec6e56`.

Real GPT-6 Luna requests exercised four full PubMed abstracts (observational imaging, an open-label treatment study, a negative-primary-result RCT and an animal/mechanistic study), plus two synthetic protocol/incomplete-abstract cases. The review led to prompt 2.1, preserving numeric results and avoiding superiority/equivalence confusion. Three of the four stored legacy abstracts were clipped, which confirmed the need for source refresh before regeneration. This small qualitative review is not an accuracy benchmark or a guarantee of error-free summaries. Results were not written back to the article corpus; historical summaries were not regenerated in bulk.

The structured-facts extension (prompt 2.2) was validated with mocked strict responses and backward-compatibility tests; no additional live LLM requests were made at that stage. All 19 revised PubMed phrases returned results without query errors/warnings, and representative title/abstract queries for all four topics parsed successfully from arXiv. These checks validate syntax and sample relevance, not exhaustive recall. Contract 3 / prompt 3.0 adds closed facets, outcome/follow-up and durable update jobs; its initial acceptance used mocked model responses. Bulk tests include fixed 1,000-item membership, crashes, cancellation during source refresh/model calls, pause/resume, provider errors, transaction rollback, null-valid completeness, concurrent edits, auth/CSRF and version rollback. No real corpus jobs were created or processed during offline acceptance.

The follow-up consistency review added regression coverage for ordinary-batch reservations created mid-run, exhaustion recovery from a paused job, model-mismatch rejection on resume, manual versus diagnostic pauses in monitoring, isolated outcome/follow-up rendering, and complete CSV research fields/JSON array cells/version 0. Chromium and WebKit additionally exercise topic creation followed by bulk-filter use without a reload, plus preserved keyboard focus and open diagnostics across unchanged and changed polling responses. These are local, offline fixture scenarios; no production worker or real corpus update is started.

A subsequently authorized local live pilot updated the ten newest additions through the durable job handler using GPT-6 Luna. All ten completed with one recorded application attempt each; previous content was retained, other articles and ordinary pipeline runs were unchanged, and sitemap/UI checks passed. Recorded usage was 14,400 input and 5,403 output tokens. The worker stopped after this fixed selection. This is execution evidence, not a semantic-quality benchmark: review found an incorrect behavioral-testing tag for ciliary tissue measurements, publication audience used as study population, and inconsistent follow-up/comparator/limitations interpretations. Refine those definitions before a wider campaign. Legacy off-topic source matches also remain; regeneration does not reclassify the archive.

The contract-v4 refinement uses one generated schema, explicit tag/field definitions, supporting source publication types and GPT-6 Luna with medium reasoning in prompt 4.2. The 101-test suite covers schema export parity, old-content compatibility, publication-type propagation through both generation paths, v3→v4 rollback, ex-vivo filters and evaluation positive/negative controls. Chromium/WebKit fixture acceptance passed; local corpus checks covered the ten updated pages, comparison and new filters without browser errors.

Live development evaluated ten real abstracts and four explicitly synthetic boundary cases over several iterations. The first v4 pilot still produced semantic errors despite valid JSON. Final prompt-4.2 responses passed 12/14 initial reference annotations; source review identified two annotation issues (requiring a primary endpoint when none was ranked, and forcing a future-work statement to be either always absent or always present). Those corrections are documented in the fixture annotations. Rechecking the same responses passed 14/14, without additional model calls; all complete responses were also reviewed against their sources. This is a small targeted regression sample, not an accuracy percentage or a guarantee over the corpus.

Only the same ten real articles (local IDs 51224–51233) received the reviewed final responses, using the normal content-save helper with source-fingerprint/revision/protection checks and a pre-write snapshot. Synthetic cases were never published. Final response publication reused already received JSON instead of paying for another generation. The earlier durable job retains its original prompt-4.0 history; the article editor shows the current prompt 4.2. No other articles or ordinary pipeline runs changed, sitemap was rebuilt, and the worker is stopped. Development iterations totaled 43 model requests (142,045 recorded input and 25,387 recorded output tokens); production generation still uses one request per attempt.

## Release discipline

A later explicit request authorized publication of the latest ten articles under contract 6 / prompt 6.0. Local durable job #4 processed IDs 51224–51233 with one application attempt each, 10/10 successes (46,718 input / 9,459 output tokens). Four articles match Epilepsy, including the previously borderline suspected-harm case; six remain outside the configured scope. The fixed content checks passed 10/10 without changing expectations or responses during this run. Previous v5 content and a pre-write snapshot were retained, other articles were unchanged, and the worker stopped after the fixed selection. This is bounded local acceptance evidence, not an archive-wide accuracy guarantee or a deployment.

On 2026-11-27, contract 6 / prompt 6.0 / taxonomy 3 introduced one shared substantive-connection rule for all topics and condition tags, including suspected treatment harms with unresolved causality. SQLite remains schema 5. All 115 offline tests passed, including one-call rule propagation in both generation paths and invalidation of a pinned job after changing the global rule. A separate read-only live pilot passed 11/11 initial expectations on the first request each (three real cases, eight synthetic controls; 48,181 input / 7,017 output tokens). No responses were published and no archive job was started. The previously excluded competing-cause case now qualifies while preserving uncertainty. Rechecking old v5 responses under the revised expectations still exposes that earlier miss (9/10); old reports were not rewritten. These targeted checks are not an archive-wide accuracy guarantee. See TOPIC_RELEVANCE.md and the ignored local review for evidence.

A separately authorized 2026-11-27 local pilot regenerated the latest ten additions (51224–51233) through durable job #3 under contract 5 / prompt 5.0. All ten succeeded with one application attempt each (41,148 input / 8,784 output tokens); three matched Epilepsy and seven were excluded from collections. Other article rows remained unchanged and previous v4 content was retained. The worker stopped after this fixed selection. Semantic review found a borderline exclusion for an adverse reaction with levetiracetam as a competing suspect (51231), and two old condition-tag expectations differed from the newer treatment-safety interpretation (51228/51232). The existing content regression sample passed 8/10; neither reference expectations nor generated responses were changed to turn those failures into passes. This evidence calls for explicit agreement on suspected treatment harms and general animal toxicology before a wider cleanup, not an archive-wide correctness claim.

The subsequent topic-relevance release (contract 5 / prompt 5.0 / schema 5) passed 113 offline tests. Chromium and WebKit acceptance includes independent topic overrides, exclusion filters and returning to automatic classification, at widths 320/375/390/768/1440 without page errors or overflow. The fixed 12-case topic evaluation passed all initial expectations on the first request per case: eight stored corpus abstracts and four synthetic boundaries, totaling 48,211 input / 10,626 output tokens. Four refined source queries parsed successfully against PubMed/arXiv. These are targeted acceptance checks, not an archive-wide accuracy or retrieval-recall estimate.

The local database was backed up and migrated to schema 5. Two-way SQL comparison of every pre-existing column in articles, categories, jobs/items, pipeline runs and source cursors found no changes. No evaluation responses were published; all 51,233 article rows retain their prior content versions. No bulk cleanup or worker was started. Evidence is in ignored `test-results/topics-v5/` and the local Russian report; see `TOPIC_RELEVANCE.md` for the supported workflow.

1. Back up the database and record the schema version.
2. Run the offline suite and inspect the changed public/admin flows in a browser.
3. Review `git diff --check` and ensure no `.env`, database, local Russian notes or screenshots are tracked.
4. Check dependency vulnerabilities using `python -m pip_audit -r requirements.txt` on an environment with normal trusted TLS access. Investigate findings rather than hiding them or disabling certificate verification.
5. Follow the explicit operations runbook for migration and rollback. Local validation alone does not deploy changes.

Bump the content contract when its stored shape/semantics change, and bump the prompt revision when generation instructions or taxonomy semantics change. In-flight jobs pin both and pause on mismatches. Keep documentation, the JSON schema, UI field labels and API behavior consistent when changing content fields. Do not add a mandatory editorial queue or more models to compensate for a prompt defect without a demonstrated need.
# Publication-date acceptance (2026-11-27)

Schema 6 adds source date provenance without changing the LLM contract. The full
offline suite passes 139 tests, including 24 date-specific checks. The isolated
Chromium/WebKit harness now verifies month-precision editing and restoration to
source dates as well as existing admin/mobile flows. The latest ten local papers
were refreshed through the metadata-only command; a full database comparison
confirmed that text, AI and topic fields were unchanged and no other article rows
changed. A separate read-only replay of 87 saved future-date source records
selected 11 online publication dates and 76 labelled PubMed-entry fallbacks.
See [Publication dates](PUBLICATION_DATES.md) for policy and repair commands.


## Bounded campaign acceptance (2026-11-27)

The full offline suite passes 144 tests. New checks cover ID-based selection, a pinned worker exiting without processing ordinary/later jobs, pause handling, whole-database campaign comparisons and generation of source/JSON review samples. At that checkpoint, the first explicitly authorized local 1,000-paper campaign was running as job 5. Automated reports and sampled content-review findings are recorded separately; the completion checkpoint follows. See ARCHIVE_CAMPAIGNS.md.


## First campaign completion and source-input acceptance (2026-11-27)

All 1,000 selected local papers were updated: 998 in the original job and two in a
bounded repair job after fixing PubMed OtherAbstract handling. The repair used
plain-language summaries, preserved their provenance and left unsupported facts
null. The current classification lists 626 papers and excludes 374; excluded
records remain stored and directly accessible with noindex. The full article-table
comparison found exactly the selected 1,000 changed rows, no other changes or
membership changes, and preserved previous summaries. All 11 previously future
issue dates now use labelled nonfuture display dates while retaining bibliography.

The full offline suite passes 153 tests. JSON Schema export is synchronized.
Chromium/WebKit fixture acceptance covers alternative source labels and the
existing admin/mobile workflows. Local-corpus smoke checks passed at
320/375/390/768/1280/1440 px, plus focused repaired/excluded/date pages at 320/390.
The selected sitemap membership equals the 626 public records; focused RSS
inclusion/exclusion checks passed. No second campaign or deployment was started.

A review of 52 distinct source/output pairs found informative summaries and
preserved negative findings, but also residual omissions and ambiguous decisions:
a missing explicit condition tag, protocol classification despite representative
observed data, and a multifocus review whose exclusion merits boundary testing.
These are follow-up quality cases, not a claim of perfect scientific accuracy.
Prompt 6.1 separates topic reasoning from the summary and identifies the source
text basis; contract 6 and taxonomy 3 are unchanged. Existing successful outputs
are not silently reprocessed. See SOURCE_INPUTS.md and ARCHIVE_CAMPAIGNS.md.


## Post-campaign boundary acceptance (2026-11-27)

Prompt 6.5 / taxonomy 4 keeps stored content contract 6 and SQLite schema 6.
The exact model schema now requires source support or null for every condition
ID; one adapter maps supported entries into existing arrays. Both generated
schema artifacts are checked. The full offline suite passes 164 tests, including
invalid evidence maps, one-call normalization, preservation of previous content,
arXiv evaluation, historical provenance and the shared before-ID campaign filter.
Chromium/WebKit acceptance passed at 320/375/390/768/1440 px, including filter
preview/queueing, admin edits, rollback, public filters and comparison.

Eight real sources and eight synthetic controls were fixed before live evaluation.
Four development revisions produced 15/16, 13/16, 14/16 and 16/16 check passes;
the first three reports were retained. Three expectations were strengthened after
full-response review and annotated; none was relaxed to turn a failure into a pass.
Each revision used one request per case with SDK retries disabled (64 development
requests total). The final source/output pairs were read in full. The final pilot
recorded 94,327 input and 13,315 output tokens. This is targeted regression evidence,
not a reproducibility study or a population accuracy estimate.

A bidirectional SQL comparison found no changes to articles, categories, update
jobs or job items relative to the pre-evaluation snapshot. No results were published
and no next campaign was queued. Shared policy changes can make stored assessments
noncurrent without changing their visibility. Archive continuation can be bounded
with before_id instead of implicitly reprocessing the previous batch. See
BOUNDARY_QUALITY.md for definitions, evaluation commands and limitations.

## Second archive campaign acceptance (2026-11-27)

The second fixed selection contained 1,000 canonical articles below ID 50215
(50214 through 49212). Job 7 completed with 999 successes and one content failure;
a separate one-item recovery job preserved that history and updated the remaining
article. All 1,000 now use contract 6 / prompt 6.5 / taxonomy 4. Public visibility
is 563 matched, 435 out of scope and 2 insufficient-information records.

Whole-database comparison found exactly the selected 1,000 articles changed,
with previous summaries retained, no additions/deletions and no changes outside
the selection. Contract, provenance, nonfuture publication dates and sitemap/API
visibility checks passed. Real-data Chromium checks covered detail pages at
320/390 px, comparison, filtered RSS, excluded-page noindex and completed admin
jobs. No page overflow or JavaScript errors were found. Production Python files
were unchanged, so the existing 164-test baseline was not rerun for this data-only
campaign.

Review of 53 distinct source/output pairs identified residual scope inconsistency
for dementia caregiving, a neurodegenerative subtype outside named examples, and
mixed-diagnosis cohorts. Review-design inflation, unsupported comparator detail
and ambiguous effect-direction wording also remain acceptance cases. These are
sampled findings, not a corpus error-rate estimate. A larger campaign is held at
the content-quality gate until the shared scope definitions and controls are
consistent; successful structural checks alone do not clear that gate.

The one-item recovery used the same schema/prompt with a 4,000-token ceiling and
returned 1,839 completion tokens, exceeding the former 1,800 ceiling. Truncation
is supported but cannot be proven for the previous attempts because only their
error class was retained. Standard configuration was not silently changed.
Recorded job token totals omit usage from rejected content responses and must
not be represented as complete provider billing. The next continuation boundary
is strictly below ID 49212, without implicitly revisiting earlier policy versions.

## Archive refinement acceptance (2026-11-27)

The 2026-11-27 campaign used content contract 6, prompt 6.8, taxonomy 5, GPT-6 Sol,
high reasoning and an 8,000 completion-token ceiling. Policy refinements cover
disease-specific care, supported mixed-cohort subgroups, open disease classes,
review designation and faithful structured comparisons. See
[Boundary quality](BOUNDARY_QUALITY.md) for paired live evaluation and limits.

Acceptance: 170 offline tests passed, including rejected-response token
accounting, safe diagnostics, scope-upgrade safeguards and single-call settings.
Chromium and WebKit fixture checks passed at 320, 375, 390, 768 and 1440 pixels.
The production article/category/job/item tables were unchanged throughout pilots.
The next authorized local campaign selects 10,000 eligible IDs strictly below
49212, descending, with one end audit and no implicit regeneration of earlier
campaigns. English documentation is tracked; Russian plans, raw live responses,
database snapshots and campaign manifests remain ignored local evidence.


## Credit-exhaustion recovery acceptance (2026-11-28)

Known API credit/quota errors now pause bulk work with sanitized actionable diagnostics and no retry deadline. Transient rate-limit backoff remains bounded. Normal generation uses the same safe explanation; article content attempts and successful results are preserved. Five regression cases cover flat/nested quota payloads, resume of the same item, transient backoff and ordinary-batch stopping. All 175 offline tests passed. The paused real-data admin view passed at 320/390/1440 pixels without horizontal overflow or JavaScript errors. No generation semantics or model settings changed.


## Scientific source markup and Luna default (2026-11-28)

PubMed parser version 2 preserves powers, subscripts, inline text/tails, block boundaries, XML entities and common MathML structure. Unsupported MathML remains explicitly labelled source XML; arXiv TeX stays intact. Older cached PubMed sources refresh before eligible regeneration in both worker paths, with manual metadata protected and the same refresh indication in administration. Already-current articles are not automatically queued. Audit previously generated cohorts against their source XML before deployment; lost markup cannot be safely inferred from flattened numbers.

All 198 offline tests passed. The local 20-record paired experiment used identical frozen sources and contract 6 / prompt 6.8 / taxonomy 5, with no database writes. Chat-authored JSON was sealed before the 20 Luna API requests. Both sets validated 20/20; neither eliminated all tag/field interpretation errors. The review is not blind or independent and does not estimate archive-wide accuracy. Raw inputs, outputs and Russian audit artifacts remain ignored locally.

Luna is again the production default (`reasoning_effort=high`, maximum 8,000 completion tokens). Historical Sol results and pinned jobs retain their provenance. Changing the default does not resume or rewrite a paused Sol job.

The local comparison preview passed Chromium layout checks at 320/390/1440 px with no overflow or JavaScript errors. After the local server restart, authenticated admin reads confirmed Luna and the outdated-source refresh indication. Bidirectional SQL EXCEPT against the pre-experiment snapshot still found no changes in articles, categories, update jobs or update items.


## Luna continuation acceptance (2026-11-28)

Prompt 6.9 / taxonomy 6 clarifies secondary human data, analytical versus algorithmic studies, actual method use, BOLD-CVR, survey comparators, statistic identity, follow-up scope and concise metadata. Contract 6, vocabulary IDs and topic policy are unchanged. All 206 offline tests passed, including atomic remainder transfer, rollback, idempotence, and equal current/public eligibility of Sol/Luna outputs from the previous prompt. Eight explicit synthetic live Luna cases passed their source-based checks in one response each, outside the article database.

The local continuation retained the 919 completed Sol records unchanged and transferred exactly the original 9,081 pending IDs into a new Luna job. The original job keeps its model/prompt and successful-item accounting. No synthetic fixture was published. The worker is pinned to the continuation only; its stop hook writes per-job operational audits and a combined original-campaign report, leaving scientific review explicit.

The first 20 real continuation records succeeded in one item attempt each: 13 matched and 7 out of scope. All 13 focused startup checks passed, including unchanged preserved-Sol rows. Real admin/public Chromium checks at 320/390/1440 px found no overflow or JavaScript errors. Prognostic-model design and video-EEG subgroup method selection remain explicit boundary-review notes, not grounds for silently rewriting active job definitions. Full campaign scientific review remains pending.


## Routine publishing acceptance (2026-11-29)

Schema 7 adds exact DOI keys, persistent UTC request reservations and admin options without regenerating content. The suite passed 267 tests, including independent discovery/update cursors, source-arrival date parameters, incomplete-page rejection, concurrent budget reservations, update sub-limits, restart/day rollover, new-paper priority, empty/paused queues, DOI preference/fallback/ambiguity and admin validation/CSRF. The final individual Regenerate override passed the focused 13-test suite.

The disposable Chromium/WebKit harness now uses current-contract published fixtures. It verifies mobile budget editing and preservation of unsaved settings during status polling alongside the existing editorial/bulk/research flows. The live local catalog passed widths 320/375/390/768/1280/1440 without horizontal overflow or JavaScript errors; final budget/DOI-page checks passed at 320/390/1440. No paid generation or timer installation was performed during this acceptance. See [Automatic publishing](AUTOMATIC_PUBLISHING.md) for deployment and billing boundaries.

Final DOI checks after bulk source refresh passed the 61-test publishing/bulk/parallel suite. The 13 routine-publishing tests also passed after moving UTC-date selection inside the budget write lock.

## Stable discovery acceptance (2026-11-29)

Schema 8 passed **277 offline tests**. Added coverage includes frozen PubMed lists
across changed live results and database reopen, incomplete EFetch retries without
another ESearch, incomplete/duplicate ID-list rejection, closed UTC-day boundaries,
finite catch-up independent of daily arrivals, CRDT versus EDAT, preserved local
discovery timestamps, date-only repair consistency, migration replay with unchanged
content/budget, and daily arrivals taking priority over later catch-up inserts.

The Chromium/WebKit fixture harness passed mobile and desktop flows at widths
320, 375, 390, 768 and 1440 without page errors or horizontal overflow. It also
checks pinned-list counters and preservation of expanded source details across
status refreshes. A separate disposable database passed a real PubMed check with
three already-known PMIDs: one record imported, two resumed without another
ESearch, and a same-day repeat skipped. That check made no model requests and
did not write the application corpus.

The explicit local package of 273 records (IDs 51958–52230) completed on
GPT-6 Luna/high: 249 generated successfully, 24 lacked usable source text and
were skipped without model calls, 217 became public, 30 were out of scope and
two had insufficient topic evidence. Each generated item succeeded in one content
attempt. CRDT was refreshed for all 273; no future card dates were emitted.
The routine counter remained 17/200, with existing-paper usage 0/10. The audit
found no changed articles outside the selection, missing IDs, foreign-key errors
or sitemap failures. Source-to-output review sampled all four topics and both
nonpublic decision classes; it is not an exhaustive scientific review of all 249.
Final read-only checks against the restarted local application returned HTTP 200
for health, admin, catalog and sitemap; the latest ten public records had contract
6 and explicit CRDT precision. Live catalog widths 320/390/1440 had no horizontal
overflow or JavaScript errors.

Migration and package backups/reports are private ignored local artifacts. The
local web app was restarted; no production deploy or host timer was installed.
