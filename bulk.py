"""Durable, single-host article update jobs. No model calls in HTTP handlers."""
import json
import hashlib
from datetime import timedelta
from sqlalchemy import func, or_, and_
from openai import OpenAIError
from database import Article, UpdateJob, UpdateItem
from content import CONTENT_VERSION, PROMPT_VERSION, publication_types_for, source_text_type_for
from config import Settings
from timeutils import utcnow
from locking import pipeline_lock, AlreadyRunning
from source_refresh import refresh_source, SourceUnavailableError, NoUsableSource, quarantine_unassessed
from summarize_articles import create_client, generate_content, apply_generated, content_error_detail, provider_error_info
from sitemap import build_sitemaps
from topics import policy, policy_version, category_match
from work_identity import generation_representative, can_generate

ACTIVE = ('queued', 'running', 'paused', 'waiting')
TERMINAL = ('succeeded', 'failed', 'skipped', 'cancelled')


class JobConflict(ValueError):
    pass


def candidates(db, category_id=None, source='', target=CONTENT_VERSION, *, before_id=None):
    query = db.query(Article).filter(Article.duplicate_of.is_(None), Article.is_hidden.is_(False),
        Article.manual_edit.is_(False), or_(Article.content_version < target,
            Article.topic_policy_version.is_(None), Article.topic_policy_version != policy_version(policy(db))))
    query = query.filter(~and_(Article.topic_pending.is_(True), func.coalesce(Article.last_error, '') == 'NoUsableSource'))
    usable = and_(func.length(func.trim(func.coalesce(Article.abstract, ''))) > 0,
                  or_(Article.source_record.is_not(None), Article.manual_metadata.is_(True)))
    refreshable = and_(Article.source_id.is_not(None), Article.source.in_(('PubMed', 'arXiv')), Article.source_record.is_(None), Article.manual_metadata.is_(False))
    query = query.filter(or_(usable, refreshable), generation_representative())
    if before_id is not None:
        if before_id < 1: raise ValueError('Before ID must be positive')
        query = query.filter(Article.id < before_id)
    if category_id: query = query.filter(category_match(category_id))
    if source: query = query.filter(Article.source == source)
    return query


def corpus_status(db):
    base = db.query(Article).filter(Article.duplicate_of.is_(None))
    old = base.filter(or_(Article.content_version < CONTENT_VERSION, Article.topic_policy_version.is_(None),
                         Article.topic_policy_version != policy_version(policy(db))))
    eligible = candidates(db).count()
    protected = old.filter(Article.is_hidden.is_(False), Article.manual_edit.is_(True)).count()
    hidden = old.filter(Article.is_hidden.is_(True)).count()
    remaining = old.count()
    linked = old.filter(Article.is_hidden.is_(False), Article.manual_edit.is_(False), ~generation_representative()).count()
    return dict(target_version=CONTENT_VERSION, updated=base.count()-remaining, remaining=remaining,
        eligible=eligible, protected=protected, hidden=hidden, linked=linked, unavailable=remaining-eligible-protected-hidden-linked)


def selection_digest(rows, filters, model):
    value = dict(rows=[list(row) for row in rows], filters=filters, model=model,
                 contract=CONTENT_VERSION, prompt=PROMPT_VERSION)
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def selection(db, count, category_id=None, source='', model=None, *, before_id=None):
    filters = dict(category_id=category_id, source=source, before_id=before_id,
                   selection_order='id_desc', topic_policy_version=policy_version(policy(db)))
    rows = candidates(db, category_id, source, before_id=before_id).with_entities(
        Article.id, Article.revision, Article.content_version, Article.topic_policy_version).order_by(Article.id.desc()).limit(count).all()
    if len(rows) < count:
        raise ValueError(f'Only {len(rows)} eligible papers match. Choose a smaller count.')
    return rows, filters, selection_digest(rows, filters, model or Settings.from_env().model)


def preview_data(db, rows, filters, token, model, offset=0):
    ids = [row[0] for row in rows]
    page = ids[offset:offset+50]
    articles = {a.id:a for a in db.query(Article).filter(Article.id.in_(page))}
    return dict(total=len(ids), offset=offset, selection_token=token, filters=filters,
                model=model, target_version=CONTENT_VERSION, prompt_version=PROMPT_VERSION,
                results=[dict(id=id, title=articles[id].title, source=articles[id].source,
                              content_version=articles[id].content_version) for id in page])


def preview_job(db, count, category_id=None, source='', model=None, *, before_id=None, offset=0):
    # Freeze all reads in this response, including the policy and the preview page.
    db.connection().exec_driver_sql('BEGIN')
    model = model or Settings.from_env().model
    rows, filters, token = selection(db, count, category_id, source, model, before_id=before_id)
    result = preview_data(db, rows, filters, token, model, offset)
    scope = db.query(Article).filter(Article.duplicate_of.is_(None), or_(Article.content_version < CONTENT_VERSION,
        Article.topic_policy_version.is_(None), Article.topic_policy_version != filters['topic_policy_version']))
    if before_id: scope = scope.filter(Article.id < before_id)
    if category_id: scope = scope.filter(category_match(category_id))
    if source: scope = scope.filter(Article.source == source)
    result['excluded'] = dict(hidden=scope.filter(Article.is_hidden.is_(True)).count(),
        protected=scope.filter(Article.is_hidden.is_(False), Article.manual_edit.is_(True)).count())
    return result


def create_job(db, count, request_key, category_id=None, source='', model=None, *, before_id=None, selection_token=None, require_preview=False):
    db.connection().exec_driver_sql('BEGIN IMMEDIATE')
    existing = db.query(UpdateJob).filter_by(request_key=request_key).first()
    if existing:
        filters = json.loads(existing.filters)
        if (existing.total != count or filters.get('retries_job_id') or filters.get('continues_job_id')
                or (filters.get('category_id'), filters.get('source'), filters.get('before_id')) != (category_id, source, before_id)
                or (require_preview and filters.get('selection_token') != selection_token)):
            raise JobConflict('Request key belongs to another selection')
        return existing
    if db.query(UpdateJob).filter(UpdateJob.status.in_(ACTIVE)).first():
        raise JobConflict('An update job is already active. Resume or cancel it first.')
    try:
        rows, filters, token = selection(db, count, category_id, source, model, before_id=before_id)
    except ValueError:
        if selection_token:
            raise JobConflict('Selection changed. Preview the update again before queuing.')
        raise
    if (require_preview or selection_token is not None) and selection_token != token:
        raise JobConflict('Selection or configuration changed. Preview the update again before queuing.')
    ids = [row[0] for row in rows]
    filters['selection_token'] = token
    job = UpdateJob(request_key=request_key, total=count, target_version=CONTENT_VERSION,
        prompt_version=PROMPT_VERSION, model=model or Settings.from_env().model,
        filters=json.dumps(filters))
    db.add(job); db.flush()
    db.add_all(UpdateItem(job_id=job.id, article_id=id, position=i) for i,id in enumerate(ids))
    db.commit()
    return job


def retry_selection(db, job_id, article_ids, model):
    prior = db.get(UpdateJob, job_id)
    if not prior: raise LookupError('Update job not found')
    if prior.status in ACTIVE or db.query(UpdateItem).filter_by(job_id=job_id, status='running').first():
        raise JobConflict('Finish or cancel the original job and let active requests finish before retrying failures.')
    if not article_ids or len(article_ids) > 500 or len(set(article_ids)) != len(article_ids):
        raise ValueError('Select 1–500 distinct failed article IDs')
    items = db.query(UpdateItem).filter(UpdateItem.job_id == job_id, UpdateItem.article_id.in_(article_ids),
        UpdateItem.status == 'failed').order_by(UpdateItem.position).all()
    eligible = {row.id:row for row in candidates(db).filter(Article.id.in_(article_ids)).with_entities(
        Article.id, Article.revision, Article.content_version, Article.topic_policy_version)}
    if len(items) != len(article_ids) or len(eligible) != len(article_ids):
        raise JobConflict('Some selected papers are not failed or are no longer eligible. Refresh the items and review the selection.')
    rows = [eligible[item.article_id] for item in items]
    filters = dict(retries_job_id=job_id, selection_order='original_position', topic_policy_version=policy_version(policy(db)))
    return rows, filters, selection_digest(rows, filters, model)


def preview_retry(db, job_id, article_ids, model, offset=0):
    db.connection().exec_driver_sql('BEGIN')
    return preview_data(db, *retry_selection(db, job_id, article_ids, model), model, offset)


def retry_failed(db, job_id, article_ids, request_key, selection_token, model):
    db.connection().exec_driver_sql('BEGIN IMMEDIATE')
    existing = db.query(UpdateJob).filter_by(request_key=request_key).first()
    if existing:
        filters = json.loads(existing.filters)
        ids = {row.article_id for row in db.query(UpdateItem.article_id).filter_by(job_id=existing.id)}
        if filters.get('retries_job_id') != job_id or filters.get('selection_token') != selection_token or ids != set(article_ids):
            raise JobConflict('Request key belongs to another selection')
        return existing
    if db.query(UpdateJob).filter(UpdateJob.status.in_(ACTIVE)).first():
        raise JobConflict('An update job is already active. Finish or cancel it first.')
    rows, filters, token = retry_selection(db, job_id, article_ids, model)
    if token != selection_token:
        raise JobConflict('Selection or configuration changed. Preview the retry again before queuing.')
    filters['selection_token'] = token
    job = UpdateJob(request_key=request_key, total=len(rows), target_version=CONTENT_VERSION,
                    prompt_version=PROMPT_VERSION, model=model, filters=json.dumps(filters))
    db.add(job); db.flush()
    db.add_all(UpdateItem(job_id=job.id, article_id=row[0], position=position) for position,row in enumerate(rows))
    db.commit()
    return job


def job_data(db, job):
    counts = dict(db.query(UpdateItem.status, func.count()).filter_by(job_id=job.id).group_by(UpdateItem.status).all())
    tokens = db.query(func.sum(UpdateItem.input_tokens), func.sum(UpdateItem.output_tokens)).filter_by(job_id=job.id).one()
    errors = db.query(UpdateItem).filter(UpdateItem.job_id == job.id, UpdateItem.last_error.is_not(None)).order_by(UpdateItem.position).limit(10).all()
    active_ids = [r.article_id for r in db.query(UpdateItem.article_id).filter_by(job_id=job.id, status='running').order_by(UpdateItem.position)]
    return dict(id=job.id, status=job.status, total=job.total, processed=sum(counts.get(s,0) for s in TERMINAL),
        active_article_ids=active_ids,
        counts=counts, target_version=job.target_version, prompt_version=job.prompt_version, model=job.model, filters=json.loads(job.filters),
        current_article_id=job.current_article_id, stage=job.stage, last_error=job.last_error,
        created_at=job.created_at, updated_at=job.updated_at, finished_at=job.finished_at,
        next_attempt_at=job.next_attempt_at, input_tokens=tokens[0] or 0, output_tokens=tokens[1] or 0,
        sitemap_error=job.sitemap_error, errors=[dict(article_id=i.article_id, status=i.status, error=i.last_error) for i in errors])


def control_job(db, job_id, action, model=None):
    db.connection().exec_driver_sql('BEGIN IMMEDIATE')
    job = db.get(UpdateJob, job_id)
    if not job: raise LookupError('Update job not found')
    if action == 'cancel' and job.status in ACTIVE:
        job.status = 'cancelled'; job.finished_at = utcnow()
        db.query(UpdateItem).filter_by(job_id=job.id, status='pending').update({'status':'cancelled','finished_at':utcnow()})
    elif action == 'pause' and job.status in ('queued','running','waiting'):
        job.status = 'paused'
    elif action == 'resume' and job.status in ('paused','waiting'):
        if (job.target_version, job.prompt_version, job.model) != (CONTENT_VERSION, PROMPT_VERSION, model or Settings.from_env().model) or json.loads(job.filters).get('topic_policy_version') != policy_version(policy(db)):
            raise JobConflict('The contract, prompt or model changed. Cancel the remainder and create a new job.')
        job.status = 'queued'; job.next_attempt_at = None; job.provider_failures = 0; job.last_error = None
    else:
        raise JobConflict('This action does not apply to the current job state.')
    job.updated_at = utcnow(); db.commit()
    return job


def continue_remaining_job(db, job_id, request_key, model=None):
    """Atomically transfer a paused job's exact pending membership to current config.

    Operational callers must hold the worker and pipeline locks and take a backup
    first. No article is changed, no worker starts, and successful history stays
    attached to its original model/prompt. A request key makes retries idempotent.
    """
    db.connection().exec_driver_sql('BEGIN IMMEDIATE')
    existing = db.query(UpdateJob).filter_by(request_key=request_key).first()
    if existing:
        if json.loads(existing.filters).get('continues_job_id') != job_id:
            raise JobConflict('Request key belongs to another operation')
        return existing
    prior = db.get(UpdateJob, job_id)
    if not prior or prior.status != 'paused':
        raise JobConflict('Pause the original job before transferring its remainder')
    if db.query(UpdateJob).filter(UpdateJob.id != job_id, UpdateJob.status.in_(ACTIVE)).first():
        raise JobConflict('Another update job is active')
    if db.query(UpdateItem).filter_by(job_id=job_id, status='running').first():
        raise JobConflict('Recover the interrupted item before transferring the job')
    pending = db.query(UpdateItem).filter_by(job_id=job_id, status='pending').order_by(UpdateItem.position).all()
    if not pending:
        raise JobConflict('No pending items to continue')
    filters = dict(json.loads(prior.filters), continues_job_id=job_id,
                   topic_policy_version=policy_version(policy(db)))
    job = UpdateJob(request_key=request_key, total=len(pending), target_version=CONTENT_VERSION,
        prompt_version=PROMPT_VERSION, model=model or Settings.from_env().model,
        filters=json.dumps(filters))
    now = utcnow()
    # Release the unique active-job slot inside this same transaction. A later
    # failure rolls it back together with the replacement; no gap is committed.
    prior.status = 'cancelled'; prior.finished_at = prior.updated_at = now
    prior.current_article_id = prior.stage = None
    prior.next_attempt_at = None
    db.flush()
    db.add(job); db.flush()
    for position, item in enumerate(pending):
        db.add(UpdateItem(job_id=job.id, article_id=item.article_id, position=position))
        item.status = 'cancelled'; item.finished_at = now
    db.commit()
    return job


def _recover(db, job_id=None):
    # Called only under the shared process lock: no live article request can own these items.
    query = db.query(UpdateItem).filter_by(status='running')
    if job_id is not None:
        query = query.filter_by(job_id=job_id)
    for item in query.all():
        job = db.get(UpdateJob, item.job_id)
        status = 'cancelled' if job.status == 'cancelled' else ('failed' if item.attempts >= 3 else 'pending')
        _finish(db, job.id, item.article_id, status, 'Interrupted; last request outcome may be unknown')
    db.commit()


def _finish(db, job_id, article_id, status, error=None, usage=None):
    item = db.get(UpdateItem, (job_id, article_id)); job = db.get(UpdateJob, job_id)
    item.status = status; item.last_error = error
    if usage:
        item.input_tokens += usage.get('input_tokens',0); item.output_tokens += usage.get('output_tokens',0)
    if status in TERMINAL: item.finished_at = utcnow()
    db.flush()
    active = db.query(UpdateItem).filter_by(job_id=job_id, status='running').order_by(UpdateItem.position).first()
    job.current_article_id = active.article_id if active else None
    job.stage = 'processing' if active else None
    job.updated_at = utcnow()
    if not db.query(UpdateItem).filter(UpdateItem.job_id==job_id, UpdateItem.status.in_(('pending','running'))).count():
        if job.status != 'cancelled': job.status = 'completed'
        job.finished_at = utcnow()


def process_one(db_store, settings=None, client=None, job_id=None):
    settings = settings or Settings.from_env()
    try:
        with pipeline_lock(db_store.path.with_suffix('.pipeline.lock')):
            return _process_locked(db_store, settings, client, job_id)
    except AlreadyRunning:
        return 'busy'


def _process_locked(db_store, settings, client, job_id=None, *, recover=True, before_generate=None, source_records=None):
    """Caller owns pipeline lock. Parallel owner recovers once before starting threads."""
    with db_store.session() as db:
        if recover:
            db.connection().exec_driver_sql('BEGIN IMMEDIATE'); _recover(db, job_id)
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        query = db.query(UpdateJob).filter(UpdateJob.status.in_(('queued','running','waiting')))
        if job_id is not None:
            query = query.filter(UpdateJob.id == job_id)
        job = query.first()
        if not job: return 'idle'
        if (job.target_version, job.prompt_version, job.model) != (CONTENT_VERSION, PROMPT_VERSION, settings.model) or json.loads(job.filters).get('topic_policy_version') != policy_version(policy(db)):
            job.status='paused'; job.last_error='Worker configuration changed; cancel the remainder and create a new job.'; db.commit(); return 'paused'
        if job.next_attempt_at and job.next_attempt_at > utcnow(): return 'waiting'
        item = db.query(UpdateItem).filter_by(job_id=job.id,status='pending').order_by(UpdateItem.position).first()
        if not item:
            if db.query(UpdateItem).filter_by(job_id=job.id, status='running').first():
                return 'draining'
            job.status='completed'; job.finished_at=utcnow(); db.commit(); return 'completed'
        job_id, article_id = job.id, item.article_id
        article = db.get(Article, article_id)
        if not article or article.is_hidden or article.manual_edit or article.duplicate_of or (article.content_version >= CONTENT_VERSION and article.topic_policy_version == policy_version(policy(db))):
            _finish(db,job_id,article_id,'skipped','Already current or protected/unavailable'); db.commit(); return 'skipped'
        item.status='running'; item.attempts+=1; item.started_at=utcnow()
        job.status='running'; job.current_article_id=article_id; job.stage='source'; job.updated_at=utcnow(); db.commit()
    own_client = client is None
    active_client = None
    try:
        source_options = {'prefetched_record': source_records.get(article_id)} if source_records is not None else {}
        refresh_source(article_id, db_store, queue_generation=False, **source_options)
        if before_generate is not None:
            before_generate()
        with db_store.session() as db:
            db.connection().exec_driver_sql('BEGIN IMMEDIATE')
            job=db.get(UpdateJob,job_id); article=db.get(Article,article_id)
            if job.status in ('paused','cancelled','waiting'):
                item=db.get(UpdateItem,(job_id,article_id)); item.attempts-=1
                _finish(db,job_id,article_id,'cancelled' if job.status=='cancelled' else 'pending'); db.commit(); return job.status
            if not article or article.manual_edit or article.is_hidden or article.duplicate_of or not can_generate(db, article) or (article.content_version >= CONTENT_VERSION and article.topic_policy_version == policy_version(policy(db))):
                _finish(db,job_id,article_id,'skipped','Changed or protected during source refresh');db.commit();return 'skipped'
            revision,title,abstract=article.revision,article.title,article.abstract
            publication_types = publication_types_for(article)
            text_type = source_text_type_for(article)
            topic_policy = policy(db)
            if json.loads(job.filters).get('topic_policy_version') != policy_version(topic_policy):
                item=db.get(UpdateItem,(job_id,article_id)); item.attempts-=1
                _finish(db,job_id,article_id,'pending'); job.status='paused'; job.last_error='Topic definitions changed'; db.commit(); return 'paused'
            job.stage='generation'; job.updated_at=utcnow(); db.commit()
        active_client = client or create_client()
        result,usage=generate_content(title,abstract,active_client,settings.model,publication_types=publication_types,topics=topic_policy,source_text_type=text_type)
        with db_store.session() as db:
            db.connection().exec_driver_sql('BEGIN IMMEDIATE')
            article=db.get(Article,article_id);job=db.get(UpdateJob,job_id)
            if policy_version(policy(db)) != policy_version(topic_policy):
                _finish(db,job_id,article_id,'pending','Topic definitions changed during generation',usage)
                job.status='paused'; job.last_error='Topic definitions changed; cancel and create a new job.'
            elif not article or article.revision != revision or article.is_hidden or article.manual_edit:
                _finish(db,job_id,article_id,'skipped','Article changed during generation',usage)
            else:
                apply_generated(article,result,settings.model)
                _finish(db,job_id,article_id,'succeeded',usage=usage)
                job.sitemap_dirty=True
                # A successful in-flight peer must not erase a shared cooldown or pause.
                if job.status not in ('paused', 'waiting', 'cancelled'):
                    job.provider_failures=0; job.last_error=None; job.next_attempt_at=None
            db.commit()
        return 'processed'
    except (OpenAIError, SourceUnavailableError) as exc:
        detail, permanent = provider_error_info(exc)
        return _provider_failure(db_store,job_id,article_id,detail,permanent=permanent,
                                 retry_after=getattr(exc,'retry_after',None))
    except ValueError as exc:
        if active_client is None and str(exc) == 'OPENAI_API_KEY is required':
            _provider_failure(db_store,job_id,article_id,'Missing API key',permanent=True); return 'paused'
        with db_store.session() as db:
            db.connection().exec_driver_sql('BEGIN IMMEDIATE')
            item=db.get(UpdateItem,(job_id,article_id));job=db.get(UpdateJob,job_id)
            status='cancelled' if job.status=='cancelled' else ('failed' if item.attempts>=3 else 'pending')
            if status == 'failed' and isinstance(exc, NoUsableSource):
                article = db.get(Article, article_id)
                if article and article.revision == getattr(exc, 'revision', article.revision):
                    if quarantine_unassessed(article): job.sitemap_dirty = True
            _finish(db,job_id,article_id,status,content_error_detail(exc),getattr(exc,'usage',None));db.commit()
        return 'content_error'
    except Exception as exc:
        _provider_failure(db_store,job_id,article_id,type(exc).__name__,permanent=True)
        return 'paused'
    finally:
        if own_client and active_client is not None: active_client.close()


def _provider_failure(db_store, job_id, article_id, error, permanent=False, retry_after=None):
    with db_store.session() as db:
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        job=db.get(UpdateJob,job_id);item=db.get(UpdateItem,(job_id,article_id));item.attempts=max(0,item.attempts-1)
        _finish(db,job_id,article_id,'cancelled' if job.status=='cancelled' else 'pending',error)
        job.provider_failures+=1;job.last_error=error
        if job.status not in ('paused','cancelled'):
            job.status='paused' if permanent or error in ('AuthenticationError','PermissionDeniedError','BadRequestError') or job.provider_failures>=3 else 'waiting'
        if job.status == 'waiting':
            deadline = utcnow()+timedelta(seconds=max(min(300,30*2**min(job.provider_failures,3)),retry_after or 0))
            job.next_attempt_at = max(job.next_attempt_at,deadline) if job.next_attempt_at else deadline
        else:
            job.next_attempt_at = None
        db.commit()
        return job.status


def flush_sitemaps(db_store, settings, *, force=False):
    # The builder owns a separate sitemap lock; pipeline ownership is unrelated.
    return flush_sitemaps_locked(db_store, settings, force=force)


def flush_sitemaps_locked(db_store, settings, *, force=False):
    """May be called while holding the pipeline lock; never acquires it here."""
    with db_store.session() as db:
        query=db.query(UpdateJob).filter(UpdateJob.sitemap_dirty.is_(True))
        if not force:
            query=query.filter(or_(UpdateJob.sitemap_at.is_(None), UpdateJob.sitemap_at < utcnow()-timedelta(minutes=5), and_(UpdateJob.status.in_(('completed','cancelled')),UpdateJob.sitemap_error.is_(None))))
        dirty=query.all()
        if not dirty:
            from sitemap_state import status
            if not force or status(db, settings)['ready']:
                return
        snapshots = {job.id: job.updated_at for job in dirty}
    error = None
    try:
        result = build_sitemaps(db_store,settings)
    except AlreadyRunning:
        return
    except Exception as exc:
        error = type(exc).__name__
        result = 0
    with db_store.session() as db:
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        for job_id, updated_at in snapshots.items():
            job = db.get(UpdateJob, job_id)
            # A parallel result committed during the build still needs a refresh.
            if error is None and result != 0 and job.updated_at == updated_at:
                job.sitemap_dirty = False
            job.sitemap_error = error
            job.sitemap_at = utcnow()
        db.commit()
