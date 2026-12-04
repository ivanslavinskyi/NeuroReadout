# Automatic discovery and publishing

Run `python automation.py` from a host timer every 15 minutes. Each invocation is a
bounded tick under the existing pipeline OS lock. It discovers due source pages,
processes a bounded persistent article queue, and rebuilds sitemap. No Redis,
web-thread scheduler, second classifier or extra model review is involved.

## Source discovery

Each active topic/query/source has three independent cursors:

| Lane | PubMed | arXiv | Completed-window interval |
|---|---|---|---|
| Daily arrivals | Create Date (`crdt`) | `submittedDate` range and sort | Closed UTC days |
| Initial catch-up | Create Date (`crdt`) | `submittedDate` range and sort | Finite initial window |
| Updates | Modification Date (`mdat`) | `lastUpdatedDate` sort and entry timestamp | 7 days |

Daily arrivals start with yesterday and advance at most one UTC day per tick.
Initial catch-up starts seven days back, fixes its final cutoff on first use and
stops permanently when that cutoff is reached. Updates start 30 days back and
run weekly after completion. All lanes overlap their lower boundary by two days;
the upper cutoff is exclusive UTC midnight. Today's incomplete calendar day is
searched after it closes. An unchanged completed window is skipped, including on
manual runs. After an outage, successive ticks catch up daily windows.

PubMed first retrieves the **complete PMID list** for a window in one ESearch
response and saves it in `source_cursors.snapshot`. Metadata pages then use those
IDs with EFetch; resuming never applies an offset to changed live search results.
Imported rows, the next offset and the cumulative new-row count commit together.
Incomplete EFetch responses leave the saved list and progress intact for retry.
The catalogue imports journal articles, not Bookshelf chapters: recognized
`PubmedBookArticle` records are counted as unsupported and shown as skipped books
in Admin Status. They are not counted as already-known articles. Every requested
PMID must still be present as an article or an explicitly recognized book record;
genuinely missing IDs keep the page and cursor unchanged. The watermark advances
only after all IDs have been accounted for. Each stage processes at most
`SOURCE_LIMIT` records per query per tick; capturing IDs does not call an LLM.
The default source limit remains **100**, independently of the 200 model-request cap.

Daily discovery runs before initial catch-up and update stages. Its cursor never
waits for those lanes to finish. Manual discovery runs daily and catch-up stages;
automatic ticks additionally run due source updates. arXiv retains date-window
paging, source timestamp checks and base-ID deduplication; its result list is not
persisted as a PMID-style snapshot.

Create Date finds newly added PubMed records even when their publication date is
old or future. It is an explicitly supported [NLM date filter](https://www.nlm.nih.gov/dataguide/eutilities/utilities.html).
arXiv provides only a submission-date query filter; updates use its documented
[update ordering](https://github.com/arXiv/arxiv-docs/blob/develop/source/help/api/user-manual.md).
These discovery dates do not replace the publication-date policy on cards.

The saved PubMed ID list freezes selection, not the source's metadata. A response
with an incomplete/duplicate ID list is rejected. PubMed windows over 10,000
results are narrowed rather than truncated; a minimum window that is still too
dense remains an actionable error. Overlap and update searches reduce late-indexing
gaps but cannot guarantee capture of arbitrarily late additions or records that
no longer match a query. Source scope and availability remain coverage limits.

**New to the database does not mean newly published.** An old article can first
arrive in PubMed today or appear while initial catch-up resumes. Keep these dates
separate: PubMed `History/PubMedPubDate[PubStatus=entrez]` supplies CRDT; `pubmed`
supplies EDAT. `source_created_at` stores CRDT at day precision (arXiv uses its
initial `published` timestamp); `discovered_at` records the first local insertion.
Neither replaces publication evidence. Historic unknown timestamps remain null;
re-fetching never pretends an old row was first discovered today.

## Identity and source updates

The unique source identity is PMID or the arXiv base ID without its version suffix.
Repeat ingestion updates that row. Whitespace-only changes and bibliography/status
changes do not queue a new model request. A changed title or usable source text
does; existing generated content remains available until a successful replacement.
Manual protections remain in force. Retraction/correction status is source metadata.

Normalized exact DOI links records across sources: trim, decode DOI URL escaping,
remove a DOI URL/`doi:` prefix and lowercase. Punctuation in a DOI suffix is
preserved. Titles are never used for fuzzy merging. Without a shared DOI, two
versions may remain separate. If a DOI belongs to multiple canonical identifiers within one source, the whole group is treated as ambiguous: no record is automatically suppressed from publishing or generation. This deliberately retains some duplicates rather than concealing distinct studies because of a source metadata error.

No linked record, original URL, historical summary or model provenance is deleted.
The public catalog, RSS, search, comparison selection and sitemap select one
current in-scope representative per unambiguous cross-source DOI: PubMed before arXiv. Ambiguous groups retain their independent records.
Direct pages retain their own source content and link related versions. Other
versions are noindex. Hiding the public representative allows another qualifying
version to appear.

Before routine model processing, a lower-priority version waits when a preferred
version already has current JSON or has processable pending source text. When the
preferred version is hidden, lacks usable input, or exhausts its content attempts,
an unprocessed version can become eligible. A newly arriving journal version can
receive its own summary: a preprint summary is never copied onto different journal
text. Explicit archive candidate selection uses the same DOI preference. An explicit Regenerate action can override that automatic preference for an individual record, while still respecting routine request limits.

## Priorities and spending controls

Admin **Status → Automatic publishing and budget** persists these options in SQLite:

| Option | Initial default | Meaning |
|---|---:|---|
| Routine AI enabled | Yes | Pause model dispatch; source collection continues |
| Total requests / UTC day | 200 | All routine model request reservations |
| Existing-paper requests / UTC day | 10 | Sub-limit inside the total allowance |
| Papers per tick | 25 | Maximum candidate selection |
| Concurrent requests | 4 | Range 1–32; use provider limits to choose capacity |

Papers with no generated content are dispatched first. Daily-arrival records take
priority over initial catch-up; within each group, source arrival and local
discovery timestamps sort newest first, with ID as the stable fallback. Already
summarized papers follow, subject to the existing-paper allowance.
Set that allowance to **0** to stop paid refreshes while continuing new publishing.
Exhausted update allowances do not block new papers. Queues survive budget limits,
source/provider failures, browser closure and restarts.

The same limits apply to the ordinary admin buttons and `pipeline.py` generation.
Explicit archive jobs (`worker.py`, bulk-update admin form) and the synthetic
`--check-model` diagnostic are separate, deliberately requested operations; their
requests are **outside** this routine allowance.

Immediately before a model request, `BEGIN IMMEDIATE` reserves a slot in a UTC-day
counter. Parallel workers cannot overspend the allowance. The current settings
are read at reservation time, so lowering a limit or pausing blocks subsequent
dispatch; already in-flight requests finish. Batch/concurrency edits apply on the
next tick. Restarting does not reset counters. Raising a cap adds capacity without
clearing usage. Counters reset by selecting the next UTC date, not local midnight.

Reservations are conservative: provider failures and process crashes after
reservation still count. Requests rejected locally before dispatch do not count.
One reservation includes the SDK's up to two transport/provider retries; this is
not an exact HTTP-attempt, token or currency cap. Tokens vary with source length;
the response ceiling is 8,000 completion tokens including reasoning. Use provider
project spending controls as an additional currency boundary. Per-run token
statistics are operational telemetry, not a complete billing ledger.

## Scheduling and monitoring

The repository includes `deploy/neuroreadout-publish.service` and `.timer` for
a Linux host. Adjust application path and service account, install the two units,
then enable the timer during deployment. Do not run the old cron entries alongside
the new timer. A Windows Task Scheduler equivalent invokes `.venv\Scripts\python.exe`
with argument `automation.py`, application working directory, every 15 minutes,
and a no-overlap policy. No local or server schedule is installed by migration.

```bash
python automation.py                       # One live tick; may spend API credits
python pipeline.py --skip-ai                # Manual bounded new discovery, no LLM
python tools/check_status.py --automatic    # Read-only, nonzero if attention needed
```

Admin status shows per-source/lane oldest watermark, unstarted/unfinished queries,
query date windows, imported/total/remaining pinned PMIDs, and new-to-database counts.
Remaining counts exclude queries whose ID lists have not yet been captured; arXiv
does not claim a pinned remaining total. Completed PubMed windows retain their
total and cumulative new-row counts; arXiv's completed-window new count is the
last page's count. Recent runs distinguish already-known matches from inserted rows.
Status also shows
new/update/linked queues, ambiguous DOI groups, public and thematic counts, daily reservations, recent
run errors and the observed timer heartbeat. It does not infer an installed timer
from saved settings. A missing heartbeat for one hour, cycle over 45 minutes,
overdue discovery/update windows or last-cycle failures produce warnings. The
read-only check exposes those warnings for an external host monitor; it sends no
email or chat messages. Budget exhaustion with queued work is also reported.

Schema 8 adds source/local arrival dates, origin lane, frozen PMID lists and window
progress. Back up and stop writers before migration. Existing IDs, summaries,
content/prompt/policy versions, accepted Sol/Luna outputs, budget counters and admin
options are preserved. Old cursor dates become UTC calendar boundaries; live-search
offsets are reset to zero because they cannot address a new saved list. Previously
imported IDs are safely recognized on replay. Old discovery cursors continue as
initial catch-up; a separate daily lane starts independently. Migration creates no
fake arrival dates and makes no model requests. Saved budget overrides are retained;
changing the default to 200 does not silently overwrite other installations' caps.
