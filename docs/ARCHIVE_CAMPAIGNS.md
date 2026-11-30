# Audited archive campaigns

Archive updates are run in fixed batches, newest article IDs first. A batch
normally contains 1,000 eligible canonical papers. A different explicit count,
including 10,000 with an audit at the end, uses the same bounded workflow. Already-current papers, duplicate aliases, hidden papers and
protected manual content are excluded; failed items are not replaced by other
papers. Future journal issue dates never determine campaign order.

## Before each batch

1. Review the current contract, prompt, model and topic policy. Finish any active
   job before creating another. Do not change these settings during a batch.
2. Take a consistent SQLite snapshot with `tools/backup_db.py`. Retain the code
   version and the selected IDs, source/topic distribution and corpus counters.
3. Queue the chosen count through the existing admin update form. Record its job
   ID. This operation fixes membership and does not itself call the model.
4. Run the bounded worker below. This command makes paid model requests.

```bash
python worker.py --job-id JOB_ID
```

Unlike the ordinary long-running `python worker.py`, a pinned worker processes
only the named job, does not interleave ordinary generation, and exits when that
job completes, pauses or is cancelled. It cannot consume a later queued job.
`--once` may also be supplied to process at most one item. The same worker and
pipeline locks, per-item transactions, protection rules and provider backoff
still apply. Stop independent collection/generation schedules when a campaign
must be the only writer for an exact before/after audit.

Missing legacy source records are refreshed before generation. This supplies
full abstracts, author/publication metadata and the current date-provenance
representation. Manual source metadata remains protected. Each successful
generation attempt requests one structured response containing the headline,
summary, SEO fields, research facts, controlled tags and topic assessment.
SDK retries, interrupted requests and failed-content retries can add billable
requests. Counts and recorded token usage are not provider billing guarantees.

## Audit gate after each batch

The deterministic checks and source/JSON review pack can be prepared with:

```bash
python tools/review_campaign.py --job-id JOB_ID --snapshot PATH_TO_BEFORE_DB --output NEW_REPORT_DIRECTORY
```

Add `--wait` to launch this read-only helper alongside a running pinned worker.
It waits for that job to stop, then writes `audit.json` and `review-samples.json`.
It never starts/resumes jobs or calls an LLM. If the worker stops unexpectedly,
it reports partial results rather than pretending the batch completed. The
sample covers original topic/source/decision strata and adds missing study
designs. A researcher-facing content review still requires reading those source
abstracts and outputs; this tool does not grade scientific accuracy.

Do not automatically enqueue the next thousand. First check:

- Selected/processed/succeeded/failed/skipped totals, retries, provider errors,
  tokens, elapsed time and terminal job state. A completed job may contain failures.
- Whole-database comparison with the pre-batch snapshot: changes must stay within
  the selected IDs. Verify unchanged protected/unselected articles and preserved
  previous content for successful replacements.
- Contract validity, content/model/prompt/topic-policy versions, source date
  provenance and precision, canonical source identities and unexpected missing
  inputs. Distinguish unavailable data from fabricated or inferred answers.
- A stratified content sample covering every original topic, both sources when
  present, matched/excluded/uncertain decisions and varied study designs. Review
  the actual source abstract alongside generated facts, numbers, conclusions,
  limitations, tags and relevance decisions. Include failures and suspicious
  records separately; do not report a sample pass as a guarantee for the archive.
- Public pages and admin state, mobile layout, filters, comparison, citations,
  RSS and sitemap visibility. Topic exclusions preserve direct article URLs.

Record operational results and limitations in an audit report. English project
documentation describes the workflow; local Russian plans/audits and snapshots
remain in ignored paths.

## Changes between batches

Prefer general fixes supported by repeated observations. Keep schema, prompt,
taxonomy/topic definitions, UI documentation and evaluation cases consistent.
Never add article-ID exceptions or force facts into null fields just to improve
completion counts. First reproduce the issue and add a focused regression case;
check any semantic change against a representative fixed sample. Changes to
content semantics need appropriate versioning and a decision about which
already-generated records need another pass. Operational fixes that preserve
content semantics do not automatically require paid regeneration.

If a systemic defect is discovered during a batch, pause at an item boundary,
preserve completed work and diagnose it before continuing. The next batch starts
only after the audit and resulting decisions have been reviewed.

Completed work no longer incurs an artificial one-second worker delay. Source-specific pacing and provider/idle backoff are unchanged. The default remains sequential; optional `--concurrency 2` through `--concurrency 32` enables bounded parallel requests for a pinned campaign. See BULK_UPDATES.md for safe switching, pacing and drain semantics.


## Continuing after policy refinements

Use **Older than article ID** in the existing admin update form (API `before_id`)
to continue below the smallest ID in the preceding batch. Selection remains ID
descending and strictly excludes the boundary itself. The preview uses the same
filter and the queued job retains it. This is a continuation boundary, not a
mutable date cursor or a separate job system.

Changed topic rules make earlier assessments noncurrent without rewriting them
or changing their visibility. The global current/noncurrent counters can therefore
change even though no article was processed. Leave the boundary empty only when
an intentional revisit of all eligible records is wanted. Keep audit manifests so
archive continuation and re-review of previously processed papers stay explicit.
## Whole-archive readiness before deployment

A completed campaign does not mean that the whole archive is ready. Reconcile
all canonical records against the agreed final content, prompt, model and topic
policy versions. Current/noncurrent UI counters primarily track the content
contract and topic policy; they are not a complete model/prompt quality audit.
Earlier pilots and campaigns remain historical until explicitly reprocessed.
Record that revisit separately instead of silently changing a running selection.

Continue below each manifest's lowest ID, then reconcile earlier records and
failures so cursor-based progress cannot hide gaps. Each accepted batch gets a
new snapshot and fixed manifest. Whole-archive authorization does not remove the
audit gate or make the worker enqueue subsequent jobs automatically.

Before deployment, account for successful, excluded, uncertain, unavailable and
protected records separately. Validate stored JSON and provenance, source
identities, dates, version consistency and preservation of canonical URLs and
duplicate aliases. Audit a source-based content sample, and verify public feed,
search, topics, RSS, sitemaps, comparison, article pages and administration against
the final database, including mobile layouts. Keep legitimate missing facts null;
do not fabricate completeness or delete out-of-scope records to improve counters.
Retain an unresolved-issues report and a final consistent backup. Deployment is
a separate action from local archive preparation.



## Mixed-model continuation

Sol and Luna records have equal publication and currency semantics. Model identity is provenance, not a quality tier, a ranking signal or an automatic regeneration trigger. Prompt/taxonomy definition updates alone do not invalidate stored contract-6 content. Use the atomic remainder handoff described in [Bulk updates](BULK_UPDATES.md) when a paused job must change configuration. Take a snapshot, preserve completed-row hashes and the original selection manifest, verify exact pending membership, then start only the new pinned worker.

At audit, validate each completed subset against its own pinned model/prompt and snapshot. Combine successful/failed/skipped/pending counts across the original successes and replacement membership; do not count transferred cancelled memberships a second time. Check the union against the original campaign IDs and prove that the preserved successful rows have not changed. Any source-markup repair in earlier completed records requires a separate evidence-based scope, regardless of model.

## Publishing reviewed repairs

Keep a separate snapshot and explicit article allowlist for corrections after an
audit. Freeze source inputs, revisions, policy and generation-schema hashes before
requests. Generate once per selected paper outside the database, review the saved
JSON, and publish that same response with revision checks and content history.
Record its actual generation prompt even if a newer prompt is installed before
publication. Mark source-grounded editorial amendments as manual edits so future
bulk jobs preserve them. A failed check remains in the raw evaluation report;
do not silently rewrite the expected result or regenerate until it passes.

Reconcile all database changes against the repair allowlist before starting the
next descending-ID batch. Snapshot again after repairs; the new batch starts
strictly below the previous fixed manifest's minimum ID, regardless of repairs
to newer papers. Older Sol/Luna versions remain preserved outside that allowlist.


## Final reconciliation and publication gate

The 2026-11-29 local reconciliation completed all remaining eligible records.
It included both legacy records and earlier current-contract records with an
outdated topic policy. The last fixed selection contained 9,841 records: 9,834
successful updates and seven unavailable source records. The complete canonical
archive contains 50,841 records, of which 50,780 satisfy the content/policy
contract and 32,088 belong to public discovery. The remaining 61 cannot currently
be regenerated from usable source text and remain outside public discovery.
No automatic next campaign or deployment is started.

Public eligibility is independent of model provenance: accepted Sol and Luna
records remain equal. New generation uses Luna with high reasoning, prompt 6.16.
The accepted historical medium pilot is preserved; it does not change the
production reasoning default. Topic overrides, restoring visibility and rolling
back content cannot bypass the current-contract publication requirement.

An offline structural audit covers every converted record; a purposive source
review covers 51 records across the final selection and earlier model/prompt
versions. Four source-supported editorial corrections retain original generation
provenance and previous content. This sample is not an archive-wide accuracy
estimate. Conservative topic boundaries and incomplete optional tags remain
review considerations, not reasons for blind keyword-based recategorization.
Russian audit reports, exact IDs, source evidence and SQLite snapshots stay in
gitignored local artifacts.
