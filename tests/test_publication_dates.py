import json
import xml.etree.ElementTree as ET
from datetime import date
import pytest
from database import Article, Database
from publication_dates import date_entry, date_view, publication, xml_date
from fetch_pubmed import parse_pubmed
from fetch_arxiv import parse_arxiv
from queries import Filters, article_query, citation
from ingestion import upsert_article
from date_refresh import update_dates, select_rows

AS_OF = date(2026, 11, 27)


@pytest.fixture(autouse=True)
def fixed_date(monkeypatch):
    monkeypatch.setattr('publication_dates.today', lambda: AS_OF)


def paper(**dates):
    return Article(title='Test paper', source='PubMed', date_added=date(2026, 11, 26),
                   publication_dates=json.dumps(dict(version=1, **dates)))


@pytest.mark.parametrize('xml,value,precision', [
    ('<Year>2027</Year>', '2027-01-01', 'year'),
    ('<Year>2026</Year><Month>Dec</Month>', '2026-12-01', 'month'),
    ('<Year>2024</Year><Month>02</Month><Day>29</Day>', '2024-02-29', 'day'),
    ('<Year>2025</Year><Month>02</Month><Day>29</Day>', None, None),
    ('<Year>2026</Year><Month>Nonsense</Month>', None, None),
    ('<Year>2026</Year><Day>25</Day>', None, None),
    ('<MedlineDate>2026 Nov</MedlineDate>', '2026-11-01', 'month'),
    ('<MedlineDate>2026 Nov-Dec</MedlineDate>', '2026-01-01', 'year'),
    ('<MedlineDate>2026 Winter</MedlineDate>', '2026-01-01', 'year'),
    ('<MedlineDate>2026 Dec-2027 Jan</MedlineDate>', None, None),
])
def test_partial_and_invalid_dates(xml, value, precision):
    result = xml_date(ET.fromstring('<PubDate>' + xml + '</PubDate>'))
    assert result['value'] == value and result['precision'] == precision
    assert result['raw']


def test_online_issue_and_indexed_are_distinct():
    row = paper(online=date_entry('2026-10-05'), issue=date_entry('2027-01-01', 'year'), indexed=date_entry('2026-10-06'))
    data = date_view(row)
    assert data['date_label'] == 'Published online · 5 Oct 2026'
    assert data['exact_publication_date'] == '2026-10-05'
    assert '(2027)' in citation(row)
    assert 'PY  - 2027' in citation(row, 'ris')
    assert 'year = {2027}' in citation(row, 'bibtex')
    assert next(d for d in data['date_details'] if d['kind'] == 'issue')['future']


def test_future_online_fallback_is_not_publication():
    row = paper(online=date_entry('2027-06-16'), issue=date_entry('2027-01-01', 'year'), indexed=date_entry('2026-11-25'))
    data = date_view(row)
    assert data['date_label'] == 'PubMed entry date · 25 Nov 2026'
    assert data['publication_date'] is None and data['exact_publication_date'] is None
    assert 'not confirmed' in data['date_details'][0]['note']
    assert date_view(paper(issue=date_entry('2027-01-01', 'year')))['display_date_kind'] == 'added'


def test_month_year_and_unknown_legacy_precision():
    assert date_view(paper(issue=date_entry('2026-11-01', 'month')))['date_label'] == 'Journal issue · Nov 2026'
    row = Article(publication_date=date(2025, 1, 1), date_added=date(2026, 11, 26))
    data = date_view(row)
    assert data['date_label'] == 'Published · 2025'
    assert data['exact_publication_date'] is None
    row.publication_date = date(2026, 12, 1)
    assert date_view(row)['display_date_kind'] == 'added'


def test_pubmed_uses_only_publication_history():
    xml = '''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID><Article><ArticleTitle>Test paper</ArticleTitle><Journal><JournalIssue><PubDate><Year>2027</Year></PubDate></JournalIssue></Journal></Article></MedlineCitation><PubmedData><History>
    <PubMedPubDate PubStatus="accepted"><Year>2025</Year><Month>01</Month><Day>01</Day></PubMedPubDate>
    <PubMedPubDate PubStatus="pmc-release"><Year>2028</Year><Month>01</Month><Day>01</Day></PubMedPubDate>
    <PubMedPubDate PubStatus="epublish"><Year>2026</Year><Month>10</Month><Day>05</Day></PubMedPubDate>
    <PubMedPubDate PubStatus="pubmed"><Year>2026</Year><Month>10</Month><Day>06</Day></PubMedPubDate>
    </History></PubmedData></PubmedArticle></PubmedArticleSet>'''
    record = parse_pubmed(xml)[0]
    assert record['publication_date'] == date(2026, 10, 5)
    dates = json.loads(record['publication_dates'])
    assert dates['issue']['precision'] == 'year'
    assert dates['indexed']['value'] == '2026-10-06'
    assert '2028' not in record['publication_dates']


def test_arxiv_uses_initial_posting_not_update():
    xml = '''<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>https://arxiv.org/abs/2401.12345v3</id><title>Paper</title><published>2024-01-02T00:00:00Z</published><updated>2026-10-01T00:00:00Z</updated></entry></feed>'''
    record = parse_arxiv(xml)[0][0]
    row = Article(**{k: record[k] for k in ('publication_date', 'date_precision', 'publication_dates')})
    assert date_view(row)['date_label'] == 'Preprint posted · 2 Jan 2024'


def test_sql_order_matches_policy_and_unknown_last_both_directions(store):
    rows = [paper(issue=date_entry('2027-01-01', 'year')),
            paper(online=date_entry('2026-11-10'), issue=date_entry('2027-01-01', 'year')),
            paper(online=date_entry('2027-01-01'), issue=date_entry('2026-10-01', 'month')),
            Article(title='Legacy', publication_date=date(2025, 12, 25)),
            paper(override=None, online=date_entry('2026-11-15'))]
    with store.session() as db:
        db.add_all(rows); db.commit()
        for order in ('asc', 'desc'):
            actual = article_query(db, Filters(order=order), public=False).all()
            dates = [publication(r)[1] for r in actual]
            assert dates[-2:] == [None, None]
            values = [e['value'] for e in dates[:-2]]
            assert values == sorted(values, reverse=order == 'desc')


def test_exact_dates_only_in_rss_and_jsonld_and_exports(published_article, client, store, article):
    with store.session() as db:
        row = db.get(Article, article)
        row.publication_dates = paper(issue=date_entry('2027-01-01', 'year'), indexed=date_entry('2026-11-25')).publication_dates
        db.commit()
    assert 'datePublished' not in client.get(f'/articles/{article}-imaging-and-cognition').text
    assert '<pubDate>' not in client.get('/rss.xml').text
    data = client.get(f'/api/articles/{article}').json()
    assert data['publication_date'] is None and data['display_date_kind'] == 'indexed'
    csv = client.get('/api/export/csv').text
    assert 'publication_date_kind' in csv and 'PubMed entry date' in csv
    with store.session() as db:
        row = db.get(Article, article)
        row.publication_dates = paper(online=date_entry('2026-10-05'), issue=date_entry('2027-01-01', 'year')).publication_dates
        db.commit()
    assert '"datePublished": "2026-10-05"' in client.get(f'/articles/{article}-imaging-and-cognition').text
    assert '05 Oct 2026' in client.get('/rss.xml').text


def test_admin_precision_override_protection_and_return_to_source(admin, store, article):
    with store.session() as db:
        row = db.get(Article, article)
        row.source_record = None
        row.publication_date = date(2026, 10, 5); row.date_precision = 'day'
        row.publication_dates = paper(online=date_entry('2026-10-05'), issue=date_entry('2027-01-01', 'year')).publication_dates
        db.commit()
    before = admin.get(f'/api/admin/articles/{article}').json()
    edited = admin.put(f'/api/admin/articles/{article}', json=dict(revision=before['revision'], publication_date='2025-06-17', date_precision='month'))
    assert edited.status_code == 200
    data = edited.json()
    assert data['publication_date'] == '2025-06-01' and data['manual_metadata']
    assert data['date_label'] == 'Published (edited) · Jun 2025'
    assert 'PY  - 2027' in admin.get(f'/api/articles/{article}/citation?format=ris').text
    restored = admin.post(f'/api/admin/articles/{article}/action', json=dict(revision=data['revision'], action='automatic_metadata')).json()
    assert restored['date_label'] == 'Published online · 5 Oct 2026'
    assert not restored['manual_metadata']


def test_admin_does_not_invent_precision_and_source_refresh_restores_latest(admin, store, article):
    record = dict(source='PubMed', source_id='1234', title='Imaging and cognition', abstract='Original abstract',
                  publication_date=date(2026, 10, 5), date_precision='day',
                  publication_dates=paper(online=date_entry('2026-10-05')).publication_dates)
    with store.session() as db:
        upsert_article(db, record, None); db.commit()
    before = admin.get(f'/api/admin/articles/{article}').json()
    assert admin.put(f'/api/admin/articles/{article}', json=dict(revision=before['revision'], date_precision=None)).status_code == 422
    edited = admin.put(f'/api/admin/articles/{article}', json=dict(revision=before['revision'], publication_date='2025-01-01', date_precision='year')).json()
    with store.session() as db:
        newer = dict(record, publication_date=date(2026, 10, 6), publication_dates=paper(online=date_entry('2026-10-06')).publication_dates)
        upsert_article(db, newer, None); db.commit()
    protected = admin.get(f'/api/admin/articles/{article}').json()
    assert protected['date_label'] == 'Published (edited) · 2025'
    assert admin.put(f'/api/admin/articles/{article}', json=dict(revision=edited['revision'], publication_date=None)).status_code == 409
    restored = admin.post(f'/api/admin/articles/{article}/action', json=dict(revision=protected['revision'], action='automatic_metadata')).json()
    assert restored['date_label'] == 'Published online · 6 Oct 2026'


@pytest.mark.parametrize('precision', ['month', 'year'])
def test_partial_dates_never_claim_an_exact_day(client, store, article, precision):
    with store.session() as db:
        row = db.get(Article, article)
        row.publication_dates = paper(issue=date_entry('2025-01-01', precision)).publication_dates
        db.commit()
    assert '<pubDate>' not in client.get('/rss.xml').text
    assert 'datePublished' not in client.get(f'/articles/{article}-imaging-and-cognition').text


def test_admin_legacy_override_and_clear_are_reversible(admin, store, article):
    with store.session() as db:
        row = db.get(Article, article); row.source_record = None
        row.publication_date = date(2025, 6, 12); row.date_precision = None
        db.commit()
    before = admin.get(f'/api/admin/articles/{article}').json()
    changed = admin.put(f'/api/admin/articles/{article}', json=dict(revision=before['revision'], publication_date=None)).json()
    assert changed['publication_date'] is None
    restored = admin.post(f'/api/admin/articles/{article}/action', json=dict(revision=changed['revision'], action='automatic_metadata')).json()
    assert restored['publication_date'] == '2025-06-12' and restored['date_precision'] is None


def test_date_only_refresh_is_bounded_idempotent_and_preserves_content(store, article):
    with store.session() as db:
        row = db.get(Article, article); row.source_record = None
        original_summary = row.summary; original_hash = row.input_hash
        db.commit()
    record = dict(source='PubMed', source_id='1234', title='Imaging and cognition', abstract='Never import this',
                  publication_date=date(2026, 10, 5), date_precision='day',
                  publication_dates=paper(online=date_entry('2026-10-05')).publication_dates)
    records = {('PubMed', '1234'): record}
    selected = select_rows(store, 1)
    assert update_dates(store, selected, records)[0]['status'] == 'would_update'
    with store.session() as db:
        assert db.get(Article, article).publication_dates is None
    assert update_dates(store, selected, records, apply=True)[0]['status'] == 'updated'
    assert update_dates(store, select_rows(store, 1), records, apply=True)[0]['status'] == 'unchanged'
    assert update_dates(store, selected, records, apply=True)[0]['status'] == 'conflict'
    with store.session() as db:
        row = db.get(Article, article)
        assert row.summary == original_summary and row.input_hash == original_hash
        assert row.source_record is None and row.ai_status == 'ready'
        assert row.abstract != record['abstract'] and row.content_version == 0
        row.manual_metadata = True; db.commit()
    assert update_dates(store, select_rows(store, 1), records, apply=True)[0]['status'] == 'protected'


def test_v5_migration_only_adds_date_storage(store, article):
    with store.engine.begin() as db:
        # A legacy fixture predates the schema-11 publication triggers.
        for (trigger,) in db.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'sitemap_%'").fetchall():
            db.exec_driver_sql(f'DROP TRIGGER {trigger}')
        db.exec_driver_sql('ALTER TABLE articles DROP COLUMN publication_dates')
        db.exec_driver_sql('PRAGMA user_version=5')
    store.migrate(); store.migrate(); store.check()
    with store.session() as db:
        row = db.get(Article, article)
        assert row.publication_dates is None and row.summary
