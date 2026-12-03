"""Run one durable update worker. Launch explicitly; Bulk HTTP handlers enqueue only."""
import argparse
import json
import time
from config import Settings
from database import database, UpdateJob
from locking import pipeline_lock
from bulk import process_one, flush_sitemaps, job_data


def run_worker(db_store, settings, once=False, job_id=None, concurrency=1, request_interval=0.25):
    """A pinned job never runs ordinary generation or consumes a later job."""
    if not 1 <= concurrency <= 32:
        raise ValueError('Concurrency must be between 1 and 32')
    if concurrency > 1 and (job_id is None or once):
        raise ValueError('Parallel execution requires --job-id and cannot use --once')
    if request_interval < 0.25:
        raise ValueError('Request interval must be at least 0.25 seconds')
    db_store.check()
    with pipeline_lock(db_store.path.with_suffix('.worker.lock')):
        if job_id is not None:
            with db_store.session() as db:
                if not db.get(UpdateJob, job_id):
                    raise ValueError('Update job does not exist')
        if concurrency > 1:
            from parallel_worker import run_parallel
            return run_parallel(db_store, settings, job_id, concurrency, request_interval)
        turns = 0
        last_progress = None
        while True:
            if job_id is not None:
                with db_store.session() as db:
                    job = db.get(UpdateJob, job_id)
                    data = job_data(db, job)
                    progress = (data['processed'], data['status'], data['last_error'])
                if progress != last_progress:
                    print(json.dumps({k: data[k] for k in ('id', 'status', 'processed', 'total', 'counts', 'input_tokens', 'output_tokens', 'last_error')}, default=str), flush=True)
                    last_progress = progress
                if data['status'] in ('completed', 'cancelled', 'paused'):
                    flush_sitemaps(db_store, settings, force=True)
                    return data['status']
            state = process_one(db_store, settings, job_id=job_id)
            flush_sitemaps(db_store, settings)
            turns += 1
            # Ordinary publishing is deliberately excluded from a bounded campaign.
            if job_id is None and turns % 10 == 0 and state not in ('paused', 'waiting', 'idle', 'busy'):
                from pipeline import run_pipeline
                run_pipeline(db_store, settings, fetch=False, limit=5)
            if once:
                return state
            if state not in ('processed', 'skipped', 'content_error'):
                time.sleep(5)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once',action='store_true',help='Process at most one selected job item')
    parser.add_argument('--job-id', type=int, help='Process only this fixed job; exit on completion, pause or cancellation; no ordinary generation')
    parser.add_argument('--concurrency', type=int, default=1, help='1–32 concurrent items for a pinned job (default: 1)')
    parser.add_argument('--request-interval', type=float, default=0.25, help='Minimum seconds between LLM request starts (minimum/default: 0.25); increase for lower API limits')
    args=parser.parse_args()
    run_worker(database, Settings.from_env(), once=args.once, job_id=args.job_id,
               concurrency=args.concurrency, request_interval=args.request_interval)


if __name__=='__main__':
    try:main()
    except KeyboardInterrupt:pass
