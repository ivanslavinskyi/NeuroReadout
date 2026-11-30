"""Shared idempotent source ingestion; source IDs, not titles, define identity."""
from timeutils import utcnow
import json
from datetime import datetime, timezone
from database import Article, input_digest, slugify

METADATA = ('title', 'abstract', 'authors', 'journal', 'doi', 'publication_date', 'date_precision', 'publication_dates', 'url')

def source_arrival(record):
    stamp = record.get('source_created_at') or (record.get('source_published') if record['source']=='arXiv' else None)
    if not stamp:
        return None
    if isinstance(stamp, str):
        stamp = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    return stamp.astimezone(timezone.utc).replace(tzinfo=None) if stamp.tzinfo else stamp


def upsert_article(db, record, category_id, queue_generation=True, discovery_query=None, discovery_mode=None):
    # Serialize the source write with admin edits before reading protection flags.
    connection = db.connection()
    if not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql('BEGIN IMMEDIATE')
    identity = record.get('source_id')
    if not identity or not record.get('title'):
        raise ValueError('Source record requires an identifier and a title')
    article = db.query(Article).filter_by(source=record['source'], source_id=identity, duplicate_of=None).first()
    created = article is None
    if created:
        article = Article(source=record['source'], source_id=identity, category_id=category_id,
                          slug=slugify(record['title']), revision=0, ai_status='pending', attempts=0, topic_pending=True,
                          discovered_at=utcnow(), discovery_lane=discovery_mode)
        db.add(article)
    before = input_digest(article.title, article.abstract)
    snapshot = json.dumps(record, ensure_ascii=False, default=str, sort_keys=True)
    discovery_changed = False
    if discovery_query:
        matches = json.loads(article.discovery_queries or '[]')
        match = dict(source=record['source'], category_id=category_id, query=discovery_query)
        if match not in matches:
            matches.append(match); article.discovery_queries=json.dumps(matches, ensure_ascii=False); discovery_changed=True
    if not created and article.source_record == snapshot:
        if discovery_changed: db.flush()
        return False
    article.source_record = snapshot
    stamp = source_arrival(record)
    if stamp:
        article.source_created_at = stamp
    article.source_status = record.get('source_status')
    if not article.manual_metadata:
        for field in METADATA:
            setattr(article, field, record.get(field))
    after = input_digest(article.title, article.abstract)
    if created or before != after:
        article.input_hash = after
        article.attempts = 0
        article.last_error = None
        if queue_generation and not article.manual_edit:
            article.ai_status = 'pending'
    article.updated_at = utcnow()
    article.revision += 1
    db.flush()
    return created
