import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from dataclasses import replace
from unittest.mock import Mock

import pytest
from config import Settings
from database import Article, Category, SourceCursor, AutomationBudget, Database
from collectors import collect_queries, cursor_key
from automation_budget import reserve, usage, DailyLimitReached
from automation_config import Options, save_options
from summarize_articles import summarize_batch, queue_query
from topics import visibility
from conftest import mock_client


def pending(db, source_id, **extra):
    row = Article(title='Brain imaging study '+source_id, abstract='Imaging was examined in 40 adults.',
                  source='PubMed', source_id=source_id, slug='study-'+source_id,
                  source_record=json.dumps({'source_parser_version': 2}), **extra)
    db.add(row)
    return row


def test_independent_modes_resume_and_due_interval(store, monkeypatch):
    now = datetime(2026, 11, 29)
    monkeypatch.setattr('collectors.utcnow', lambda: now)
    with store.session() as db:
        row = Category(name='imaging', display_name='Imaging', search_queries='brain')
        db.add(row); db.commit(); cid = row.id
    fetch = Mock(return_value=dict(new=1, processed=2, offset=2, complete=False))
    collect_queries(store, 'PubMed', 2, fetch, Mock(), mode='updates', due_only=True)
    fetch.return_value = dict(new=0, processed=0, offset=0, complete=True)
    collect_queries(store, 'PubMed', 2, fetch, Mock(), mode='new', due_only=True)
    assert fetch.call_args.args[-3:] == (now-timedelta(days=1), now, 0)
    assert collect_queries(store, 'PubMed', 2, fetch, Mock(), mode='new', due_only=True)['skipped_queries'] == 1
    collect_queries(store, 'PubMed', 2, fetch, Mock(), mode='updates', due_only=True)
    assert fetch.call_args.args[-1] == 2
    assert collect_queries(store, 'PubMed', 2, fetch, Mock(), mode='updates', due_only=True)['skipped_queries'] == 1
    with store.session() as db:
        assert db.query(SourceCursor).count() == 2
        assert db.get(SourceCursor, cursor_key('PubMed', cid, 'brain', 'new')).checked_at == now
    now += timedelta(days=3)
    assert collect_queries(store, 'PubMed', 2, fetch, Mock(), mode='new', due_only=True)['completed_queries'] == 1
    assert collect_queries(store, 'PubMed', 2, fetch, Mock(), mode='updates', due_only=True)['skipped_queries'] == 1


def test_discovery_dates_use_source_arrival(store, monkeypatch):
    from fetch_pubmed import fetch_query
    from fetch_arxiv import fetch_query as arxiv
    monkeypatch.setattr('fetch_pubmed.time.sleep', lambda _: None)
    http = Mock()
    http.get.return_value.json.return_value = {'esearchresult': {'idlist': [], 'count': '0'}}
    start, end = datetime(2026, 11, 20), datetime(2026, 11, 29)
    fetch_query(store, http, 'brain', None, 10, start, end, 0, mode='new')
    assert http.get.call_args.kwargs['params']['datetype'] == 'crdt'
    assert http.get.call_args.kwargs['params']['mindate'] == '2026/11/18'
    assert http.get.call_args.kwargs['params']['maxdate'] == '2026/11/28'
    http.get.return_value.content = '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
    arxiv(store, http, 'brain', None, 10, start, end, 0, mode='new')
    params = http.get.call_args.kwargs['params']
    assert params['sortBy'] == 'submittedDate'
    assert 'submittedDate:[202611180000 TO 202611282359]' in params['search_query']


def test_failed_page_keeps_watermark(store):
    with store.session() as db:
        db.add(Category(name='imaging', display_name='Imaging', search_queries='brain')); db.commit()
    fetch = Mock(side_effect=ValueError('bad response'))
    result = collect_queries(store, 'PubMed', 10, fetch, Mock(), mode='new', due_only=True)
    assert result['errors'] and not result['completed_queries']
    with store.session() as db:
        row = db.query(SourceCursor).one()
        assert row.window_end and row.checked_at < row.window_end and row.offset == 0


def test_budget_is_atomic_persistent_and_resets_on_utc_day(store):
    now = datetime(2026, 11, 29, 23, 59)
    with store.session() as db:
        save_options(db, Options(daily_limit=7, update_daily_limit=2))
    def attempt(_):
        try:
            reserve(store, now=now)
            return True
        except DailyLimitReached:
            return False
    with ThreadPoolExecutor(max_workers=12) as pool:
        assert sum(pool.map(attempt, range(30))) == 7
    reopened = Database(store.path)
    try:
        with pytest.raises(DailyLimitReached): reserve(reopened, now=now)
        reserve(reopened, now=now+timedelta(minutes=2))
        with reopened.session() as db:
            assert usage(db, now=now)['used'] == 7
            assert usage(db, now=now+timedelta(minutes=2))['used'] == 1
    finally:
        reopened.engine.dispose()


def test_existing_budget_is_inside_total_and_does_not_block_new(store):
    with store.session() as db:
        save_options(db, Options(daily_limit=3, update_daily_limit=1))
    reserve(store, is_update=True)
    with pytest.raises(DailyLimitReached): reserve(store, is_update=True)
    reserve(store); reserve(store)
    with pytest.raises(DailyLimitReached): reserve(store)
    with store.session() as db:
        assert usage(db)['updates_used'] == 1
        assert usage(db)['used'] == 3


def test_new_priority_cap_and_content_preservation(store, generated, article):
    with store.session() as db:
        old = db.get(Article, article); old.regenerate_requested = True
        first = pending(db, 'new-1', category_id=old.category_id)
        second = pending(db, 'new-2', category_id=old.category_id)
        save_options(db, Options(daily_limit=2, update_daily_limit=0))
        ids = [first.id, second.id]
    client = mock_client(generated)
    stats = summarize_batch(store, 10, client, concurrency=4, before_request=lambda updated: reserve(store, is_update=updated))
    assert stats['generated'] == 2 and client.chat.completions.create.call_count == 2
    with store.session() as db:
        assert all(db.get(Article, id).ai_status == 'ready' for id in ids)
        assert db.get(Article, article).summary == 'Researchers observed an association in 40 adults.'
        assert db.get(Article, article).attempts == 0
    calls = [json.loads(c.kwargs['messages'][1]['content'])['original_title'] for c in client.chat.completions.create.call_args_list]
    assert all(title.startswith('Brain imaging study new-') for title in calls)


def test_empty_queue_and_pause_do_not_create_client(store, monkeypatch, tmp_path):
    from pipeline import run_pipeline
    client = Mock(); monkeypatch.setattr('summarize_articles.create_client', client)
    settings = replace(Settings.from_env(), database_path=store.path, sitemap_dir=tmp_path/'maps')
    assert run_pipeline(store, settings, fetch=False, automatic=True)['status'] == 'success'
    with store.session() as db:
        pending(db, 'paused')
        save_options(db, Options(enabled=False))
    assert run_pipeline(store, settings, fetch=False, automatic=True)['ai']['generated'] == 0
    client.assert_not_called()


def test_doi_versions_keep_records_and_one_catalog_entry(store, published_article, generated, client):
    from content import indexable
    from summarize_articles import apply_generated
    from content import ArticleContent
    with store.session() as db:
        journal = db.get(Article, published_article); journal.doi = 'https://doi.org/10.1234/ABC'
        preprint = Article(title='Preprint', source='arXiv', source_id='2601.12345', doi=' DOI:10.1234/abc ',
            slug='preprint', abstract='Earlier abstract', category_id=journal.category_id)
        db.add(preprint); db.flush()
        apply_generated(preprint, ArticleContent.model_validate(generated), 'gpt-6-sol')
        db.commit(); pid = preprint.id
        assert preprint.doi_key == journal.doi_key == '10.1234/abc'
        assert [r.id for r in db.query(Article).filter(visibility())] == [journal.id]
        assert not indexable(preprint) and indexable(journal)
        assert preprint.ai_model == 'gpt-6-sol' and preprint.summary
    page = client.get(f'/articles/{pid}-preprint')
    assert page.status_code == 200 and 'Other source records with this DOI' in page.text and 'noindex' in page.text
    assert 'Another source version represents this work' in page.text
    assert 'not yet received a conclusive topic assessment' not in page.text
    with store.session() as db:
        db.get(Article, published_article).is_hidden = True; db.commit()
        assert [r.id for r in db.query(Article).filter(visibility())] == [pid]
        assert db.query(Article).count() == 2


def test_doi_skip_before_llm_and_fallback_when_preferred_exhausted(store, article, generated):
    with store.session() as db:
        journal = db.get(Article, article); journal.doi = '10.1234/test'; journal.ai_status = 'pending'
        preprint = Article(title='Preprint', source='arXiv', source_id='2601.23456', doi='10.1234/TEST',
            abstract='An imaging study of adults', category_id=journal.category_id, source_record='{}')
        db.add(preprint); db.commit(); pid = preprint.id
        assert [r.id for r in queue_query(db)] == [journal.id]
        preprint.regenerate_requested = True; db.commit()
        assert queue_query(db).count() == 2  # Explicit regeneration can override automatic preference.
        preprint.regenerate_requested = False
        journal.attempts = 3; journal.ai_status = 'failed'; db.commit()
        assert [r.id for r in queue_query(db)] == [pid]
    model = mock_client(generated)
    assert summarize_batch(store, client=model)['generated'] == 1
    assert model.chat.completions.create.call_count == 1


def test_admin_options_validation_auth_and_persistence(client, admin, store):
    options = dict(enabled=True, daily_limit=20, update_daily_limit=2, batch_limit=10, concurrency=2)
    assert admin.put('/api/admin/automation', json=options).status_code == 200
    assert admin.get('/api/admin/automation').json() == options
    assert admin.put('/api/admin/automation', json=dict(options, update_daily_limit=21)).status_code == 422
    assert admin.put('/api/admin/automation', json=dict(options, concurrency=0)).status_code == 422
    stats = admin.get('/api/admin/stats').json()['automation']
    assert stats['options'] == options and stats['budget']['limit'] == 20
    assert stats['warnings']  # No timer has run: do not claim that scheduling works.
    admin.headers.pop('X-CSRF-Token')
    assert admin.put('/api/admin/automation', json=options).status_code == 403


def test_schema7_migration_preserves_content_and_cursors(store, published_article):
    with store.session() as db:
        row = db.get(Article, published_article); row.doi = 'DOI:10.1234/ABC'; db.commit()
        before = row.ai_content
        db.add(SourceCursor(key='legacy', checked_at=datetime(2026, 10, 1), offset=300, window_end=datetime(2026, 10, 8))); db.commit()
    with store.engine.begin() as connection:
        connection.exec_driver_sql('DROP TABLE automation_budgets')
        connection.exec_driver_sql('DROP TABLE automation_config')
        connection.exec_driver_sql('DROP INDEX ix_article_doi')
        for name in ['ix_canonical_doi_source','ix_public_membership','ix_public_doi','ix_processing_queue']:
            connection.exec_driver_sql(f'DROP INDEX IF EXISTS {name}')
        # A legacy fixture predates the schema-11 publication triggers.
        for (trigger,) in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'sitemap_%'").fetchall():
            connection.exec_driver_sql(f'DROP TRIGGER {trigger}')
        connection.exec_driver_sql('ALTER TABLE articles DROP COLUMN doi_key')
        connection.exec_driver_sql('PRAGMA user_version=6')
    store.migrate(); store.migrate(); store.check()
    with store.session() as db:
        assert db.get(Article, published_article).ai_content == before
        assert db.get(Article, published_article).doi_key == '10.1234/abc'
        assert db.get(SourceCursor, 'legacy').offset == 0  # Mutable search offset must be replayed safely.
        assert not db.query(AutomationBudget).count()


def test_ambiguous_doi_keeps_distinct_source_ids(store, published_article, generated):
    with store.session() as db:
        journal = db.get(Article, published_article); journal.doi = '10.1234/conflict'
        for n in range(2):
            db.add(Article(title=f'Distinct preprint {n}', abstract='An independent imaging study',
                doi=journal.doi, source='arXiv', source_id=f'2601.1234{n}', source_record='{}',
                ai_content=json.dumps(generated), summary=generated['summary'], content_version=journal.content_version))
        db.commit()
        assert db.query(Article).filter(visibility()).count() == 3
        assert queue_query(db).count() == 2
    from automation import status
    with store.session() as db:
        assert status(db)['ambiguous_doi_groups'] == 1


def test_partial_source_pages_are_not_silently_completed(store, monkeypatch):
    from fetch_pubmed import fetch_query
    from fetch_arxiv import fetch_query as arxiv
    from test_pipeline import PUBMED
    monkeypatch.setattr('fetch_pubmed.time.sleep', lambda _: None)
    http = Mock()
    http.get.return_value.json.return_value = {'esearchresult': {'idlist': ['123', '456'], 'count': '2'}}
    http.get.return_value.content = PUBMED
    args = (store, http, 'brain', None, 10, datetime(2026, 11, 20), datetime(2026, 11, 29), 0)
    with pytest.raises(ValueError, match='incomplete record page'):
        fetch_query(*args, mode='new')
    http.get.return_value.content = '''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"><opensearch:totalResults>2</opensearch:totalResults></feed>'''
    with pytest.raises(ValueError, match='incomplete record page'):
        arxiv(*args, mode='new')
    with store.session() as db:
        assert db.query(Article).count() == 0
