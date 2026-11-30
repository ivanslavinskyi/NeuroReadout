import json
from unittest.mock import Mock
import pytest
from database import Article
from summarize_articles import generate_content, summarize_article, summarize_batch, InvalidSummaryError
from source_refresh import NoUsableSource
from conftest import mock_client

def test_single_strict_json_call(generated):
    client = mock_client(generated)
    result, usage = generate_content('Scientific title', 'Study abstract', client, 'gpt-6-luna')
    assert result.model_dump() == generated
    call = client.chat.completions.create.call_args.kwargs
    assert call['model'] == 'gpt-6-luna'
    assert call['response_format']['json_schema']['strict'] is True
    assert call['response_format']['json_schema']['schema']['additionalProperties'] is False
    assert call['reasoning_effort'] == 'high' and call['store'] is False
    assert 'temperature' not in call and 'max_tokens' not in call
    assert usage == {'input_tokens': 200, 'output_tokens': 100}

@pytest.mark.parametrize('change', ['blank', 'missing', 'extra', 'wrongtype', 'truncated', 'refusal'])
def test_invalid_responses_not_saved(store, article, generated, change):
    with store.session() as db:
        row = db.get(Article, article); row.ai_status = 'pending'; db.commit()
    body = dict(generated)
    if change == 'blank': body['title'] = '  '
    if change == 'missing': del body['summary']
    if change == 'extra': body['fabricated_authors'] = []
    if change == 'wrongtype': body['keywords'] = 'imaging'
    client = mock_client(body, finish='length' if change == 'truncated' else 'stop', refusal='Refused' if change == 'refusal' else None)
    with pytest.raises(ValueError): summarize_article(article, client, store)
    with store.session() as db:
        row = db.get(Article, article)
        assert row.summary == 'Researchers observed an association in 40 adults.'
        assert row.ai_status == 'failed' and row.attempts == 1

@pytest.mark.parametrize('abstract', ['', ' ', None, 'a' * 32001])
def test_invalid_input_never_calls_model(abstract, generated):
    client = mock_client(generated)
    expected = NoUsableSource if not (abstract or '').strip() else InvalidSummaryError
    with pytest.raises(expected): generate_content('Title', abstract, client)
    client.chat.completions.create.assert_not_called()

def test_legacy_and_manual_protection(store, article, generated):
    client = mock_client(generated)
    assert summarize_article(article, client, store)[0] is False
    with store.session() as db:
        row = db.get(Article, article); row.manual_edit = True; row.ai_status = 'pending'; db.commit()
    assert summarize_article(article, client, store)[0] is False
    client.chat.completions.create.assert_not_called()

def test_explicit_regeneration_releases_manual_protection_only_on_success(store, article, generated):
    with store.session() as db:
        row = db.get(Article, article); row.manual_edit = True; row.regenerate_requested = True; db.commit()
    bad = mock_client(generated, finish='length')
    with pytest.raises(ValueError): summarize_article(article, bad, store)
    with store.session() as db:
        assert db.get(Article, article).manual_edit is True
    assert summarize_article(article, mock_client(generated), store)[0]
    with store.session() as db:
        row = db.get(Article, article)
        assert not row.manual_edit and not row.regenerate_requested
        assert json.loads(row.ai_content) == generated
        assert json.loads(row.previous_content)['summary'] == 'Researchers observed an association in 40 adults.'

@pytest.mark.parametrize('change', ['manual', 'source', 'hidden'])
def test_concurrent_changes_win(store, article, generated, change):
    with store.session() as db:
        row = db.get(Article, article); row.ai_status = 'pending'; db.commit()
    client = mock_client(generated)
    response = client.chat.completions.create.return_value
    def during_call(**kwargs):
        with store.session() as db:
            row = db.get(Article, article); row.revision += 1
            if change == 'manual': row.summary = 'Manual correction'; row.manual_edit = True
            if change == 'source': row.abstract = 'New source abstract'
            if change == 'hidden': row.is_hidden = True
            db.commit()
        return response
    client.chat.completions.create.side_effect = during_call
    saved, usage = summarize_article(article, client, store)
    assert saved is False and usage['output_tokens'] == 100
    with store.session() as db:
        assert db.get(Article, article).ai_content is None

def test_bounded_batch_skips_exhausted_hidden_and_legacy(store, article, generated):
    with store.session() as db:
        db.add_all([Article(title='New', abstract='Abstract', slug='new'),
                    Article(title='Exhausted', abstract='Abstract', attempts=3),
                    Article(title='Hidden', abstract='Abstract', is_hidden=True)])
        db.commit()
    client = mock_client(generated)
    stats = summarize_batch(store, 1, client)
    assert stats['generated'] == 1 and client.chat.completions.create.call_count == 1
    assert summarize_batch(store, 1, client)['generated'] == 0
