import json
import pytest
from conftest import mock_client
from database import Article, Category, UpdateItem, UpdateJob
from config import Settings
from summarize_articles import generate_content, InvalidSummaryError, summarize_batch
import bulk
from tools.update_topic_scopes import update_scopes, LEGACY
from topics import DEFINITIONS


@pytest.mark.parametrize('defect', ['length', 'refusal', 'schema'])
def test_failed_response_usage_and_safe_details_survive_bulk_retry(store, article, generated, defect):
    with store.session() as db:
        job_id = bulk.create_job(db, 1, 'usage-on-failure').id
    body = dict(generated, methods=['secret-untrusted-payload']) if defect == 'schema' else generated
    client = mock_client(body, finish='length' if defect == 'length' else 'stop',
                         refusal='secret-untrusted-refusal' if defect == 'refusal' else None)
    assert bulk.process_one(store, client=client) == 'content_error'
    client.chat.completions.create.assert_called_once()
    with store.session() as db:
        data = bulk.job_data(db, db.get(UpdateJob, job_id))
        item = db.get(UpdateItem, (job_id, article))
        assert data['input_tokens'] == 200 and data['output_tokens'] == 100
        assert item.status == 'pending' and item.attempts == 1
        assert 'secret' not in item.last_error and 'InvalidSummaryError:' in item.last_error
        assert ('finish=length' in item.last_error) == (defect == 'length')
        assert ('refused=True' in item.last_error) == (defect == 'refusal')
        assert db.get(Article, article).content_version == 0
    assert bulk.process_one(store, client=mock_client(generated)) == 'processed'
    with store.session() as db:
        data = bulk.job_data(db, db.get(UpdateJob, job_id))
        assert data['counts'] == {'succeeded': 1}
        assert data['input_tokens'] == 400 and data['output_tokens'] == 200


def test_normal_generation_accounts_rejected_response_without_saving(store, article, generated):
    with store.session() as db:
        db.get(Article, article).ai_status = 'pending'; db.commit()
    result = summarize_batch(store, client=mock_client(generated, finish='length'))
    assert result['failed'] == 1 and result['generated'] == 0
    assert result['input_tokens'] == 200 and result['output_tokens'] == 100
    with store.session() as db:
        assert 'finish=length' in db.get(Article, article).last_error
        assert db.get(Article, article).ai_content is None


def test_default_budget_has_headroom_and_respects_explicit_configuration(monkeypatch, generated):
    monkeypatch.delenv('MAX_OUTPUT_TOKENS', raising=False)
    monkeypatch.delenv('OPENAI_MODEL', raising=False)
    assert Settings.from_env().model == 'gpt-6-luna'
    assert Settings.from_env().max_output_tokens == 8000
    client = mock_client(generated)
    generate_content('Title', 'Abstract', client)
    assert client.chat.completions.create.call_args.kwargs['model'] == 'gpt-6-luna'
    assert client.chat.completions.create.call_args.kwargs['max_completion_tokens'] == 8000
    client.chat.completions.create.assert_called_once()
    monkeypatch.setenv('MAX_OUTPUT_TOKENS', '2500')
    assert Settings.from_env().max_output_tokens == 2500
    monkeypatch.setenv('OPENAI_MODEL', 'gpt-6-sol')
    assert Settings.from_env().model == 'gpt-6-sol'


def test_scope_upgrade_preserves_custom_definitions_articles_and_is_idempotent(store, article):
    with store.session() as db:
        c = Category(name='neurodegenerative', display_name='Neurodegenerative',
                     search_queries='custom query', scope_definition=LEGACY['neurodegenerative'])
        db.add(c); db.commit(); category_id = c.id
    assert len(update_scopes(store)) == 1
    with store.session() as db:
        assert db.get(Category, category_id).scope_definition == LEGACY['neurodegenerative']
    assert len(update_scopes(store, apply=True)) == 1
    assert update_scopes(store, apply=True) == []
    with store.session() as db:
        c = db.get(Category, category_id)
        assert c.scope_definition == DEFINITIONS['neurodegenerative'] and c.search_queries == 'custom query'
        assert db.get(Article, article).content_version == 0
        c.scope_definition = 'Owner-defined custom scope'; db.commit()
    assert update_scopes(store, apply=True) == []
    with store.session() as db:
        bulk.create_job(db, 1, 'active-scope-guard')
    with pytest.raises(bulk.JobConflict): update_scopes(store, apply=True)
