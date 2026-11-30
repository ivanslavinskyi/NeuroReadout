"""Durable UTC-day reservations for automatic model requests (not a dollar limit)."""
from database import AutomationBudget
from timeutils import utcnow


class DailyLimitReached(Exception):
    pass


def reserve(db_store, limit=None, now=None, *, is_update=False, settings=None):
    with db_store.session() as db:
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        day = (now or utcnow()).date()
        from automation_config import read_options
        options = read_options(db, settings)
        total_limit = options.daily_limit if limit is None else min(limit, options.daily_limit)
        row = db.get(AutomationBudget, day)
        if row is None:
            row = AutomationBudget(day=day, used=0, updates_used=0)
            db.add(row)
        if not options.enabled or row.used >= total_limit or (is_update and row.updates_used >= options.update_daily_limit):
            raise DailyLimitReached()
        row.used += 1
        row.updates_used += int(is_update)
        db.commit()


def usage(db, limit=None, now=None, *, settings=None):
    day = (now or utcnow()).date()
    row = db.get(AutomationBudget, day)
    used = row.used if row else 0
    from automation_config import read_options
    options = read_options(db, settings)
    limit = options.daily_limit if limit is None else min(limit, options.daily_limit)
    updates_used = row.updates_used if row else 0
    return dict(day=day.isoformat(), used=used, limit=limit, remaining=max(0, limit-used),
                updates_used=updates_used, updates_limit=options.update_daily_limit,
                updates_remaining=max(0, min(limit-used, options.update_daily_limit-updates_used)))
