# Topic relevance and discovery

The current content contract is **6**, prompt **6.16**, database schema **6**. Topic assessment is part of the existing GPT-6 Luna structured response, using high reasoning. There is no separate classifier, judge, embedding service or mandatory editorial queue. One successful generation attempt uses one application model request; configured transport retries and explicit failed-item retries can still incur additional requests.

## Editorial scope

Each category has an immutable slug and an editable `scope_definition`. Built-in definitions in `topics.py` cover glioma, neurodegenerative diseases, neuroimaging and epilepsy. The configured categories define the service's scope: a neuroscience paper outside these categories is not automatically included in “All research”. Collection pause (`is_active=false`) pauses retrieval only, without changing the editorial scope or removing existing papers.

The policy combines the sorted list of category slugs, names and effective definitions with the shared relationship rule from relevance.py. A deterministic hash identifies it. Definition/name changes, new categories and shared relationship-rule changes change this hash. Existing assessments remain in place until explicitly updated. Bulk eligibility includes old content contracts and outdated/missing policy hashes. This may include manually classified papers whose generated content can still be refreshed; the independent classification override remains protected.

## One response, three outcomes

The flat article JSON adds:

- `topic_status`: `matched`, `out_of_scope`, or `insufficient_information`.
- `primary_topic`: the principal matching category slug, or null.
- `topic_ids`: all directly matching configured slugs, without duplicates.
- `topic_reason`: a short source-grounded explanation.

The model receives the same definitions for ordinary generation and bulk updates, plus the original title, abstract and supporting publication types. The retrieval category is not evidence of relevance. Schema enums restrict generated category IDs. Small local checks require a matching primary topic for `matched` and empty topic selections otherwise. Unknown classification remains null only when reading/editing legacy JSON; new model responses must give an explicit status. There is no numerical confidence threshold.

The primary topic supplies the main label. Secondary matches participate in category pages, filters, counts, RSS and exports without duplicating the article in the general feed. Negative findings, protocols, case reports and nonhuman studies are not excluded merely by publication type. Treatment safety qualifies when the actual research concerns therapy for an in-scope disease; a drug's unrelated indications do not establish relevance.

## Visibility and manual control

Public discovery requires a stored JSON payload, content version at least the current contract (`CONTENT_VERSION`, currently 6), and an effective `matched` topic decision. Hidden and duplicate records remain excluded. Legacy/unassessed records stay outside public collections, even when `topic_pending=false` or an editor assigns a matching category. A topic override cannot substitute for content conversion. New ingestion records enter the catalog only after successful conversion and assessment. `topics.visibility()` is shared by feeds, search, comparison, counts, RSS, bulk exports and sitemap generation.

Legacy, out-of-scope and inconclusive records are retained in SQLite. Direct article URLs and individual citations remain available, but pages carry noindex and a collection-status notice. Saved reading-list links remain available with a notice. Manual hiding still returns 404 and takes precedence. Model failure never erases existing content or changes its classification.

The admin article editor shows the decision, explanation, policy hash and discovery queries. Topic filters and status counters distinguish matched, excluded, inconclusive and unassessed records. Editing the thematic fields creates a `topic_override` independently of `manual_edit`/`manual_metadata`; ordinary and bulk regeneration preserve it. Choosing Automatic releases the override and restores the stored model decision. A model decision must never clear manual hiding. Legacy category-only API edits create a protected thematic override.

Rolling back to a legacy contract removes the record from public discovery. Content rollback restores the previous generated decision, category and policy metadata; the independent manual override still wins. No record is deleted as part of topic exclusion. Admin article edits/actions schedule a sitemap rebuild after saving; bulk and ordinary runs retain their existing sitemap refresh paths.

## Retrieval and provenance

Shared `search_queries` remain comma-separated for compatibility. Optional `pubmed_queries` and `arxiv_queries` contain one query per line, up to 20 each. Source-specific queries take precedence. Blank overrides use shared phrases, except unchanged built-in epilepsy/neuroimaging defaults, which use the tighter source-specific definitions in `source_queries.py`. Custom shared queries are preserved. The admin shows the effective queries, including fallback defaults.

Epilepsy retrieval no longer uses standalone antiseizure-drug-class terms. Brain imaging queries require neural context for ambiguous modalities. PubMed MeSH Major Topic is an additional OR branch, never mandatory: not all records have MeSH indexing. No broad exclusion-word list is used. Query version 3 creates independent collection cursors using the existing bounded initial window; it does not rescan the whole archive.

Each source match records source, category ID and query in `discovery_queries`, including repeat discovery of an existing record. It does not change editorial classification. Historical provenance is not fabricated when it was never recorded.

## Concurrency, migration and evaluation

Take a SQLite snapshot, then run `python init_db.py` before starting the updated web app/worker. Schema 5 only adds category settings and article assessment/provenance fields; it preserves IDs, summaries and content versions. The current publication gate excludes unconverted records without deleting their data. Database and content versions are separate concepts.

Bulk jobs pin the policy hash alongside the contract, prompt and model. A mismatch pauses processing/resume; cancel the remainder and create a new selection. The policy is checked again after source refresh and after generation. A response generated under changed rules is not committed. Ordinary generation likewise discards a stale-policy response without consuming a content-failure attempt. Existing revision checks protect concurrent edits.

`evals/topic_cases.json` started with eight corpus references and four synthetic boundaries; it now also includes suspected therapy harms, shared safety rules across topics, incidental history and preclinical positive/negative controls. Expectations are written before requests. This command makes one paid model request per selected case, writes a report and **never updates articles or starts a worker**:

```powershell
python tools/evaluate_content.py --cases evals/topic_cases.json --kind all --live --output test-results/topics/pilot.json
```

The 2026-11-26 local pilot passed 12/12 predefined checks on the first attempt (48,211 input / 10,626 output tokens). The eight corpus inputs used available stored abstracts; this was not a fresh source-metadata audit. Synthetic responses were not published. The reviewed examples cover cross-topic inclusion, reclassification, obvious exclusions, treatment safety, a protocol and insufficient source information. This small targeted sample does not estimate archive-wide precision/recall. Inspect false exclusions as well as removed noise before authorizing a large campaign. No archive cleanup was started during acceptance.

## Universal substantive connection (contract 6)

`relevance.py` supplies one relationship rule to the generation payload, the condition-tag schema descriptions, the admin topic help and the policy fingerprint. It applies to existing and future topics. Contract 6 / prompt 6.0 / taxonomy 3 changes the semantic boundary without adding JSON fields or database columns; That topic-policy change used schema 5; the subsequent date-provenance migration uses schema 6. Stored v5 decisions are not rewritten or relabelled current.

A paper qualifies through its direct subject **or an explicitly linked diagnostic/treatment/safety question**. Suspected adverse reactions during treatment for an identified in-scope condition qualify even with competing possible drugs or unresolved causality. The summary must preserve that uncertainty. The same relationship can establish a condition tag when the condition is supported by the source; topic membership never mechanically creates a condition or method tag. A study of brain-imaging safety in healthy volunteers can match Neuroimaging while having no condition tags.

Preclinical toxicology qualifies when the research objective or interpretation explicitly links it to an in-scope treatment regimen. A background sentence giving a drug's usual indication is insufficient. Incidental medical history, medication lists and unrelated uses remain excluded. Relevant animal work is not rejected simply because it lacks human participants.

The three older adverse-reaction reference cases now require an epilepsy topic and condition tag, with dated `annotation_note` entries documenting this policy revision. Old failed reports remain intact. In particular, the previous v5 response for the competing-cause AGEP case remains a known miss under the new rule; updating an expectation is not evidence that the earlier response improved. Live evaluation outputs stay separate from articles unless publication is explicitly authorized.

Prompt 6.1 clarifies source-text provenance and keeps classification commentary exclusively in topic_reason. See [Source inputs](SOURCE_INPUTS.md). The response contract remains 6; prior successful records are not automatically regenerated for this prompt-only refinement.


Prompt 6.5 / taxonomy 4 clarifies that a substantive component of a multifocus
study or review can qualify independently of its dominant subject. A described
analysis, mechanism, risk factor or management discussion qualifies; isolated
symptoms, histories and undiscussed lists do not. The shared relationship text
still reaches both classification and condition-tag definitions and participates
in the policy fingerprint. Historical content is not relabelled current or
rewritten. See BOUNDARY_QUALITY.md for fixed positive and negative controls.

Prompt 6.8 / taxonomy 5 extends this consistently to disease-specific care and
caregiver support, protocols and mixed-diagnosis subgroups. Built-in scopes now
distinguish an open disease class from its examples and distinguish substantive
imaging analysis from routine diagnostic scans. `tools/update_topic_scopes.py`
previews/upgrades known old defaults while retaining custom scope text and existing
article decisions. See BOUNDARY_QUALITY.md for the migration and new controls.
