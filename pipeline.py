"""Bounded sequential collection, generation and sitemap job. No external queue."""
from timeutils import utcnow
import argparse
import json
from datetime import timedelta
from config import Settings
from database import database, PipelineRun, AdminSession, LoginAttempt
from locking import pipeline_lock, AlreadyRunning
from sitemap import build_sitemaps
from summarize_articles import summarize_batch

def run_pipeline(db_store=database, settings=None, fetch=True, generate=True, limit=None, sources=('PubMed', 'arXiv'), *, automatic=False):
    settings = settings or Settings.from_env()
    try:
        with pipeline_lock(db_store.path.with_suffix('.pipeline.lock')):
            return _run(db_store, settings, fetch, generate, limit, sources, automatic=automatic)
    except AlreadyRunning:
        return {'status': 'busy'}


def run_reserved(reservation, db_store, settings, fetch):
    """The admin route reserves the same OS lock before accepting a run."""
    try:
        return _run(db_store, settings, fetch, True, None, ('PubMed', 'arXiv'))
    finally:
        reservation.__exit__(None, None, None)

def _run(db_store, settings, fetch, generate, limit, sources, *, automatic=False):
    db_store.check()
    detail, errors = {'automatic': automatic}, []
    with db_store.session() as db:
        db.query(PipelineRun).filter_by(status='running').update({'status': 'interrupted', 'finished_at': utcnow()})
        run = PipelineRun(detail=json.dumps(detail))
        db.add(run)
        db.commit()
        run_id = run.id
    try:
        if fetch:
            import fetch_pubmed
            import fetch_arxiv
            for mode in (('new', 'bootstrap', 'updates') if automatic else ('new', 'bootstrap')):
                for source, collector in [('PubMed', fetch_pubmed.collect), ('arXiv', fetch_arxiv.collect)]:
                    if source not in sources:
                        continue
                    key = source if mode == 'new' else source + ' ' + mode
                    try:
                        extra = dict(mode=mode, due_only=automatic)
                        detail[key] = collector(db_store, settings.source_limit, **extra)
                        if detail[key].get('errors'):
                            errors.append(f'{key}: {len(detail[key]["errors"])} query failures')
                    except Exception as exc:
                        errors.append(f'{key}: {type(exc).__name__}')
                    with db_store.session() as db:
                        db.get(PipelineRun, run_id).detail = json.dumps(dict(detail, errors=errors))
                        db.commit()
        if generate:
            try:
                from automation_budget import reserve, usage
                from automation_config import read_options
                with db_store.session() as db:
                    options = read_options(db, settings)
                    budget = usage(db, settings=settings)
                remaining = budget['remaining'] if options.enabled else 0
                extra = dict(concurrency=options.concurrency, new_only=budget['updates_remaining'] == 0,
                             before_request=lambda is_update: reserve(db_store, is_update=is_update, settings=settings))
                if remaining:
                    detail['ai'] = summarize_batch(db_store, min(limit or options.batch_limit, options.batch_limit, remaining), model=settings.model, **extra)
                else:
                    detail['ai'] = dict(generated=0, failed=0, input_tokens=0, output_tokens=0, daily_limit_reached=True)
                if detail['ai'].get('failed') or detail['ai'].get('error'):
                    errors.append('Generation failures; see article status')
            except Exception as exc:
                detail['ai'] = {'generated': 0, 'failed': 0, 'input_tokens': 0,
                                'output_tokens': 0, 'error': type(exc).__name__}
                errors.append(f'AI: {type(exc).__name__}')
        try:
            detail['sitemap_chunks'] = build_sitemaps(db_store, settings)
        except AlreadyRunning:
            # A separate retry/admin builder owns publication. Database triggers
            # retain every content change, including commits during its snapshot.
            detail['sitemap_pending'] = True
        except Exception as exc:
            errors.append(f'Sitemap: {type(exc).__name__}')
    except BaseException:
        errors.append('Run interrupted')
        raise
    finally:
        detail['errors'] = errors
        if automatic:
            from automation import status
            with db_store.session() as db:
                snapshot = status(db, settings)
                detail['queue'] = snapshot['queue']
                detail['linked'] = snapshot['linked']
                detail['public'] = snapshot['public']
                detail['topics'] = snapshot['topics']
                detail['budget'] = snapshot['budget']
        with db_store.session() as db:
            run = db.get(PipelineRun, run_id)
            run.status = 'partial' if errors else 'success'
            run.finished_at = utcnow()
            run.detail = json.dumps(detail)
            db.query(PipelineRun).filter(PipelineRun.started_at < utcnow()-timedelta(days=90)).delete()
            db.query(AdminSession).filter(AdminSession.expires_at < utcnow()).delete()
            db.query(LoginAttempt).filter(LoginAttempt.started_at < utcnow()-timedelta(minutes=15)).delete()
            db.commit()
    return dict(status='partial' if errors else 'success', **detail)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--skip-fetch', action='store_true')
    parser.add_argument('--skip-ai', action='store_true')
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error('--limit must be positive')
    result = run_pipeline(fetch=not args.skip_fetch, generate=not args.skip_ai, limit=args.limit)
    print(json.dumps(result))
    return int(result['status'] not in ('success', 'busy'))

if __name__ == '__main__':
    raise SystemExit(main())
