"""Refresh a legacy source record before explicitly regenerating its old summary."""
import time
import logging
import math
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
import json
import re
import requests
from source_markup import PUBMED_PARSER_VERSION
from database import Article, UpdateItem
from ingestion import upsert_article
from pacing import SOURCE_GATES


class SourceRefreshError(ValueError):
    pass


class NoUsableSource(SourceRefreshError):
    """A successful source read yielded no substantive text; not a network error."""


def usable_abstract(text):
    """Reject only empty text and an exact source placeholder, not short abstracts."""
    value = (text or '').strip()
    return bool(value and not re.fullmatch(r'\[\s*figure\s*:\s*see\s+text\s*\]\.?', value, re.I))


def quarantine_unassessed(article):
    """Withhold unsupported legacy discovery, preserving content and overrides."""
    if (not article or article.ai_content or article.topic_override or article.manual_edit
            or article.manual_metadata or article.topic_pending):
        return False
    from timeutils import utcnow
    article.topic_pending = True
    article.last_error = 'NoUsableSource'
    article.updated_at = utcnow()
    article.revision += 1
    return True


class SourceUnavailableError(RuntimeError):
    def __init__(self, message, *, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def source_retry_after(response):
    """Honor source cooldowns; use a conservative delay for headerless 429s."""
    if response is None:
        return None
    raw = response.headers.get('Retry-After', '')
    try:
        seconds = float(raw)
    except (TypeError, ValueError):
        try:
            value = parsedate_to_datetime(raw)
            if value.tzinfo is None: value = value.replace(tzinfo=timezone.utc)
            seconds = (value-datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            seconds = 180 if response.status_code == 429 else 0
    return seconds if math.isfinite(seconds) and 0 <= seconds <= 31536000 else None


def prefetch_sources(db_store, job_id, cache, slots):
    """Read ahead up to 128 source records; never write articles or enqueue work.

    The coordinator owns this cache. Refill only when an imminent claim is a
    cache miss, so a sliding window does not trigger one fetch per new item.
    """
    with db_store.session() as db:
        pending = db.query(Article).join(UpdateItem, UpdateItem.article_id == Article.id).filter(
            UpdateItem.job_id == job_id, UpdateItem.status == 'pending').order_by(UpdateItem.position).limit(128).all()
        def wanted(a):
            return (a.source in ('PubMed','arXiv') and not a.manual_edit and not a.is_hidden
                    and not a.duplicate_of and needs_source_refresh(a))
        if not any(wanted(a) and a.id not in cache for a in pending[:slots]):
            return cache
        needed = [(a.id, a.source, a.source_id) for a in pending if wanted(a) and a.id not in cache]
        retained = {a.id: cache[a.id] for a in pending if a.id in cache}
    for source in dict.fromkeys(source for _,source,_ in needed):
        group = [(id,identity) for id,kind,identity in needed if kind==source][:128 if source=='PubMed' else 64]
        try:
            SOURCE_GATES[source].wait()
            if source == 'PubMed':
                from fetch_pubmed import BASE_URL, parse_pubmed
                response = requests.get(BASE_URL+'efetch.fcgi', params={
                    'db':'pubmed','id':','.join(identity for _,identity in group),'retmode':'xml'}, timeout=60)
                response.raise_for_status()
                parsed = parse_pubmed(response.content)
            else:
                from fetch_arxiv import parse_arxiv
                response = requests.get('https://export.arxiv.org/api/query', params={
                    'id_list':','.join(identity for _,identity in group),'max_results':len(group)},
                    headers={'User-Agent':'NeuroReadout/2.0 (research metadata)'}, timeout=60)
                response.raise_for_status()
                parsed, _ = parse_arxiv(response.content)
            records = {r['source_id']:r for r in parsed}
            # Missing/malformed records fall back to individual bounded refresh.
            for article_id, identity in group:
                record = records.get(identity)
                # A parsed record with no abstract is still a successful source
                # response. Reuse it for NoUsableSource validation rather than
                # repeating individual HTTP requests on each bounded attempt.
                retained[article_id] = record
        except requests.RequestException as exc:
            error = SourceUnavailableError('Source prefetch temporarily unavailable', retry_after=source_retry_after(exc.response))
            error.article_id = group[0][0]
            logging.getLogger(__name__).warning('%s prefetch: %s HTTP %s retry_after=%s', source, type(exc).__name__,
                exc.response.status_code if exc.response is not None else None, error.retry_after)
            raise error from exc
        except Exception:
            # Preserve per-item validation/retry semantics for malformed batch XML.
            retained.update({article_id:None for article_id,_ in group})
    return retained


def needs_source_refresh(article):
    if not article or not article.source_id or article.manual_metadata:
        return False
    if article.topic_pending and article.last_error == 'NoUsableSource':
        return True
    if not article.source_record:
        return True
    if article.source == 'PubMed':
        record = json.loads(article.source_record)
        return record.get('source_parser_version') != PUBMED_PARSER_VERSION
    return False


def refresh_source(article_id, db_store, queue_generation=True, prefetched_record=None):
    with db_store.session() as db:
        article = db.get(Article, article_id)
        if not needs_source_refresh(article):
            if article and not usable_abstract(article.abstract):
                error = NoUsableSource('No usable source abstract')
                error.revision = article.revision
                raise error
            return
        source, identity, category_id = article.source, article.source_id, article.category_id
        revision = article.revision
    try:
        if prefetched_record and prefetched_record.get('source') == source and prefetched_record.get('source_id') == identity:
            records = [prefetched_record]
        elif source == 'PubMed':
            from fetch_pubmed import BASE_URL, parse_pubmed
            SOURCE_GATES['PubMed'].wait()
            response = requests.get(BASE_URL+'efetch.fcgi', params={'db':'pubmed','id':identity,'retmode':'xml'}, timeout=60)
            response.raise_for_status()
            records = parse_pubmed(response.content)
        elif source == 'arXiv':
            from fetch_arxiv import parse_arxiv
            SOURCE_GATES['arXiv'].wait()
            response = requests.get('https://export.arxiv.org/api/query', params={'id_list':identity}, timeout=60)
            response.raise_for_status()
            records, _ = parse_arxiv(response.content)
        else:
            raise SourceRefreshError('Unsupported source')
        record = next((r for r in records if r['source_id'] == identity), None)
        if not record or not usable_abstract(record.get('abstract')):
            error = NoUsableSource('No usable source abstract')
            error.revision = revision
            raise error
        with db_store.session() as db:
            upsert_article(db, record, category_id, queue_generation=queue_generation)
            current = db.get(Article, article_id)
            if current and current.last_error == 'NoUsableSource':
                current.last_error = None
                current.attempts = 0
                if queue_generation and not current.manual_edit: current.ai_status = 'pending'
            db.commit()
    except NoUsableSource:
        raise
    except requests.RequestException as exc:
        logging.getLogger(__name__).warning('Source refresh %s: %s HTTP %s', source, type(exc).__name__,
            exc.response.status_code if exc.response is not None else None)
        raise SourceUnavailableError('Source is temporarily unavailable', retry_after=source_retry_after(exc.response)) from exc
    except Exception as exc:
        raise SourceRefreshError('Could not refresh source; existing content preserved') from exc
