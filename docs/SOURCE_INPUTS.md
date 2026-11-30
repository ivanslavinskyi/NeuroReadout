# Source text and generation

The generator uses the text actually present in the source record. It never
retrieves or reconstructs a missing full paper with another model request.

## PubMed text selection

Prefer nonempty `MedlineCitation/Article/Abstract/AbstractText` sections. If the
standard abstract is absent or empty, inspect `MedlineCitation/OtherAbstract`.
Prefer English entries; within the same language priority, prefer an alternative
abstract over a plain-language summary. Keep one text, not a concatenation of
different versions. Preserve section labels, the source language and its kind.
NLM explicitly supports [OtherAbstract and plain-language summaries](https://dtd.nlm.nih.gov/ncbi/pubmed/doc/out/250101/el-OtherAbstract.html).

The source snapshot records `source_text_type` (`abstract`,
`plain_language_summary`, `other_abstract`, or `missing`) and
`source_text_language`. arXiv continues to supply its standard abstract. Legacy
records without source evidence have an unknown text basis until refreshed.
Optional manual changes to the input text are labelled as manually edited text.

## Scientific markup

`source_markup.py` converts actual XML markup to plain text before generation.
Superscripts and subscripts retain explicit structure: `10<sup>7</sup>` becomes
`10^(7)`, and `CO<sub>2</sub>` becomes `CO_(2)`. Formatting tags retain their text,
adjacent punctuation and tails; paragraph and line-break boundaries remain
separated. Unicode symbols and XML-decoded entities are preserved. Escaped text
is not reparsed as HTML or unescaped twice. Already flattened `107` values cannot
be repaired by guessing where a superscript used to be.

PubMed also accepts [MathML](https://www.ncbi.nlm.nih.gov/books/NBK3828/?report=reader).
Common powers, indices, fractions, roots and fences are rendered with explicit
grouping. A semantics wrapper uses its presentation representation once, without
appending duplicate annotations. Unsupported MathML structures remain labelled
source XML in plain text instead of being silently flattened into false numbers.
This is not a full MathML typesetter. UI rendering must continue to escape source
text; the retained XML must never be inserted as executable HTML. arXiv TeX and
Unicode notation remain unchanged.

New PubMed snapshots carry `source_parser_version=2`. Both ordinary and bulk
generation refresh older cached PubMed sources before an otherwise eligible
regeneration. Manual metadata is protected, failed refreshes preserve old
summaries, and administration reports the pending source refresh. This does not
automatically enqueue or rewrite already-current articles. Before deployment,
audit earlier generated cohorts for affected source markup and explicitly plan
any required re-fetch/regeneration; the original markup cannot be recovered from
flattened text alone. No additional LLM call is used for parsing or refreshing.

## One model response

The existing `abstract` input contains the selected source text. The same request
includes `source_text_type`. Prompt 6.1 introduced, and current prompt 6.16 retains, the requirement for the model to use only that
evidence and leave unreported results, sample sizes, comparators and other facts
null. A brief plain-language summary may support a topic and objective without
supporting any observed results. No second classifier, enrichment call or model
judge is added. Both ordinary generation and bulk updates pass this context.

Headline, summary, SEO and research facts describe the paper itself. Collection
scope and classification explanations belong only in `topic_reason`; they must
not spill into the reader-facing scientific summary. The source-text clarification introduced in prompt 6.1 did not change the response shape. Later prompt 6.5 adds an internal condition-support map, normalized into the existing stored arrays. The stored content contract remains 6. Taxonomy revision 8 and the current model input/output boundary are described in [Boundary quality](BOUNDARY_QUALITY.md). Existing contract-6 outputs are not automatically regenerated solely
because the prompt revision changes. Job configuration is still pinned, so the
new prompt must be introduced between jobs.

## Public and admin display

Public JSON includes `source_text_type`, `source_text_label`,
`source_text_notice`, and `summary_basis`. CSV includes `source_text_type`.
Article pages identify what the AI summary is based on; cards, reading lists and
comparison identify alternative source texts. The admin editor shows the same
source basis. Comparison describes missing facts as unreported in the available
source text, without claiming that a full research abstract was examined.

Source metadata does not become model-generated bibliography. Authors, journal,
identifiers and dates still come from the source, and date rules remain those in
[Publication dates](PUBLICATION_DATES.md). Missing all usable text remains a
source error and preserves the previously published content.

## Confirmed unavailable source text

Bulk refresh reuses successfully parsed records even when their abstract is
empty. Validation then preserves the old content without repeated source HTTP
requests. A missing record still receives the existing bounded individual
fallback; absence from a batch alone is not treated as definitive evidence.
PubMed request starts share a one-second process-local gate; arXiv uses three
seconds. These source limits are separate from model concurrency.

`NoUsableSource` distinguishes a successful source read with no usable record/text
from a network/provider error. Empty text and the exact `[Figure: see text]`
placeholder are rejected before a model request. Other short texts and substantive
abstracts containing a figure reference remain usable.

After the existing bounded failure attempts, an unassessed legacy record without
generated JSON or manual protection is withheld from discovery using the existing
`topic_pending` flag. Its text, identifiers and history remain in the database;
no invented `out_of_scope` decision is stored. Its direct page is noindex and
identifies the retained summary as unrefreshed. Existing generated summaries,
manual content/metadata and topic overrides are preserved, including visibility.
Network failures alone do not activate this rule, and a concurrent edit takes
precedence over an older source check.

Withheld unavailable records are counted as unavailable and excluded from new
bulk selections. A successful explicit source refresh, even with unchanged text,
clears the source error and restores generation eligibility. Publication still
waits for a successful assessment or explicit manual classification. Editing a
source or receiving changed valid source text also allows the normal workflow
to resume. No additional LLM call or schema migration is introduced.


Newly discovered records with no usable source text remain outside public
discovery. Their detail page and saved-list card say that no summary is available;
they must not promise pending generation or imply that an archived summary exists.
Older records with retained text keep the separate archive notice. A later source
update providing usable text resets the failed attempt state and queues normal
generation. The public `summary_unavailable` flag distinguishes these states.
