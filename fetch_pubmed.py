"""PubMed XML parsing and bounded, paginated incremental collection."""
import json
from publication_dates import xml_date, pubmed_dates, preferred
from source_queries import source_query
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
import requests
from source_markup import text_of, PUBMED_PARSER_VERSION
from database import database
from ingestion import upsert_article
from collectors import SearchWindowTooLarge
from timeutils import utcnow
BASE_URL = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/'

def parse_date(node):
    entry = xml_date(node)
    return (date.fromisoformat(entry['value']), entry['precision']) if entry and entry['value'] else (None, None)


def publication_date(node):
    return preferred(pubmed_dates(node))


def extract_pub_date(node):
    return publication_date(node)[0]

def source_abstract(node):
    """Prefer the article abstract; preserve the nature of any fallback text."""
    primary = node.find('./MedlineCitation/Article/Abstract')
    alternatives = sorted(node.findall('./MedlineCitation/OtherAbstract'),
        key=lambda n: ((n.get('Language') or 'eng').lower() not in ('eng', 'en', 'english'),
                       n.get('Type') == 'plain-language-summary'))
    for entry in ([primary] if primary is not None else []) + alternatives:
        sections = []
        for part in entry.findall('AbstractText'):
            label, value = part.get('Label'), text_of(part)
            if value:
                sections.append(f'{label}: {value}' if label else value)
        if sections:
            kind = 'abstract' if entry is primary else ('plain_language_summary' if entry.get('Type') == 'plain-language-summary' else 'other_abstract')
            language = node.findtext('./MedlineCitation/Article/Language') if entry is primary else entry.get('Language', 'eng')
            return '\n\n'.join(sections), kind, language
    return '', 'missing', None


def parse_pubmed(xml):
    root = ET.fromstring(xml)
    result = []
    for node in root.findall('.//PubmedArticle'):
        identity = node.findtext('.//MedlineCitation/PMID')
        title = text_of(node.find('.//ArticleTitle'))
        if not identity or not title:
            continue
        abstract, text_type, text_language = source_abstract(node)
        authors = []
        structured_authors = []
        for author in node.findall('.//Article/AuthorList/Author'):
            name = author.findtext('CollectiveName') or ' '.join(filter(None, [author.findtext('LastName'), author.findtext('ForeName') or author.findtext('Initials')]))
            if name:
                authors.append(name)
                structured_authors.append(dict(family=author.findtext('LastName'),
                    given=author.findtext('ForeName') or author.findtext('Initials'),
                    literal=author.findtext('CollectiveName')))
        types = [text_of(n) for n in node.findall('.//PublicationType')]
        status = 'retracted' if 'Retracted Publication' in types else ('retraction notice' if 'Retraction of Publication' in types else ('correction' if 'Published Erratum' in types else None))
        dates = pubmed_dates(node)
        created = dates.get('created', {})
        created_at = datetime.fromisoformat(created['value']) if created.get('value') and created.get('precision') == 'day' else None
        published, precision = preferred(dates)
        result.append(dict(source='PubMed', source_id=identity, title=title, source_parser_version=PUBMED_PARSER_VERSION,
                           abstract=abstract, source_text_type=text_type, source_text_language=text_language, authors=', '.join(authors), authors_structured=structured_authors,
                           journal=text_of(node.find('.//Journal/Title')) or None,
                           doi=node.findtext('.//ArticleId[@IdType="doi"]'), publication_date=published, source_created_at=created_at,
                           date_precision=precision, publication_dates=json.dumps(dates, sort_keys=True), source_status=status, publication_types=types,
                           url=f'https://pubmed.ncbi.nlm.nih.gov/{identity}/'))
    return result

def fetch_query(db_store, http, query, category_id, limit, since, until, offset, *, mode='updates', snapshot_key=None):
    from database import SourceCursor
    snapshot = None
    if snapshot_key:
        with db_store.session() as db:
            cursor = db.get(SourceCursor, snapshot_key)
            snapshot = json.loads(cursor.snapshot) if cursor.snapshot is not None else None
            offset = cursor.offset
    if snapshot is None:
        time.sleep(.4)
        response = http.get(BASE_URL + 'esearch.fcgi', params=dict(db='pubmed', term=source_query('PubMed', query),
            retmode='json', retstart=0, retmax=10000, sort='pub_date',
            datetype='crdt' if mode in ('new', 'bootstrap') else 'mdat',
            mindate=(since-timedelta(days=2)).strftime('%Y/%m/%d'),
            maxdate=(until-timedelta(days=1)).strftime('%Y/%m/%d'), tool='NeuroReadout'), timeout=30)
        response.raise_for_status()
        search = response.json()['esearchresult']
        if search.get('errorlist') or search.get('ERROR'):
            raise ValueError('Invalid PubMed query')
        total = int(search.get('count', 0))
        if total > 10000:
            raise SearchWindowTooLarge('PubMed date window exceeds 10000 results')
        ids = search['idlist']
        if len(ids) != total or len(set(ids)) != total or any(not id.isdigit() for id in ids):
            raise ValueError('PubMed returned an incomplete identifier snapshot')
        snapshot = dict(ids=ids, new=0, captured_at=utcnow().isoformat())
        if snapshot_key:
            with db_store.session() as db:
                cursor = db.get(SourceCursor, snapshot_key)
                cursor.snapshot = json.dumps(snapshot)
                # An old mutable-page offset must never address a new snapshot.
                cursor.offset = offset = 0
                db.commit()
    ids = snapshot['ids']
    selected = ids[offset:offset+limit]
    records = {}
    unsupported = set()
    for start in range(0, len(selected), 100):
        chunk = selected[start:start+100]
        time.sleep(.4)
        response = http.get(BASE_URL + 'efetch.fcgi', params=dict(db='pubmed', id=','.join(chunk), retmode='xml'), timeout=60)
        response.raise_for_status()
        parsed = parse_pubmed(response.content)
        parsed_ids = {r['source_id'] for r in parsed}
        if parsed_ids != set(chunk):
            # PubMed also returns Bookshelf chapters. Keep article-only ingestion,
            # but account for their own PMID instead of stalling a frozen page.
            # References/citations and genuinely missing article IDs do not count.
            root = ET.fromstring(response.content)
            book_ids = {node.findtext('./BookDocument/PMID')
                        for node in root.findall('./PubmedBookArticle')}
            if (not all(id and id.isdigit() for id in book_ids)
                    or parsed_ids & book_ids or parsed_ids | book_ids != set(chunk)):
                raise ValueError('PubMed returned an incomplete record page')
            unsupported.update(book_ids)
        records.update({r['source_id']: r for r in parsed})
    new = 0
    with db_store.session() as db:
        for id in selected:
            if id not in unsupported:
                new += int(upsert_article(db, records[id], category_id, discovery_query=query, discovery_mode=mode))
        offset += len(selected)
        snapshot['new'] += new
        snapshot['unsupported'] = snapshot.get('unsupported', 0) + len(unsupported)
        if snapshot_key:
            cursor = db.get(SourceCursor, snapshot_key)
            cursor.offset, cursor.snapshot = offset, json.dumps(snapshot)
        db.commit()  # Source rows and snapshot progress commit together.
    return dict(new=new, processed=len(selected), unsupported=len(unsupported),
                offset=offset, complete=offset>=len(ids), total=len(ids),
                window_new=snapshot['new'], window_unsupported=snapshot['unsupported'])


def collect(db_store=database, limit=100, http=None, *, mode='new', due_only=False):
    from collectors import collect_queries
    from functools import partial
    return collect_queries(db_store, 'PubMed', limit, partial(fetch_query, mode=mode), http, mode=mode, due_only=due_only, snapshots=True)


if __name__ == '__main__':
    from pipeline import run_pipeline
    print(run_pipeline(sources=('PubMed',), generate=False))
