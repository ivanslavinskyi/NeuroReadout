"""One JSON contract for automatic generation, manual edits and public rendering."""
import json
import copy
from datetime import datetime
from publication_dates import date_view
from urllib.parse import urlsplit
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
PROMPT_VERSION = '6.16'
CONTENT_VERSION = 6
GENERATION_EFFORT = 'high'
from taxonomy import FACETS, LIMITS, DEFINITIONS, facet_defaults, facet_description
RESEARCH_FIELDS = ['research_question', 'population', 'sample_size', 'comparator', 'key_result', 'primary_outcome', 'follow_up']
TOPIC_DEFAULTS = {'topic_status': None, 'primary_topic': None, 'topic_ids': [], 'topic_reason': None}

class ArticleContent(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    title: str = Field(description='Specific, neutral research headline grounded in the abstract. Preserve study scope/species, anatomical extent and uncertainty; do not strengthen claims. An anatomical qualifier for one finding must not narrow other unspecified findings. When outcomes disagree, scope the headline to the endpoint that improved or explicitly convey mixed results.')
    summary: str = Field(description='2–4 concise sentences: question, design/population, main observed results and a relevant source-grounded caveat. Preserve key numbers and negative/inconclusive results. Identify protocols, reviews and nonhuman studies accurately.')
    seo_title: str = Field(description='Natural descriptive search title for this paper, consistent with the headline and evidence; no clickbait. Prefer roughly 50-75 characters when feasible without losing essential scientific scope; this is not a hard limit.')
    seo_description: str = Field(description='One short neutral sentence describing this paper: its research question or subject, design, population and source-supported comparison. Describe what was investigated, not what was found. Do not state observed results, effect directions, benefits, harms, preferences or performance estimates in this search preview; detailed findings belong in summary and key_result. Preserve counting units, subgroup scope and uncertainty. Aim for roughly 120-170 characters where feasible; meaning takes priority.')
    keywords: list[str] = Field(description='3–6 precise source-supported research concepts. Free search terms, not new taxonomy entries.')
    study_type: str | None = Field(description='Concise factual design/publication type, such as retrospective cohort, practical guide or randomized animal experiment. Not a mini-summary. Null when unclear.')
    limitations: str | None = Field(description='ONLY author-stated limitations of this study, its evidence or interpretation. Explicit uncertainty in causal attribution or questions stated to remain unresolved after the findings count without a Limitations heading. A background knowledge gap motivating the study is not a reported limitation; do not assume it remains unresolved after the study. A negative result, poor clinical practice or unmet care need is a finding, not itself a study limitation. Do not supply generic design caveats, inferred weaknesses, your own arithmetic critique, or lists of what the abstract omits. Null if none is stated.')
    research_question: str | None = Field(None, description='Explicit research objective/question, briefly paraphrased. For a practical guide/editorial without a research question use null; do not turn its purpose into a newly invented study question.')
    population: str | None = Field(None, description='Studied participants, organisms, tissues or specimens, including species and group context. Distinguish measured human observations from simulated human-like responses. For reviews: subjects of the reviewed evidence. For protocols: distinguish planned subjects from already recruited/randomized participants using the source\'s stated status, never infer status from the publication type alone. Never the publication readership, guidance audience or hypothetical future beneficiaries. Null if not specified.')
    sample_size: str | None = Field(None, description='Explicit counts with their original counting unit and group/subsample role. Interviews, visits, recordings and scans are not unique participants unless explicitly equated; preserve repeat observations separately. Distinguish studies, participants, observations and model runs, and training, validation and test sets. A training count does not describe a validation effect, including in short metadata. In protocols separate target/planned enrollment from actual recruited/randomized/analyzed counts; do not relabel a reported completed enrollment as planned. If the source mixes tenses without resolving status, state the reported count neutrally. One patient is valid for an explicit single case. Never infer equal group sizes. If no actual count is supplied, return JSON null, even when the source explicitly says counts are not reported. Never put a missing-count sentence in this field. A stated observation count may remain alongside uncertainty about the unique-participant count.')
    comparator: str | None = Field(None, description='Explicit comparison group, reference method, alternative condition or baseline. Intervention doses qualify only when a comparison between them is stated. Explicit contrasts between survey groups or preferences for named alternatives qualify; describe them as preference comparisons, not randomized controls. Do not substitute the intervention/exposure list or text saying no comparator is reported. Null when no comparator is specified.')
    key_result: str | None = Field(None, description='Main observed finding with informative reported numbers and uncertainty. Use explicit verbs for each effect: reduced an elevated marker, not the ambiguous phrase attenuated changes and increased marker. Preserve metric units, statistic identity (e.g. Spearman rho versus Pearson r), interval type and comparison context. Report individual metrics instead of an unresolved derived gap across rounds/subgroups; do not repeat that gap without paired underlying values for the same comparison. Never calculate a replacement gap or assign a CI to an unidentified estimand. Review results belong to reviewed evidence. Null for a future-study plan or guidance without results; preserve actual representative results from a demonstrated procedure.')
    primary_outcome: str | None = Field(None, description='Explicitly identifiable main measured endpoint/variable, preferably a declared primary endpoint. Do not invent a primary hierarchy, substitute the research aim or list of methods. Null for guidance/protocols/reviews unless an endpoint is explicitly described; label planned or reviewed endpoints appropriately.')
    follow_up: str | None = Field(None, description='Explicit observation duration or reassessment timepoint, with its stated reference event (baseline, surgery, treatment start/end, discharge). Assessment at the end of a 12-week intervention is not 12 weeks after the intervention. Do not invent the reference event when ambiguous; retain the source wording. Distinguish treatment duration alone from observation, and planned from completed assessments. Exclude recruitment/publication date ranges, survival estimates, time-to-event results and assay execution time. Null if no observation duration or reassessment timepoint is specified; never substitute a missing-information sentence.')
    study_design: str | None = None
    study_systems: list[str] = Field(default_factory=list)
    methods: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    topic_status: Literal['matched', 'out_of_scope', 'insufficient_information'] | None = None
    primary_topic: str | None = Field(None, description='Main matching topic ID from supplied topic definitions; null unless matched.')
    topic_ids: list[str] = Field(default_factory=list, description='All directly relevant supplied topic IDs. No incidental mentions; no new topics. Empty unless matched.')
    topic_reason: str | None = Field(None, description='One short source-grounded sentence explaining the topical decision, including exclusion or insufficient information. No confidence score.')

    @model_validator(mode='after')
    def topic_consistency(self):
        if len(self.topic_ids) != len(set(self.topic_ids)):
            raise ValueError('Duplicate topics')
        if self.topic_status == 'matched':
            if not self.primary_topic or self.primary_topic not in self.topic_ids:
                raise ValueError('A matched article needs a primary topic in topic_ids')
        elif self.primary_topic is not None or self.topic_ids:
            raise ValueError('Unmatched articles cannot have topics')
        if self.topic_status and not (self.topic_reason or '').strip():
            raise ValueError('A thematic reason is required')
        return self

    @field_validator('study_design', 'study_systems', 'methods', 'conditions')
    @classmethod
    def controlled_facets(cls, value, info):
        values = [value] if info.field_name == 'study_design' and value is not None else (value or [])
        if any(v not in FACETS[info.field_name] for v in values):
            raise ValueError('Unknown controlled tag')
        if len(values) > LIMITS.get(info.field_name, 1) or len(set(values)) != len(values):
            raise ValueError('Too many or duplicate tags')
        return value



    @field_validator('title', 'summary', 'seo_title', 'seo_description')
    @classmethod
    def not_empty(cls, value):
        if not value.strip():
            raise ValueError('Required content must not be blank')
        return value.strip()


def build_schema():
    """Derive the model schema; old readers/manual edits retain nullable defaults."""
    schema = ArticleContent.model_json_schema()
    schema['required'] = list(schema['properties'])
    for field in schema['properties'].values():
        field.pop('default', None)
    for group in FACETS:
        field = schema['properties'][group]
        field['description'] = facet_description(group)
        if group == 'study_design':
            field.pop('anyOf', None)
            field.update(type=['string', 'null'], enum=[*FACETS[group], None])
        else:
            field['items']['enum'] = list(FACETS[group])
            field['maxItems'] = LIMITS[group]
    return schema


SCHEMA = build_schema()


def build_generation_schema():
    """Require an explicit decision for each condition; keep stored arrays stable."""
    schema = copy.deepcopy(SCHEMA)
    schema['properties']['conditions'] = dict(
        type='object', additionalProperties=False, required=list(FACETS['conditions']),
        description=facet_description('conditions') + '\nFor EVERY key, return a short source-grounded phrase showing how that condition is studied, monitored, treated or substantively reviewed; otherwise null. A named study population undergoing disease-specific monitoring/treatment qualifies. A diagnosis count in an etiologic tally is not a disease-specific finding, even when called a cause or associated disorder: return null unless its own mechanism, diagnostic course, treatment or outcome is described beyond membership/count. At most two non-null entries. Do not return booleans or generic missing-information phrases.',
        properties={key: dict(type=['string', 'null'], description=description)
                    for key, description in DEFINITIONS['conditions'].items()})
    return schema


GENERATION_SCHEMA = build_generation_schema()


def normalize_generated(payload):
    """Normalize one strict model response; never infer or add a condition."""
    decisions = payload.get('conditions')
    if (not isinstance(decisions, dict) or set(decisions) != set(FACETS['conditions'])
            or any(value is not None and (not isinstance(value, str) or not value.strip()) for value in decisions.values())):
        raise ValueError('Expected source support or null for every condition')
    return dict(payload, conditions=[key for key in FACETS['conditions'] if decisions[key] is not None])

def content_for(article):
    if article.ai_content:
        return dict.fromkeys(RESEARCH_FIELDS) | facet_defaults() | TOPIC_DEFAULTS | json.loads(article.ai_content)
    title = article.title or 'Untitled research'
    summary = article.summary or ''
    return dict(title=title, summary=summary, seo_title=title,
                seo_description=summary or f'Research record: {title}',
                keywords=[k.strip() for k in (article.keywords or '').split(',') if k.strip()],
                study_type=None, limitations=None, **dict.fromkeys(RESEARCH_FIELDS), **facet_defaults(), **TOPIC_DEFAULTS)

def path_for(article):
    return f'/articles/{article.id}-{article.slug or "research"}'


def publication_types_for(article):
    record = json.loads(article.source_record) if article.source_record else {}
    return record.get('publication_types', [])


def source_text_type_for(article):
    if not article.source_record:
        return 'unknown'
    record = json.loads(article.source_record)
    if article.manual_metadata and record.get('abstract') != article.abstract:
        return 'manual'
    kind = record.get('source_text_type', 'abstract')
    return kind if kind in ('abstract', 'plain_language_summary', 'other_abstract', 'missing') else 'unknown'


def capture_content_source(article):
    """Bind a successfully generated summary to the exact effective input.

    ``input_hash`` is mutable ingestion state, not proof of an older summary's
    input. Never use it to backfill missing content provenance.
    """
    from database import input_digest
    article.content_input_hash = input_digest(article.title, article.abstract)
    article.content_source_text_type = source_text_type_for(article)


def update_manual_content_source(article, previous_summary):
    """Keep provenance for SEO-only edits; do not invent it for rewritten prose."""
    if article.summary != previous_summary:
        article.content_input_hash = None
        article.content_source_text_type = None
        article.generated_at = None


def summary_provenance(article):
    from database import input_digest
    fingerprint = getattr(article, 'content_input_hash', None)
    kind = getattr(article, 'content_source_text_type', None)
    if not (article.summary or '').strip():
        return dict(summary_source_state='unknown', summary_source_notice=None,
                    summary_source_type=None, summary_generated_at=None)
    if article.topic_pending and article.last_error == 'NoUsableSource':
        state, notice = 'unavailable', None  # The source-text notice explains it.
    elif fingerprint:
        changed = (fingerprint != input_digest(article.title, article.abstract)
                   or kind != source_text_type_for(article))
        state = 'changed' if changed else 'current'
        notice = ('The source record has changed since this summary was created. '
                  'The earlier summary is shown here until it is updated.') if changed else None
    else:
        state = 'unknown'
        notice = None
    generated_at = getattr(article, 'generated_at', None) if fingerprint else None
    return dict(summary_source_state=state, summary_source_notice=notice,
                summary_source_type=kind if fingerprint else None,
                summary_generated_at=generated_at.isoformat() + 'Z' if generated_at else None)


def source_text_display(article):
    kind = source_text_type_for(article)
    labels = {'abstract': 'Abstract', 'plain_language_summary': 'Plain-language summary',
              'other_abstract': 'Alternative abstract', 'missing': 'Source text unavailable',
              'unknown': 'Available source text', 'manual': 'Manually edited source text'}
    notice = ('The available source is a plain-language summary. Study details and findings are limited to that text.'
              if kind == 'plain_language_summary' else
              'The available text is an alternative abstract supplied with the source record.' if kind == 'other_abstract' else None)
    unavailable = article.topic_pending and article.last_error == 'NoUsableSource'
    retained = bool((article.summary or '').strip())
    if unavailable:
        notice = ('Current source text is unavailable. This older summary is retained for reference and has not been refreshed.'
                  if retained else 'No usable source text is available for this record, so a summary could not be generated.')
    provenance = summary_provenance(article)
    basis = {'abstract': 'THE ABSTRACT', 'plain_language_summary': 'A PLAIN-LANGUAGE SUMMARY', 'other_abstract': 'AN ALTERNATIVE ABSTRACT', 'manual': 'MANUALLY EDITED SOURCE TEXT'}.get(provenance['summary_source_type'], 'AVAILABLE SOURCE TEXT')
    prefix = 'EDITED SUMMARY' if article.manual_edit else 'AI-GENERATED SUMMARY'
    summary_basis = prefix if provenance['summary_source_state'] == 'unknown' else prefix + ' · BASED ON ' + basis
    return dict(source_text_type=kind, source_text_label=labels[kind], source_text_notice=notice,
                summary_unavailable=unavailable and not retained,
                summary_basis=('ARCHIVED SUMMARY · SOURCE TEXT UNAVAILABLE' if retained else 'SUMMARY UNAVAILABLE')
                if unavailable else summary_basis, **provenance)


def citation_authors(article):
    """Use source-provided name parts when available; never guess legacy surname order."""
    record = json.loads(article.source_record) if article.source_record else {}
    if record.get('authors') == article.authors and record.get('authors_structured'):
        result = []
        for author in record['authors_structured']:
            if author.get('literal'):
                result.append(dict(name=author['literal'], citation=author['literal'], type='Organization'))
            else:
                family, given = author.get('family') or '', author.get('given') or ''
                result.append(dict(name=' '.join(filter(None, [given, family])),
                                   citation=', '.join(filter(None, [family, given])), type='Person'))
        return result
    return [dict(name=name.strip(), citation=name.strip(), type='Person')
            for name in (article.authors or '').split(',') if name.strip()]

def safe_url(value):
    try:
        parts = urlsplit(value or '')
        return value if parts.scheme in ('https', 'http') and parts.netloc and not parts.username else None
    except ValueError:
        return None

def date_label(article):
    return date_view(article)['date_label']

def public_article(article):
    data = content_for(article)
    from seo import status_aware_metadata
    data['seo_title'], data['seo_description'] = status_aware_metadata(
        data['seo_title'], data['seo_description'], article.source_status)
    from topics import effective, listed
    data.update(effective(article))
    in_collection = listed(article)
    collection_notice = '' if in_collection else (
        'This record is hidden from public pages.' if article.is_hidden else
        'This record redirects to its canonical source record.' if article.duplicate_of else
        'Another source version represents this work in the research catalogue. This record and its citation are preserved.'
        if article.content_version >= CONTENT_VERSION and data['topic_status'] == 'matched' else
        'This paper is outside the current research catalogue or has not yet received a conclusive topic assessment. Its original link and citation remain available.')
    source_record = json.loads(article.source_record) if article.source_record else {}
    return dict(id=article.id, original_title=article.title, authors=article.authors,
                discovered_at=article.discovered_at.isoformat()+'Z' if article.discovered_at else None,
                source_created_at=article.source_created_at.isoformat()+'Z' if article.source_created_at else None,
                source_created_precision=('day' if article.source == 'PubMed' else 'second') if article.source_created_at else None,
                source_types=source_record.get('publication_types', []), **source_text_display(article),
                journal=article.journal, doi=article.doi, source=article.source,
                source_id=article.source_id, source_status=article.source_status,
                **date_view(article), url=safe_url(article.url), path=path_for(article),
                category_id=article.category_id, in_collection=in_collection, collection_notice=collection_notice,
                category_name=article.category.display_name if article.category else 'Research',
                category_path='/topics/' + article.category.name if article.category else None,
                is_legacy=not bool(article.ai_content), content_version=article.content_version or 0,
                facet_labels={key: [FACETS[key][v] for v in ([data[key]] if key == 'study_design' and data[key] else data[key] or []) if v in FACETS[key]] for key in FACETS}, **data)

def indexable(article):
    from topics import listed
    return not article.is_hidden and not article.duplicate_of and listed(article) and bool((article.summary or '').strip())


def remember_content(article):
    article.previous_content = json.dumps(content_for(article), ensure_ascii=False) if article.summary else None
    article.previous_metadata = json.dumps({'content_version': article.content_version or 0,
        'prompt_version': article.prompt_version, 'ai_model': article.ai_model,
        'category_id': article.category_id, 'topic_policy_version': article.topic_policy_version,
        'topic_pending': article.topic_pending,
        'content_input_hash': getattr(article, 'content_input_hash', None),
        'content_source_text_type': getattr(article, 'content_source_text_type', None),
        'generated_at': article.generated_at.isoformat() if article.generated_at else None})


def restore_content(article):
    previous = ArticleContent.model_validate_json(article.previous_content)
    metadata = json.loads(article.previous_metadata or '{}')
    remember_content(article)
    article.ai_content = previous.model_dump_json()
    article.summary = previous.summary
    article.keywords = ', '.join(previous.keywords)
    article.content_version = metadata.get('content_version', 0)
    article.prompt_version = metadata.get('prompt_version')
    article.ai_model = metadata.get('ai_model')
    article.topic_policy_version = metadata.get('topic_policy_version')
    article.topic_pending = metadata.get('topic_pending', False)
    article.content_input_hash = metadata.get('content_input_hash')
    article.content_source_text_type = metadata.get('content_source_text_type')
    article.generated_at = datetime.fromisoformat(metadata['generated_at']) if metadata.get('generated_at') else None
    if 'category_id' in metadata:
        article.category_id = metadata['category_id']
    from topics import sync_category
    from sqlalchemy.orm import object_session
    if object_session(article): sync_category(article, object_session(article))
