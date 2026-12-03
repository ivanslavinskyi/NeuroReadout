# Research tools

These features use the existing FastAPI, SQLite and browser JavaScript. No new service, account system or model call is introduced.

## Applying filters and browsing more results

Change the source, sort order or research filters, then select **Apply filters** below the controls. **Search** submits the same form. Changing a control alone does not replace the currently displayed results, and applying a query starts from its first page.

The bottom of the feed offers ordinary **Previous** and **Next** links, plus **Load more** when JavaScript is available. Load more appends the next batch below the existing papers using the applied filters and ordering, including on topic pages. It does not apply unsaved edits in the filter form. Saved/read state, collection actions, comparison and compact-summary controls work on appended cards. A failed request leaves the existing results in place and can be retried; an incompatible pagination response asks the reader to refresh instead of duplicating a page.

**Papers per page** offers 20, 50, 100, 150, 200 or 250 papers. Select a size and use **Apply page size** to return to the first page with the current applied filters and sort order. The browser remembers this choice in a `neuro-page-size` preference cookie; an explicit `limit` in a URL takes precedence. The public API retains its default of 20 when no limit is supplied. The 250 limit applies to one page/request; repeated Load more can display more papers in the same document.

After appending, Next points to the next batch not yet shown; Previous remains before the page originally opened. Load more leaves the browser URL unchanged, so reloading returns to that initial page rather than claiming that the accumulated list is a single server-rendered page. Without JavaScript, filter submission, page-size selection and ordinary page links remain usable.

## Library, read history and collections

**Save to library** keeps a paper in **Library → Saved papers**. Saving and marking a paper read are independent: **Mark read** records an explicit reading mark without saving it. **Read history** (`/library/?view=read`) includes every explicitly marked paper, including papers that are not saved. Opening a paper records a visit, but never marks it read. **Mark unread** removes the mark. Read marks are personal progress indicators; they do not verify that the original publication has been read.

Use **Add to collection** from the feed, article page or library. Selecting a collection applies membership immediately and also saves the paper if needed. **Create and add** creates a collection and adds the current paper in the same storage update. A paper can belong to several collections. Removing it from one collection keeps it saved and preserves its other collections, note and read mark. Collection management is separate from the currently displayed library filter.

**Add note** / **Edit note** opens a separate editor. **Save note** saves the paper if needed. A note explains why the paper matters to the reader; it is optional. An unsaved note remains a draft until saved, and closing the editor warns before discarding it. If another tab changes the same note, the editor reports the conflict instead of silently overwriting it.

Clicking **Saved** opens the paper's library controls. **Remove from library** is an explicitly named action; when the paper has a note or collection memberships, its confirmation explains that they will also be removed. Its read mark is retained. Removing an entire collection keeps its papers saved and preserves their notes and read marks. Available **Undo** actions restore the affected data only while it has not been changed again; they do not overwrite newer work from another tab.

The Saved view supports a collection and a read/unread filter. **All saved papers** resets both. Changing membership immediately updates the displayed list and count. Read history is a separate view ordered by reading mark time; Saved papers are ordered by save time. Missing historical timestamps are not invented.

**Export this view** downloads RIS bibliography for the current filtered view in its displayed order. The selection is fixed when the export starts. If the 100-paper limit applies, the interface announces that it will export the first 100 of the selected papers. Unavailable citation records are reported as skipped, not silently replaced by other papers. A RIS file does not include private notes, collection membership or reading marks.

### Browser storage and transfer

The versioned workspace lives in `neuro-workspace-v2` localStorage. It contains saved papers, explicit reading marks, notes, collections and saved searches. The previous `neuro-workspace-v1`, `neuro-library-v2` and `neuro-searches-v1` formats remain readable; successful edits write the new workspace without deleting the old keys. Existing or imported papers with a note or collection membership are recovered into Saved papers so their annotations remain accessible. This normalization is explained in the library or import preview.

At most 1,000 paper records, 50 collections and 50 saved searches are supported. When space is needed, only visit-only records without saved/read marks, notes or memberships may be discarded. Merely opening another paper never evicts an explicit read mark. If all records represent explicit user work, an optional visit is skipped and a new explicit save/mark reports the capacity limit without changing existing data.

Saving stores a small identity snapshot, including available title, original link and identifiers. When the server cannot return a paper, its saved identity and personal note remain visible. This is not an offline copy of the summary or original publication. Older records gain available snapshot data when successfully loaded; absent information is not fabricated.

**Back up or transfer library** downloads JSON with the workspace's papers, read marks, notes, collections and saved searches. Importing adds data to the current workspace: saved/read flags and memberships are combined, and an existing nonempty local note takes precedence over an imported note. A previously removed save/read mark may therefore return from an older backup. The preview describes these rules and any recovered annotated papers. Imports are validated before a single storage write; repeated imports do not duplicate the same records.

Damaged storage is shown as an error, rather than an empty library. The recovery flow can download the current raw data, validate a backup and restore it after confirmation, retaining a local copy of the damaged value before replacement. Recovery refuses to overwrite data that changed after the preview or an unsupported newer workspace version. If browser storage is unavailable or full, writes report failure rather than showing false success.

All personal data is local to this browser and origin, including its port. There is no account or cross-device synchronization. Before clearing browser data or changing browser/domain, export JSON and import it at the destination. Paper IDs must belong to the same NeuroReadout catalogue. The comparison selection is separate and is not included in library JSON. Keep a backup outside browser storage; migration snapshots in localStorage do not survive clearing browser data.

## Saved searches and RSS

Apply filters on the research feed, open **Save search**, and enter a name. The current applied `q`, `keyword`, `category_id` and `source` are stored, plus controlled study-design/system/method/condition filters and the `sort_by`/`order` values, excluding the current page. Saving the same normalized query updates its name instead of creating a duplicate. Up to 50 named searches live in the versioned workspace. `/searches/` offers open, edit, duplicate, remove and copy/open RSS actions. Search names and filters are rendered as text, never HTML. Clearing browser data removes these searches; other devices do not receive them. Saving a search does not save the papers currently returned by it; results can change as the catalogue grows.

`/rss.xml` is a public RSS 2.0 endpoint. It returns up to 50 matching visible canonical records with nonempty summaries, ordered by descending article ID (recently added, not most recently edited). Pending replacement does not hide an existing usable summary. Empty summaries, hidden records and aliases are excluded. Paging and sort parameters do not pin a subscription to old results. The limit is intentional: RSS is a recent discovery feed, not a complete history export.

Each item uses the original scientific title, a stable `/articles/{id}` GUID, a link to its canonical page, an escaped AI summary, an original-source link and available creator/DOI metadata. A full publication date is included only when day precision is known and the publication date is not in the future. Entry/addition dates never substitute for publication in RSS. Topic pages advertise their filtered feed with an alternate link. RSS clients, including [Zotero feeds](https://www.zotero.org/support/feeds), can subscribe to these URLs; this project does not implement a Zotero-specific API or guarantee metadata import in every reader. References: [RSS 2.0 specification](https://www.rssboard.org/rss-specification).

URLs derive from `SITE_URL`, so a deployed reader needs the production origin. RSS is served from existing data; opening or polling it never invokes generation. No email notifications or server-side subscriptions are stored. Both RSS and its public search URLs contain the search filters; they are not private links.

## Structured facts and comparison

The initial structured-facts extension added `research_question`, `population`, `sample_size`, `comparator` and `key_result` to the same JSON response. Values are nullable strings, preserving textual context such as subsample counts and planned recruitment. A missing comparator is not evidence that a study had no control. A protocol without findings has a null main result. Study design and reported limitations remain separate existing fields.

Detail pages show available facts. The admin editor can optionally edit them with the same protection, revision and rollback rules as other generated content. The current contract 6 retains primary outcome, follow-up and controlled tags, and adds topic assessment; see `BULK_UPDATES.md`. Earlier stored JSON is read with null/empty defaults, and existing articles are not automatically regenerated for this feature.

Select **Compare** on feed, article or library cards, then open the **Compare** navigation link. The comparison tool and its navigation remain available independently of Library. Two to four papers appear in an aligned table of study characteristics, with scrolling and explicit row labels on narrow screens. `/compare/?ids=…` reads stored values only. Missing fields say **Not available in this summary** or **Not specified in this summary**; the renderer does not extract or invent values from old prose. Hidden/unknown papers are omitted with an unavailable count and removable placeholders. Selections persist in `neuro-comparison-v1`; comparison URLs can also be opened directly. At most four IDs are accepted. Selecting a paper for comparison does not save it or create a collection. The feature neither pools results nor ranks study quality.

## Source-query refinement

Reviewed defaults in `source_queries.py` replace ambiguous standalone GBM/ALS and overly broad words with full disease or imaging phrases. Plain phrases compile to quoted PubMed `[Title/Abstract]` queries or an arXiv `ti:`/`abs:` phrase union. PubMed's field also includes author keywords, per the [PubMed guide](https://pubmed.ncbi.nlm.nih.gov/help/#title-abstract-tiab). Phrase and field syntax follows the [arXiv manual](https://github.com/arXiv/arxiv-docs/blob/develop/source/help/api/user-manual.md).

This prioritizes topical precision over exhaustive recall. Exact phrases can miss synonyms and unusual word order; it is not a systematic-review search strategy. Shared phrases remain available; source-specific query overrides now let administrators use each provider's native syntax. Unchanged built-in epilepsy/neuroimaging defaults use tighter source-specific queries. Topic assessment is included in the existing generation response, without a separate classifier call. See TOPIC_RELEVANCE.md.

New installations receive reviewed defaults through explicit `init_db.py --seed`. For existing databases, `tools/update_topic_queries.py` previews recognized legacy defaults and `--apply` updates only those values, preserving custom queries and taking a settings snapshot. Existing articles and their topics are unchanged. Versioned cursor keys prevent reusing offsets from the previous query semantics; new bounded 30-day windows begin on the next scheduled collection. Upsert deduplicates existing source IDs.

## Topic colors and mobile navigation

The Topics editor exposes its existing hex color setting. Labels use that color consistently in the feed, detail, library and comparison. An external `/topic-colors.css` stylesheet validates hex values and chooses black or white text for contrast. This avoids weakening the Content Security Policy with inline styles. Colors do not replace text labels.

The topic list is a vertical navigation instead of a horizontal scroller. It starts expanded at all viewport sizes and remains usable without JavaScript. The main Topic filter remains available.

The feed exposes Sort by (Publication date or Added to service) and Order (Newest first or Oldest first). Added to service uses the stable article ID order. Submit Search or Apply filters to apply; the selected sort is retained through pagination and Load more. RSS continues to use latest additions independently of the screen's sort direction.

Publication dates preserve source precision and distinguish online publication, journal issue and entry/addition dates. Publication sorting keeps unknown or future dates last in both directions. See [Publication dates](PUBLICATION_DATES.md).

## Verification

`node --test tests/workspace.test.cjs` exercises workspace migration, validation, merge, capacity and recovery with in-memory storage. `python tools/review_library.py` starts a disposable local catalogue and a separate headless browser context to verify user-visible library flows, filtered RIS, comparison preservation, responsive layouts and error recovery. It does not open the user's browser profile or use the production database; its screenshots and results stay under ignored `test-results/library/`. It uses installed Chrome by default; set `BROWSER_CHANNEL=chromium` when a bundled Chromium binary has been installed.

`python tools/review_feed_pagination.py` uses a separate 270-paper synthetic catalogue and headless Chrome context to verify explicit filter application, topic-aware paging, page-size preferences, repeated Load more, appended card actions, overlap deduplication, error recovery and ordinary navigation without JavaScript. It blocks external browser requests and records screenshots at 320, 390 and 1440 pixels plus results under ignored `test-results/feed-pagination/`. The same `BROWSER_CHANNEL` override applies.
