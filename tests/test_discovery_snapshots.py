"""Resume, calendar boundaries and provenance checks without source/model requests."""
import json
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest
from database import Article, Category, Database, SourceCursor, AutomationBudget
from collectors import collect_queries, cursor_key
from fetch_pubmed import collect, parse_pubmed
from ingestion import upsert_article
from publication_dates import date_view


def setup_topic(store):
    with store.session() as db:
        row = Category(name='imaging', display_name='Imaging', search_queries='brain')
        db.add(row); db.commit()
        return row.id


def fake_pubmed(monkeypatch, ids, *, books=(), missing=()):
    monkeypatch.setattr('fetch_pubmed.time.sleep', lambda _: None)
    def response(url, params, **kwargs):
        result = Mock()
        if url.endswith('esearch.fcgi'):
            result.json.return_value = {'esearchresult': dict(count=str(len(ids)), idlist=list(ids))}
        else:
            records = []
            for id in params['id'].split(','):
                if id in missing:
                    continue
                if id in books:
                    records.append(f'<PubmedBookArticle><BookDocument><PMID>{id}</PMID>'
                                   '<DocumentTitle>Book chapter</DocumentTitle></BookDocument></PubmedBookArticle>')
                else:
                    records.append(f'<PubmedArticle><MedlineCitation><PMID>{id}</PMID><Article>'
                                   f'<ArticleTitle>Study {id}</ArticleTitle><Abstract><AbstractText>'
                                   'An imaging study of forty participants.</AbstractText></Abstract>'
                                   '</Article></MedlineCitation></PubmedArticle>')
            result.content = '<PubmedArticleSet>' + ''.join(records) + '</PubmedArticleSet>'
        return result
    http = Mock(); http.get.side_effect = response
    return http


def test_snapshot_resume_survives_live_search_changes_and_reopen(store, monkeypatch):
    now = datetime(2026, 11, 29, 23, 59)
    monkeypatch.setattr('collectors.utcnow', lambda: now)
    setup_topic(store)
    ids = ['10', '20', '30']
    http = fake_pubmed(monkeypatch, ids)
    first = collect(store, 1, http)
    assert first['new'] == 1 and first['windows'][0]['remaining'] == 2
    ids[:] = ['99', '30', '20', '10']  # Live search changed after the snapshot.
    reopened = Database(store.path)
    try:
        second = collect(reopened, 10, http)
        assert second['new'] == 2 and second['completed_queries'] == 1
        assert sum(c.args[0].endswith('esearch.fcgi') for c in http.get.call_args_list) == 1
        assert collect(reopened, 10, http)['skipped_queries'] == 1
        with reopened.session() as db:
            assert {r.source_id for r in db.query(Article)} == {'10','20','30'}
            cursor = db.query(SourceCursor).one()
            assert cursor.snapshot is None and cursor.last_new == cursor.last_total == 3
        now += timedelta(minutes=2)
        result = collect(reopened, 10, http)
        assert result['new'] == 1 and result['known'] == 3
        searches = [c.kwargs['params'] for c in http.get.call_args_list if c.args[0].endswith('esearch.fcgi')]
        assert [s['maxdate'] for s in searches] == ['2026/11/28','2026/11/29']
        assert searches[0]['mindate'] == '2026/11/26'
    finally:
        reopened.engine.dispose()


def test_partial_efetch_preserves_snapshot_and_retries_without_research(store, monkeypatch):
    setup_topic(store)
    http = fake_pubmed(monkeypatch, ['1','2'])
    parser = __import__('fetch_pubmed').parse_pubmed
    monkeypatch.setattr('fetch_pubmed.parse_pubmed', lambda raw: parser(raw)[:1])
    result = collect(store, 2, http)
    assert result['errors'][0]['error'] == 'ValueError'
    with store.session() as db:
        row = db.query(SourceCursor).one()
        assert row.snapshot and row.offset == 0 and row.window_end
        assert db.query(Article).count() == 0
    monkeypatch.setattr('fetch_pubmed.parse_pubmed', parser)
    assert collect(store, 2, http)['new'] == 2
    assert sum(c.args[0].endswith('esearch.fcgi') for c in http.get.call_args_list) == 1


def test_mixed_book_page_resumes_snapshot_and_reports_unsupported_separately(store, monkeypatch):
    monkeypatch.setattr('collectors.utcnow', lambda: datetime(2026, 12, 3))
    setup_topic(store)
    ids = [str(id) for id in range(1, 202)]
    http = fake_pubmed(monkeypatch, ids, books={'198', '199', '200'})
    assert collect(store, 100, http)['new'] == 100
    result = collect(store, 100, http)
    assert not result['errors']
    assert (result['processed'], result['new'], result['known'], result['unsupported']) == (100, 97, 0, 3)
    assert result['windows'][0]['remaining'] == 1
    with store.session() as db:
        assert db.query(Article).count() == 197
        assert not db.query(Article).filter(Article.source_id.in_(['198', '199', '200'])).count()
        cursor = db.query(SourceCursor).one()
        assert cursor.offset == 200 and cursor.window_end
        assert json.loads(cursor.snapshot)['unsupported'] == 3
    final = collect(store, 100, http)
    assert final['new'] == 1 and final['unsupported'] == 0
    assert final['completed_queries'] == 1 and final['windows'][0]['unsupported'] == 3
    with store.session() as db:
        cursor = db.query(SourceCursor).one()
        assert cursor.snapshot is None and cursor.offset == 0
        assert cursor.last_total == 201 and cursor.last_new == 198
    assert sum(c.args[0].endswith('esearch.fcgi') for c in http.get.call_args_list) == 1


def test_books_do_not_mask_missing_article_or_advance_existing_snapshot(store, monkeypatch):
    setup_topic(store)
    ids = [str(id) for id in range(1, 201)]
    missing = {'197'}
    http = fake_pubmed(monkeypatch, ids, books={'198', '199', '200'}, missing=missing)
    assert collect(store, 100, http)['new'] == 100
    with store.session() as db:
        cursor = db.query(SourceCursor).one()
        before = (cursor.offset, cursor.checked_at, cursor.window_end, cursor.snapshot)
    result = collect(store, 100, http)
    assert result['errors'][0]['error'] == 'ValueError'
    assert result['processed'] == result['unsupported'] == result['new'] == 0
    with store.session() as db:
        cursor = db.query(SourceCursor).one()
        assert (cursor.offset, cursor.checked_at, cursor.window_end, cursor.snapshot) == before
        assert db.query(Article).count() == 100
    missing.clear()
    retried = collect(store, 100, http)
    assert not retried['errors'] and retried['new'] == 97 and retried['unsupported'] == 3
    assert retried['completed_queries'] == 1
    assert sum(c.args[0].endswith('esearch.fcgi') for c in http.get.call_args_list) == 1


def test_all_book_page_completes_without_importing_or_counting_known_articles(store, monkeypatch):
    setup_topic(store)
    result = collect(store, 100, fake_pubmed(monkeypatch, ['1', '2'], books={'1', '2'}))
    assert not result['errors'] and result['completed_queries'] == 1
    assert result['processed'] == result['unsupported'] == 2
    assert result['new'] == result['known'] == 0
    with store.session() as db:
        assert db.query(Article).count() == 0
        cursor = db.query(SourceCursor).one()
        assert cursor.snapshot is None and cursor.window_end is None
        assert cursor.last_total == 2 and cursor.last_new == 0


@pytest.mark.parametrize('book', [
    '<PubmedBookArticle><BookDocument><PMID>999</PMID></BookDocument></PubmedBookArticle>',
    '<PubmedBookArticle><BookDocument><PMID>1</PMID></BookDocument></PubmedBookArticle>',
    '<PubmedBookArticle><BookDocument><ReferenceList><PMID>2</PMID></ReferenceList></BookDocument></PubmedBookArticle>',
])
def test_unrelated_ambiguous_or_reference_book_ids_do_not_satisfy_coverage(store, monkeypatch, book):
    setup_topic(store)
    http = fake_pubmed(monkeypatch, ['1', '2'], missing={'2'})
    response = http.get.side_effect
    def with_book(url, **kwargs):
        result = response(url, **kwargs)
        if url.endswith('efetch.fcgi'):
            result.content = result.content.replace('</PubmedArticleSet>', book + '</PubmedArticleSet>')
        return result
    http.get.side_effect = with_book
    result = collect(store, 100, http)
    assert result['errors'][0]['error'] == 'ValueError'
    with store.session() as db:
        cursor = db.query(SourceCursor).one()
        assert cursor.offset == 0 and cursor.snapshot and cursor.window_end
        assert db.query(Article).count() == 0


@pytest.mark.parametrize('ids,count', [(['1'],2), (['1','1'],2), (['bad'],1)])
def test_incomplete_identifier_list_never_commits_or_advances(store, monkeypatch, ids, count):
    setup_topic(store)
    monkeypatch.setattr('fetch_pubmed.time.sleep', lambda _: None)
    http=Mock()
    http.get.return_value.json.return_value={'esearchresult':dict(count=str(count), idlist=ids)}
    assert collect(store, 10, http)['errors']
    assert http.get.call_count == 1
    with store.session() as db:
        row=db.query(SourceCursor).one()
        assert row.snapshot is None and row.offset == 0 and row.window_end
        assert db.query(Article).count() == 0


def test_bootstrap_is_finite_and_does_not_block_daily_lane(store, monkeypatch):
    now=datetime(2026,11,29,14)
    monkeypatch.setattr('collectors.utcnow',lambda:now)
    cid=setup_topic(store)
    fetch=Mock(return_value=dict(new=1,processed=1,offset=1,complete=False))
    collect_queries(store,'PubMed',1,fetch,Mock(),mode='bootstrap')
    fetch.return_value=dict(new=0,processed=0,offset=0,complete=True)
    assert collect_queries(store,'PubMed',1,fetch,Mock(),mode='new')['completed_queries']==1
    now+=timedelta(days=4)
    collect_queries(store,'PubMed',1,fetch,Mock(),mode='bootstrap')
    assert fetch.call_args.args[-2:]==(datetime(2026,11,29),1)
    now+=timedelta(days=30)
    assert collect_queries(store,'PubMed',1,fetch,Mock(),mode='bootstrap')['skipped_queries']==1
    assert collect_queries(store,'PubMed',1,fetch,Mock(),mode='new')['completed_queries']==1
    assert fetch.call_args.args[-2]==datetime(2026,11,30)  # One completed day per catch-up tick.
    with store.session() as db:
        from automation import status
        bootstrap=next(s for s in status(db,now=now)['sources'] if s['source']=='PubMed' and s['mode']=='bootstrap')
        assert bootstrap['complete'] and not bootstrap['overdue']
        assert db.get(SourceCursor,cursor_key('PubMed',cid,'brain','bootstrap')).bootstrap_end==datetime(2026,11,29)


def test_crdt_edat_publication_and_first_discovery_remain_distinct(store, monkeypatch):
    xml='''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID><Article>
    <ArticleTitle>Study</ArticleTitle><Abstract><AbstractText>We studied imaging in 40 adults.</AbstractText></Abstract>
    <Journal><JournalIssue><PubDate><Year>2099</Year></PubDate></JournalIssue></Journal>
    </Article></MedlineCitation><PubmedData><History>
    <PubMedPubDate PubStatus="entrez"><Year>2026</Year><Month>11</Month><Day>27</Day></PubMedPubDate>
    <PubMedPubDate PubStatus="pubmed"><Year>2026</Year><Month>11</Month><Day>25</Day></PubMedPubDate>
    </History></PubmedData></PubmedArticle></PubmedArticleSet>'''
    record=parse_pubmed(xml)[0]
    assert record['source_created_at']==datetime(2026,11,27)
    now=datetime(2026,11,29,14)
    monkeypatch.setattr('ingestion.utcnow',lambda:now)
    with store.session() as db:
        assert upsert_article(db,record,None,discovery_mode='new')
        row=db.query(Article).one(); first=row.discovered_at
        row.ai_status='ready'; row.summary='Saved summary'; db.commit()
        now+=timedelta(days=2)
        record['journal']='Updated journal metadata'
        assert not upsert_article(db,record,None,discovery_mode='bootstrap')
        db.commit()
        assert row.discovered_at==first and row.discovery_lane=='new'
        assert row.ai_status=='ready' and row.summary=='Saved summary'
        view=date_view(row,datetime(2026,11,29).date())
        assert view['display_date_kind']=='created' and view['publication_date'] is None
        assert view['display_date']=='2026-11-27'
    missing=parse_pubmed(xml.replace('PubStatus="entrez"','PubStatus="accepted"'))[0]
    assert missing['source_created_at'] is None


def test_schema8_replays_legacy_windows_without_touching_content_or_budget(store, published_article):
    from automation_budget import reserve
    reserve(store, now=datetime(2026,11,29))
    with store.session() as db:
        before=db.get(Article,published_article).ai_content
        db.add(SourceCursor(key='old',checked_at=datetime(2026,11,20,17),window_end=datetime(2026,11,29,17),offset=200))
        db.commit()
    with store.engine.begin() as conn:
        conn.exec_driver_sql('DROP INDEX ix_article_source_created')
        conn.exec_driver_sql('DROP INDEX ix_article_discovered')
        conn.exec_driver_sql('DROP INDEX ix_article_legacy_added')
        # A schema-7 fixture predates publication invalidation triggers.
        for (trigger,) in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'sitemap_%'").fetchall():
            conn.exec_driver_sql(f'DROP TRIGGER {trigger}')
        for col in ('discovered_at','source_created_at','discovery_lane'):
            conn.exec_driver_sql(f'ALTER TABLE articles DROP COLUMN {col}')
        for col in ('bootstrap_end','snapshot','last_completed_at','last_total','last_new'):
            conn.exec_driver_sql(f'ALTER TABLE source_cursors DROP COLUMN {col}')
        conn.exec_driver_sql('PRAGMA user_version=7')
    store.migrate(); store.migrate(); store.check()
    with store.session() as db:
        row=db.get(Article,published_article)
        assert row.ai_content==before and row.discovered_at is None and row.source_created_at is None
        cursor=db.get(SourceCursor,'old')
        assert cursor.offset==0 and cursor.checked_at==datetime(2026,11,20) and cursor.window_end==datetime(2026,11,29)
        assert db.query(AutomationBudget).one().used==1


def test_daily_arrivals_precede_later_inserted_bootstrap_records(store, generated):
    from test_automatic_publishing import pending
    from summarize_articles import summarize_batch
    from conftest import mock_client
    cid=setup_topic(store)
    with store.session() as db:
        daily=pending(db,'daily',category_id=cid,discovery_lane='new',source_created_at=datetime(2026,11,28))
        db.flush()
        backlog=pending(db,'backlog',category_id=cid,discovery_lane='bootstrap',source_created_at=datetime(2026,11,29))
        db.commit()
        assert backlog.id>daily.id
        daily_id,backlog_id=daily.id,backlog.id
    assert summarize_batch(store,limit=1,client=mock_client(generated))['generated']==1
    with store.session() as db:
        assert db.get(Article,daily_id).ai_status=='ready'
        assert db.get(Article,backlog_id).attempts==0


def test_date_repair_keeps_crdt_column_and_snapshot_consistent(store, article):
    from date_refresh import select_rows,update_dates
    record=dict(source='PubMed',source_id='1234',title='Imaging and cognition',
        publication_date=None,date_precision=None,publication_dates=json.dumps(dict(version=1,
        created=dict(value='2026-11-27',precision='day',raw='2026 11 27'))),source_created_at=datetime(2026,11,27))
    results=update_dates(store,select_rows(store,1),{('PubMed','1234'):record},apply=True)
    assert results[0]['status']=='updated'
    with store.session() as db:
        row=db.get(Article,article)
        assert row.source_created_at==datetime(2026,11,27) and row.discovered_at is None
        assert json.loads(row.source_record)['source_created_at'].startswith('2026-11-27')
        assert row.summary and row.attempts==0
