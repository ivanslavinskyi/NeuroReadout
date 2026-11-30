# Publication dates

Dates are deterministic source metadata, never model output. Schema 8 retains the
`publication_dates` JSON introduced in schema 6 and adds separate source-arrival
and first-local-discovery timestamps. This does not change content contract 6 or
prompt 6.16. Take a SQLite snapshot and run `python init_db.py` before this release.

## Source evidence and card policy

The version 1 date object retains independent `online`, `preprint`, `issue`,
`print`, `created`, and `indexed` entries as available. Each has `value` (an ISO sorting
anchor, possibly null), `precision` (`day`, `month`, `year`, or null), and `raw`
source text. A month/year anchor's day is not an assertion about publication day.
Unsupported text/ranges remain raw evidence. A single-year season/range can be
represented at year precision; a range spanning years has no inferred date.

PubMed `ArticleDate[DateType=Electronic]`, `epublish`, and `aheadofprint` supply
electronic publication candidates; the earliest valid candidate is retained.
`JournalIssue/PubDate` supplies the bibliographic issue date. `ppublish` supplies
print publication when available. `PubStatus=entrez` supplies CRDT (record creation);
`PubStatus=pubmed` supplies EDAT (entry date). Accepted/received/revised dates, MeSH indexing, record creation and
PMC embargo release never become publication dates. arXiv uses `published`,
not the last revision's `updated` timestamp.

Cards, comparison, the reading list and API use the same policy:

1. A nonfuture online publication date, or initial arXiv posting date.
2. Otherwise a nonfuture issue/print date, preserving known precision.
3. Otherwise a nonfuture CRDT, labelled **Record created in PubMed**.
4. Otherwise a nonfuture EDAT, labelled **PubMed entry date**.
5. Otherwise the original service addition date, labelled **Added to NeuroReadout**.

`source_created_at` stores PubMed CRDT at day precision; its midnight anchor is
not an exact arrival time. arXiv uses the initial `published` timestamp. Public
JSON supplies `source_created_precision` alongside this timestamp. `discovered_at`
records the first local insertion in UTC and is never rewritten on source refresh.
The detail/admin date list also displays this timestamp when known. Historical
unknown timestamps remain null; migration does not backdate or invent them.

Future dates remain in source evidence and the article detail/admin display.
Future issue dates are allowed bibliographic metadata; future electronic dates
are explicitly unconfirmed. They do not delete or hide an article and are never
clamped to today. Eligibility is evaluated on each read using the UTC calendar
date, so stored dates do not need a daily rewrite. A date reaching the present
is still a source assertion, not an independent publisher verification.

Legacy past dates with unknown precision display only their year, are sorted at
year precision, and are not emitted as exact machine-readable dates. Legacy
future values remain unconfirmed regardless of inferred display precision.
Refreshing source dates upgrades that evidence without regenerating content.

## Sorting, citations and exports

Publication sorting uses only publication candidates, never an entry/addition
fallback. Unknown/future values sort last in both directions; article ID breaks
ties. **Added to service** keeps its existing stable ID ordering. RSS continues
to select latest additions independently of the feed screen's sort settings.

RIS, BibTeX and text citations prefer the source issue/print year, including
future bibliographic years. They do not substitute the online year merely
because the card uses online publication. When no issue/print year exists, a
manual publication override or eligible publication year is used.

Public JSON/CSV `publication_date` is the eligible publication anchor, possibly
null, accompanied by `date_precision` and `publication_date_kind`. The display
fallback is separate (`display_date`, `display_date_kind`, `date_label`). JSON
also provides `date_details` and `exact_publication_date`. Use `date_label` for
human display rather than formatting an anchor as an exact day. JSON-LD
`datePublished` and RSS `pubDate` are omitted unless an eligible day-precision
publication date exists. Indexing/addition dates never fill these fields.

## Optional manual editing

The admin editor shows the card result and all source date meanings. Its
publication date input edits a protected override; precision is selectable.
Month/year edits are normalized to their sorting anchor. A blank override
explicitly clears confirmed publication, allowing the labelled display fallback.
Source issue dates remain available for citation. Editing a date does not change
summary text or request generation. Existing revision/conflict checks apply.
**Use source metadata** removes the override and restores source values; without
a complete source record, date evidence or the original legacy date is retained.
Other manually edited metadata continues to use the existing protection model.

## Metadata-only repair

```bash
# Read sources and preview; article changes are rolled back.
python tools/refresh_dates.py --latest 10 --output .audit-local/dates-preview.json

# Explicitly write only the selected latest canonical records.
python tools/refresh_dates.py --latest 10 --output .audit-local/dates-applied.json --apply
```

Each invocation pins IDs/revisions before fetching. The two commands select
independently: compare their `selected` lists if new records may arrive between
preview and apply. The limit is explicit (1–1000), not an implicit archive scan.
Hidden/excluded canonical papers count in this latest-ID selection; aliases do
not. Manual source metadata is protected. Missing source responses, changed
titles/identities, or concurrent revisions are reported and skipped, without
substituting other articles. Network failure aborts before any article write.

Apply creates a consistent sibling `.before.db` snapshot, then commits date
changes in one transaction. Only date fields (including `source_created_at`), the date portion of an existing
source snapshot, `revision`, and `updated_at` can change. A partial source snapshot
is never created for a legacy paper. Abstracts, source status, authors, summaries,
AI versions, previous content, topic decisions and queues are untouched.
Repeated identical source evidence produces no article changes. No LLM is called.
The JSON report records before/after evidence and display values. Keep reports
and snapshots in ignored local paths. Rebuild the sitemap after a successful
repair if current last-modified values are needed (`python pipeline.py --skip-fetch --skip-ai`).

Normal collection continues to refresh source dates automatically when a record
is fetched. This command is for an explicitly bounded repair; it adds no new
scheduler or recurring manual-review requirement.
