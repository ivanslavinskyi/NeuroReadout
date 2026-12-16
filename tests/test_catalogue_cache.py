"""Cache correctness across writers, paging and a deliberately tiny DB pool."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from dataclasses import replace
from threading import Barrier, Event
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import catalogue_cache
from catalogue_cache import CatalogueCache, CatalogueBusy
from config import Settings
from content import CONTENT_VERSION
from database import Article, Category
from main import create_app
from queries import Filters, article_query, article_count


@pytest.fixture
def cache(store):
    return CatalogueCache(store.session)


def test_paging_reuses_ids_and_does_not_cache_article_bodies(cache, store, published_article):
    statements = []
    def capture(conn, cursor, statement, parameters, context, many):
        statements.append(statement)
    event.listen(store.engine, 'before_cursor_execute', capture)
    try:
        assert cache.page(Filters()) == (1, (published_article,))
        statements.clear()
        assert cache.page(Filters(offset=1, limit=50)) == (1, ())
        assert all('FROM articles' not in s for s in statements)
    finally:
        event.remove(store.engine, 'before_cursor_execute', capture)


@pytest.mark.parametrize('values', [
    {}, {'sort_by':'id', 'order':'asc'}, {'q':'imaging'},
    {'q':'imaging', 'sort_by':'relevance'}, {'keyword':'imaging'},
    {'method':'fmri'}, {'source':'arXiv'}, {'study_design':'observational'},
])
def test_same_results_as_uncached_sql(cache, store, published_article, generated, values):
    with store.session() as db:
        topic = db.get(Article, published_article).category_id
        for i in range(8):
            db.add(Article(title=f'Imaging {i}', summary='Imaging result',
                ai_content=json.dumps(generated), content_version=CONTENT_VERSION,
                source='PubMed' if i % 2 else 'arXiv', category_id=topic,
                doi=f'10.1234/{i // 2}', publication_date=date(2026, 1, i + 1),
                date_precision='day', is_hidden=i == 3))
        db.commit()
        filters = Filters(**values, limit=2, offset=1)
        expected = article_count(db, filters), tuple(a.id for a in article_query(db, filters).offset(1).limit(2))
    assert cache.page(filters) == expected
    assert cache.page(filters) == expected


def test_external_commit_invalidates_ids_and_topic_counts(cache, store, published_article):
    assert cache.page(Filters())[0] == 1
    assert cache.topics() == {'imaging': 1}
    # Independent SQLite connection represents another worker/process.
    with sqlite3.connect(store.path) as writer:
        writer.execute('UPDATE articles SET is_hidden=1 WHERE id=?', (published_article,))
    assert cache.page(Filters()) == (0, ())
    assert cache.topics() == {}
    with sqlite3.connect(store.path) as writer:
        writer.execute('UPDATE articles SET is_hidden=0 WHERE id=?', (published_article,))
    assert cache.page(Filters()) == (1, (published_article,))


def test_secondary_topics_and_override_invalidate(cache, store, published_article, generated):
    with store.session() as db:
        topic = Category(name='epilepsy', display_name='Epilepsy')
        db.add(topic); db.commit(); topic_id = topic.id
    filters = Filters(category_id=topic_id)
    assert cache.page(filters) == (0, ())
    assert cache.topics() == {'imaging': 1}
    with store.session() as db:
        db.get(Article, published_article).topic_override = json.dumps(dict(
            generated, primary_topic='epilepsy', topic_ids=['epilepsy', 'imaging']))
        db.commit()
    assert cache.page(filters) == (1, (published_article,))
    assert cache.topics() == {'epilepsy': 1, 'imaging': 1}


def test_nonpublic_doi_peer_can_invalidate_public_membership(cache, store, published_article, generated):
    with store.session() as db:
        db.get(Article, published_article).doi = '10.1234/shared'
        peer = Article(title='Preprint', source='arXiv', doi='10.1234/shared',
            content_version=CONTENT_VERSION, ai_content=json.dumps(generated))
        db.add(peer); db.commit(); peer_id = peer.id
    assert cache.page(Filters(sort_by='id'))[1] == (published_article,)
    with store.session() as db:
        # Two PubMed identifiers make the DOI ambiguous, even if one is hidden.
        db.add(Article(title='Ambiguous DOI', source='PubMed', doi='10.1234/shared', is_hidden=True))
        db.commit()
    assert cache.page(Filters(sort_by='id'))[1] == (peer_id, published_article)


def test_writer_during_build_is_not_retained(cache, store, published_article, monkeypatch):
    original = catalogue_cache.article_query
    changed = False
    def query(db, filters):
        nonlocal changed
        if not changed:
            changed = True
            with sqlite3.connect(store.path) as writer:
                writer.execute('UPDATE articles SET is_hidden=1 WHERE id=?', (published_article,))
        return original(db, filters)
    monkeypatch.setattr(catalogue_cache, 'article_query', query)
    assert cache.page(Filters()) == (0, ())
    assert not cache._entries
    assert cache.page(Filters()) == (0, ())


def test_expiry_and_failure_release_gate(cache, published_article, monkeypatch):
    tick = 0
    monkeypatch.setattr(catalogue_cache, 'monotonic', lambda: tick)
    cache.page(Filters())
    original = catalogue_cache.article_query
    def fail(*args, **kwargs):
        raise RuntimeError('Synthetic failure')
    monkeypatch.setattr(catalogue_cache, 'article_query', fail)
    assert cache.page(Filters()) == (1, (published_article,))
    tick = cache.ttl + 1
    with pytest.raises(RuntimeError, match='Synthetic failure'):
        cache.page(Filters())
    monkeypatch.setattr(catalogue_cache, 'article_query', original)
    assert cache.page(Filters()) == (1, (published_article,))


def test_rss_excludes_empty_summaries_before_paging(cache, store, published_article, generated):
    with store.session() as db:
        db.add(Article(title='Empty summary', source='PubMed', summary=' ',
            content_version=CONTENT_VERSION, ai_content=json.dumps(generated)))
        db.commit()
    assert cache.page(Filters(limit=1), summary_only=True) == (1, (published_article,))
    assert cache.page(Filters(limit=1))[0] == 2


def test_midnight_invalidates_future_date_order(cache, store, published_article, generated, monkeypatch):
    import publication_dates
    now = datetime(2026, 12, 7, 23, 59)
    monkeypatch.setattr(catalogue_cache, 'utcnow', lambda: now)
    monkeypatch.setattr(publication_dates, 'today', lambda: now.date())
    with store.session() as db:
        db.get(Article, published_article).publication_date = date(2026, 12, 7)
        future = Article(title='Tomorrow', source='PubMed', content_version=CONTENT_VERSION,
            ai_content=json.dumps(generated), publication_date=date(2026, 12, 8), date_precision='day')
        db.add(future); db.commit(); future_id = future.id
    assert cache.page(Filters())[1] == (published_article, future_id)
    now += timedelta(minutes=2)
    assert cache.page(Filters())[1] == (future_id, published_article)


def test_bounded_entries_and_large_result_fallback(store, published_article, generated):
    with store.session() as db:
        db.add_all(Article(title=f'Imaging {i}', source='PubMed',
            content_version=CONTENT_VERSION, ai_content=json.dumps(generated)) for i in range(4))
        db.commit()
    cache = CatalogueCache(store.session, max_entries=2, max_ids=3, max_entry_ids=2)
    filters = Filters(sort_by='id', offset=3, limit=1)
    with store.session() as db:
        expected = tuple(a.id for a in article_query(db, filters).offset(3).limit(1))
    assert cache.page(filters) == (5, expected)
    assert cache.page(filters) == (5, expected)
    with store.session() as db:
        first = tuple(a.id for a in article_query(db, filters).limit(1))
    assert cache.page(filters.model_copy(update={'offset': 0})) == (5, first)
    assert cache._weight <= 3
    for q in ['nothing', 'absent', 'missing']:
        cache.page(Filters(q=q))
    assert len(cache._entries) == 2 and cache._weight <= 3


def test_simultaneous_misses_build_once(cache, store, published_article, monkeypatch):
    real = catalogue_cache.article_query
    calls = []
    barrier = Barrier(6)
    def query(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)
    monkeypatch.setattr(catalogue_cache, 'article_query', query)
    def request(_):
        barrier.wait(timeout=5)
        return cache.page(Filters())
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(request, range(6)))
    assert results == [(1, (published_article,))] * 6
    assert len(calls) == 1


def test_hot_hits_and_independent_work_can_pass_a_slow_builder(store, published_article):
    cache = CatalogueCache(store.session, max_builds=2)
    warm = cache.page(Filters())
    started, finish = Event(), Event()

    def slow(db, _):
        started.set()
        assert finish.wait(5)
        return 'done', 1

    with ThreadPoolExecutor(max_workers=3) as workers:
        leader = workers.submit(cache._get, 'slow', slow)
        try:
            assert started.wait(3)
            assert workers.submit(cache.page, Filters()).result(timeout=2) == warm
            assert workers.submit(cache.topics).result(timeout=2) == {'imaging': 1}
            assert not leader.done()
        finally:
            finish.set()
        assert leader.result(timeout=3) == 'done'
    assert not cache._building


def test_cold_work_is_bounded_and_waiters_release_connections(store, published_article):
    cache = CatalogueCache(store.session, max_builds=1, wait_timeout=0.05)
    started, finish = Event(), Event()
    warm = cache.page(Filters())

    def slow(db, _):
        db.connection()
        started.set()
        assert finish.wait(5)
        return 'first', 1

    with ThreadPoolExecutor(max_workers=2) as workers:
        leader = workers.submit(cache._get, 'first', slow)
        try:
            assert started.wait(3)
            assert cache.page(Filters()) == warm
            for key in ('first', 'second'):
                with pytest.raises(CatalogueBusy):
                    cache._get(key, lambda *_: pytest.fail('too many active builders'))
                assert store.engine.pool.checkedout() == 1
            assert len(cache._building) == 1
        finally:
            finish.set()
        assert leader.result(timeout=3) == 'first'
    assert cache._get('second', lambda *_: ('ready', 1)) == 'ready'
    assert not cache._building and store.engine.pool.checkedout() == 0


def test_late_builder_cannot_replace_new_revision(store, published_article):
    cache = CatalogueCache(store.session)
    started, finish = Event(), Event()

    def slow(db, _):
        started.set()
        assert finish.wait(5)
        return (published_article,), 1

    with ThreadPoolExecutor(max_workers=2) as workers:
        leader = workers.submit(cache._get, 'result', slow)
        try:
            assert started.wait(3)
            with sqlite3.connect(store.path) as writer:
                writer.execute('UPDATE articles SET is_hidden=1 WHERE id=?', (published_article,))
            newer = workers.submit(cache._get, 'result', lambda *_: ((), 1))
            assert newer.result(timeout=2) == ()
        finally:
            finish.set()
        leader.result(timeout=3)
    assert cache._get('result', lambda *_: pytest.fail('new result was lost')) == ()
    assert cache._weight == 1 and not cache._building


def test_builder_failure_and_uncached_rankings_release_capacity(store):
    cache = CatalogueCache(store.session, max_builds=1, wait_timeout=0.2)

    def fail(*_):
        raise RuntimeError('test')

    with pytest.raises(RuntimeError):
        cache._get('error', fail)
    assert cache._get('error', lambda *_: ('ready', 1)) == 'ready'
    for value in range(3):
        assert cache._get('relevance', lambda *_: (value, 1), cache=False) == value
    assert len(cache._entries) == 1 and not cache._building


def test_unavailable_revision_connection_is_retryable(store, published_article, tmp_path):
    store.engine.dispose()
    store.engine = create_engine('sqlite:///' + str(store.path), pool_size=1, max_overflow=0,
                                 pool_timeout=0.05, connect_args={'check_same_thread': False})
    store.session = sessionmaker(bind=store.engine, expire_on_commit=False)
    settings = replace(Settings.from_env(), database_path=store.path,
                       site_url='http://testserver', sitemap_dir=tmp_path / 'maps')
    with TestClient(create_app(settings, store)) as client:
        with store.engine.connect():
            response = client.get('/api/articles')
            assert response.status_code == 503
            assert response.headers['retry-after'] == '5'
            assert response.headers['cache-control'] == 'no-store'
            assert 'QueuePool' not in response.text
        assert client.get('/api/articles').status_code == 200


def test_busy_gate_returns_retryable_503_without_db_checkout(client, published_article):
    cache = client.app.state.catalogue_cache
    cache.wait_timeout = 0.01
    cache._lock.acquire()
    try:
        response = client.get('/')
        assert response.status_code == 503 and response.headers['retry-after'] == '5'
        assert client.app.state.database.engine.pool.checkedout() == 0
    finally:
        cache._lock.release()
    assert client.get('/').status_code == 200


def test_html_routes_work_with_one_connection(store, published_article, tmp_path):
    store.engine.dispose()
    store.engine = create_engine('sqlite:///' + str(store.path),
        connect_args={'check_same_thread': False}, pool_size=1, max_overflow=0, pool_timeout=0.25)
    store.session = sessionmaker(bind=store.engine, expire_on_commit=False)
    settings = replace(Settings.from_env(), database_path=store.path,
        site_url='http://testserver', sitemap_dir=tmp_path / 'maps')
    with TestClient(create_app(settings, store)) as client:
        for path in ['/', '/topics/imaging', '/searches/', '/compare/?ids=' + str(published_article),
                     '/articles/' + str(published_article), '/about/', '/library/']:
            assert client.get(path).status_code == 200, path
        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(lambda _: client.get('/topics/imaging').status_code, range(8)))
        assert statuses == [200] * 8
    assert store.engine.pool.checkedout() == 0
