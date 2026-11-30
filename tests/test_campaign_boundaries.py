import json
import sys
import pytest
from pathlib import Path

from conftest import mock_client
from content import CONTENT_VERSION
from database import Article
from tools import evaluate_content as evaluator


def test_wire_schema_and_normalization_preserve_storage_and_one_call(generated):
    from content import GENERATION_SCHEMA, SCHEMA
    from taxonomy import FACETS
    from summarize_articles import generate_content
    expected = dict(generated, conditions=['multiple_sclerosis'])
    client = mock_client(expected)
    result, _ = generate_content('Monitoring', 'Patients with multiple sclerosis.', client)
    client.chat.completions.create.assert_called_once()
    assert result.model_dump() == expected
    wire = GENERATION_SCHEMA['properties']['conditions']
    assert wire['type'] == 'object' and set(wire['required']) == set(FACETS['conditions'])
    assert wire['additionalProperties'] is False
    assert SCHEMA['properties']['conditions']['type'] == 'array'
    assert json.loads((Path(__file__).resolve().parents[1] / 'docs/article-generation.schema.json').read_text(encoding='utf-8')) == GENERATION_SCHEMA


@pytest.mark.parametrize('defect', ['missing', 'unknown', 'blank', 'boolean', 'integer', 'too_many'])
def test_invalid_condition_decisions_preserve_previous_article(store, article, generated, defect):
    from taxonomy import FACETS
    from summarize_articles import summarize_article
    decisions = dict.fromkeys(FACETS['conditions'], None)
    if defect == 'missing': del decisions['glioma']
    if defect == 'unknown': decisions['invented'] = 'Unsupported ID'
    if defect == 'blank': decisions['glioma'] = ' '
    if defect == 'boolean': decisions['glioma'] = True
    if defect == 'integer': decisions['glioma'] = 1
    if defect == 'too_many': decisions.update(glioma='Studied', alzheimer='Studied', parkinson='Studied')
    with store.session() as db:
        row = db.get(Article, article); before = row.summary; row.ai_status = 'pending'; db.commit()
    client = mock_client(dict(generated, conditions=decisions))
    with pytest.raises(ValueError): summarize_article(article, client, store)
    client.chat.completions.create.assert_called_once()
    with store.session() as db: assert db.get(Article, article).summary == before


def test_frozen_boundary_cases_require_coverage_and_reject_noise():
    cases = {c['name']: c for c in json.loads((Path(__file__).resolve().parents[1] /
                                              'evals/campaign_boundary_cases.json').read_text())}
    coverage = cases['short_source_condition_coverage']['checks']
    correct = dict(topic_status='matched', study_design='observational', sample_size=None,
                   key_result=None, limitations=None, conditions=['multiple_sclerosis'],
                   topic_ids=['neuroimaging'], population='Patients with multiple sclerosis',
                   research_question='MRI monitoring efficiency')
    assert evaluator.evaluate(correct, coverage) == []
    assert evaluator.evaluate(dict(correct, conditions=[]), coverage)
    assert evaluator.evaluate({}, coverage)
    excluded = cases['incidental_disease_does_not_qualify']['checks']
    assert evaluator.evaluate(dict(topic_status='out_of_scope', conditions=[], study_design='observational',
                                   key_result='Median wait 25 days'), excluded) == []
    assert evaluator.evaluate(dict(correct, key_result='Median wait 25 days'), excluded)
    assert evaluator.evaluate({'summary': 'Accuracy was WITHIN 0.6 percentage points'},
                              {'not_matches': {'summary': ['within 0[.]6 percentage points']}})


def test_read_only_evaluation_supports_arxiv_and_preserves_actual_provenance(store, article, generated, tmp_path, monkeypatch):
    with store.session() as db:
        row = db.get(Article, article)
        row.source = 'arXiv'; row.source_id = '2611.12345'
        row.ai_content = json.dumps(generated); row.content_version = CONTENT_VERSION
        row.prompt_version = 'historical'; row.ai_model = 'historical-model'
        row.topic_policy_version = 'historical-policy'; db.commit()
    cases = tmp_path / 'cases.json'; output = tmp_path / 'report.json'
    cases.write_text(json.dumps([dict(name='arxiv', source='arXiv', source_id='2611.12345', checks={})]))
    monkeypatch.setattr(evaluator, 'database', store)
    monkeypatch.setattr(evaluator, 'create_client', lambda: (_ for _ in ()).throw(AssertionError('No model call')))
    monkeypatch.setattr(sys, 'argv', ['evaluate', '--cases', str(cases), '--output', str(output)])
    assert evaluator.main() == 0
    result = json.loads(output.read_text())['results'][0]
    assert result['generation']['prompt_version'] == 'historical'
    assert result['generation']['topic_policy_version'] == 'historical-policy'
    with store.session() as db:
        assert db.get(Article, article).prompt_version == 'historical'


def test_live_pilot_disables_sdk_retries_and_never_writes_article(store, article, generated, tmp_path, monkeypatch):
    from unittest.mock import Mock
    cases = tmp_path / 'cases.json'; output = tmp_path / 'report.json'
    cases.write_text(json.dumps([dict(name='synthetic', synthetic=True, title='Test',
                                     abstract='Observed source data.', publication_types=[], checks={})]))
    model = mock_client(generated)
    factory_client = Mock(); factory_client.with_options.return_value = model
    monkeypatch.setattr(evaluator, 'database', store)
    monkeypatch.setattr(evaluator, 'create_client', lambda: factory_client)
    monkeypatch.setattr(sys, 'argv', ['evaluate', '--cases', str(cases), '--kind', 'all', '--live', '--output', str(output)])
    assert evaluator.main() == 0
    factory_client.with_options.assert_called_once_with(max_retries=0)
    model.chat.completions.create.assert_called_once()
    with store.session() as db:
        assert db.get(Article, article).content_version == 0
