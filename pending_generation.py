"""Partition pending records without changing generation priority or eligibility."""
from sqlalchemy import and_, case, func

from database import Article
from summarize_articles import existing_content


GROUPS = ('new', 'archive', 'updates')


def group_expression():
    # Existing content always makes this a refresh, even for a daily arrival.
    # CASE's fallback deliberately includes old records with no discovery lane.
    return case((existing_content(), 'updates'),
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
