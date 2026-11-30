"""arXiv collection over HTTPS, sorted by update time and deduplicated by base ID."""
from source_queries import source_query
import time
import json
from publication_dates import DATE_POLICY_VERSION, date_entry
from datetime import datetime, timedelta
import feedparser
import requests
from database import database, source_identity
from ingestion import upsert_article

def parse_arxiv(xml):
    feed = feedparser.parse(xml)
    if feed.bozo:
        raise ValueError('Invalid arXiv feed')
    records = []
    for entry in feed.entries:
        identity = source_identity('arXiv', entry.get('id', ''))
        if not identity:
            raise ValueError('arXiv returned an error or an entry without an ID')
        published = datetime.fromisoformat(entry.published.replace('Z', '+00:00')).date() if entry.get('published') else None
        records.append(dict(source='arXiv', source_id=identity, title=' '.join(entry.title.split()),
            abstract=entry.get('summary', '').strip(), authors=', '.join(a.name for a in entry.get('authors', [])),
            publication_date=published, date_precision='day' if published else None,
            publication_dates=json.dumps(dict(version=DATE_POLICY_VERSION, preprint=date_entry(published, raw=entry.get('published'))) if published else dict(version=DATE_POLICY_VERSION), sort_keys=True),
            doi=entry.get('arxiv_doi'), journal=entry.get('arxiv_journal_ref'), source_status='preprint',
            url=f'https://arxiv.org/abs/{identity}', source_updated=entry.get('updated'), source_published=entry.get('published')))
    return records, int(feed.feed.get('opensearch_totalresults', len(records)))

def fetch_query(db_store, http, query, category_id, limit, since, until, offset, *, mode='updates'):
    new, processed, count, complete = 0, 0, 0, False
    term = source_query('arXiv', query)
    if mode in ('new', 'bootstrap'):
        lower = (since-timedelta(days=2)).strftime('%Y%m%d%H%M')
        upper = (until-timedelta(minutes=1)).strftime('%Y%m%d%H%M')
        term = f'({term}) AND submittedDate:[{lower} TO {upper}]'
    while count < limit:
        time.sleep(3)
        response = http.get('https://export.arxiv.org/api/query', params=dict(search_query=term,
            start=offset, max_results=min(100, limit-count), sortBy='submittedDate' if mode in ('new', 'bootstrap') else 'lastUpdatedDate', sortOrder='descending'),
            headers={'User-Agent': 'NeuroReadout/2.0 (research metadata)'}, timeout=60)
        response.raise_for_status()
        records, total = parse_arxiv(response.content)
        if not records and offset < total:
            raise ValueError('arXiv returned an incomplete record page')
        with db_store.session() as db:
            for record in records:
                stamp = record.get('source_published' if mode in ('new', 'bootstrap') else 'source_updated')
                updated = datetime.fromisoformat(stamp.replace('Z', '+00:00')).replace(tzinfo=None) if stamp else None
                if updated and updated >= until:
                    continue  # Collected in the next fixed window, including during a long backlog.
                if updated and updated < since - timedelta(days=2):
                    complete = True
                    break
                new += int(upsert_article(db, record, category_id, discovery_query=query, discovery_mode=mode))
                processed += 1
            db.commit()
        count += len(records)
        offset += len(records)
        if complete or not records or offset >= total:
            complete = True
            break
    return dict(new=new, processed=processed, offset=offset, complete=complete)


def collect(db_store=database, limit=100, http=None, *, mode='new', due_only=False):
    from collectors import collect_queries
    from functools import partial
    return collect_queries(db_store, 'arXiv', limit, partial(fetch_query, mode=mode), http, mode=mode, due_only=due_only)


if __name__ == '__main__':
    from pipeline import run_pipeline
    print(run_pipeline(sources=('arXiv',), generate=False))
