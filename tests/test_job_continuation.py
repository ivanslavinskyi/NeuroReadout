import json
import pytest
from database import Article, UpdateJob, UpdateItem
from bulk import create_job, continue_remaining_job, candidates, JobConflict, corpus_status
from content import CONTENT_VERSION, PROMPT_VERSION, indexable
from topics import policy, policy_version
from queries import article_query, Filters
from conftest import mock_client
from summarize_articles import summarize_article


def prepare(store, article, generated):
    with store.session() as db:
        old = create_job(db, 1, 'old-sol', model='gpt-6-sol')
        old.prompt_version = '6.8'; old.status = 'paused'
        # Keep a successful Sol row and add it to history before the pending row.
        row = Article(title='Completed Sol article', abstract='Source', summary=generated['summary'],
            ai_content=json.dumps(generated), ai_status='ready', content_version=CONTENT_VERSION,
            topic_policy_version=policy_version(policy(db)), prompt_version='6.8', ai_model='gpt-6-sol')
        db.add(row); db.flush()
        old.total = 2
        db.get(UpdateItem, (old.id, article)).position = 1
        db.add(UpdateItem(job_id=old.id, article_id=row.id, position=0, status='succeeded',input_tokens=200,output_tokens=100))
        db.commit()
        return old.id, row.id


def test_exact_atomic_continuation_preserves_success_and_is_idempotent(store, article, generated):
    old_id, saved_id = prepare(store, article, generated)
    with store.session() as db:
        saved = db.get(Article, saved_id)
        before = {c.name:getattr(saved,c.name) for c in Article.__table__.columns}
        new = continue_remaining_job(db, old_id, 'luna-continuation')
        assert new.total == 1 and new.model == 'gpt-6-luna' and new.prompt_version == PROMPT_VERSION
        assert json.loads(new.filters)['continues_job_id'] == old_id
        assert db.get(UpdateJob, old_id).status == 'cancelled'
        assert db.get(UpdateJob, old_id).model == 'gpt-6-sol'
        assert db.get(UpdateItem, (old_id,saved_id)).status == 'succeeded'
        assert db.get(UpdateItem, (old_id,saved_id)).input_tokens == 200
        assert db.get(UpdateItem, (old_id,article)).status == 'cancelled'
        assert [i.article_id for i in db.query(UpdateItem).filter_by(job_id=new.id)] == [article]
        assert {c.name:getattr(db.get(Article,saved_id),c.name) for c in Article.__table__.columns} == before
        new_id = new.id
    with store.session() as db:
        assert continue_remaining_job(db, old_id, 'luna-continuation').id == new_id
        assert db.query(UpdateJob).count() == 2


@pytest.mark.parametrize('bad_state', ['running','queued','empty','inflight'])
def test_unsafe_transfer_leaves_original_job_intact(store, article, generated, bad_state):
    old_id, saved_id = prepare(store, article, generated)
    with store.session() as db:
        if bad_state in ('running','queued'):
            db.get(UpdateJob,old_id).status=bad_state
        else:
            db.get(UpdateItem,(old_id,article)).status='running' if bad_state=='inflight' else 'failed'
        db.commit()
    with store.session() as db:
        with pytest.raises(JobConflict): continue_remaining_job(db,old_id,'invalid')
    with store.session() as db:
        assert db.query(UpdateJob).count()==1
        assert db.get(UpdateItem,(old_id,saved_id)).status=='succeeded'


def test_transfer_failure_rolls_back_cancellation(store, article, generated, monkeypatch):
    old_id, _ = prepare(store,article,generated)
    with store.session() as db:
        monkeypatch.setattr(db, 'commit', lambda: (_ for _ in ()).throw(RuntimeError('disk failure')))
        with pytest.raises(RuntimeError): continue_remaining_job(db,old_id,'failed-transfer')
    with store.session() as db:
        assert db.query(UpdateJob).count()==1
        assert db.get(UpdateJob,old_id).status=='paused'
        assert db.get(UpdateItem,(old_id,article)).status=='pending'


@pytest.mark.parametrize('model', ['gpt-6-sol','gpt-6-luna'])
def test_previous_prompt_and_model_do_not_make_current_content_stale(client, store, article, generated, model):
    with store.session() as db:
        row=db.get(Article,article)
        row.ai_content=json.dumps(generated); row.content_version=CONTENT_VERSION
        row.topic_policy_version=policy_version(policy(db)); row.prompt_version='6.8'; row.ai_model=model
        db.commit()
        assert candidates(db).count()==0
        assert corpus_status(db)['updated']==1
        assert indexable(row)
        assert article_query(db,Filters()).count()==1
    assert client.get(f'/api/articles/{article}').status_code==200
    request=mock_client(generated)
    assert not summarize_article(article,request,store)[0]
    request.chat.completions.create.assert_not_called()
