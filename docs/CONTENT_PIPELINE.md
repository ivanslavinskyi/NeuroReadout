# Content pipeline

## One model call

`gpt-6-luna` is the default model. The worker calls Chat Completions with `response_format.type=json_schema`, the strict schema generated from `content.py` and `taxonomy.py` (exported as `docs/article-generation.schema.json`), `reasoning_effort=high`, `max_completion_tokens=MAX_OUTPUT_TOKENS` (default 8,000; reasoning and JSON share this ceiling), and `store=false`. It does not pass the old `max_tokens` or a temperature setting.

Stored/public content has the following keys. The model returns the same keys, but `conditions` is an object containing every existing condition ID with a short source-grounded support phrase or null. `normalize_generated()` converts supported entries into the condition-ID array shown below; it never infers a disease. The remaining fields are unchanged.

```json
{
  "title": "A research headline supported by the abstract",
  "summary": "A concise description of the question, design and findings.",
  "seo_title": "A descriptive search title for this paper",
  "seo_description": "A short description useful when choosing whether to read the paper.",
  "keywords": ["research concept", "method"],
  "study_type": null,
  "limitations": null,
  "research_question": null,
  "population": null,
  "sample_size": null,
  "comparator": null,
  "key_result": null,
  "primary_outcome": null,
  "follow_up": null,
  "study_design": null,
  "study_systems": [],
  "methods": [],
  "conditions": [],
  "topic_status": "insufficient_information",
  "primary_topic": null,
  "topic_ids": [],
  "topic_reason": "The available record does not identify its research subject."
}
```

All keys are required in new model responses. The application records content contract version 6 separately from the prompt revision. Controlled tags use the bounded vocabulary in `taxonomy.py`; unknown/duplicate tags are rejected. `primary_outcome` and `follow_up` are nullable strings. All research fields still come from the same response. See `BULK_UPDATES.md` for versioning and update jobs. `study_type`, `limitations`, `research_question`, `population`, `sample_size`, `comparator` and `key_result` may be null. Structured facts come from the same response, with no extra model call. Sample sizes retain group/subsample context; planned sizes are labelled planned. Protocols without findings have a null `key_result`. Main text fields must be nonempty, keywords must be an array of strings, and unexpected properties are rejected. A refused, incomplete, malformed or truncated response is not published. There are no relevance scores, a second reviewing model, or a mandatory human approval queue.

The prompt asks for evidence-preserving English, plain text, no invented results/identifiers, and no clinical overstatement. Protocols must distinguish planned targets from actual enrollment and must not invent efficacy findings. The limitations field contains only explicitly author-reported limitations or unresolved questions; null does not mean that the study is flawless. Field/tag definitions and type-specific behavior are documented in `CONTENT_QUALITY.md`. Prompt version `6.16` is recorded with newly generated content. It asks for sample size, population/comparator and an informative quantitative result when available. Negative primary findings must remain negative; failure to demonstrate superiority is not proof of equivalence. Missing abstract details must not be presented as proven study defects. Human and animal findings remain distinct.

Reference: [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs).

## Source metadata

Authors, original title, journal, dates, DOI, PMID/arXiv ID and publication status come from the source parser, not the model. A JSON source snapshot is retained separately. PubMed publication types are preserved and displayed as source types, separately from the model-generated study design. They are also passed into the same model request as supporting classification metadata; they do not justify inventing absent facts. PubMed abstracts include every AbstractText section and label. Partial dates preserve year/month precision for display; unavailable dates stay null rather than becoming today's date. The original source's future issue date is not silently rewritten.

PubMed explicitly reported retracted-publication/retraction-notice/correction types are surfaced. arXiv records are labelled preprints. This is source-derived status, not independent verification of peer review or continuous retraction monitoring.

Collection has separate daily-arrival, finite bootstrap and source-update cursors per topic/query. It covers completed UTC days: daily arrival cursors begin one day back, bootstrap seven days back with a frozen end, and update cursors thirty days back. Daily work advances in one-day windows; updates are due weekly. PubMed arrivals/bootstrap use CRDT; source refreshes use MDAT, with a two-day overlap. PubMed first saves the full PMID list for the current window, then imports bounded batches from that frozen list. Source rows and progress commit together; later searches cannot reorder an unfinished list. Windows above the 10,000-ID ceiling are split and retried; a minimum one-day window that still exceeds the limit fails visibly without advancing the cursor. Query failures retain progress and do not stop other queries. Run details report unfinished windows and errors.

arXiv uses HTTPS and timeouts, submission dates for arrivals/bootstrap and update dates for refreshes. Its offset pagination is not a frozen source snapshot; overlapping idempotent upserts reduce duplicates but do not make either source an exhaustive archive.

References: [NLM E-utilities parameters](https://dataguide.nlm.nih.gov/eutilities/utilities.html), [arXiv API manual](https://github.com/arXiv/arxiv-docs/blob/develop/source/help/api/user-manual.md).

## Regeneration and retries

Unchanged source snapshots cause no write or model call. Changes limited to whitespace (including Unicode spacing and line breaks) refresh the source representation without requeuing generation; input comparison normalizes whitespace consistently for ingestion and admin source edits. Scientific symbols, exponents, subscripts, numbers and word boundaries are retained, so substantive changes still trigger generation. Existing records are compared using their current text rather than requiring a mass rewrite of stored hashes. Changed effective title/abstract resets attempts and queues automatic content. Existing summaries survive while replacement is pending or failed. Source status can update even when manual metadata is protected.

One run selects at most `BATCH_LIMIT` eligible records. The SDK makes at most two transient retries per model call. Invalid content/source inputs receive at most three attempts until a source change or explicit admin retry resets the counter. Provider errors (including exhausted transient retries) stop generation for that run without consuming the article attempt allowance. Later scheduled runs can recover automatically. Source refresh network outages likewise stop the batch without exhausting individual articles; the sitemap stage remains independent. Failed/incomplete JSON is recorded by exception class only, without provider bodies or credentials.

The `MAX_ABSTRACT_CHARS` limit (32,000 by default) rejects oversized inputs without silently truncating them. Such records remain diagnostic failures unless their source changes or an administrator optionally fixes the input. API-call token counts include received successful and rejected structured responses, as well as responses discarded due to a concurrent edit. Missing provider usage, transport retries and interruption before local commit can still leave unrecorded cost; the provider billing dashboard is authoritative. Rejected responses retain only a fixed local reason, finish reason and refusal flag, never raw model/refusal text in admin diagnostics.

## Optional manual actions

| Action | Effect |
|---|---|
| Save generated fields | Saves the same JSON shape, stores one previous version, enables `manual_edit` |
| Save source fields | Protects source metadata separately; source IDs and URLs are not editable |
| Regenerate and replace | Queues replacement even for protected content; removes protection only after success |
| Return content to automatic | Removes manual content protection and queues an update; already automatic content is unchanged |
| Retry generation | Resets attempts for an automatic record |
| Restore previous content | Swaps the current/previous JSON and enables manual content protection |
| Use source metadata | Restores the latest saved source snapshot and removes metadata protection; only changed title/abstract queues new content |
| Hide / restore visibility | Reversible public visibility; ingestion does not resurrect a hidden record |

The browser skips an unchanged editor save. Keywords use one line per keyword, preserving commas inside a keyword. Unsaved edits require save/discard before another action; stale editors offer a reload control. Editing authors, DOI or journal alone does not request paid regeneration.

A successful manual edit or visibility change advances the revision. A model result based on an older revision is discarded. A stale editor receives HTTP 409 and must reload before saving. Rollback also restores content version and prompt/model provenance. There is no history beyond one previous content object.

## Backward-compatible structured facts

Stored JSON from earlier prompt versions is read with null defaults for research fields and empty controlled tag arrays. Manual saves and one-version rollback accept this older shape; new model responses must include every key in the current strict schema. Detail and comparison pages never infer absent fields from old prose or invoke the model. Database schema v4 adds content-version/previous metadata and durable job tables. Migration does not backfill or regenerate article content. An individually regenerated article receives the current shape.

## Existing corpus

Legacy summaries remain stored and readable through their direct archive URLs, with noindex. They are excluded from the public catalog until converted to the current contract and assessed as in scope. Their original title supplies the headline/SEO title and their summary supplies the description until a source change or explicit regeneration creates the new JSON. For an eligible legacy record with a known source ID and no source snapshot, the worker refreshes the full source record before requesting replacement content. Protected manual source metadata is not refreshed. Unavailable/missing source records preserve the old summary and expose a diagnostic error. This avoids regenerating from historically clipped abstracts. Older authors/date strings are not retroactively verified by migration. Citation exports use original scientific titles and available metadata; legacy comma-separated author names are best-effort, so verify references against the source before publication.

Contract 5 also requires topic_status, primary_topic, topic_ids and topic_reason in the same response. Generation uses current topic definitions, and article visibility follows the effective thematic decision. Schema 5 introduced independent manual topic overrides and query provenance; the current publication gate additionally requires current-contract content, regardless of overrides; see TOPIC_RELEVANCE.md.

Schema 6 additionally stores source date meanings and precision. This metadata-only policy does not change the model contract or queue generation. See [Publication dates](PUBLICATION_DATES.md) for card dates, citation years, manual overrides and bounded repairs.

## Alternative source text

PubMed plain-language summaries and alternative abstracts can supply input when a standard abstract is absent. The source type is retained, passed in the existing model request and shown in the UI. Missing details stay null. Prompt 6.1 also separates collection-scope reasoning from the scientific summary. See [Source inputs](SOURCE_INPUTS.md).
