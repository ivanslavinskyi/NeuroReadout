"""Select the newest 50 public summaries without counting every match."""
from sqlalchemy import Integer, column, func, select, table, text

from database import Article
from queries import article_query
from search import parse_search
from taxonomy import FOLLOW_FIELDS
from topics import visibility


RSS_LIMIT = 50
_STRUCTURED_FILTERS = FOLLOW_FIELDS - {'q', 'qv'}
_FTS = table('articles_fts', column('rowid', Integer))


def select_rss_ids(db, filters):
    """Subscriptions always start at the newest ID regardless of the source page."""
    parsed = parse_search(filters.q, filters.qv)
    has_summary = func.length(func.trim(Article.summary)) > 0
    if (parsed.active and not parsed.expression) or any(getattr(filters, k) for k in _STRUCTURED_FILTERS):
        # Keep the catalogue's exact identity/DOI rules and let SQLite choose its
        # selective indexes for sparse combinations of topic, source and facets.
        latest = filters.model_copy(update={'sort_by': 'id', 'order': 'desc'})
        query = article_query(db, latest).with_entities(Article.id).filter(has_summary)
        return tuple(row.id for row in query.limit(RSS_LIMIT))

    # For ordinary text, FTS5 can stream matches in descending rowid order.
    # The unfiltered feed can walk the article IDs in the same order. Keeping
    # membership inside EXISTS allows both to stop at the 50th eligible ID.
    if parsed.expression:
        candidate = _FTS.c.rowid
        query = select(candidate).where(text('articles_fts MATCH :terms').bindparams(terms=parsed.expression))
    else:
        candidate = Article.__table__.alias('recent').c.id
        query = select(candidate)
    eligible = select(Article.id).where(Article.id == candidate, visibility(), has_summary).exists()
    return tuple(db.scalars(query.where(eligible).order_by(candidate.desc()).limit(RSS_LIMIT)))
