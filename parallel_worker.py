"""Bounded single-host concurrency, sharing the sequential item's transaction rules."""
import json
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

import bulk
from database import UpdateJob
from locking import pipeline_lock
from pacing import StartGate
from timeutils import utcnow
from source_refresh import prefetch_sources, SourceUnavailableError


def run_parallel(db_store, settings, job_id, concurrency, request_interval):
    """Caller owns worker lock. Recover once; never reclaim live peer requests."""
    gate = StartGate(request_interval)
    with pipeline_lock(db_store.path.with_suffix('.pipeline.lock')):
        with db_store.session() as db:
            db.connection().exec_driver_sql('BEGIN IMMEDIATE')
            bulk._recover(db, job_id)
        futures = set()
        last_progress = None
        last_sitemap_check = 0.0
        source_cache = {}
        with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix='article') as pool:
            try:
                while True:
                    finished = {f for f in futures if f.done()}
                    for future in finished:
                        futures.remove(future)
                        # Unexpected coordinator/DB errors pause issuance; item transactions
                        # remain atomic and running items are recovered at the next start.
                        future.result()
                    with db_store.session() as db:
                        job = db.get(UpdateJob, job_id)
                        data = bulk.job_data(db, job)
                    progress = (data['processed'], data['status'], data['last_error'])
                    if progress != last_progress:
                        print(json.dumps({**{k: data[k] for k in ('id','status','processed','total','counts','input_tokens','output_tokens','last_error')},
                                          'concurrency': concurrency}, default=str), flush=True)
                        last_progress = progress
                    if time.monotonic() - last_sitemap_check >= 5 or not futures:
                        terminal = data['status'] in ('completed', 'cancelled', 'paused') and not futures
                        bulk.flush_sitemaps_locked(db_store, settings, force=terminal)
                        last_sitemap_check = time.monotonic()
                    if data['status'] in ('completed','cancelled','paused'):
                        if not futures:
                            return data['status']
                    elif data['status'] != 'waiting' or not data['next_attempt_at'] or data['next_attempt_at'] <= utcnow():
                        slots = min(concurrency - len(futures), data['counts'].get('pending', 0))
                        if slots:
                            try:
                                source_cache = prefetch_sources(db_store, job_id, source_cache, slots)
                            except SourceUnavailableError as exc:
                                bulk._provider_failure(db_store, job_id, exc.article_id, 'SourceUnavailableError', retry_after=exc.retry_after)
                                slots = 0
                        for _ in range(slots):
                            futures.add(pool.submit(bulk._process_locked, db_store, settings, None, job_id,
                                                    recover=False, before_generate=gate.wait, source_records=source_cache))
                    if futures:
                        wait(futures, timeout=1, return_when=FIRST_COMPLETED)
                    else:
                        time.sleep(1)
            except BaseException as exc:
                # Keep ownership until every dispatched thread has drained. Each thread
                # rechecks pause after its source request and before calling the LLM.
                with db_store.session() as db:
                    db.connection().exec_driver_sql('BEGIN IMMEDIATE')
                    job = db.get(UpdateJob, job_id)
                    if job.status in ('queued','running','waiting'):
                        job.status = 'paused'
                        job.last_error = 'Worker interrupted' if isinstance(exc, KeyboardInterrupt) else type(exc).__name__
                        job.updated_at = utcnow()
                        db.commit()
                raise
