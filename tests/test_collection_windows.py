from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from collectors import collect_queries, SearchWindowTooLarge
from database import Category, SourceCursor
from fetch_pubmed import fetch_query


def test_large_window_is_narrowed_and_resume_retains_cutoff(store, monkeypatch):
    now = datetime(2026, 11, 29)
    monkeypatch.setattr('collectors.utcnow', lambda: now)
    with store.session() as db:
        db.add(Category(name='test', display_name='Test', search_queries='brain'))
        db.commit()
    seen = []
    def fetch(db, http, query, category, limit, since, until, offset):
        seen.append((since, until, offset))
        if (until - since).days > 8:
            raise SearchWindowTooLarge()
        return dict(new=0, processed=limit, offset=offset+limit, complete=offset > 0)
    result = collect_queries(store, 'PubMed', 100, fetch, Mock())
    assert not result['errors'] and result['narrowed_windows'] == 2
    assert result['backlog_queries'] == 1
    cutoff = seen[-1][1]
    with store.session() as db:
        cursor = db.query(SourceCursor).one()
        assert cursor.checked_at == now-timedelta(days=30)
        assert cursor.window_end == cutoff and cursor.offset == 100
    monkeypatch.setattr('collectors.utcnow', lambda: now+timedelta(days=3))
    result = collect_queries(store, 'PubMed', 100, fetch, Mock())
    assert not result['errors'] and seen[-1][1:] == (cutoff, 100)
    with store.session() as db:
        cursor = db.query(SourceCursor).one()
        assert cursor.checked_at == cutoff and cursor.window_end is None


def test_dense_minimum_window_is_bounded_and_not_advanced(store, monkeypatch):
    now = datetime(2026, 11, 29)
    monkeypatch.setattr('collectors.utcnow', lambda: now)
    with store.session() as db:
        db.add(Category(name='test', display_name='Test', search_queries='dense,working'))
        db.commit()
    attempts = []
    def fetch(db, http, query, category, limit, since, until, offset):
        if query == 'dense':
            attempts.append(until)
            raise SearchWindowTooLarge()
        return dict(new=0, processed=0, offset=0, complete=True)
    result = collect_queries(store, 'PubMed', 100, fetch, Mock())
    assert len(attempts) == 5 and attempts == sorted(set(attempts), reverse=True)
    assert len(result['errors']) == 1 and result['errors'][0]['error'] == 'SearchWindowTooLarge'
    with store.session() as db:
        cursor = db.query(SourceCursor).filter(SourceCursor.window_end.is_not(None)).one()
        assert cursor.checked_at == now-timedelta(days=30) and cursor.offset == 0


def test_growing_window_restarts_paging_without_advancing_watermark(store, monkeypatch):
    now = datetime(2026, 11, 29)
    monkeypatch.setattr('collectors.utcnow', lambda: now)
    with store.session() as db:
        db.add(Category(name='test', display_name='Test', search_queries='brain'))
        db.commit()
    calls = []
    def fetch(db, http, query, category, limit, since, until, offset):
        calls.append((since, until, offset))
        if len(calls) > 1 and (until-since).days > 8:
            raise SearchWindowTooLarge()
        return dict(new=0, processed=100, offset=offset+100, complete=False)
    collect_queries(store, 'PubMed', 100, fetch, Mock())
    result = collect_queries(store, 'PubMed', 100, fetch, Mock())
    assert not result['errors'] and result['narrowed_windows'] == 2
    assert calls[1][2] == 100 and calls[-1][2] == 0
    assert all(c[0] == now-timedelta(days=30) for c in calls)
    with store.session() as db:
        cursor = db.query(SourceCursor).one()
        assert cursor.window_end == calls[-1][1] and cursor.offset == 100


@pytest.mark.parametrize('count', [10000, 10001])
def test_pubmed_accepts_exact_limit_and_signals_larger_window(store, monkeypatch, count):
    monkeypatch.setattr('fetch_pubmed.time.sleep', lambda _: None)
    http = Mock()
    http.get.return_value.json.return_value = {'esearchresult': dict(count=str(count), idlist=[str(n) for n in range(123, 123+count)], errorlist={})}
    monkeypatch.setattr('fetch_pubmed.parse_pubmed', lambda _: [dict(source='PubMed', source_id='123', title='Paper', abstract='Source abstract')])
    args = (store, http, 'brain', None, 1, datetime(2026, 11, 1), datetime(2026, 11, 29), 0)
    if count > 10000:
        with pytest.raises(SearchWindowTooLarge):
            fetch_query(*args)
        assert http.get.call_count == 1
    else:
        result = fetch_query(*args)
        assert result['new'] == 1 and result['offset'] == 1 and not result['complete']
