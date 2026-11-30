# Content semantics and quality checks

The service keeps one model response per generation. Content contract 6 / prompt 6.16 retains the refined field/tag definitions and adds topic assessment without adding a second classifier, a model judge, a semantic rules engine or a mandatory editorial queue. SQLite uses schema 8; this storage version does not change the content contract or prompt. See TOPIC_RELEVANCE.md for thematic decisions and the separate topic evaluation set.

## One source of definitions

`ArticleContent` in `content.py` defines field types, backward-compatible defaults and semantic descriptions. `taxonomy.py` contains tag IDs, labels, definitions and group rules. `build_schema()` derives the normalized content schema from both. `build_generation_schema()` derives the exact strict model schema, replacing only the condition array with required source-support decisions. Every model-output key is required; nullable facts and empty selections remain valid. Admin/API readers can still accept older content with defaults.

`docs/article-content.schema.json` describes normalized stored/public content. `docs/article-generation.schema.json` derives from it and requires source support or null for every condition ID in the model response. Both are generated artifacts, not independently maintained definitions:

```bash
python tools/export_content_schema.py
python tools/export_content_schema.py --check
```

The offline test suite checks synchronization. Interface labels and admin tag tooltips use the same vocabulary. Schema validity checks structure and membership, not whether a scientific interpretation is true.

The generation effort is `high` in the same GPT-6 Luna call. This uses reasoning tokens within the existing output-token cap; it does not add a second call. Prompt revision 6.8 uses more reasoning within the same single response; it can increase latency and token usage. Luna is the production default. Historical Sol comparisons remain documented; see [Boundary quality](BOUNDARY_QUALITY.md) for the local comparison and its limits.

## Field boundaries

| Field | Meaning and missing-value behavior |
|---|---|
| `population` | Studied participants, organisms, tissues or specimens. Explicitly reviewed subjects or planned participants are allowed with context. Publication readership is never a population. |
| `sample_size` | Explicit counts with group/subsample context. Distinguish studies from participants and planned from enrolled counts. |
| `comparator` | Explicit comparison group, reference method, baseline or alternative condition. An exposure list alone is insufficient. |
| `primary_outcome` | An identifiable measured endpoint, without inventing a primary hierarchy. Planned/reviewed endpoints must retain that context. |
| `follow_up` | Explicit follow-up/observation duration or later reassessment timepoint of subjects or samples. A reassessment date does not imply continuous monitoring. Recruitment windows, survival estimates, time-to-event results and assay execution times are not observation duration. |
| `limitations` | Limitations or unresolved questions explicitly stated by the abstract authors, including explicit uncertainty about causal attribution without a formal limitations heading. Generic design critiques and inferred reporting gaps do not belong here. |
| `key_result` | Observed findings with relevant numbers and uncertainty; null for a protocol or guidance without observed results. |

For unknown, inapplicable or unsupported fields return `null`, not a sentence about missing information. The public comparison says **Not reported in the available source text**. A null field does not imply the full paper lacks that information or that a study has no limitations. Filling more fields is not a quality objective.

Empirical studies, cases, evidence reviews, protocols and guidance use these same fields with different applicable content. A review is not a newly recruited cohort; a protocol has no observed results; a guide's readers are not participants. Source publication types, when available, are passed in the same model request as supporting metadata. They cannot justify facts omitted from the abstract or override explicit contradictory source text.

## Controlled tags

Tags refer to central subjects and methods used, explicitly planned in protocols, or central to reviewed evidence. Incidental background, unrelated comorbidity, exclusion criteria and speculative applications do not qualify. If the vocabulary has no suitable method, use `[]`; never choose a loosely related ID.

In contract 4, `behavioral_testing` requires organism behavior/cognition, rather than cell or cilia movement. `sequencing` requires sequencing, not gene-expression measurement alone. `human` and `animal` mean living study subjects, not merely the species from which a cell culture or isolated specimen originated. `ex_vivo` is isolated native tissue/organ work; `in_vitro` is culture/cell-line/organoid work. A randomized laboratory animal experiment remains `experimental`; `randomized_trial` identifies a human intervention study. Existing IDs remain readable for earlier contracts, whose classification may be less precise.

## Developer evaluation

`evals/content_cases.json` contains ten real-source regression cases from the local pilot plus four explicitly synthetic boundary cases: human randomized trial, planned imaging protocol, meta-analysis, and cell culture. Real cases reference stable PubMed IDs and use the already stored full abstracts; they do not trigger source fetching. Synthetic cases are developer fixtures and must not be published as research.

Initial expectations are written before requests and cover both false-positive prevention and preservation of useful information: required/forbidden tags, nullable values, sample sizes, numerical results and contextual labels. They are deliberately limited checks, not a scientific accuracy score. Review complete responses against the abstracts as well, including fields not covered by an assertion. Maintain positive controls so returning null everywhere cannot count as an improvement. Correct source changes or reference-annotation errors transparently, with a source-based explanation; do not loosen expectations just to make a run pass. Preserve the original responses and failed reports. `annotation_note` documents reviewed boundaries, including a multi-endpoint paper without an explicit primary hierarchy and a future-work statement that may be omitted or faithfully retained as an unresolved question.

Read-only evaluation of the ten stored articles, requiring the current contract:

```bash
python tools/evaluate_content.py --kind corpus --output test-results/quality/corpus.json
```

Explicit paid evaluation of four synthetic cases (responses go to the report, never to article rows):

```bash
python tools/evaluate_content.py --kind synthetic --live --output test-results/quality/synthetic.json
```

`--case NAME` restricts cases; `--kind all --live` would make a paid request for every selected case. Existing report paths are refused to avoid silently replacing evidence. Reports contain source fingerprints, contract/prompt/schema versions, responses, failures and received usage. Provider failure stops the run. The command does not start a worker or edit articles. CI only runs offline tests, never paid evaluation.

To recheck the exact same responses after a documented annotation correction, without more requests:

```bash
python tools/evaluate_content.py --kind all --report test-results/quality/original.json --output test-results/quality/rechecked.json
```

This retains the original generation metadata, references the prior report and fingerprints the revised expectation file. `--report` cannot be combined with `--live`.

Run targeted evaluation when changing model, prompt or taxonomy semantics. A small passing sample does not establish universal correctness or stability over repeated model runs. No automatic corpus-wide reprocessing follows an evaluation. Preserve a pre-campaign snapshot before deliberately upgrading stored articles, then use the durable job workflow.

## Scope limits

Contract 4 does not implement relevance scoring, automatic topic reassignment, hiding or deletion. Historical off-topic matches remain a separate source-query/archive-quality concern. Nor does the content schema guarantee factual correctness: it reduces ambiguity and makes known failure modes testable. Optional manual editing and rollback remain available.

Prompt 6.1 clarifies source-text provenance and keeps classification commentary exclusively in topic_reason. See [Source inputs](SOURCE_INPUTS.md). The response contract remains 6; prior successful records are not automatically regenerated for this prompt-only refinement.


The current prompt 6.16 / taxonomy 10 refinements, explicit per-condition support in the single model response, procedural/empirical boundaries and fixed audit regression cases are described in [Boundary quality](BOUNDARY_QUALITY.md). This does not expand the taxonomy or add a reviewing model.

## Reasoning-effort experiment (November 2026)

Production remains GPT-6 Luna with **high** reasoning and prompt 6.16. Experimental
revision 6.17 changed only reasoning to medium; its schema, taxonomy, topic policy
and output cap were unchanged. On identical frozen inputs, medium passed 21/22
checks versus high's saved 22/22, using about 30% fewer output tokens. This is a
small, single-run comparison, not a general accuracy or total-cost estimate.

A local 1,000-record experiment updated 998 records (525 publicly eligible);
two had no usable source. Manual source review of 28 stratified records found
three field-level problems, corrected with edit history: conflicting endpoint
definitions, omission of an important author conclusion, and time-to-event
misclassified as follow-up. These observations do not establish that high would
avoid every error. Medium was not promoted. Its valid stored records remain
current under contract 6, with truthful 6.17 provenance; restoring high does not
automatically regenerate them or invalidate earlier Sol results.

`evals/medium_reasoning_cases.json` preserves these three source-based checks for
future evaluations. They detect known omissions and are not a substitute for
reading the source. Original frozen controls and failed responses are retained;
no runtime heuristics or extra reviewer calls were added.

The subsequent 10,000-record high-effort campaign updated 9,982 records, of which
6,164 met publication rules. Eighteen records lacked usable source text. A
33-record source review led to three manual corrections with original provenance:
synthetic fMRI augmentation is not by itself an `in_silico` study system; reviewed
wearable measurements of people support `human`; unnamed parenthetical score
statistics must not be labeled as medians. `evals/campaign_007_cases.json` retains
these regression checks. The prompt and taxonomy were unchanged. Non-exhaustive
method tags and occasional unnecessary missing-information sentences remain
editorial limitations; this sample is not an archive-wide accuracy estimate.


The final local archive reconciliation updated 9,834 of 9,841 selected records;
seven lacked usable source text. The complete converted corpus contains 50,780
records, including 917 preserved Sol records. Source-based review covered 36
final-package records and 15 historical Sol/Luna records. Four editorial repairs
corrected a symptom-resolution interval used as follow-up, an omitted explicit
observation interval, a procedural guide labeled as a future-study protocol, and
a systematically analyzed retrospective cohort labeled as a case report.
`evals/campaign_008_cases.json` preserves source-linked regression checks; the
existing prompt already states these distinctions, so no new runtime keyword
heuristic, schema revision or extra LLM request was added.

Conservative disease-model and imaging-scope boundaries and incomplete optional
method tags remain audit notes. Do not infer a disease from a cell-line or animal
model name using unstated background knowledge. Any future boundary revision
requires explicit positive and negative controls, including false exclusions.
The purposive review does not estimate scientific accuracy across all records.


The first ordinary collection trial after archive completion generated 285 new
records and refreshed 15 records whose source inputs changed. Twelve were formatting-only changes, revealing an unnecessary-generation bug; whitespace-normalized input comparison now prevents that recurrence. The other three changes restored scientific index markup and appropriately required regeneration. Source-based review
of 19 generated examples (plus four unavailable-source records) led to five
record-level corrections: an ambiguous adverse-event qualifier; an unsupported
fMRI specificity and a position paper's invented question; an unnamed interval
called an IQR; a methods guide's invented research question; and a false exclusion
of explicitly compared memory-care service outcomes. The thematic correction is
a protected editorial override, preserving the model's original decision.
`evals/fresh_collection_cases.json` includes these cases and a negative control
for generic elder-care communication. These are offline regression controls, not
evidence that rerunning the same model will always avoid the mistakes. The prompt
and thematic-policy versions were not silently changed during processing.
