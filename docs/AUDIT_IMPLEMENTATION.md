# Audit implementation — 30 November 2026

This delivery addresses the eight confirmed correctness/consistency findings and
the first administration and browser-library improvements from the product audit.

## Correctness and performance

- Public topic counters share one grouped query. Indexed visibility, DOI peer
  checks, topic status and processing queues avoid repeated full payload scans.
  Counts still reflect current database state; there is no stale count cache.
- Topic edits require the revision returned by the admin API. Writes are serialized
  with `BEGIN IMMEDIATE`; a missing/stale revision returns 409 without applying the
  edits. The editor retains the draft and provides **Reload saved version**.
- Hidden and alias records cannot report `in_collection=true`. The admin list
  distinguishes generation, topic assessment and public visibility.
- Library/detail comparison buttons both require public collection membership.
  Retained source links remain readable without promising comparison availability.
- Missing comparison facts say **Not available in this summary**; null does not
  assert that the authors failed to report a fact. Limitations refer to source
  text rather than always claiming an abstract.
- Opening an article records `viewed_at`. **Mark read** explicitly controls the read
  flag. Existing read marks are preserved because historical intent cannot be
  reconstructed. Save/read actions record timestamps; legacy records keep unknown
  timestamps until a new action.
- Saved searches retain `sort_by` and `order`. RSS excludes display ordering and
  continues to return recently added matches.
- Architecture, source discovery, schema version and domain-transfer documentation
  now describe the implemented behavior.

## Administration

Articles support full-text search plus a separate exact identifier field (internal
ID, PMID, arXiv ID or DOI, including a DOI URL). Numeric identifiers match either
internal ID or source ID, so an ambiguous number can return more than one record.
Filters combine topic, source, generation/topic status, public/legacy state,
manual content/metadata/topic protection, error presence and publication dates.
Dates use the stored publication date and exclude missing dates. Status metrics
link to the corresponding list; `/admin?article=ID` opens the article editor.

**View all items** provides status-filtered job diagnostics in pages of 50, with
attempts, recorded tokens, errors and links to article editors. **All update jobs**
pages through the full job history, 20 jobs at a time. These read-only views do not
start requests or retry failures. Existing explicit queue/retry actions are intact.

## Browser workspace

The version-1 `neuroreadout-workspace` JSON document contains:

| Field | Content and limit |
| --- | --- |
| `library` | Up to 1,000 numeric article IDs; saved/read flags, optional timestamps, note up to 2,000 characters, collection memberships |
| `collections` | Up to 50 unique names, up to 80 characters each |
| `searches` | Up to 50 name/query pairs; name up to 100 and query up to 2,000 characters |

The single `neuro-workspace-v1` local-storage value allows imports to commit in one
write. When absent, the application reads the legacy library/search keys and
upgrades them on the first successful edit. It leaves those keys intact. Theme
and comparison selections stay separate and are not included in backups.

Collections support creation, renaming, deletion, filtering and assignment to
multiple collections. Deleting a collection keeps the saved papers and notes.
Notes are browser-local and included in backups. Unsaved organization drafts
survive library rerenders and trigger a navigation warning.

Import accepts a file up to 5 MB, validates its version, types and limits, and
shows a preview before the user merges it. Invalid files, capacity overflow or a
failed storage write do not replace existing data. Merge combines saved/read
flags and collection memberships, keeps the latest known timestamps, preserves
an existing nonempty note, and skips exact name/query search duplicates. Repeated
imports are idempotent. Article IDs must belong to the same migrated catalogue.

Searches can be renamed, duplicated and edited, including filters and ordering.
Changing a query does not send email or trigger model work. Storage remains local
to an origin/device; transfer to the new domain requires exporting on the old
origin before unconditional redirects. See [MIGRATION.md](MIGRATION.md).

## Upgrade and validation

Deploy static files and backend together. Stop the web service and workers, take
a consistent SQLite backup, run `python init_db.py`, then restart. Schema **9**
adds a category revision column and query indexes. Migration from schema 8
preserves article content, discovery snapshots and cursor positions. It neither
regenerates summaries nor resets administrator sessions. Use `--admin` only for
an intentional password/session reset.

Regression coverage includes migration preservation/idempotence, stale topic
writes, visibility/count consistency, combined admin filters, history pagination
and access control; all **283 pytest tests** pass locally, as does `pip check`.
The browser acceptance harness passes in both engines and covers legacy storage upgrade,
explicit reading, collection/note editing, download/import round trips, invalid
imports, repeat merges, saved-search editing/ordering, topic conflicts and job
diagnostics in Chromium and WebKit at 320, 375, 390, 768 and 1440 pixels.

On the local audit snapshot (52,366 rows, 32,977 public representatives), topic
counts remain 9,803 glioma, 12,098 neurodegeneration, 11,770 neuroimaging and 4,776
epilepsy. Measurements are local checks, not production latency guarantees.
The feed measured approximately 2.4–2.9 seconds versus 8.2–8.8 seconds in the audit;
the admin category endpoint was approximately 0.8–1.0 seconds versus 5.7–12 seconds,
and admin stats approximately 2.5 seconds versus 6.2–9.5 seconds. Local load and
filesystem cache state affect these timings.

## Remaining roadmap

A follow-up delivery adds exact bulk-selection previews and selected-failure retries;
see [BULK_UPDATES.md](BULK_UPDATES.md). The local database was migrated from schema 8
to 9 after a consistent backup. Hashes of all pre-existing table fields matched
before and after migration, and SQLite integrity/foreign-key checks passed.
The migration preserves all 52,366 article records and 32,977 public representatives.

The browsing follow-up adds a persistent compact feed view, independently removable
server-rendered filter chips, and a comparison table with aligned fact rows for up
to four papers. It also exposes the keyword filter in the form and supports
removing unavailable comparison entries individually. Cards, filter removal and
the comparison table retain useful behavior without JavaScript. No schema change
or source/model request is involved.

The audit backlog still includes richer
source/content history, source refresh controls, DOI-conflict review, operational
backup/alert UI, feedback handling,
multivalue/date research filters, new-since-last-visit discovery, accounts/sync,
email digests and shared collections. The new queuing controls were validated
using disposable fixtures; no paid generation or production deployment was performed.
