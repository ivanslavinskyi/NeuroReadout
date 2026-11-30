"""Topic policy, effective classification and shared discovery visibility."""
import hashlib
import json
from sqlalchemy import func, or_, and_, select, true, literal_column
from database import Category, Article
from relevance import RELATION_RULES
from content import CONTENT_VERSION

DEFINITIONS = {
    'glioma': 'Research on glioma and its subtypes, including glioblastoma, astrocytoma, oligodendroglioma and diffuse intrinsic pontine glioma: biology, diagnosis, treatment, care and outcomes. Include relevant models and a named glioma subgroup with described management/diagnostic results in a mixed-tumor study, even if presumed rather than confirmed (preserve that uncertainty). Exclude unspecified brain tumors and other tumors without such a glioma component.',
    'neurodegenerative': 'Research on neurodegenerative diseases and dementia: mechanisms, diagnosis, treatment, monitoring, rehabilitation, quality of life, care and disease-specific caregiver support. Alzheimer, Parkinson, ALS and Huntington are examples, not an exhaustive list; explicitly studied other neurodegenerative disorders and subtypes also qualify without a matching condition tag. Include protocols and reviews using the same substantive-subject boundary. Exclude isolated delirium, nonspecific symptoms without a supported neurodegenerative connection, generic aging/caregiving and incidental dementia history.',
    'neuroimaging': 'Brain or nervous-system imaging research and methods, including MRI, fMRI, PET and diffusion imaging. Include evaluated imaging techniques and substantive analysis of imaging measurements. A clinical cohort does not qualify merely because lesions were discovered or diagnosed by a scan before management; imaging must be analysed or evaluated in the research itself. Exclude imaging of unrelated organs and generic image processing without neural application.',
    'epilepsy': 'Research on epilepsy, seizures, mechanisms, diagnosis, differential diagnosis of suspected seizures and treatment. Include treatment safety when directly about epilepsy therapy. A drug also used as an antiseizure medicine, incidental epilepsy history or background mention alone is insufficient. Exclude unrelated drug applications and generic toxicity without epilepsy-treatment focus.',
}

def policy(db):
    # Collection can be paused without removing a topic from the editorial scope.
    return [dict(id=c.name, name=c.display_name, definition=c.scope_definition or DEFINITIONS.get(c.name, c.display_name))
            for c in db.query(Category).order_by(Category.name)]

def policy_version(topics):
    return hashlib.sha256(json.dumps({'topics': topics, 'relation_rules': RELATION_RULES}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]

def validate_topics(content, topics):
    allowed = {t['id'] for t in topics}
    if any(t not in allowed for t in content.topic_ids):
        raise ValueError('Unknown topic in classification')

def effective(article):
    data = json.loads(article.topic_override or article.ai_content or '{}')
    return {key: data.get(key, default) for key, default in (
        ('topic_status', None), ('primary_topic', None), ('topic_ids', []), ('topic_reason', None))}

def listed(article):
    # An editorial topic override cannot publish an unconverted legacy record.
    from work_identity import is_representative
    return (not article.is_hidden and not article.duplicate_of
            and article.content_version >= CONTENT_VERSION and bool(article.ai_content)
            and effective(article)['topic_status'] == 'matched'
            and is_representative(article))

def status_expression():
    return func.coalesce(func.json_extract(func.coalesce(Article.topic_override, Article.ai_content), literal_column("'$.topic_status'")), literal_column("'unassessed'"))

def visibility():
    from work_identity import base_public, public_representative
    return and_(base_public(Article), public_representative())

def category_match(category_id):
    name = select(Category.name).where(Category.id == category_id).scalar_subquery()
    entries = func.json_each(func.coalesce(Article.topic_override, Article.ai_content), '$.topic_ids').table_valued('value').alias()
    return or_(and_(status_expression() == 'unassessed', Article.category_id == category_id),
               and_(status_expression() == 'matched', select(1).select_from(entries).where(entries.c.value == name).exists()))

def sync_category(article, db):
    assessment = effective(article)
    if assessment['topic_status'] is not None:
        row = db.query(Category).filter_by(name=assessment['primary_topic']).first() if assessment['primary_topic'] else None
        article.category_id = row.id if row else None

def counts(db):
    return dict(db.query(status_expression(), func.count()).filter(Article.duplicate_of.is_(None)).group_by(status_expression()).all())


def collection_counts(db):
    """Count all topic memberships in one pass through the public collection."""
    entries = func.json_each(func.coalesce(Article.topic_override, Article.ai_content), '$.topic_ids').table_valued('value').alias()
    return dict(db.query(entries.c.value, func.count(func.distinct(Article.id)))
                .select_from(Article).join(entries, true())
                .filter(visibility()).group_by(entries.c.value).all())
