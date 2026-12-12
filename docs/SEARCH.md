# Search contract and operation

Search uses SQLite FTS5 over separate original title, displayed title, abstract,
stored summary, keywords, authors and journal columns. It searches stored text;
the application does not fetch or search full PDFs for a query.

See the [December 2026 offline study of search and related papers](PGVECTOR_STUDY.md)
for experimental rankings, limitations and pilot criteria. The public search
contract below remains unchanged.

## Semantic discovery

When `SEMANTIC_ENABLED=1`, the feed offers a separate English question box
and a way to retry an empty keyword search. The [discovery API](API.md)
also powers three related papers with a Compare link and suggestions from
one to three explicitly selected saved papers. Regular feed totals,
pagination, exact lookup, exports, saved searches and RSS use the standard
query below. A ranked selection has no total or next page.

The local MiniLM encoder represents the question or each original title
and its keywords as a normalized 384-dimensional vector. PostgreSQL applies
the selected filters before exact cosine retrieval over the public projection.
The ranker combines vector and partial FTS5/BM25 ranks with reciprocal rank
fusion. A small set of English intent rules boosts specific scholarly phrases
such as “seizure forecasting”. Vocabulary checks and similarity thresholds
can return no suggestions, including for misspellings or unfamiliar terms.
Scores do not quantify evidence quality. Compare offline measurements only
with the corresponding experimental settings.

The service precomputes neighbors for the twelve newest indexed IDs per
revision and caches other articles as requested. Library suggestions alternate
between seeds. The browser further removes saved and read papers. Cached IDs
are checked against the live catalogue. A publication can take one refresh
cycle to appear. A failed search service leaves ordinary catalogue routes
available. See [deployment, refresh and rollback](../deploy/mainserver/semantic-operations.md).

## Queries and compatibility

`q` accepts up to 200 characters. Input is normalized to NFC before parsing, so
precomposed and decomposed accents have the same behavior. The index uses
`unicode61`: case-insensitive matching with its default Latin-diacritic handling,
without stemming, fuzzy matching, translation or semantic expansion.

New forms submit `qv=2`:

- Unquoted words are required together, in any indexed fields.
- Double quotes require consecutive words in their specified order, within one
  field: `brain "functional connectivity"`.
- Punctuation separates words; underscores are separators too.
- The limit is 20 words total, including words inside phrases. Excess input,
  unclosed/empty quotes, asterisks and unquoted uppercase Boolean operators return
  HTTP 422 with an explanation. OR/NOT/NEAR/prefix search is not enabled.
- Quoted `"OR"` is a literal word; ordinary lowercase `or` is also a literal word.
- Whitespace-only input leaves the collection unfiltered. Punctuation-only input
  yields no results.

Existing links without `qv` use version 1. They retain all-word matching, including
the historical behavior of ignoring phrase quotes and prefix punctuation,
treating Boolean-looking words literally, and using the first 20 word tokens.
NFC normalization and exact scientific-identifier recognition apply to both
versions. Expanded searchable columns apply to both versions too. Pagination,
saved searches, RSS and export preserve an explicit `qv=2`; opening an older saved
search does not silently switch its grammar. Submitting the main search form uses the new grammar. The saved-search editor
keeps the previous matching mode until the reader changes its Matching selector.

## Scientific identifiers

A complete DOI (bare, `doi:` or doi.org URL), PMID (bare number, `PMID:` or PubMed
URL), or arXiv identifier (bare, `arXiv:`, abs/pdf URL, optional version suffix)
uses exact lookup. All other selected filters still apply. Bare numeric input is
a PMID, not a local article ID; quote it to search a numeric text token in qv=2.

DOIs use the stored normalized `doi_key`. arXiv versions are removed and archive
names compare case-insensitively. URLs are parsed locally; no request is sent to
a user-supplied URL. Source URLs must have a recognized hostname and path.

Exact lookup keeps the public visibility boundary. A visible source record can
resolve to its preferred public DOI representative only when the DOI group is
unambiguous. A hidden, duplicate or legacy source record cannot disclose its
public peer. A source filter applies to the resulting representative, so an
arXiv-only filter may exclude a work represented by PubMed.

## Sorting and shared consumers

`sort_by=date` remains the default for compatibility. `sort_by=id` sorts by order
of addition. Both honor `order=asc|desc` and use ID as the stable tie-breaker.

`sort_by=relevance` opts a text query into FTS5 BM25, always best first regardless
of `order`; equal scores use descending article ID. Weights in index-column order
are original title 8, displayed title 8, abstract 1, summary 2, keywords 4,
authors 1, journal 1. These are explicit initial weights, not a claim of a
completed relevance benchmark. Relevance without a text query (including exact
identifiers) falls back to date/order.

HTML, `/api/articles`, CSV/JSON export and RSS use `queries.article_query` for the
same matching and visibility rules. HTML/API support pages up to 250 articles.
Exports retain the existing 1000-row bound and current offset. RSS intentionally
returns the newest 50 qualifying records with usable summaries; it does not
preserve pagination or relevance order.

HTML/API totals use `queries.article_count(db, filters, public=True)`. It shares
the same matching/filter construction but removes ranking before building the
query, so SQLite computes the FTS membership list once instead of probing it
for every public candidate. The helper does not mutate filters or apply page
offset/limit. Do not replace it with `ranked_query.order_by(None).count()`;
removing ordering leaves the expensive relevance join in the count query.

Read-only profiling on the 52,600-record local database (3 December 2026) compared
three runs per text query. Median count times changed from 2526 to 36 ms for
`functional connectivity`, 2387 to 31 ms for the quoted phrase, and 1572 to 17 ms
for `Azwad`; counts stayed 1350, 1037 and 1. EXPLAIN changed from a per-candidate
FTS `=M7` lookup to a single FTS `M7` list subquery. These are local measurements,
not a concurrent-load benchmark. Exact source-ID queries retain the conservative
DOI-representative predicate and measured around 0.5 seconds per count/select;
they remain a known optimization opportunity. A candidate-ID UNION did not
provide a repeatable improvement and is not used.

## SSR highlights

`search.search_presentations(db, articles, filters)` accepts only the current
page, at most 250 articles, and returns a mapping by article ID. Its batch query
rechecks public visibility and matching; it does not issue one query per result.
The application attaches this presentation only to HTML cards. API, RSS,
citations and export retain their plain source strings.

Each presentation contains `title` and `summary` segment lists, optional
`snippet={label, segments}`, and an optional scientific `identifier` label.
Segments are `{text: str, matched: bool}`, never HTML. Jinja escapes every text
segment and creates only the fixed `<mark>` wrapper. Do not use `|safe`, raw
`innerHTML` or mutate article content with highlighted markup.

FTS auxiliary functions identify matches, including case/diacritic variants and
complete phrases. Collision-checked random delimiters are parsed into segments.
Full-field reconstruction is checked against the selected article to avoid
substituting concurrently edited text into a card. Contextual excerpts are
labeled Original title, Abstract, Keywords, Authors or Journal, limited to 32
FTS tokens and 480 characters. An excerpt does not masquerade as the displayed
summary. If several non-display fields match, one contextual excerpt is shown;
bibliographic fields take precedence. Excerpts are omitted when all their
matching words are already highlighted in the displayed title or summary.

## Migration and validation

Schema 11 calls `search_index.migrate_search_index(connection)` inside the
existing explicit migration transaction. It replaces the old combined-title
view/index/triggers, rebuilds from article rows and never changes article data.
INSERT/DELETE and updates to title, ai_content, abstract, summary, keywords,
authors or journal maintain the index. Startup only checks schema compatibility;
it does not rebuild the index.

Before migration, take the normal consistent database backup described in
OPERATIONS. Run the application's explicit migration against the intended
installation. A failure rolls the transaction back, including the old index.
Restoring the pre-migration backup is the rollback path when reverting code;
older application versions do not support schema 11. Do not lower user_version
manually on an index with the new column layout.

`tests/test_search.py` covers query compatibility and bounds, NFC/diacritics,
phrase boundaries, relevance and stable pagination, exact identity/visibility
rules, bibliographic matching, SSR escaping and marker collisions, 250-record
batch behavior, shared consumer semantics, index update/delete triggers, and
successful/failed migration behavior on temporary databases.
