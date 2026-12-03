"""Run one bounded automatic tick. Install a host timer; do not run a web-thread scheduler."""
import json
from datetime import timedelta
from sqlalchemy import func
from database import Category, SourceCursor, PipelineRun, Article
from config import Settings
from collectors import cursor_key
from source_queries import collection_queries
from summarize_articles import queue_query
from automation_budget import usage
from timeutils import utcnow


def status(db, settings=None, now=None):
    settings, now = settings or Settings.from_env(), now or utcnow()
    categories = db.query(Category).filter_by(is_active=True).all()
    cursors = {row.key: row for row in db.query(SourceCursor)}
    sources, warnings = [], []
    for mode, interval in [('new', 1), ('bootstrap', 7), ('updates', 7)]:
        for source in ('PubMed', 'arXiv'):
            keys = [cursor_key(source, c.id, q, mode) for c in categories for q in collection_queries(c, source)]
            rows = [cursors[k] for k in keys if k in cursors]
            oldest = min((r.checked_at for r in rows), default=None)
            missing = len(keys)-len(rows)
            lag = max(0, (now-oldest).total_seconds()/3600) if oldest else None
            backlog = sum(r.window_end is not None for r in rows)
            bootstrap_done = mode == 'bootstrap' and not missing and all(r.bootstrap_end is not None and r.checked_at >= r.bootstrap_end and r.window_end is None for r in rows)
            stale = bool(keys) and not bootstrap_done and (missing > 0 or lag is None or lag > interval*24+12)
            if stale:
                warnings.append(f'{source} {mode}: collection is incomplete or overdue')
            windows = []
            for c in categories:
                for query in collection_queries(c, source):
                    row = cursors.get(cursor_key(source,c.id,query,mode))
                    snapshot = json.loads(row.snapshot) if row and row.snapshot else None
                    total = len(snapshot['ids']) if snapshot else None
                    windows.append(dict(topic=c.display_name, query=query,
                        since=(row.checked_at-timedelta(days=2)).date().isoformat() if row and row.window_end else None,
                        until=(row.window_end-timedelta(days=1)).date().isoformat() if row and row.window_end else None,
                        captured_at=snapshot.get('captured_at') if snapshot else None,
                        total=total, imported=row.offset if row and row.window_end else None,
                        remaining=max(0,total-row.offset) if total is not None else None,
                        new=snapshot.get('new',0) if snapshot else None,
                        last_total=row.last_total if row else None, last_new=row.last_new if row else None,
                        completed_at=row.last_completed_at.isoformat()+'Z' if row and row.last_completed_at else None))
            sources.append(dict(source=source, mode=mode, queries=len(keys), missing=missing, windows=windows,
                complete=bootstrap_done, pinned_remaining=sum(w['remaining'] or 0 for w in windows),
                backlog=backlog, through=oldest.isoformat()+'Z' if oldest else None,
                lag_hours=round(lag, 1) if lag is not None else None, overdue=stale))
    latest = db.query(PipelineRun).filter(func.json_extract(PipelineRun.detail, '$.automatic') == True).order_by(PipelineRun.id.desc()).first()
    if latest is None or latest.started_at < now-timedelta(hours=1):
        warnings.append('Automatic timer has not been observed within one hour')
    elif latest.status in ('partial', 'interrupted'):
        warnings.append('Last automatic cycle requires attention; see run errors')
    elif latest.status == 'running' and latest.started_at < now-timedelta(minutes=45):
        warnings.append('Automatic cycle has been running for over 45 minutes')
    from automation_config import read_options
    options = read_options(db, settings)
    budget = usage(db, now=now, settings=settings)
    queued = queue_query(db).count()
    new_queued = queue_query(db, new_only=True).count()
    if queued and not budget['remaining']:
        warnings.append('Automatic daily request limit reached; queue is preserved')
    from sitemap_state import warnings as sitemap_warnings
    sitemap, sitemap_reasons = sitemap_warnings(db, settings, now)
    warnings.extend(sitemap_reasons)
    from topics import visibility, counts
    ambiguous = db.query(Article.doi_key).filter(Article.doi_key.is_not(None), Article.duplicate_of.is_(None)).group_by(
        Article.doi_key, Article.source).having(func.count() > 1).distinct().count()
    return dict(sources=sources, queue=queued, new_queue=new_queued, update_queue=queued-new_queued,
        ambiguous_doi_groups=ambiguous, sitemap=sitemap,
        linked=queue_query(db, include_linked=True).count()-queued,
        public=db.query(Article).filter(visibility()).count(), topics=counts(db),
        budget=budget, options=options.model_dump(), concurrency=options.concurrency, batch_limit=options.batch_limit,
        last_run=dict(id=latest.id, status=latest.status, started_at=latest.started_at.isoformat()+'Z',
                      finished_at=latest.finished_at.isoformat()+'Z' if latest.finished_at else None) if latest else None,
        warnings=warnings)


def main():
    from pipeline import run_pipeline
    result = run_pipeline(automatic=True)
    print(json.dumps(result))
    return int(result['status'] not in ('success', 'busy'))


if __name__ == '__main__':
    raise SystemExit(main())
