"""Run independent source queries with bounded pages and a fixed collection window."""
import hashlib
from datetime import datetime, time, timedelta
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from database import Category, SourceCursor
from timeutils import utcnow
from source_queries import QUERY_VERSION, collection_queries


class SearchWindowTooLarge(ValueError):
    """The source cannot page the whole current date window."""


def cursor_key(source, category_id, query, mode='updates'):
    # Preserve existing update cursors, including unfinished archive windows.
    prefix = {'new': 'daily-v1:', 'bootstrap': 'new:', 'updates': ''}[mode]
    return hashlib.sha256(f'{prefix}{QUERY_VERSION}:{source}:{category_id}:{query}'.encode()).hexdigest()


def collect_queries(db_store, source, limit, fetch_query, http=None, *, mode='updates', due_only=False, snapshots=False):
    if mode not in ('new', 'bootstrap', 'updates'):
        raise ValueError('Unknown collection mode')
    now = utcnow()
    cutoff = datetime.combine(now.date(), time.min)  # Exclusive: only completed UTC days.
    interval = timedelta(days=1 if mode == 'new' else 7)
    owns_http = http is None
    if owns_http:
        http = requests.Session()
        retry = Retry(total=2, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504], allowed_methods=['GET'])
        http.mount('https://', HTTPAdapter(max_retries=retry))
    result = dict(new=0, known=0, processed=0, unsupported=0, errors=[], backlog_queries=0, narrowed_windows=0, skipped_queries=0, completed_queries=0, mode=mode, windows=[])
    try:
        with db_store.session() as db:
            categories = db.query(Category).filter_by(is_active=True).all()
        for category in categories:
            for query in collection_queries(category, source):
                key = cursor_key(source, category.id, query, mode)
                try:
                    with db_store.session() as db:
                        cursor = db.get(SourceCursor, key)
                        if cursor is None:
                            lookback = {'new': 1, 'bootstrap': 7, 'updates': 30}[mode]
                            cursor = SourceCursor(key=key, checked_at=cutoff-timedelta(days=lookback), offset=0)
                            db.add(cursor)
                        if mode == 'bootstrap' and cursor.bootstrap_end is None:
                            cursor.bootstrap_end = cutoff
                        target = cursor.bootstrap_end if mode == 'bootstrap' else cutoff
                        if cursor.checked_at >= target and cursor.window_end is None:
                            db.commit()
                            result['skipped_queries'] += 1
                            continue
                        if due_only and mode == 'updates' and cursor.window_end is None and cutoff - cursor.checked_at < interval:
                            result['skipped_queries'] += 1
                            continue
                        if cursor.window_end is None:
                            # Daily windows stay small even after a prolonged outage.
                            cursor.window_end = min(target, cursor.checked_at + timedelta(days=1)) if mode == 'new' else target
                        db.commit()
                        since, until, offset = cursor.checked_at, cursor.window_end, cursor.offset
                    while True:
                        try:
                            extra = {'snapshot_key': key} if snapshots else {}
                            page = fetch_query(db_store, http, query, category.id, limit, since, until, offset, **extra)
                            break
                        except SearchWindowTooLarge:
                            # Keep the overlap and the lower watermark. Persist a
                            # smaller cutoff, so later runs resume this exact window.
                            days = (until.date() - since.date()).days
                            if days <= 1:
                                raise  # Dense minimum window: never silently skip it.
                            until = datetime.combine(since.date() + timedelta(days=max(1, days // 2)), time.min)
                            offset = 0  # A changed window must not reuse a page offset.
                            with db_store.session() as db:
                                cursor = db.get(SourceCursor, key)
                                cursor.window_end, cursor.offset = until, offset
                                cursor.snapshot = None
                                db.commit()
                            result['narrowed_windows'] += 1
                    result['new'] += page['new']
                    result['processed'] += page['processed']
                    result['unsupported'] += page.get('unsupported', 0)
                    result['known'] += page['processed'] - page['new'] - page.get('unsupported', 0)
                    result['completed_queries'] += int(page['complete'])
                    result['backlog_queries'] += int(not page['complete'])
                    with db_store.session() as db:
                        cursor = db.get(SourceCursor, key)
                        cursor.offset = 0 if page['complete'] else page['offset']
                        if page['complete']:
                            # Advance to this frozen window's cutoff, never to the current clock.
                            cursor.checked_at = until
                            cursor.window_end = None
                            cursor.last_completed_at = now
                            cursor.last_total = page.get('total', page['offset'])
                            cursor.last_new = page.get('window_new', page['new'])
                            cursor.snapshot = None
                        result['windows'].append(dict(topic=category.name, query=query,
                            since=since.isoformat(), until=until.isoformat(), processed=page['offset'],
                            total=page.get('total'), remaining=max(0,page['total']-page['offset']) if 'total' in page else None,
                            unsupported=page.get('window_unsupported', page.get('unsupported', 0)),
                            complete=page['complete']))
                        db.commit()
                except Exception as exc:
                    # One broken query must not stop other topics. Keep its cursor for retry.
                    result['errors'].append(dict(topic=category.name, query=query, error=type(exc).__name__))
    finally:
        if owns_http:
            http.close()
    return result
