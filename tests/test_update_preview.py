from unittest.mock import Mock

import bulk
from database import Article, Category, UpdateJob, UpdateItem
from conftest import mock_client


def add_candidate(store, **changes):
    with store.session() as db:
        values = dict(title='Another paper', abstract='Usable source text', source='PubMed', source_record='{}')
        values.update(changes)
        row = Article(**values); db.add(row); db.commit()
        return row.id


def failed_job(store, article):
    with store.session() as db:
        job = bulk.create_job(db, 1, 'original-failed-job')
        item = db.get(UpdateItem, (job.id, article))
        item.status = 'failed'; item.attempts = 3; item.last_error = 'TestFailure'; item.input_tokens = 123
        job.status = 'completed'; db.commit()
        return job.id


def test_preview_excludes_protection_and_pages_exact_membership(admin, store, article, monkeypatch):
    generate = Mock(); monkeypatch.setattr(bulk, 'generate_content', generate)
    for _ in range(51): add_candidate(store)
    protected = add_candidate(store, manual_edit=True)
    hidden = add_candidate(store, is_hidden=True)
    first = admin.get('/api/admin/updates/preview?count=52').json()
    second = admin.get('/api/admin/updates/preview?count=52&offset=50').json()
    assert first['selection_token'] == second['selection_token']
    ids = [r['id'] for r in first['results'] + second['results']]
    assert len(ids) == len(set(ids)) == 52 and ids == sorted(ids, reverse=True)
    assert protected not in ids and hidden not in ids
    assert first['excluded'] == {'hidden':1, 'protected':1}
    with store.session() as db: assert db.query(UpdateJob).count() == 0
    response = admin.post('/api/admin/updates', json=dict(count=52, request_key='preview-exact-selection', selection_token=first['selection_token']))
    assert response.status_code == 202
    with store.session() as db:
        assert [i.article_id for i in db.query(UpdateItem).order_by(UpdateItem.position)] == ids
    generate.assert_not_called()


def test_submission_requires_preview_and_rejects_new_membership(admin, store, article):
    body = dict(count=1, request_key='preview-required')
    assert admin.post('/api/admin/updates', json=body).status_code == 409
    token = admin.get('/api/admin/updates/preview?count=1').json()['selection_token']
    add_candidate(store)
    assert admin.post('/api/admin/updates', json=dict(body, selection_token=token)).status_code == 409
    with store.session() as db: assert db.query(UpdateJob).count() == 0


def test_preview_detects_edits_policy_and_loss_of_eligibility(admin, store, article):
    for change in ['revision','policy','hidden']:
        token = admin.get('/api/admin/updates/preview?count=1').json()['selection_token']
        with store.session() as db:
            if change == 'revision': db.get(Article, article).revision += 1
            elif change == 'policy': db.query(Category).one().scope_definition = 'A changed topic scope'
            else: db.get(Article, article).is_hidden = True
            db.commit()
        result = admin.post('/api/admin/updates', json=dict(count=1, request_key='stale-'+change+'-selection', selection_token=token))
        assert result.status_code == 409
    with store.session() as db: assert db.query(UpdateJob).count() == 0


def test_retry_keeps_original_history_and_runs_selected_items_once(admin, store, article, generated):
    original = failed_job(store, article)
    before = admin.get(f'/api/admin/updates/{original}/items').json()
    assert before['results'][0]['retry_eligible']
    preview = admin.post(f'/api/admin/updates/{original}/retry-preview', json={'article_ids':[article]})
    assert preview.status_code == 200
    body = dict(article_ids=[article], selection_token=preview.json()['selection_token'], request_key='retry-selected-failure')
    response = admin.post(f'/api/admin/updates/{original}/retry', json=body)
    assert response.status_code == 202
    retry = response.json()['id']; assert retry != original
    assert response.json()['filters']['retries_job_id'] == original
    again = admin.post(f'/api/admin/updates/{original}/retry', json=body)
    assert again.status_code == 202 and again.json()['id'] == retry
    assert admin.get(f'/api/admin/updates/{original}/items').json() == before
    model = mock_client(generated)
    assert bulk.process_one(store, client=model, job_id=retry) == 'processed'
    assert model.chat.completions.create.call_count == 1
    with store.session() as db:
        old = db.get(UpdateItem,(original,article)); new = db.get(UpdateItem,(retry,article))
        assert (old.status,old.attempts,old.last_error,old.input_tokens) == ('failed',3,'TestFailure',123)
        assert new.status == 'succeeded' and new.attempts == 1
    # Lost responses can be retried even after the selected article became current.
    assert admin.post(f'/api/admin/updates/{original}/retry', json=body).json()['id'] == retry


def test_retry_refuses_protected_stale_and_nonfailed_items(admin, store, article):
    original = failed_job(store, article)
    url = f'/api/admin/updates/{original}'
    token = admin.post(url+'/retry-preview', json={'article_ids':[article]}).json()['selection_token']
    with store.session() as db:
        db.get(Article,article).manual_edit = True; db.commit()
    assert admin.post(url+'/retry',json=dict(article_ids=[article],selection_token=token,request_key='protected-retry')).status_code == 409
    assert admin.post(url+'/retry-preview',json={'article_ids':[article]}).status_code == 409
    with store.session() as db:
        db.get(Article,article).manual_edit = False
        db.get(UpdateItem,(original,article)).status = 'succeeded'; db.commit()
    assert admin.post(url+'/retry-preview',json={'article_ids':[article]}).status_code == 409
    assert admin.post(url+'/retry-preview',json={'article_ids':[article,article]}).status_code == 422
    assert admin.post(url+'/retry-preview',json={'article_ids':[]}).status_code == 422
    with store.session() as db: assert db.query(UpdateJob).count() == 1


def test_retry_does_not_bypass_active_job_or_reuse_request_key(admin, store, article):
    original = failed_job(store,article)
    token = admin.post(f'/api/admin/updates/{original}/retry-preview',json={'article_ids':[article]}).json()['selection_token']
    with store.session() as db: job = bulk.create_job(db,1,'different-active-job')
    response = admin.post(f'/api/admin/updates/{original}/retry',json=dict(article_ids=[article],selection_token=token,request_key='new-retry-key'))
    assert response.status_code == 409
    assert admin.post(f'/api/admin/updates/{job.id}/retry-preview',json={'article_ids':[article]}).status_code == 409
    assert admin.post(f'/api/admin/updates/{original}/retry',json=dict(article_ids=[article],selection_token=token,request_key='different-active-job')).status_code == 409


def test_retry_copies_only_selected_failures_in_original_order(admin, store, article):
    second = add_candidate(store); third = add_candidate(store)
    with store.session() as db:
        original = bulk.create_job(db,3,'three-original-items'); original.status = 'completed'
        for item in db.query(UpdateItem): item.status = 'failed'
        db.commit(); job_id = original.id
    ids = [article,third]
    preview = admin.post(f'/api/admin/updates/{job_id}/retry-preview',json={'article_ids':ids}).json()
    assert [row['id'] for row in preview['results']] == [third,article]
    result = admin.post(f'/api/admin/updates/{job_id}/retry',json=dict(article_ids=ids,selection_token=preview['selection_token'],request_key='only-selected-failures'))
    assert result.status_code == 202 and result.json()['total'] == 2
    with store.session() as db:
        assert [item.article_id for item in db.query(UpdateItem).filter_by(job_id=result.json()['id']).order_by(UpdateItem.position)] == [third,article]
        assert db.get(UpdateItem,(job_id,second)).status == 'failed'


def test_retry_preview_rejects_changed_prompt(admin, store, article, monkeypatch):
    original = failed_job(store,article)
    token = admin.post(f'/api/admin/updates/{original}/retry-preview',json={'article_ids':[article]}).json()['selection_token']
    monkeypatch.setattr(bulk,'PROMPT_VERSION','a-new-prompt')
    assert admin.post(f'/api/admin/updates/{original}/retry',json=dict(article_ids=[article],selection_token=token,request_key='stale-prompt-retry')).status_code == 409
    with store.session() as db: assert db.query(UpdateJob).count() == 1


def test_preview_and_retry_require_admin_and_csrf(client, admin, article, store):
    original = failed_job(store,article)
    admin.headers.pop('X-CSRF-Token')
    assert admin.post(f'/api/admin/updates/{original}/retry-preview',json={'article_ids':[article]}).status_code == 403
    admin.cookies.clear()
    assert admin.get('/api/admin/updates/preview?count=1').status_code == 401
    assert admin.post(f'/api/admin/updates/{original}/retry',json=dict(article_ids=[article],selection_token='0'*64,request_key='unauthorized-key')).status_code == 401
