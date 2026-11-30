# Quality boundaries after an archive audit

The current generator uses prompt **6.16**, taxonomy definitions **10**, stored
content contract **6** and SQLite schema **6**. There are no new taxonomy IDs,
background classifiers, reviewing models or mandatory editorial stages.

## Explicit condition coverage in one response

A free condition array can omit an explicitly studied disease even when the
summary and topic decision name it correctly. The generation schema therefore
requires all existing condition keys, each containing a short source-grounded
phrase explaining its substantive role or null. For example, an imaging cohort
monitoring a named disease supports that disease independently of its imaging
topic. Negative findings do not remove the condition under investigation.

`GENERATION_SCHEMA` derives from `SCHEMA` and the same taxonomy definitions.
Only its `conditions` representation differs. `normalize_generated()` requires
every known key and string-or-null values, then maps nonnull entries into the
existing ID array. Normal content validation retains the two-condition maximum.
There is no keyword matching, disease inference or automatic addition of tags.
An unsupported or incomplete response follows the existing failure path and
preserves previous content. Evidence phrases guide selection within the request;
they are not an independent verification of the model's interpretation.

Stored JSON, public API/CSV/RSS, filters, saved searches, comparison, manual edits
and rollback keep condition arrays. Existing content is not migrated or rewritten.
The exact schemas are generated together by `tools/export_content_schema.py`:

- `docs/article-content.schema.json`: normalized stored/public representation.
- `docs/article-generation.schema.json`: the strict model response representation.

## Shared semantic rules

- **Substantive components:** a topic may be one of several analysed subjects.
  A review that explains a class of drug-induced seizures can qualify for epilepsy;
  a symptom listed in a case presentation or an undiscussed adverse-event list
  does not. The same rule applies to other topics and condition tags.
- **Design:** a future study plan has no observed results. A laboratory procedure
  with actual representative biological observations can be experimental; a
  procedural guide without a study can have a null design. Algorithm benchmarking
  remains computational even on physical hardware or an edge-device testbed.
- **Limitations:** negative findings and poor clinical practice are not themselves
  limitations of the evidence. Preserve author-stated methodological limitations
  and unresolved questions without inventing a critique.
- **Numbers:** retain original metrics, units and context. Do not silently convert
  an ambiguous percentage gap to percentage points or repair conflicting values.
  Omit an unresolved derived comparison while retaining unambiguous source values;
  explicitly consistent comparisons remain useful positive controls.
- **Follow-up:** a survival endpoint at a stated horizon alone is not a reported
  observation schedule. A separate duration or reassessment statement is needed.

These are model instructions, not deterministic guarantees of scientific accuracy.

## Fixed evaluation

`evals/campaign_boundary_cases.json` contains eight real-source cases and eight
synthetic controls covering the four topics, both sources, short source text,
positive/negative findings and incidental mentions. Real cases use stored source
text and include explicit source names; no fetching or publication is performed.

```bash
python tools/evaluate_content.py --cases evals/campaign_boundary_cases.json --kind corpus --output NEW_BASELINE.json
python tools/evaluate_content.py --cases evals/campaign_boundary_cases.json --kind all --live --output NEW_PILOT.json
```

The second command makes paid requests: exactly one application request per case,
with SDK retries disabled in the evaluator. Reports preserve failures; they cannot
overwrite an existing report. Evaluation iterations are development experiments,
not extra calls added to the production processing of a paper. Ordinary processing
retains its existing bounded error recovery and one response per successful attempt.

Checks are frozen before a pilot. Any later correction or stricter expectation
must be annotated and the original cases/report retained. Read full source/output
pairs as well as assertions. Reports record schema fingerprints, source fingerprints,
versions, received token usage and actual historical generation provenance when
evaluating stored content. A small passing pilot is not a corpus-wide accuracy
estimate or a reason to automatically launch the next campaign.

Changing shared relevance rules changes the policy fingerprint. Historical rows
keep their original versions and visibility; counters can mark them noncurrent.
Use the optional `before_id` campaign boundary to continue the archive without
implicitly revisiting the preceding batch. See [Archive campaigns](ARCHIVE_CAMPAIGNS.md).

## Second-campaign refinements

The shared boundary includes care, rehabilitation, quality of life and caregiver
support when a named disease defines the population/intervention. A protocol
uses the same topical scope as a completed study; no treatment benefit is implied.
Named examples do not close a broad disease class. A neurodegenerative subtype
can qualify for the topic without an available condition tag. Nonspecific symptoms
and incidental diagnoses still do not establish a disease subject.

A mixed cohort qualifies for each supported disease component with described
diagnostic results, management or outcomes, even if the subgroup is small or its
diagnosis is presumed. A comorbidity list alone does not qualify. Merely discovering
a lesion through imaging does not make a subsequent management study imaging
research. Conditions remain limited to two supported IDs, methods to three.

Review labels require actual evidence: the adverb "systematically" does not by
itself establish a systematic review. Classify the analysis being reported rather
than its parent project; a single-group analysis without the parent trial's control
period is not a randomized comparison. State effect directions explicitly, omit
unresolved derived comparisons, and attach confidence intervals only to identified
estimands. Unspecified comparison groups remain null.

`evals/campaign_002_cases.json` adds ten real-source cases and eight synthetic
controls to the previous sixteen cases. Expectations cover scope, negative controls,
design, comparator evidence, numerical direction, confidence intervals and a dense
diagnostic abstract. Evaluations use one request per case, never publish outputs,
and retain unsuccessful reports. Annotated expectation corrections accept spelled-out sample counts and an
explicit feature-set comparator that the original strict-null expectation missed.
Original fixtures/reports remain retained; fabricated DBS states remain disallowed.

For existing installations, run `python tools/update_topic_scopes.py` to preview
and `python tools/update_topic_scopes.py --apply` to replace only known old built-in
scope text. Empty scopes already use the new defaults. Custom editorial definitions
are preserved. Application requires no active bulk job, uses the existing locks and
saves a before/after scope file. Restart the web process and workers after code changes.

The default completion ceiling is 8,000 tokens, shared by reasoning and JSON.
Prompt 6.8 uses `high` reasoning in the same single request, which may take longer.
Rejected responses expose fixed local diagnostics (reason, finish reason, refusal
flag) and contribute received usage to existing counters. Raw refusal/model text
is not put into administrative errors. No extra validator model, rule engine,
mandatory editorial queue, database migration or new vocabulary was introduced.

## Sol acceptance for the next archive campaign (2026-11-27)

The historical campaign selected `gpt-6-sol`; the production default has since returned to `gpt-6-luna` for cost control. Both Sol and Luna passed **34/34** fixed
checks on identical source inputs, prompt 6.8, taxonomy 5, topic policy,
`reasoning_effort=high`, strict JSON schema and an 8,000-token completion ceiling.
Each pilot used one request per case with SDK retries disabled; neither wrote
article content. Automated checks tied, so they alone do not establish a winner.

Source review found a modest Sol advantage: it preserved a patient-based endpoint
where Luna's SEO description substituted examinations, retained an explicit
Alzheimer care-population tag, and populated an explicitly compared feature set
that Luna left null. Conversely, Sol omitted some supported MRI method tags.
PET used as a diagnostic reference and demonstrated imaging conditions remain
interpretive boundary cases, not evidence of a model win. This is a small,
development-set comparison, not a blinded or statistically significant proof of
general superiority. The next bounded campaign still requires an end audit.

Both pilots used 225,937 input tokens. Sol returned 41,273 completion tokens versus
51,382 for Luna (19.67% fewer, including reasoning). Observed total times were
approximately 297 and 346 seconds respectively, with different timing methods;
neither token counts nor these timings establish dollar cost or production SLA.

The 8,000 ceiling provides headroom: an earlier Luna high-effort response was
actually truncated at 4,000, and its successful retry used 4,716 completion tokens.
This is a ceiling, not a fixed per-paper allocation. Rejected responses now retain
reported usage and sanitized finish/refusal/schema diagnostics. Existing bounded
retries remain; no extra judging/classification request was added.



## Secondary data and evidence scope (prompt 6.9 / taxonomy 6)

The vocabulary IDs and stored contract 6 are unchanged. Human now explicitly includes secondary clinical/imaging records and human-authored posts. Counts must preserve their units: posts are not people. Algorithm development/benchmarking is computational; applying established algorithms to characterize people or their experiences is observational. Computer execution alone is not an in-silico experimental system. Small sample size alone does not establish a case series.

Brain BOLD imaging of cerebrovascular reactivity, including hypercapnic challenges without cognitive tasks, qualifies as fMRI. A modality mentioned only as the subject of a preference survey is not a method used by the survey. Named survey alternatives and respondent-group contrasts may populate comparator without implying assigned treatment. More than three supported systems are summarized in population while the facet selects the central three.

Keep statistical identities (Spearman rho, Pearson r, confidence versus credible intervals). Follow-up contains observation duration, not an appended survival horizon. Headlines must scope improvements to the supported endpoint when results differ. SEO titles and descriptions have soft editorial targets of roughly 50–75 and 120–170 characters; no mechanical truncation or extra model call is introduced.

`evals/refinement_69_cases.json` supplies eight clearly labelled synthetic regression examples for these boundaries. They must never be imported into the corpus. Live evaluation is explicit, uses one response per example, and does not write articles. Passing these examples is not proof of archive-wide scientific accuracy.

Earlier Sol and Luna outputs remain equally eligible for public display. Prompt/taxonomy clarification alone does not invalidate already-current contract/topic-policy content. Provenance is preserved; targeted source-markup remediation remains a separate evidence-based operation, independent of model identity.

## Combined archive audit refinements (prompt 6.10–6.11 / taxonomy 7–8)

`relevance.EVIDENCE_CHECKS` supplies generation guidance for applying the existing
substantive-connection rule consistently to topics and conditions. A separately
analyzed risk factor or negative comparison can qualify. An unrelated control
diagnosis, recording-access cohort label, legal-case history or undiscussed
component of a combined multimorbidity measure does not by itself qualify.
For neuroimaging, both neural anatomy/application and analyzed imaging must be
supported; generic MRI/PET is not enough. Topic scopes and the policy fingerprint
are unchanged; these clarifications do not invalidate the entire completed archive.

Protocol fields distinguish target enrollment from already recruited/randomized
participants. Follow-up preserves its reference event. Every result, including
SEO, must keep the model/group, endpoint and comparator together. When those
qualifiers do not fit, a research-question description is preferable to an
ambiguous shortened claim. Explicit subacute pain is not relabelled chronic.

The specific EEG method includes analysis/reporting of existing recordings;
new acquisition is not required. Distinct EEG and cellular patch-clamp components
may warrant both EEG and electrophysiology, but a broad redundant tag should not
replace EEG. An implemented seizure-analysis component within an evaluated
clinical reporting system can qualify for epilepsy; future capabilities alone
cannot. Overall report-quality results must not be recast as separately measured
seizure accuracy. Explicit animal seizure mechanisms support the epilepsy tag.

The 22 real-source regression references are in `evals/refinement_610_cases.json`;
the subsequent four synthetic controls are in `evals/refinement_611_cases.json`.
Keep raw failures rather than retrying until green. A checked response may be
published without another model request; explicit editorial corrections must
retain their provenance and manual protection. One local pilot passed 21/22
predefined checks; manual source review required four field-level corrections.
This is evidence of improvement on known boundaries, not an accuracy guarantee.
The final synthetic controls passed after correcting one test expectation that
required an unsupported machine-learning tag; the original report was retained
and the same responses were rechecked without additional requests.

## Prompts 6.12–6.16: preserve evidence roles and counting units

Background uncertainty motivates a study; it does not establish a limitation of
the completed study. Populate `limitations` only from author-stated limitations
or uncertainty explicitly remaining after the findings. Keep legitimate missing
values null instead of inventing an assessment of methodological quality.

Within-subject, crossover, sham control, session count and pilot status do not
determine random versus nonrandom allocation. If allocation is unspecified and
the study is not explicitly single-arm, use null for the controlled design and
retain the descriptive experimental features in `study_type`. Explicitly
randomized, nonrandomly allocated and single-arm studies retain their supported
design tags. The `experimental` tag remains for nonclinical experiments.

Preserve the original counting unit: interviews, visits, recordings and scans
need not represent distinct people. Keep training, validation and test counts
attached to their own results, including in short SEO descriptions. Likewise,
an anatomical qualifier for one finding must not narrow other findings whose
location is unspecified.

A human-like model or comparison with human cortical organization alone does
not establish empirical human observations. Explicit human datasets still
qualify even without participant counts or new recruitment. These refinements
use taxonomy revision 10 with unchanged tag IDs, stored contract 6 and topic
policy. `evals/refinement_612_cases.json` contains real-source regressions and
clearly marked synthetic positive/negative controls. Evaluate each once and
review the saved response against its source; no second reviewer request or
additional runtime heuristics are introduced.

Prompt 6.13 further clarifies that a source explicitly saying a count is not
reported still requires JSON null, not a missing-information sentence. A partial
actual fact (for example, an interview count with unknown unique people) remains
valid. The same absence rule applies to comparator and follow-up. The initial
6.12 pilot retained a failed missing-count example; the revised prompt is tested
against the same frozen expectations with a separate report.

Prompt 6.14 / taxonomy 10 make two existing boundaries explicit: a predictive
algorithm is not itself a simulated study system, and a brain segmentation
benchmark name does not establish an imaging modality. Unknown dataset origin
leaves systems empty; an unspecified modality leaves imaging relevance
insufficient under the existing policy. Explicit measured brain MRI and explicit
simulations retain their respective tags. `evals/refinement_614_cases.json` adds
these checks after manual review caught errors missed by the earlier assertions;
original fixtures and both earlier reports remain unchanged.

Prompt 6.15 clarifies that diagnosis counts in etiologic tallies follow the same
incidental-mention rule as comorbidity counts. Calling a tally an etiologic
analysis does not establish disease-specific findings. A single case with its
own disease-specific management or outcome still qualifies. The fixed controls
in `evals/refinement_615_cases.json` include both cases and preserve earlier
field expectations. Manual review, not just the targeted assertions, is part of
the pilot acceptance gate. This does not change the topic-policy fingerprint.

Prompt 6.16 makes SEO descriptions neutral scope previews: question/subject,
design, population and supported comparison. They do not compress observed
results, preferences or effect directions. Detailed findings remain in the
summary and comparison fields. This reduces endpoint substitutions in short
metadata without adding a second model call, response field or postprocessor.
Existing manually reviewed descriptions retain their historical provenance.
