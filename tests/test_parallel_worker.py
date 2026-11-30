import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import Mock

import httpx
import pytest
from openai import RateLimitError
import bulk
import parallel_worker
import worker
from config import Settings
from conftest import mock_client
from database import Article, UpdateItem, UpdateJob
from locking import AlreadyRunning, pipeline_lock
from pacing import StartGate


def setup_job(store, article, count):
    with store.session() as db:
        db.add_all(Article(title=f'Paper {i}', abstract='A usable abstract', summary='Old', source_record='{}')
                   for i in range(count - 1))
        db.commit()
        return bulk.create_job(db, count, 'parallel-fixture').id


def state(store, job_id):
    with store.session() as db:
        return bulk.job_data(db, db.get(UpdateJob, job_id))


def action(store, job_id, value):
    with store.session() as db:
        bulk.control_job(db, job_id, value)


@pytest.fixture
def fast(monkeypatch, store, tmp_path):
    monkeypatch.setattr(parallel_worker, 'StartGate', lambda _: StartGate(0))
    monkeypatch.setattr(bulk, 'flush_sitemaps_locked', Mock())
    return replace(Settings.from_env(), database_path=store.path, sitemap_dir=tmp_path/'maps')


def test_32_concurrent_unique_claims_preserve_completed_and_exclude_ordinary(store, article, generated, monkeypatch, fast):
    job_id = setup_job(store, article, 66)
    bulk.process_one(store, client=mock_client(generated), job_id=job_id)
    with store.session() as db:
        done = db.query(UpdateItem).filter_by(job_id=job_id, status='succeeded').one().article_id
        row = db.get(Article, done)
        saved = (row.ai_content, row.revision, row.generated_at)
    lock = threading.Lock(); barrier = threading.Barrier(32)
    calls = []; active = 0; maximum = 0
    def create():
        client = mock_client(generated); response = client.chat.completions.create.return_value
        def generate(**kwargs):
            nonlocal active, maximum
            title = json.loads(kwargs['messages'][1]['content'])['original_title']
            with lock:
                calls.append(title); index = len(calls); active += 1; maximum = max(maximum, active)
            if index <= 32: barrier.wait(timeout=20)
            assert bulk.process_one(store, client=client, job_id=job_id) == 'busy'
            with lock: active -= 1
            return response
        client.chat.completions.create.side_effect = generate
        return client
    monkeypatch.setattr(bulk, 'create_client', create)
    ordinary = Mock(); monkeypatch.setattr('pipeline.run_pipeline', ordinary)
    assert worker.run_worker(store, fast, job_id=job_id, concurrency=32) == 'completed'
    assert len(calls) == len(set(calls)) == 65 and maximum == 32
    assert state(store, job_id)['counts'] == {'succeeded': 66}
    ordinary.assert_not_called()
    with store.session() as db:
        row = db.get(Article, done)
        assert (row.ai_content, row.revision, row.generated_at) == saved
        assert all(i.attempts == 1 for i in db.query(UpdateItem).filter_by(job_id=job_id))
    assert worker.run_worker(store, fast, job_id=job_id, concurrency=32) == 'completed'
    assert len(calls) == 65


@pytest.mark.parametrize('command', ['pause', 'cancel'])
def test_control_drains_started_calls_without_issuing_more(store, article, generated, monkeypatch, fast, command):
    job_id = setup_job(store, article, 10)
    barrier = threading.Barrier(4); released = threading.Event()
    lock = threading.Lock(); calls = 0
    def create():
        client = mock_client(generated); response = client.chat.completions.create.return_value
        def generate(**kwargs):
            nonlocal calls
            with lock: calls += 1; index = calls
            barrier.wait(timeout=10)
            if index == 1:
                action(store, job_id, command); released.set()
            else: assert released.wait(10)
            return response
        client.chat.completions.create.side_effect = generate
        return client
    monkeypatch.setattr(bulk, 'create_client', create)
    result = worker.run_worker(store, fast, job_id=job_id, concurrency=4)
    assert result == ('paused' if command == 'pause' else 'cancelled')
    assert calls == 4
    assert state(store, job_id)['counts'] == {'succeeded': 4, 'pending' if command == 'pause' else 'cancelled': 6}
    assert state(store, job_id)['active_article_ids'] == []


@pytest.mark.parametrize('quota', [True, False])
def test_peer_success_does_not_erase_provider_pause_or_backoff(store, article, generated, monkeypatch, fast, quota):
    job_id = setup_job(store, article, 5)
    barrier = threading.Barrier(2); lock = threading.Lock(); calls = 0
    expected = 'paused' if quota else 'waiting'
    def create():
        client = mock_client(generated); response = client.chat.completions.create.return_value
        def generate(**kwargs):
            nonlocal calls
            with lock: calls += 1; index = calls
            barrier.wait(timeout=10)
            if index == 1:
                raise RateLimitError('secret', response=httpx.Response(429, request=httpx.Request('POST','https://api.openai.com')),
                                     body={'code': 'insufficient_quota' if quota else 'rate_limit_exceeded'})
            until = time.monotonic() + 10
            while state(store, job_id)['status'] != expected and time.monotonic() < until: time.sleep(.01)
            assert state(store, job_id)['status'] == expected
            return response
        client.chat.completions.create.side_effect = generate
        return client
    monkeypatch.setattr(bulk, 'create_client', create)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(worker.run_worker, store, fast, job_id=job_id, concurrency=2)
        until = time.monotonic() + 15
        while state(store, job_id)['counts'].get('succeeded',0) != 1 and time.monotonic() < until: time.sleep(.01)
        data = state(store, job_id)
        assert data['status'] == expected and data['last_error'] and 'secret' not in data['last_error']
        assert data['counts'] == {'pending':4,'succeeded':1}
        assert bool(data['next_attempt_at']) == (not quota)
        if not quota: action(store, job_id, 'pause')
        assert future.result(timeout=10) == 'paused'
    assert calls == 2


def test_atomic_rollback_and_parallel_recovery(store, article, generated, monkeypatch, fast):
    job_id = setup_job(store, article, 2)
    original = bulk.apply_generated
    def fail(*args): original(*args); raise RuntimeError('before commit')
    monkeypatch.setattr(bulk, 'apply_generated', fail)
    monkeypatch.setattr(bulk, 'create_client', lambda: mock_client(generated))
    assert worker.run_worker(store, fast, job_id=job_id, concurrency=2) == 'paused'
    with store.session() as db:
        assert all(a.ai_content is None for a in db.query(Article))
        assert all(i.status == 'pending' for i in db.query(UpdateItem))
        item = db.query(UpdateItem).first(); item.status = 'running'; item.attempts = 1
        db.commit()
    monkeypatch.setattr(bulk, 'apply_generated', original)
    action(store, job_id, 'resume')
    assert worker.run_worker(store, fast, job_id=job_id, concurrency=2) == 'completed'
    assert state(store, job_id)['counts'] == {'succeeded':2}


def test_parallel_respects_revision_conflicts(store, article, generated, monkeypatch, fast):
    job_id = setup_job(store, article, 2)
    def create():
        client = mock_client(generated); response = client.chat.completions.create.return_value
        def generate(**kwargs):
            if json.loads(kwargs['messages'][1]['content'])['original_title'] == 'Imaging and cognition':
                with store.session() as db:
                    row = db.get(Article, article); row.manual_edit = True; row.revision += 1; db.commit()
            return response
        client.chat.completions.create.side_effect = generate
        return client
    monkeypatch.setattr(bulk, 'create_client', create)
    assert worker.run_worker(store, fast, job_id=job_id, concurrency=2) == 'completed'
    assert state(store, job_id)['counts'] == {'skipped':1,'succeeded':1}
    with store.session() as db: assert db.get(Article, article).ai_content is None


def test_pacing_serializes_start_times(monkeypatch):
    import pacing
    now = [0.0]; waits = []
    monkeypatch.setattr(pacing.time, 'monotonic', lambda: now[0])
    def sleep(delay): waits.append(delay); now[0] += delay
    monkeypatch.setattr(pacing.time, 'sleep', sleep)
    gate = StartGate(.4)
    for _ in range(4): gate.wait()
    assert waits == pytest.approx([.4,.4,.4])
    assert now[0] == pytest.approx(1.2)


def test_sitemap_build_keeps_dirty_when_peer_commits(store, article, generated, monkeypatch, tmp_path):
    job_id = setup_job(store, article, 1)
    bulk.process_one(store, client=mock_client(generated))
    from timeutils import utcnow
    def build(*args):
        with store.session() as db:
            db.get(UpdateJob, job_id).updated_at = utcnow(); db.commit()
    monkeypatch.setattr(bulk, 'build_sitemaps', build)
    bulk.flush_sitemaps(store, Settings.from_env())
    with store.session() as db: assert db.get(UpdateJob, job_id).sitemap_dirty
    monkeypatch.setattr(bulk, 'build_sitemaps', Mock())
    bulk.flush_sitemaps(store, Settings.from_env())
    with store.session() as db: assert not db.get(UpdateJob, job_id).sitemap_dirty


def test_parallel_options_and_exclusive_owner(store, article, fast):
    job_id = setup_job(store, article, 1)
    for kw in ({'concurrency':33}, {'concurrency':2}, {'concurrency':2,'job_id':job_id,'once':True}):
        with pytest.raises(ValueError): worker.run_worker(store, fast, **kw)
    with pipeline_lock(store.path.with_suffix('.worker.lock')):
        with pytest.raises(AlreadyRunning): worker.run_worker(store, fast, job_id=job_id, concurrency=2)


@pytest.mark.parametrize('source',['PubMed','arXiv'])
def test_source_prefetch_batches_without_writes_and_refresh_uses_cache(store, article, monkeypatch, source):
    import source_refresh
    job_id = setup_job(store, article, 3)
    with store.session() as db:
        for row in db.query(Article):
            row.source=source; row.source_id=str(row.id); row.source_record=None
        db.commit()
        before = [(r.id,r.title,r.revision,r.source_record) for r in db.query(Article).order_by(Article.id)]
    records = [dict(source=source,source_id=str(i),title=f'Refreshed {i}',abstract='Source',source_parser_version=2) for i,_,_,_ in before]
    get = Mock(return_value=Mock(content=b'xml')); monkeypatch.setattr(source_refresh.requests,'get',get)
    monkeypatch.setattr('fetch_pubmed.parse_pubmed',lambda _:records)
    monkeypatch.setattr('fetch_arxiv.parse_arxiv',lambda _:(records,len(records)))
    cache = source_refresh.prefetch_sources(store,job_id,{},2)
    assert len(cache)==3 and get.call_count==1
    assert len(get.call_args.kwargs['params']['id' if source=='PubMed' else 'id_list'].split(','))==3
    if source=='arXiv': assert get.call_args.kwargs['params']['max_results']==3
    assert source_refresh.prefetch_sources(store,job_id,cache,2) is cache
    assert get.call_count==1
    with store.session() as db:
        assert [(r.id,r.title,r.revision,r.source_record) for r in db.query(Article).order_by(Article.id)]==before
    source_refresh.refresh_source(article,store,queue_generation=False,prefetched_record=cache[article])
    assert get.call_count==1
    with store.session() as db:
        row=db.get(Article,article)
        assert row.title==f'Refreshed {article}' and row.ai_status=='ready'


@pytest.mark.parametrize('source', ['PubMed', 'arXiv'])
def test_empty_prefetched_record_never_refetches_or_calls_model(store, article, monkeypatch, source):
    import source_refresh
    job_id = setup_job(store, article, 1)
    with store.session() as db:
        row = db.get(Article, article)
        row.source = source; row.source_id = str(article); row.source_record = None
        original = row.summary
        db.commit()
    records = [dict(source=source, source_id=str(article), title='No abstract', abstract='')]
    get = Mock(return_value=Mock(content=b'xml'))
    monkeypatch.setattr(source_refresh.requests, 'get', get)
    monkeypatch.setattr(source_refresh, 'SOURCE_GATES', {source: Mock()})
    monkeypatch.setattr('fetch_pubmed.parse_pubmed', lambda _: records)
    monkeypatch.setattr('fetch_arxiv.parse_arxiv', lambda _: (records, 1))
    model = Mock(); monkeypatch.setattr(bulk, 'create_client', model)
    cache = {}
    for _ in range(3):
        cache = source_refresh.prefetch_sources(store, job_id, cache, 1)
        assert bulk._process_locked(store, Settings.from_env(), None, job_id,
                                    recover=False, source_records=cache) == 'content_error'
    assert get.call_count == 1
    model.assert_not_called()
    with store.session() as db:
        assert db.get(UpdateItem, (job_id, article)).status == 'failed'
        assert db.get(Article, article).summary == original
        assert db.get(Article, article).topic_pending


def test_prefetch_network_failure_backoff_without_model_calls(store, article, monkeypatch, fast):
    import source_refresh,requests
    job_id=setup_job(store,article,1)
    with store.session() as db:
        db.get(Article,article).source_record=None;db.commit()
    monkeypatch.setattr(source_refresh.requests,'get',Mock(side_effect=requests.ConnectionError('secret')))
    model=Mock();monkeypatch.setattr(bulk,'create_client',model)
    with ThreadPoolExecutor(1) as pool:
        future=pool.submit(worker.run_worker,store,fast,job_id=job_id,concurrency=2)
        deadline=time.monotonic()+10
        while state(store,job_id)['status']!='waiting' and time.monotonic()<deadline:time.sleep(.01)
        assert state(store,job_id)['counts']=={'pending':1}
        assert state(store,job_id)['last_error']=='SourceUnavailableError'
        action(store,job_id,'pause')
        assert future.result(timeout=10)=='paused'
    model.assert_not_called()
    with store.session() as db:assert db.get(UpdateItem,(job_id,article)).attempts==0


def test_source_cooldown_honors_header_and_never_shortens_peer_deadline(store,article):
    from source_refresh import source_retry_after
    from timeutils import utcnow
    from datetime import timedelta
    from email.utils import format_datetime
    import requests
    response=requests.Response();response.status_code=429
    assert source_retry_after(response)==180
    response.headers['Retry-After']='600'
    assert source_retry_after(response)==600
    response.headers['Retry-After']=format_datetime(utcnow()+timedelta(seconds=600))
    assert 598<=source_retry_after(response)<=600
    job_id=setup_job(store,article,1)
    bulk._provider_failure(store,job_id,article,'SourceUnavailableError',retry_after=600)
    first=state(store,job_id)['next_attempt_at']
    assert first>=utcnow()+timedelta(seconds=598)
    bulk._provider_failure(store,job_id,article,'SourceUnavailableError',retry_after=1)
    assert state(store,job_id)['next_attempt_at']==first
