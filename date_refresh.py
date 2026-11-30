"""Explicit metadata-only refresh. No generation, ingestion or topic side effects."""
import json
import time
from datetime import date
import requests
from database import Article
from publication_dates import date_view
from timeutils import utcnow
from ingestion import source_arrival

DATE_FIELDS = ('publication_date', 'date_precision', 'publication_dates', 'source_created_at')


def fetch_date_records(rows, http=None):
    http = http or requests.Session()
    result = {}
    for source in ('PubMed', 'arXiv'):
        ids = [r['source_id'] for r in rows if r['source'] == source and r['source_id']]
        for start in range(0, len(ids), 100):
            batch = ids[start:start + 100]
            if source == 'PubMed':
                from fetch_pubmed import BASE_URL, parse_pubmed
                time.sleep(.4)
                response = http.get(BASE_URL + 'efetch.fcgi', params=dict(db='pubmed', id=','.join(batch), retmode='xml'), timeout=60)
                response.raise_for_status()
                records = parse_pubmed(response.content)
            else:
                from fetch_arxiv import parse_arxiv
                time.sleep(3)
                response = http.get('https://export.arxiv.org/api/query', params={'id_list': ','.join(batch)}, timeout=60)
                response.raise_for_status()
                records, _ = parse_arxiv(response.content)
            for record in records:
                if record['source_id'] in batch:
                    result[(source, record['source_id'])] = record
    return result


def select_rows(store, limit):
    with store.session() as db:
        return [dict(id=r.id, source=r.source, source_id=r.source_id, revision=r.revision)
                for r in db.query(Article).filter(Article.duplicate_of.is_(None)).order_by(Article.id.desc()).limit(limit)]


def update_dates(store, selected, records, apply=False):
    results = []
    with store.session() as db:
        # The snapshot and selection precede this transaction. Revision checks prevent
        # a source fetch from overwriting an intervening edit or generation.
        db.connection().exec_driver_sql('BEGIN IMMEDIATE' if apply else 'BEGIN')
        for item in selected:
            article = db.get(Article, item['id'])
            result = dict(id=item['id'])
            record = records.get((item['source'], item['source_id']))
            if not article or article.duplicate_of or article.revision != item['revision']:
                result['status'] = 'conflict'
            elif article.manual_metadata:
                result['status'] = 'protected'
            elif not record:
                result['status'] = 'missing_source'
            elif (article.source, article.source_id) != (record['source'], record['source_id']) or ' '.join((article.title or '').split()) != ' '.join(record['title'].split()):
                result['status'] = 'identity_mismatch'
            else:
                record = dict(record, source_created_at=source_arrival(record) or article.source_created_at)
                result['before'] = {key: getattr(article, key) for key in DATE_FIELDS}
                result['before_view'] = date_view(article)
                old_record = article.source_record
                for key in DATE_FIELDS:
                    setattr(article, key, record[key])
                # Do not create a partial source_record: legacy generation still needs
                # the complete source refresh. Existing snapshots keep all other fields.
                if old_record:
                    snapshot = json.loads(old_record)
                    snapshot.update({key: record[key] for key in DATE_FIELDS})
                    article.source_record = json.dumps(snapshot, ensure_ascii=False, default=str, sort_keys=True)
                result['after'] = {key: getattr(article, key) for key in DATE_FIELDS}
                result['after_view'] = date_view(article)
                changed = result['before'] != result['after'] or old_record != article.source_record
                result['status'] = ('updated' if apply else 'would_update') if changed else 'unchanged'
                if changed:
                    article.revision += 1
                    article.updated_at = utcnow()
            results.append(result)
        if apply:
            db.commit()
        else:
            db.rollback()
    return results
