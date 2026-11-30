from datetime import date
from unittest.mock import Mock
import bulk
import worker
from config import Settings
from database import Article, UpdateItem, UpdateJob
from conftest import mock_client


def test_selection_is_id_order_not_mutable_addition_or_publication_dates(store, article):
    with store.session() as db:
        db.get(Article, article).date_added = date(2099, 1, 1)
        other = Article(title='Newer ID', abstract='Abstract', summary='Old', source_record='{}', date_added=date(2000, 1, 1))
        db.add(other); db.commit(); newer_id = other.id
    with store.session() as db:
        job = bulk.create_job(db, 1, 'id-order-campaign')
        assert db.query(UpdateItem).filter_by(job_id=job.id).one().article_id == newer_id


def test_pinned_worker_stops_and_never_runs_ordinary_or_later_jobs(store, article, generated, monkeypatch):
    with store.session() as db:
        db.add_all(Article(title=f'Paper {i}', abstract='Abstract', summary='Old', source_record='{}') for i in range(13))
        db.commit()
    with store.session() as db:
        job_id = bulk.create_job(db, 12, 'bounded-campaign').id
    client = mock_client(generated)
    monkeypatch.setattr(bulk, 'create_client', lambda: client)
    monkeypatch.setattr(worker.time, 'sleep', lambda _: None)
    monkeypatch.setattr(worker, 'flush_sitemaps', Mock())
    ordinary = Mock()
    monkeypatch.setattr('pipeline.run_pipeline', ordinary)
    assert worker.run_worker(store, Settings.from_env(), job_id=job_id) == 'completed'
    assert client.chat.completions.create.call_count == 12
    ordinary.assert_not_called()
    with store.session() as db:
        assert db.query(Article).filter_by(content_version=0).count() == 2
        next_id = bulk.create_job(db, 1, 'next-campaign').id
    assert worker.run_worker(store, Settings.from_env(), job_id=job_id) == 'completed'
    assert bulk.process_one(store, client=client, job_id=job_id) == 'idle'
    with store.session() as db:
        assert db.get(UpdateJob, next_id).status == 'queued'
    assert client.chat.completions.create.call_count == 12


def test_pinned_worker_exits_when_paused(store, article, monkeypatch):
    with store.session() as db:
        job_id = bulk.create_job(db, 1, 'paused-campaign').id
    with store.session() as db:
        bulk.control_job(db, job_id, 'pause')
    process = Mock()
    monkeypatch.setattr(worker, 'process_one', process)
    monkeypatch.setattr(worker, 'flush_sitemaps', Mock())
    assert worker.run_worker(store, Settings.from_env(), job_id=job_id) == 'paused'
    process.assert_not_called()


def test_continuation_boundary_is_shared_by_preview_and_fixed_selection(admin, store, article, generated):
    import json
    from content import CONTENT_VERSION
    with store.session() as db:
        newer = Article(title='Already processed under previous policy', abstract='Source', summary='Old',
                        source_record='{}', content_version=CONTENT_VERSION, topic_policy_version='previous-policy')
        db.add(newer); db.commit(); boundary = newer.id
    assert admin.get('/api/admin/updates').json()['eligible'] == 2
    assert admin.get(f'/api/admin/updates?before_id={boundary}').json()['eligible'] == 1
    assert admin.get('/api/admin/updates?before_id=0').status_code == 422
    response = admin.post('/api/admin/updates', json=dict(count=1, request_key='continue-below-boundary', before_id=boundary, selection_token=admin.get(f'/api/admin/updates/preview?count=1&before_id={boundary}').json()['selection_token']))
    assert response.status_code == 202
    assert response.json()['filters']['before_id'] == boundary
    with store.session() as db:
        item = db.query(UpdateItem).filter_by(job_id=response.json()['id']).one()
        assert item.article_id == article
        assert db.get(Article, boundary).topic_policy_version == 'previous-policy'
    assert bulk.process_one(store, client=mock_client(generated), job_id=response.json()['id']) == 'processed'
    with store.session() as db:
        assert db.get(Article, boundary).topic_policy_version == 'previous-policy'
        assert json.loads(db.get(UpdateJob, response.json()['id']).filters)['before_id'] == boundary
