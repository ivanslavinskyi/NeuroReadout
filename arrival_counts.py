"""Recent additions to the visible catalogue, measured by discovery rather than publication."""
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import and_, case, func, or_

from database import Article
from timeutils import utcnow
from topics import visibility


def recent_arrivals(db, now=None):
    """Count UTC calendar days including today; legacy records use their stored date.

    Discovery timestamps are immutable during source refresh and regeneration.
    Do not substitute publication dates, source arrival dates or generation times.
    Keeping the two time columns in separate range predicates allows indexes on
    each, rather than applying a date function to every article in the catalogue.
    """
    now = now or utcnow()
    if now.tzinfo is not None:
        now = now.astimezone(timezone.utc).replace(tzinfo=None)
    today = now.date()
    starts = {
        'today': today,
        'last_7_days': today - timedelta(days=6),
        'last_30_days': today - timedelta(days=29),
    }

    def since(day):
        return or_(
            Article.discovered_at >= datetime.combine(day, time.min),
            and_(Article.discovered_at.is_(None), Article.date_added >= day),
        )

    already_added = or_(
        Article.discovered_at <= now,
        and_(Article.discovered_at.is_(None), Article.date_added <= today),
    )
    counts = db.query(*[
        func.coalesce(func.sum(case((since(day), 1), else_=0)), 0)
        for day in starts.values()
    ]).filter(visibility(), since(starts['last_30_days']), already_added).one()
    return {
        **{key: int(count) for key, count in zip(starts, counts)},
        'timezone': 'UTC',
        'as_of': now.isoformat(timespec='seconds') + 'Z',
    }
