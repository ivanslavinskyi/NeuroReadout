"""Read-only collection and generation freshness checks for an external monitor."""
import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import or_
from database import database, PipelineRun, Article, UpdateJob, UpdateItem
from timeutils import utcnow


def check_status(db_store=database, max_age_hours=36, now=None, *, automatic=False):
    cutoff = (now or utcnow()) - timedelta(hours=max_age_hours)
    db_store.check()
    with db_store.session() as db:
        if automatic:
            from automation import status
            result = status(db, now=now)
            return dict(result, healthy=not result['warnings'], reasons=result['warnings'])
        latest = db.query(PipelineRun).order_by(PipelineRun.id.desc()).first()
        runs = db.query(PipelineRun).filter(PipelineRun.finished_at >= cutoff).order_by(PipelineRun.id.desc()).all()
        details = [(run, json.loads(run.detail)) for run in runs]
        sources = {}
        for name in ('PubMed', 'arXiv'):
            good = next((run for run, detail in details if name in detail and not detail[name].get('errors')), None)
            sources[name] = good.finished_at.isoformat() + 'Z' if good else None
        from summarize_articles import queue_query
        eligible = queue_query(db).count()
        good_ai = next((run for run, detail in details if 'ai' in detail and not detail['ai'].get('error')), None)
        reasons = [f'{name} collection is stale or failing' for name, finished in sources.items() if not finished]
        if eligible and not good_ai:
            reasons.append('AI processing is stale or failing')
        job=db.query(UpdateJob).filter(UpdateJob.status.in_(['queued','running','waiting','paused'])).first()
        if job and job.status == 'paused' and job.last_error:
            reasons.append('Bulk update requires attention: ' + job.last_error)
        elif job and job.status != 'paused' and job.updated_at < cutoff:
            reasons.append('Bulk update job is stalled')
        from sitemap_state import warnings as sitemap_warnings
        sitemap, sitemap_reasons = sitemap_warnings(db, now=now)
        reasons.extend(sitemap_reasons)
        return {'bulk_job_status': job.status if job else None, 'healthy': not reasons, 'reasons': reasons, 'last_run_status': latest.status if latest else None,
                'sitemap': sitemap, 'sources': sources, 'last_ai_success': good_ai.finished_at.isoformat() + 'Z' if good_ai else None,
                'eligible': eligible,
                'pending': db.query(Article).filter_by(ai_status='pending',is_hidden=False,duplicate_of=None).count(),
                'failed': db.query(Article).filter_by(ai_status='failed',is_hidden=False,duplicate_of=None).count()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--max-age-hours', type=int, default=36)
    parser.add_argument('--automatic', action='store_true', help='Check each discovery/update cursor, timer heartbeat and budget')
    args = parser.parse_args()
    if args.max_age_hours < 1:
        parser.error('--max-age-hours must be positive')
    result = check_status(max_age_hours=args.max_age_hours, automatic=args.automatic)
    print(json.dumps(result))
    return 0 if result['healthy'] else 1

if __name__ == '__main__':
    raise SystemExit(main())
