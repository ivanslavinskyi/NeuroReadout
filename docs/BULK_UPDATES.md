# Content contracts and durable updates

## Versions and controlled tags

The current content contract is **6**, the prompt revision is **6.16**, and the controlled vocabulary revision is **10**. These are separate from SQLite schema **9**. The application assigns `content_version` after successful generation; the model does not choose it. Nullable research fields and empty facet arrays are valid complete results.

`taxonomy.py` defines stable IDs, English labels and inclusion/exclusion definitions for `study_design` (one value or null), `study_systems` (up to 3), `methods` (up to 3), and `conditions` (up to 2). Model schema descriptions and admin tag hints derive from this vocabulary. Unknown IDs and duplicates are rejected. The model selects only the main subjects/methods, not incidental mentions. Free `keywords` remain searchable prose, not taxonomy entries. There are no confidence/quality scores or automatic term creation.

The same response adds nullable `primary_outcome` and `follow_up`, retaining the previously introduced research facts. There is still one model request per generation, with bounded SDK retries. Filters `study_design`, `study_system`, `method` and `condition` use exact IDs and work across HTML, public API, exports, RSS and saved searches. Multiple groups combine with AND. Filters do not match untagged legacy records. Public descriptions/canonical URLs and noindex behavior follow the existing filtered-page rules.

Migration preserves existing article text. It labels non-JSON legacy content as version 0, older structured content as 1, and existing five-field research JSON as 2. It never upgrades data just because nullable defaults can be displayed. Successful generation now stores 6. Contracts 0–5 remain readable and become eligible for an explicitly queued upgrade. This release requires schema 9; migration does not classify existing papers. Topic policy hashes also determine update eligibility. Manual saves preserve the existing content version and protect the record; they do not silently certify a legacy record as migrated. Rollback swaps both content and previous version/prompt/model metadata, so corpus counts remain meaningful.

Contract 4 refines semantics rather than adding a new response structure. `ex_vivo` distinguishes isolated native tissue/organs from living animals and cultured cells. Human randomized/nonrandomized intervention designs are distinguished from laboratory animal experiments. Population excludes readership, follow-up excludes survival estimates/recruitment windows/assay time, and limitations contains only explicitly author-reported limitations or unresolved questions. See `CONTENT_QUALITY.md` for field boundaries and evaluation.

## Admin workflow

In **Status → Update older papers**, choose a count, optional topic and source. The page shows matching eligibility and global current/not-updated/protected/hidden/unavailable counts. Newest article IDs are selected first; future journal dates do not determine priority. The requested count must fit the current eligible set and can exceed the ordinary `BATCH_LIMIT` (for example, 1,000). One active job, including a paused job, is allowed.

**Preview update** shows the exact selected IDs and scientific titles, 50 per page, with the current model, contract and prompt. It also shows hidden and manually protected outdated records excluded by the chosen filters. Previewing does not create a job or call the model.

**Confirm and queue** records that reviewed list of article IDs. A fingerprint binds the complete selection, article revisions, filters, topic policy and model/prompt/contract. Confirmation rechecks it inside the write transaction; changed membership, revisions, eligibility or configuration require another preview. Pages of the preview must retain the same fingerprint. Queuing neither calls the model inside the HTTP handler nor launches a subprocess; an already running worker may begin processing immediately. A request key makes repeated submissions idempotent. Records that later become current, hidden or manually protected are skipped, not replaced by extra records. Missing usable inputs are excluded when known in advance; source/content failures encountered later are reported per item.

The progress denominator is the selected count. Processed means succeeded + failed + skipped + cancelled; pending/running are not completed work. Separate counters prevent failures from looking like successful upgrades. The UI polls every five seconds while Status is visible. Closing the browser has no effect on work.

Each job shows its selected topic/source, target contract and model. **View all items** opens paginated diagnostics (50 records per page) with a status filter and links to article editors. **All update jobs** provides paginated history (20 jobs per page), including jobs older than the ten displayed in the status overview. These views do not retry or start paid work. Polling preserves open diagnostics and keyboard focus; topic options refresh after admin edits without reloading the page.

Pause prevents the next request; an already started model call may finish and save its result. Cancellation marks pending items cancelled and preserves completed work; an in-flight model response may still be saved. If cancellation arrives during source refresh, no model call starts. Resume reuses the same fixed selection. A changed contract, prompt, model or topic-policy configuration pauses the job; cancel its remainder and create a new job for the new configuration. A completed job with failures remains completed; a new job can select remaining outdated records.

## Retry selected failures

Open **View all items** on a completed or cancelled job. Select eligible failed papers across pages (up to 500), or select eligible failures on the current page. **Preview retry** shows the exact list under the current configuration. Closing the preview does not queue work. Confirming creates a separate job whose `filters.retries_job_id` points to the original job. It preserves original item statuses, errors, attempt counts and token records. Only the selected failures are copied, in their original order; each new item starts with zero attempts and zero usage.

Active or draining original jobs cannot be retried. Finish or cancel them and wait for in-flight requests to finish. Another active update job blocks confirmation. Hidden/manual-content records, current records, linked versions waiting for a preferred source and unusable inputs remain subject to normal eligibility. A stale selection is rejected as a whole; it is not silently replaced or partially queued. Refresh the item list and review the changed papers. A repeated request key returns the same created job; reusing it for another operation or selection is rejected.

## HTTP preview contract

- `GET /api/admin/updates/preview?count=N&...&offset=0` returns a `selection_token`, selected count, configuration, exclusion counts and a page of article IDs/titles. Filters match the existing update form.
- `POST /api/admin/updates` requires that token with the original count/filters and a unique `request_key`. Missing or stale preview tokens return 409 (invalid selection parameters still return 422). Existing integrations must add this preview step.
- `POST /api/admin/updates/{id}/retry-preview?offset=0` accepts `article_ids` and returns the same preview shape.
- `POST /api/admin/updates/{id}/retry` accepts `article_ids`, `selection_token` and `request_key`.
- All routes require an administrator session; POST routes require CSRF protection. Tokens are consistency fingerprints, not authorization credentials. Each preview is a consistent read transaction; each confirmation is a short `BEGIN IMMEDIATE` transaction.

These features require no schema beyond version 9. Operational Python callers of `create_job` retain explicit direct-queue behavior; the browser/API workflow requires preview. No worker or paid generation is started by previewing.

## Worker operation

Run explicitly from the application directory, only when processing is intended:

```bash
python worker.py
```

`python worker.py --once` processes at most one selected item and exits. These commands can make paid API calls. Automated acceptance tests use disposable data; actual corpus processing requires an explicit campaign launch.

Use one managed worker process on the same host and database as the web application. A service manager should restart unexpected exits. The `.worker.lock` file prevents duplicate worker loops and reports worker availability in the UI. The existing `.pipeline.lock` serializes each processing slice with normal CLI/admin pipeline work; do not delete either lock file to bypass ownership. In sequential mode the lock is released between items. The unpinned sequential worker gives normal generation a bounded opportunity after ten turns, up to five records (also subject to the routine batch, daily and existing-paper limits). Pinned jobs never interleave ordinary generation. Parallel pinned mode holds the pipeline lock until all dispatched items have drained. Routine collection and generation use the single automation timer; replace old cron entries when enabling it. Active-job members are excluded from normal generation, including while paused.

On Windows use the virtual environment's Python executable and the project working directory in the service/task runner. On Linux use the equivalent service manager. Stop web, worker and collection processes before migrations or database restore. Never start a production worker automatically just by opening an admin page.

## Persistence and failure behavior

`update_jobs` stores target versions/model, fixed total, filters, state, provider backoff and sitemap status. `update_items` stores membership/order, state, attempt count, diagnostics and recorded tokens. A partial unique index enforces one active job. State changes use short SQLite write transactions; no write transaction spans source or model HTTP requests.

Each item refreshes missing legacy source data while respecting manual metadata protection. Bulk source refresh does not independently queue normal generation, so cancellation cannot unintentionally move that work into the ordinary queue. Current summaries stay available until replacement succeeds.

The article result and successful item status commit in one transaction after checking the article revision. Concurrent manual/visibility/source changes win. Saved successes are never requested again by job recovery. Under the process lock, a leftover running item is recovered as pending, or terminal when cancelled/exhausted. Invalid source/content responses are limited to three attempts. Interrupted attempts count toward this bound.

Recovery completes a job when its last interrupted item exhausts the attempt allowance, even if the job had been paused, releasing the active-job slot. Ordinary generation rechecks job reservations between articles and after source refresh: a selection read before a bulk job was queued cannot keep consuming that job's paused records. An already started ordinary request may still finish.

Provider/source network failures do not exhaust the item content allowance. Transient failures wait at least 60 then 120 seconds; source Retry-After headers can extend this delay (including HTTP-date values). A source HTTP 429 without that header waits at least 180 seconds. An in-flight peer never shortens an existing cooldown. Three consecutive provider failures pause the job. Authentication, permission, bad-request configuration errors, missing API credentials and unexpected internal errors pause it immediately. Resume is explicit after such a pause. Diagnostics store exception classes, not provider bodies or secrets. Individual content failures do not stop other selected papers.

There is no exactly-once billing guarantee: a process can die after the provider accepted/completed a request but before the local commit. Such an interrupted request may be repeated. Token counters include received responses saved, rejected for invalid/incomplete content, or discarded due to a revision conflict. Provider retries, missing usage and interruption before commit can still incur unrecorded cost. Rejected-content diagnostics retain a safe local reason, finish reason and refusal flag; they do not store raw response/refusal text. Provider billing is authoritative. Set provider spending controls separately; article counts are not monetary caps.

Sitemap requests persist transactionally with public changes. Bulk workers attempt publication at most every five minutes during work, then force a final flush on pause, completion or cancellation. The web process independently retries pending or failed publication every 30 seconds. Historical generations return HTTP 410; an outdated active map returns 503 until refreshed. Failures preserve the publication request and content. See [Sitemap publication and recovery](SITEMAPS.md). The monitoring command checks stale queued/running/waiting jobs as well as ordinary sources/generation. A manual pause without a job error is not treated as a stalled active job. A paused job with a provider/configuration diagnostic requires attention and makes the monitor unhealthy immediately.

## Acceptance and recovery

Offline tests cover fixed 1,000-item selection without processing it, idempotency, null-complete content, pause/cancel during calls, crash recovery, transactional failure, provider backoff, bounded invalid responses, concurrent edits, version rollback, filters, sitemap failure and authentication/CSRF. Browser acceptance uses an isolated database and a fake model response. No actual corpus job is created or processed by these checks.

After a service restart, the worker resumes eligible queued/running work. Inspect paused diagnostics and use Resume after fixing the cause. Cancelling a job does not undo successful results; individual rollback remains available. Database/code rollback requires a matching pre-migration snapshot. To revert an entire content campaign, preserve a pre-campaign database snapshot before starting it; the application is not a multi-version history system.

Contract 5 adds thematic decisions and independently protected topic overrides. See [Topic relevance](TOPIC_RELEVANCE.md) for policy pinning, visibility and source queries.

## Bounded archive campaigns

Use `python worker.py --job-id JOB_ID` to process one fixed job and exit on completion, pause or cancellation. This mode never interleaves ordinary generation and cannot consume another job. See [Audited archive campaigns](ARCHIVE_CAMPAIGNS.md) for snapshots, the 1,000-paper audit gate and changes between batches.

Prompt 6.1 clarifies source-text provenance and keeps classification commentary exclusively in topic_reason. See [Source inputs](SOURCE_INPUTS.md). The response contract remains 6; prior successful records are not automatically regenerated for this prompt-only refinement.


The optional `before_id` filter continues below a previous campaign boundary.
It applies to both the eligibility preview and the fixed selection and is shown
on the job. Global counters distinguish current from noncurrent classification;
a policy change can make previously updated papers noncurrent. No content is
rewritten until explicitly queued. See ARCHIVE_CAMPAIGNS.md and BOUNDARY_QUALITY.md.
## Exhausted API credits and temporary rate limits

HTTP 429 does not always mean a short-lived request limit. When the SDK reports
`credit_balance_exhausted` or `insufficient_quota`, the job pauses with a fixed,
actionable billing diagnostic. No further items are attempted, no retry countdown
is shown, and successful results and pending membership remain intact. Resume
the same job after the account issue is resolved; restart its bounded worker if
it exited. Do not create a replacement campaign or reset successful items.

Temporary rate limits and connection errors retain the existing bounded backoff.
Quota/provider errors do not consume the article's invalid-content attempts.
The normal generation batch also stops with the same safe diagnostic. Raw API
messages, account identifiers, request bodies and credentials are not stored in
admin errors. SDK retries remain bounded; the job pauses when the SDK returns
the quota error. An operational-only recovery change does not alter the content
contract, prompt, topic policy or selected model.



## Changing configuration for a paused remainder

`bulk.continue_remaining_job(db, job_id, request_key, model=...)` is an operational helper, not a new automatic generation path. The caller must hold both worker and pipeline locks and take a consistent database snapshot first. It requires a paused source job, no running items, no other active job and at least one pending item. It atomically cancels only pending memberships and creates a new job with exactly those IDs in their existing order under the current configuration. Completed article rows, successful memberships, token accounting and their original model/prompt provenance are unchanged. The request key makes a repeated invocation idempotent; database failures roll back both cancellation and creation.

The new job records `continues_job_id`; administration identifies the relationship. It does not select another newest-N slice or treat Sol output as inferior to Luna output. Failed/skipped members are not silently retried. Start a pinned worker only after verifying the replacement membership and the preserved-success snapshot. Audit each model's job against its own provenance, and combine memberships for the original campaign audit.


## Parallel archive execution

After a backup, a fixed job can run with bounded concurrency:

```bash
python worker.py --job-id JOB_ID --concurrency 32 --request-interval 0.25
```

Concurrency is 1–32 (default 1). Values above 1 require a fixed job ID and cannot be combined with `--once`. One process owns both OS locks; it recovers interrupted memberships exactly once before dispatching threads. Claims and article/item commits use short serialized SQLite write transactions, while network requests overlap. The worker never creates another job or consumes another job's members. Successful memberships are excluded from claims, irrespective of their model.

The shared LLM gate starts at most four application-level requests per second by default. Increase `--request-interval` for projects with lower request/token limits; this is conservative pacing, not automatic limit discovery or a guarantee for arbitrary account tiers. SDK retries remain bounded and may add requests. The parallel coordinator prefetches up to 128 pending PubMed records or 64 arXiv records per read-only source request (arXiv explicitly sets max_results) and supplies them to individual item refreshes. The bounded in-memory cache is refilled only on an imminent miss; no article is written by prefetch. Missing/malformed batch records fall back to ordinary individual refresh. Network failure stops issuance through shared backoff without consuming an item attempt. PubMed request starts are spaced by at least 1 second and arXiv by 3 seconds across all item threads, independently of the LLM gate. Each article still uses one generation response, apart from ordinary bounded retries.

Pause/cancel stops new claims. Threads recheck job state after source loading and the LLM gate; already started LLM calls can finish and save valid results. The worker remains online until they drain. A successful peer cannot clear another item's provider pause/backoff. Temporary provider failures stop new issuance and retain shared cooldown; three failures without a subsequent eligible success pause the job, including failures from the same in-flight wave. Quota/authentication failures pause immediately when returned by the SDK.

Admin progress includes all active article IDs (source preparation, pacing and generation), not just the last updated job pointer. Active count is not a count of simultaneous LLM calls. Jobs retain the original descending-ID claim order; completion order can differ. Sitemap builds retain the dirty flag when another result commits during the build.

The admin status view allows only one status refresh at a time. A slow response
is rendered before the next automatic poll; a five-second polling interval must
not repeatedly invalidate pending responses. The isolated browser harness tests
this behavior with a six-second response delay.

To switch a running sequential campaign: pause, wait until no running items and the worker exits, take a SQLite backup, record the successful IDs/content hashes, then resume the same job and launch the parallel worker. Do not reset memberships or rerun successful articles. A crash after a provider response but before local commit still cannot guarantee exactly-once billing.


Routine budgets in Admin Status do not limit explicitly queued archive work. The ordinary publishing slices interleaved by an unpinned sequential worker do use those budgets. DOI preference is rechecked after source refresh so a newly learned DOI can prevent a redundant archive request. See [Automatic publishing](AUTOMATIC_PUBLISHING.md).
