# Research tools

These features use the existing FastAPI, SQLite and browser JavaScript. No new service, account system or model call is introduced.

## Saved searches and RSS

Apply filters on the research feed, open **Save this search or follow with RSS**, and enter a name. The current applied `q`, `keyword`, `category_id` and `source` are stored, plus controlled study-design/system/method/condition filters, excluding the current page and ordering. The same filter combination updates the existing name instead of creating duplicates. Up to 50 named searches live in `neuro-searches-v1` localStorage. `/searches/` offers open, remove and copy/open RSS actions. Search names and filters are rendered as text, never HTML. Clearing browser data removes these searches; other devices do not receive them.

`/rss.xml` is a public RSS 2.0 endpoint. It returns up to 50 matching visible canonical records with nonempty summaries, ordered by descending article ID (recently added, not most recently edited). Pending replacement does not hide an existing usable summary. Empty summaries, hidden records and aliases are excluded. Paging and sort parameters do not pin a subscription to old results. The limit is intentional: RSS is a recent discovery feed, not a complete history export.

Each item uses the original scientific title, a stable `/articles/{id}` GUID, a link to its canonical page, an escaped AI summary, an original-source link and available creator/DOI metadata. A full publication date is included only when day precision is known and the publication date is not in the future. Entry/addition dates never substitute for publication in RSS. Topic pages advertise their filtered feed with an alternate link. RSS clients, including [Zotero feeds](https://www.zotero.org/support/feeds), can subscribe to these URLs; this project does not implement a Zotero-specific API or guarantee metadata import in every reader. References: [RSS 2.0 specification](https://www.rssboard.org/rss-specification).

URLs derive from `SITE_URL`, so a deployed reader needs the production origin. RSS is served from existing data; opening or polling it never invokes generation. No email notifications or server-side subscriptions are stored. Both RSS and its public search URLs contain the search filters; they are not private links.

## Structured facts and comparison

The initial structured-facts extension added `research_question`, `population`, `sample_size`, `comparator` and `key_result` to the same JSON response. Values are nullable strings, preserving textual context such as subsample counts and planned recruitment. A missing comparator is not evidence that a study had no control. A protocol without findings has a null main result. Study design and reported limitations remain separate existing fields.

Detail pages show available facts. The admin editor can optionally edit them with the same protection, revision and rollback rules as other generated content. The current contract 6 retains primary outcome, follow-up and controlled tags, and adds topic assessment; see `BULK_UPDATES.md`. Earlier stored JSON is read with null/empty defaults, and existing articles are not automatically regenerated for this feature.

Select **Compare** on feed/detail/reading-list cards, then open the Compare navigation link. Two to four papers appear side by side on wide screens and as vertically stacked cards on small screens. `/compare/?ids=…` reads stored values only. Missing fields say **Not reported in the available abstract** for a prepared field; older contracts show one **Structured data has not been prepared** notice; the renderer does not extract or invent values from old prose. Hidden/unknown papers are omitted with an unavailable count. Selections persist in `neuro-comparison-v1`; comparison URLs can also be opened directly. At most four IDs are accepted. The feature neither pools results nor ranks study quality.

## Source-query refinement

Reviewed defaults in `source_queries.py` replace ambiguous standalone GBM/ALS and overly broad words with full disease or imaging phrases. Plain phrases compile to quoted PubMed `[Title/Abstract]` queries or an arXiv `ti:`/`abs:` phrase union. PubMed's field also includes author keywords, per the [PubMed guide](https://pubmed.ncbi.nlm.nih.gov/help/#title-abstract-tiab). Phrase and field syntax follows the [arXiv manual](https://github.com/arXiv/arxiv-docs/blob/develop/source/help/api/user-manual.md).

This prioritizes topical precision over exhaustive recall. Exact phrases can miss synonyms and unusual word order; it is not a systematic-review search strategy. Shared phrases remain available; source-specific query overrides now let administrators use each provider's native syntax. Unchanged built-in epilepsy/neuroimaging defaults use tighter source-specific queries. Topic assessment is included in the existing generation response, without a separate classifier call. See TOPIC_RELEVANCE.md.

New installations receive reviewed defaults through explicit `init_db.py --seed`. For existing databases, `tools/update_topic_queries.py` previews recognized legacy defaults and `--apply` updates only those values, preserving custom queries and taking a settings snapshot. Existing articles and their topics are unchanged. Versioned cursor keys prevent reusing offsets from the previous query semantics; new bounded 30-day windows begin on the next scheduled collection. Upsert deduplicates existing source IDs.

## Topic colors and mobile navigation

The Topics editor exposes its existing hex color setting. Labels use that color consistently in the feed, detail, reading list and comparison. An external `/topic-colors.css` stylesheet validates hex values and chooses black or white text for contrast. This avoids weakening the Content Security Policy with inline styles. Colors do not replace text labels.

Below 960 px the topic list is a collapsible vertical navigation instead of a horizontal scroller. Without JavaScript the list remains expanded and usable. Changes in viewport size update its default open state. The main Topic filter remains available.

The feed exposes Sort by (Publication date or Added to service) and Order (Newest first or Oldest first). Added to service uses the stable article ID order. Submit Search to apply; the selected sort is retained through pagination. RSS continues to use latest additions independently of the screen's sort direction.

Publication dates preserve source precision and distinguish online publication, journal issue and entry/addition dates. Publication sorting keeps unknown or future dates last in both directions. See [Publication dates](PUBLICATION_DATES.md).
