import json
from dataclasses import replace
from unittest.mock import Mock
import pytest
from pydantic import ValidationError
from openai import APIConnectionError, RateLimitError
import httpx
import bulk
from database import Article, UpdateJob, UpdateItem
from content import ArticleContent, CONTENT_VERSION, PROMPT_VERSION
from conftest import mock_client
from config import Settings
from summarize_articles import summarize_batch
from locking import pipeline_lock


def job(store, count=1, key='test-request-0001'):
    with store.session() as db: return bulk.create_job(db,count,key).id


def read_job(store,id):
    with store.session() as db:return bulk.job_data(db,db.get(UpdateJob,id))


def control(store,id,action):
    with store.session() as db:return bulk.control_job(db,id,action).status


def test_job_submission_is_durable_idempotent_and_does_not_generate(admin,store,article,monkeypatch):
    generate=Mock();monkeypatch.setattr(bulk,'generate_content',generate)
    body={'count':1,'request_key':'same-request-key','selection_token':admin.get('/api/admin/updates/preview?count=1').json()['selection_token']}
    a=admin.post('/api/admin/updates',json=body);b=admin.post('/api/admin/updates',json=body)
    assert a.status_code==b.status_code==202 and a.json()['id']==b.json()['id']
    assert admin.post('/api/admin/updates',json=dict(body,request_key='another-request-key')).status_code==409
    generate.assert_not_called()
    stats=admin.get('/api/admin/updates').json()
    assert stats['corpus']['remaining']==1 and stats['eligible']==1 and not stats['worker_online']
    assert a.json()['total']==1


def test_success_commits_article_and_item_once(store,article,generated):
    id=job(store);client=mock_client(generated)
    assert bulk.process_one(store,client=client)=='processed'
    data=read_job(store,id)
    assert data['status']=='completed' and data['counts']=={'succeeded':1} and data['input_tokens']==200
    with store.session() as db:
        row=db.get(Article,article)
        assert row.content_version==CONTENT_VERSION and row.prompt_version==PROMPT_VERSION
        assert json.loads(row.previous_metadata)['content_version']==0
        assert bulk.corpus_status(db)['remaining']==0
    assert bulk.process_one(store,client=client)=='idle'
    client.chat.completions.create.assert_called_once()


def test_pause_resume_cancel_and_fixed_membership(store,article,generated):
    id=job(store)
    with store.session() as db:db.add(Article(title='Arrived later',abstract='New',source_record='{}',summary='Old'));db.commit()
    assert control(store,id,'pause')=='paused'
    client=mock_client(generated);assert bulk.process_one(store,client=client)=='idle'
    client.chat.completions.create.assert_not_called()
    assert control(store,id,'resume')=='queued'
    assert control(store,id,'cancel')=='cancelled'
    data=read_job(store,id);assert data['total']==1 and data['counts']=={'cancelled':1}


def test_pause_during_call_saves_current_result_only(store,article,generated):
    with store.session() as db:db.add(Article(title='Second',abstract='Abstract',summary='Old',source_record='{}'));db.commit()
    id=job(store,2);client=mock_client(generated);response=client.chat.completions.create.return_value
    def pause(**kwargs):control(store,id,'pause');return response
    client.chat.completions.create.side_effect=pause
    bulk.process_one(store,client=client)
    assert read_job(store,id)['status']=='paused' and read_job(store,id)['processed']==1
    bulk.process_one(store,client=client);client.chat.completions.create.assert_called_once()


def test_cancel_during_call_finishes_one_and_cancels_remaining(store,article,generated):
    with store.session() as db:db.add(Article(title='Second',abstract='Abstract',summary='Old',source_record='{}'));db.commit()
    id=job(store,2);client=mock_client(generated);response=client.chat.completions.create.return_value
    def cancel(**kwargs):control(store,id,'cancel');return response
    client.chat.completions.create.side_effect=cancel;bulk.process_one(store,client=client)
    data=read_job(store,id);assert data['status']=='cancelled' and data['counts']=={'cancelled':1,'succeeded':1}


def test_crash_recovers_unfinished_item(store,article,generated):
    id=job(store);client=mock_client(generated);client.chat.completions.create.side_effect=KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):bulk.process_one(store,client=client)
    assert read_job(store,id)['counts']=={'running':1}
    with store.session() as db:assert db.get(Article,article).content_version==0
    bulk.process_one(store,client=mock_client(generated))
    assert read_job(store,id)['counts']=={'succeeded':1}


def test_transaction_failure_never_half_updates_content(store,article,generated,monkeypatch):
    id=job(store)
    original=bulk.apply_generated
    def fail(*args):original(*args);raise RuntimeError('Fail before transaction commit')
    monkeypatch.setattr(bulk,'apply_generated',fail)
    bulk.process_one(store,client=mock_client(generated))
    with store.session() as db:assert db.get(Article,article).content_version==0 and db.get(Article,article).ai_content is None
    assert read_job(store,id)['status']=='paused' and read_job(store,id)['counts']=={'pending':1}


def test_provider_failure_waits_without_exhausting_content_attempts(store,article,generated):
    id=job(store);client=mock_client(generated)
    client.chat.completions.create.side_effect=APIConnectionError(request=httpx.Request('POST','https://api.openai.com'))
    assert bulk.process_one(store,client=client)=='waiting'
    assert read_job(store,id)['status']=='waiting'
    with store.session() as db:assert db.get(UpdateItem,(id,article)).attempts==0
    assert bulk.process_one(store,client=client)=='waiting'
    client.chat.completions.create.assert_called_once()
    control(store,id,'resume');bulk.process_one(store,client=mock_client(generated))
    assert read_job(store,id)['status']=='completed'


@pytest.mark.parametrize('body', [
    {'type': 'insufficient_quota', 'code': 'credit_balance_exhausted'},
    {'error': {'type': 'insufficient_quota', 'code': 'credit_balance_exhausted'}},
    {'type': 'insufficient_quota', 'code': 'insufficient_quota'},
])
def test_exhausted_quota_pauses_preserves_content_and_resumes_same_item(store,article,generated,body):
    id=job(store);client=mock_client(generated)
    response=httpx.Response(429, request=httpx.Request('POST','https://api.openai.com'))
    client.chat.completions.create.side_effect=RateLimitError('secret-provider-payload',response=response,body=body)
    assert bulk.process_one(store,client=client)=='paused'
    data=read_job(store,id)
    assert data['status']=='paused' and data['counts']=={'pending':1}
    assert data['next_attempt_at'] is None and 'exhausted' in data['last_error']
    assert 'secret' not in data['last_error'] and 'resume' in data['last_error']
    with store.session() as db:
        item=db.get(UpdateItem,(id,article));row=db.get(Article,article)
        assert item.attempts==0 and item.last_error==data['last_error']
        assert row.content_version==0 and row.summary=='Researchers observed an association in 40 adults.'
    assert bulk.process_one(store,client=client)=='idle'
    client.chat.completions.create.assert_called_once()
    control(store,id,'resume')
    assert bulk.process_one(store,client=mock_client(generated))=='processed'
    assert read_job(store,id)['counts']=={'succeeded':1}


def test_transient_rate_limit_keeps_bounded_backoff(store,article,generated):
    id=job(store);client=mock_client(generated)
    response=httpx.Response(429, request=httpx.Request('POST','https://api.openai.com'))
    client.chat.completions.create.side_effect=RateLimitError('secret',response=response,
        body={'type':'tokens','code':'rate_limit_exceeded','message':'secret'})
    for attempt in range(3):
        with store.session() as db:
            db.get(UpdateJob,id).next_attempt_at=None;db.commit()
        expected='paused' if attempt==2 else 'waiting'
        assert bulk.process_one(store,client=client)==expected
        data=read_job(store,id)
        assert data['status']==expected and data['last_error']=='RateLimitError'
        assert (data['next_attempt_at'] is None)==(expected=='paused')
    with store.session() as db:assert db.get(UpdateItem,(id,article)).attempts==0


def test_normal_generation_stops_on_quota_without_marking_content_defective(store,article,generated):
    with store.session() as db:
        db.get(Article,article).ai_status='pending'
        db.add(Article(title='Next paper',abstract='Abstract',source_record='{}',ai_status='pending'))
        db.commit()
    client=mock_client(generated)
    response=httpx.Response(429,request=httpx.Request('POST','https://api.openai.com'))
    client.chat.completions.create.side_effect=RateLimitError('secret-provider-message',response=response,
        body={'type':'insufficient_quota','code':'credit_balance_exhausted'})
    stats=summarize_batch(store,client=client)
    assert stats['generated']==0 and stats['failed']==1
    assert 'credit balance exhausted' in stats['error'] and 'secret' not in stats['error']
    client.chat.completions.create.assert_called_once()
    with store.session() as db:
        row=db.get(Article,article)
        assert row.attempts==0 and row.ai_status=='pending' and row.content_version==0


def test_invalid_content_is_bounded_and_preserves_summary(store,article,generated):
    id=job(store);client=mock_client(dict(generated,methods=['invented_tag']))
    for _ in range(3):assert bulk.process_one(store,client=client)=='content_error'
    assert read_job(store,id)['counts']=={'failed':1}
    with store.session() as db:
        row=db.get(Article,article);assert row.content_version==0 and row.summary=='Researchers observed an association in 40 adults.'


@pytest.mark.parametrize('change',['manual','hidden','source'])
def test_concurrent_edit_wins_and_usage_is_recorded(store,article,generated,change):
    id=job(store);client=mock_client(generated);response=client.chat.completions.create.return_value
    def edit(**kwargs):
        with store.session() as db:
            row=db.get(Article,article);row.revision+=1
            if change=='manual':row.manual_edit=True
            elif change=='hidden':row.is_hidden=True
            else:row.abstract='A changed abstract'
            db.commit()
        return response
    client.chat.completions.create.side_effect=edit;bulk.process_one(store,client=client)
    assert read_job(store,id)['counts']=={'skipped':1} and read_job(store,id)['input_tokens']==200
    with store.session() as db:assert db.get(Article,article).content_version==0


def test_reserved_items_are_not_taken_by_normal_pipeline(store,article,generated):
    job(store)
    with store.session() as db:db.get(Article,article).ai_status='pending';db.commit()
    client=mock_client(generated);assert summarize_batch(store,client=client)['generated']==0
    client.chat.completions.create.assert_not_called()
    with pipeline_lock(store.path.with_suffix('.pipeline.lock')):assert bulk.process_one(store,client=client)=='busy'


def test_changed_contract_pauses_job(store,article,generated):
    id=job(store)
    with store.session() as db:db.get(UpdateJob,id).target_version=1;db.commit()
    client=mock_client(generated);assert bulk.process_one(store,client=client)=='paused'
    client.chat.completions.create.assert_not_called()


def test_rollback_restores_contract_and_counts(admin,store,article,generated):
    id=job(store);bulk.process_one(store,client=mock_client(generated))
    row=admin.get(f'/api/admin/articles/{article}').json()
    result=admin.post(f'/api/admin/articles/{article}/action',json={'revision':row['revision'],'action':'rollback'})
    assert result.status_code==200 and result.json()['content_version']==0
    stats=admin.get('/api/admin/updates').json()['corpus'];assert stats['protected']==1 and stats['remaining']==1 and stats['eligible']==0


def test_facets_are_closed_and_filters_shared(client,store,article,generated):
    for data in [dict(generated,methods=['unknown']),dict(generated,conditions=['als','als']),dict(generated,study_systems=['human','animal','in_vitro','in_silico'])]:
        with pytest.raises(ValidationError):ArticleContent.model_validate(data)
    with store.session() as db:
        row=db.get(Article,article);row.ai_content=json.dumps(generated);row.content_version=CONTENT_VERSION;db.commit()
    assert client.get('/api/articles?method=fmri&study_system=human').json()['total']==1
    assert client.get('/api/articles?condition=als').json()['total']==0
    assert client.get('/api/articles?method=bogus').status_code==422
    assert 'Imaging and cognition' in client.get('/rss.xml?method=fmri').text
    assert '<item>' not in client.get('/rss.xml?method=eeg').text
    page=client.get('/?method=fmri').text
    assert 'noindex,follow' in page and 'method=fmri' in page
    assert client.get('/api/export/json?method=eeg').json()==[]


def test_sitemap_failure_does_not_undo_success(store,article,generated,tmp_path,monkeypatch):
    id=job(store);bulk.process_one(store,client=mock_client(generated))
    monkeypatch.setattr(bulk,'build_sitemaps',Mock(side_effect=OSError('disk')))
    settings=replace(Settings.from_env(),sitemap_dir=tmp_path/'maps')
    bulk.flush_sitemaps(store,settings);bulk.flush_sitemaps(store,settings)
    bulk.build_sitemaps.assert_called_once()
    assert read_job(store,id)['sitemap_error']=='OSError' and read_job(store,id)['counts']=={'succeeded':1}


def test_arbitrary_large_selection_is_not_worker_batch_limit(store):
    with store.session() as db:
        db.add_all(Article(title=f'Paper {i}',abstract='Usable',summary='Old',source_record='{}') for i in range(1001));db.commit()
    id=job(store,1000)
    assert read_job(store,id)['total']==1000 and read_job(store,id)['counts']=={'pending':1000}
    with store.session() as db:assert db.query(Article).filter(Article.content_version==0).count()==1001


def test_unavailable_input_count_and_overlarge_request(admin,store,article):
    with store.session() as db:
        row=db.get(Article,article);row.abstract='';row.manual_metadata=True;db.commit()
    status=admin.get('/api/admin/updates').json()
    assert status['eligible']==0 and status['corpus']['unavailable']==1
    assert admin.post('/api/admin/updates',json={'count':1,'request_key':'not-enough-input'}).status_code==422


def test_cancel_after_source_refresh_does_not_queue_normal_generation(store,article,generated,monkeypatch):
    from ingestion import upsert_article
    id=job(store)
    def refresh(article_id,db_store,queue_generation=True):
        with db_store.session() as db:
            upsert_article(db,dict(source='PubMed',source_id='1234',title='Updated source',abstract='Full source results'),None,queue_generation=queue_generation);db.commit()
        control(store,id,'cancel')
    monkeypatch.setattr(bulk,'refresh_source',refresh)
    client=mock_client(generated);bulk.process_one(store,client=client)
    client.chat.completions.create.assert_not_called()
    with store.session() as db:assert db.get(Article,article).ai_status=='ready'
    assert summarize_batch(store,client=client)['generated']==0


def test_nullable_fields_still_complete_the_contract(store,article,generated):
    from content import RESEARCH_FIELDS
    generated.update({key:None for key in RESEARCH_FIELDS})
    generated.update(study_design=None,study_systems=[],methods=[],conditions=[])
    id=job(store);bulk.process_one(store,client=mock_client(generated))
    with store.session() as db:assert bulk.corpus_status(db)['updated']==1


def test_updates_require_auth_and_csrf(client,article):
    assert client.get('/api/admin/updates').status_code==401
    response=client.post('/api/admin/login',json={'username':'owner','password':'a-long-test-password'},headers={'X-Requested-With':'NeuroReadout'})
    assert response.status_code==200
    assert client.post('/api/admin/updates',json={'count':1,'request_key':'no-csrf-token'}).status_code==403


def test_recovery_finishes_exhausted_paused_job(store, article, generated):
    id = job(store)
    with store.session() as db:
        item = db.get(UpdateItem, (id, article))
        item.status = 'running'; item.attempts = 3
        run = db.get(UpdateJob, id)
        run.status = 'paused'; run.current_article_id = article; run.stage = 'generation'
        db.commit()
    client = mock_client(generated)
    bulk.process_one(store, client=client)
    result = read_job(store, id)
    assert result['status'] == 'completed' and result['counts'] == {'failed': 1}
    assert result['processed'] == result['total'] and result['finished_at']
    client.chat.completions.create.assert_not_called()
    assert job(store, key='retry-after-interrupted-job') != id


def test_resume_rejects_changed_model(admin, store, article):
    id = job(store)
    control(store, id, 'pause')
    with store.session() as db:
        db.get(UpdateJob, id).model = 'different-model'; db.commit()
    response = admin.post(f'/api/admin/updates/{id}', json={'action': 'resume'})
    assert response.status_code == 409
    assert read_job(store, id)['status'] == 'paused'


def test_normal_batch_rechecks_reservations_between_calls(store, article, generated):
    with store.session() as db:
        db.get(Article, article).ai_status = 'pending'
        db.add(Article(title='Second', abstract='Abstract', source_record='{}', ai_status='pending'))
        db.commit()
    client = mock_client(generated)
    response = client.chat.completions.create.return_value
    def reserve(**kwargs):
        if client.chat.completions.create.call_count == 1:
            id = job(store, 2)
            control(store, id, 'pause')
        return response
    client.chat.completions.create.side_effect = reserve
    result = summarize_batch(store, client=client)
    assert result['generated'] == 1
    client.chat.completions.create.assert_called_once()


@pytest.mark.parametrize('error', [None, 'AuthenticationError'])
def test_monitor_distinguishes_manual_pause_from_provider_pause(store, article, error, tmp_path):
    from database import PipelineRun
    from tools.check_status import check_status
    from timeutils import utcnow
    id = job(store)
    control(store, id, 'pause')
    with store.session() as db:
        db.get(UpdateJob, id).last_error = error
        db.add(PipelineRun(status='success', finished_at=utcnow(), detail=json.dumps(
            {'PubMed': {'errors': []}, 'arXiv': {'errors': []}, 'ai': {'error': None}})))
        db.commit()
    from sitemap import build_sitemaps
    build_sitemaps(store, replace(Settings.from_env(), sitemap_dir=tmp_path/'maps'))
    result = check_status(store)
    assert result['bulk_job_status'] == 'paused'
    assert result['healthy'] == (error is None)
    assert bool(result['reasons']) == (error is not None)
