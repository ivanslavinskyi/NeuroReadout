import json
from datetime import date, datetime

from database import Article, Category, SourceCursor, UpdateJob, UpdateItem
from content import CONTENT_VERSION


def test_topic_revision_rejects_stale_and_missing_writes(admin, article):
    topic = admin.get('/api/admin/categories').json()[0]
    payload = {key: topic[key] for key in ['name','display_name','search_queries','revision']}
    url = f"/api/admin/categories/{topic['id']}"
    assert admin.put(url, json=dict(payload, display_name='New name')).status_code == 200
    assert admin.put(url, json=dict(payload, color='#112233')).status_code == 409
    payload.pop('revision')
    assert admin.put(url, json=payload).status_code == 409
    current = admin.get('/api/admin/categories').json()[0]
    assert current['display_name'] == 'New name' and current['revision'] == 1
    assert admin.put(url, json=dict(payload, revision=1, color='#112233')).status_code == 200


def test_v9_migration_does_not_reset_v8_discovery(store, published_article):
    with store.session() as db:
        original = db.get(Article, published_article).ai_content
        db.add(SourceCursor(key='v8-snapshot', checked_at=datetime(2026,11,1), offset=2,
                            snapshot='{"ids":["1","2","3"]}'))
        db.commit()
    with store.engine.begin() as connection:
        connection.exec_driver_sql('ALTER TABLE categories DROP COLUMN revision')
        for name in ['ix_canonical_doi_source','ix_public_membership','ix_public_doi','ix_topic_status','ix_processing_queue']:
            connection.exec_driver_sql(f'DROP INDEX {name}')
        connection.exec_driver_sql('PRAGMA user_version=8')
    store.migrate(); store.migrate(); store.check()
    with store.session() as db:
        assert db.get(Article, published_article).ai_content == original
        assert db.get(SourceCursor, 'v8-snapshot').offset == 2
        assert json.loads(db.get(SourceCursor, 'v8-snapshot').snapshot)['ids'] == ['1','2','3']
        assert db.query(Category).one().revision == 0


def test_hidden_collection_flag_and_counts_update_immediately(admin, client, published_article):
    row = admin.get(f'/api/admin/articles/{published_article}').json()
    assert row['in_collection']
    hidden = admin.post(f'/api/admin/articles/{published_article}/action', json={'revision':row['revision'],'action':'hide'}).json()
    assert not hidden['in_collection'] and 'hidden' in hidden['collection_notice']
    assert client.get('/api/categories').json()[0]['count'] == 0
    assert client.get(f'/api/articles/{published_article}').status_code == 404
    assert admin.get('/api/admin/articles?publication=excluded').json()['total'] == 1
    restored = admin.post(f'/api/admin/articles/{published_article}/action', json={'revision':hidden['revision'],'action':'restore'}).json()
    assert restored['in_collection']
    assert client.get('/api/categories').json()[0]['count'] == 1


def test_admin_identifier_and_combined_filters(admin, store, published_article):
    with store.session() as db:
        row = db.get(Article, published_article)
        row.doi = '10.1234/Exact'; row.manual_edit = True
        row.publication_date = date(2026,11,1); row.last_error = 'TransientError'
        db.commit()
    for identifier in [str(published_article), '1234', 'https://doi.org/10.1234/EXACT']:
        response = admin.get('/api/admin/articles', params={'identifier':identifier, 'source':'PubMed', 'publication':'public', 'protection':'content', 'has_error':'yes', 'date_from':'2026-11-01', 'date_to':'2026-11-01'})
        assert response.status_code == 200 and response.json()['total'] == 1
    assert admin.get('/api/admin/articles?protection=automatic').json()['total'] == 0
    assert admin.get('/api/admin/articles?publication=legacy').json()['total'] == 0
    assert admin.get('/api/admin/articles?identifier=99999').json()['total'] == 0
    assert admin.get('/api/admin/articles?date_from=2026-11-02&date_to=2026-11-01').status_code == 422


def test_job_diagnostics_paginate_beyond_ten_errors_and_keep_history(admin, store):
    with store.session() as db:
        jobs = [UpdateJob(request_key=f'history-{i}', status='completed', total=0, target_version=CONTENT_VERSION, prompt_version='test', model='offline') for i in range(21)]
        db.add_all(jobs); db.flush()
        job = jobs[-1]; job.total = 55
        for position in range(55):
            row = Article(title=f'Paper {position}'); db.add(row); db.flush()
            db.add(UpdateItem(job_id=job.id, article_id=row.id, position=position, status='failed', last_error=f'Error {position}'))
        db.commit(); job_id = job.id
    history = admin.get('/api/admin/updates/history').json()
    assert history['total'] == 21 and len(history['results']) == 20
    assert len(admin.get('/api/admin/updates/history?offset=20').json()['results']) == 1
    first = admin.get(f'/api/admin/updates/{job_id}/items?status=failed').json()
    last = admin.get(f'/api/admin/updates/{job_id}/items?status=failed&offset=50').json()
    assert first['total'] == 55 and len(first['results']) == 50 and len(last['results']) == 5
    assert last['results'][-1]['error'] == 'Error 54'
    assert admin.get(f'/api/admin/updates/{job_id}/items?status=succeeded').json()['total'] == 0
    assert admin.get('/api/admin/updates/999999/items').status_code == 404
    admin.post('/api/admin/logout')
    assert admin.get('/api/admin/updates/history').status_code == 401
    assert admin.get(f'/api/admin/updates/{job_id}/items').status_code == 401


def test_saved_search_sort_is_separate_from_rss(client, published_article):
    page = client.get('/?method=fmri&sort_by=id&order=asc').text
    assert 'data-query="order=asc&amp;sort_by=id&amp;method=fmri"' in page
    assert 'href="/rss.xml?method=fmri"' in page
    assert 'Not available in this summary' in client.get(f'/compare/?ids={published_article}').text
