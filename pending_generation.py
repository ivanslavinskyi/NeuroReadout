"""Partition pending records without changing generation priority or eligibility."""
from sqlalchemy import and_, case, func
from sqlalchemy.orm import object_session

from database import Article
from summarize_articles import existing_content
from work_identity import can_generate, generation_representative, preferred


GROUPS = ('new', 'archive', 'updates', 'linked')


def group_expression():
    # Use the worker's exact DOI/override/fallback rules. Linked source records
    # stay intact but must not look like first summaries still awaiting work.
    # Existing content otherwise makes this a refresh, even for a daily arrival.
    # CASE's fallback deliberately includes old records with no discovery lane.
    return case((~generation_representative(), 'linked'),
                (existing_content(), 'updates'),
                (Article.discovery_lane == 'new', 'new'), else_='archive')


def pending_condition():
    return and_(Article.duplicate_of.is_(None), Article.ai_status == 'pending')


def group_condition(group):
    if group not in GROUPS:
        raise ValueError('Unknown pending group')
    return and_(pending_condition(), group_expression() == group)


def breakdown(db):
    group = group_expression()
    counts = dict(db.query(group, func.count(Article.id)).filter(pending_condition()).group_by(group).all())
    return {name: counts.get(name, 0) for name in GROUPS}


def linked_version(article):
    """Explain a pending record's exclusion using the same live worker policy."""
    db = object_session(article)
    if article.ai_status != 'pending' or article.duplicate_of or db is None or can_generate(db, article):
        return None
    # A blocked record has an unambiguous DOI: at most one record per source.
    peer = db.query(Article).filter(
        Article.doi_key == article.doi_key, Article.source != article.source,
        preferred(Article, article), Article.is_hidden.is_(False),
        Article.duplicate_of.is_(None)).order_by(Article.id).first()
    if peer is None:
        return None
    from content import CONTENT_VERSION
    return dict(id=peer.id, source=peer.source,
                covered=bool(peer.content_version >= CONTENT_VERSION and peer.ai_content))
