# Search previews and summary provenance

Article pages remain server-rendered. Their HTML includes the research summary,
study facts, original scientific title, citation, source link and structured data.
The existing Library, collection and note controls are preserved. Topic links on
an article point to its permanent `/topics/{slug}` page.

## Original publication and local page

`seo.article_seo()` returns a JSON-LD graph with two distinct entities:

- A `WebPage` for the NeuroReadout URL, with the local SEO title and description.
- A `ScholarlyArticle` for the original publication, with its original title,
  source URL, authors, DOI, journal and exact publication date when available.

The page links to the paper through `mainEntity`. Research authors are not
assigned as authors of the generated summary. A local generation or import date
is never substituted for the paper's publication date. The source entity does
not use an AI-written title or description. Structured data describes these
entities; it is not a promise of a particular Google search feature.

## Source status in previews

Known `retracted`, `correction`, `retraction notice` and `preprint` source statuses
are applied deterministically to the rendered SEO title and description, including
Open Graph and Twitter metadata. Existing introductory labels are preserved;
for example, `This erratum corrects ...` already describes a correction. No new
model call is needed and stored model output is unchanged. The same status is
visible on the article and recorded on the original entity in JSON-LD.

This does not hide retracted papers, correction notices or preprints. Their
eligibility still follows the existing publication policy. Changing that policy
requires an explicit editorial decision; a correction notice is not equivalent
to a retracted original paper.

## Input recorded for a generated summary

Schema 11 adds nullable `Article.content_input_hash` and
`Article.content_source_text_type`. Successful generation records a whitespace-
normalized fingerprint of the effective original title and source text, plus
the kind of input text used in that generation. These fields belong to the
summary. The existing `input_hash` remains mutable source/ingestion state.

Existing rows are not backfilled from `input_hash`: ingestion may have updated
that hash after their summary was generated. Null provenance means the previous
input is unknown, not that the summary is wrong. Public pages use a neutral
`AI-GENERATED SUMMARY` caption for these rows. They do not display migration
warnings or claim a verified source basis.

The public API exposes:

| Field | Meaning |
|---|---|
| `summary_source_state` | `current`, `changed`, `unknown`, or `unavailable` |
| `summary_source_type` | Recorded generation input type; null if unknown |
| `summary_source_notice` | Reader-facing notice for a known source change; otherwise null |
| `summary_generated_at` | Stored generation time in UTC when linked to recorded summary provenance |
| `source_text_type` | Kind of source text currently stored, independently of the summary |

`current` means the recorded fingerprint and input kind still match the current
effective source. It is not a scientific accuracy assessment. A changed title,
source text or input kind produces `changed`; the page retains the earlier
summary, its original input caption and generation time, and explains that the
source has changed. A pending rerun without an input change does not falsely
mark the summary stale. Whitespace-only and bibliographic changes do not change
the text fingerprint. Publication eligibility is not tied to this display state.

Manual changes to SEO fields alone preserve the summary's provenance. Rewriting
the summary clears its recorded fingerprint, input kind and generation time:
an editor save does not prove which source version the replacement prose used.
The caption becomes `EDITED SUMMARY`. One-version rollback restores provenance
and generation time with the restored text; restoring old prose against a newer
source can therefore correctly show `changed`.

## Verification

`tests/test_seo_provenance.py` covers source statuses, duplicate-label prevention,
entity separation, SSR metadata, permanent topic links, source changes,
whitespace updates, unknown historical provenance, manual edits and rollback.
Tests use isolated databases and make no paid model or external source requests.

Schema/JSON validation verifies structure, not the truth of a scientific claim.
Source-based evaluation of headlines, previews, summaries and study facts remains
necessary; these changes do not add a second model review or trigger corpus-wide
regeneration.
