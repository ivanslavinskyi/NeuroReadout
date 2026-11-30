import json
from pathlib import Path

import pytest
from conftest import mock_client
from content import ArticleContent, CONTENT_VERSION, SCHEMA
from database import Article
from summarize_articles import summarize_article
from taxonomy import FACETS, LIMITS
from tools.evaluate_content import evaluate
import bulk


def test_generated_schema_artifact_and_old_content_compatibility(generated):
    artifact = Path(__file__).resolve().parents[1] / 'docs/article-content.schema.json'
    assert json.loads(artifact.read_text(encoding='utf-8')) == SCHEMA
    assert set(SCHEMA['required']) == set(ArticleContent.model_fields)
    for group, choices in FACETS.items():
        field = SCHEMA['properties'][group]
        values = field['enum'] if group == 'study_design' else field['items']['enum']
        assert set(v for v in values if v is not None) == set(choices)
        assert field['description']
        if group != 'study_design': assert field['maxItems'] == LIMITS[group]
    legacy = {key: generated[key] for key in ('title', 'summary', 'seo_title', 'seo_description', 'keywords', 'study_type', 'limitations')}
    assert ArticleContent.model_validate(legacy).study_systems == []
    assert ArticleContent.model_validate(dict(generated, study_systems=['ex_vivo'])).study_systems == ['ex_vivo']


@pytest.mark.parametrize('mode', ['ordinary', 'bulk'])
def test_source_publication_types_reach_the_same_single_model_call(store, article, generated, mode):
    with store.session() as db:
        row = db.get(Article, article)
        row.source_record = json.dumps({'source_parser_version': 2, 'publication_types': ['Journal Article', 'Observational Study']})
        row.ai_status = 'pending'
        db.commit()
    client = mock_client(generated)
    if mode == 'bulk':
        with store.session() as db: bulk.create_job(db, 1, 'metadata-test-job')
        bulk.process_one(store, client=client)
    else:
        summarize_article(article, client, store)
    client.chat.completions.create.assert_called_once()
    call = client.chat.completions.create.call_args.kwargs
    payload = json.loads(call['messages'][1]['content'])
    assert payload['source_publication_types'] == ['Journal Article', 'Observational Study']
    assert payload['abstract'].startswith('An observational study')
    from relevance import RELATION_RULES
    assert payload['topic_relation_rules'] == RELATION_RULES
    assert RELATION_RULES in call['response_format']['json_schema']['schema']['properties']['conditions']['description']


def test_v3_upgrade_and_rollback_preserve_contract_semantics(admin, store, article, generated):
    with store.session() as db:
        row = db.get(Article, article)
        row.ai_content = json.dumps(generated); row.content_version = 3; row.prompt_version = '3.0'
        row.ai_model = 'gpt-6-luna'; db.commit()
        assert bulk.corpus_status(db)['remaining'] == 1
    with store.session() as db: bulk.create_job(db, 1, 'upgrade-contract-three')
    bulk.process_one(store, client=mock_client(dict(generated, study_systems=['ex_vivo'])))
    row = admin.get(f'/api/admin/articles/{article}').json()
    assert row['content_version'] == CONTENT_VERSION
    assert row['content']['study_systems'] == ['ex_vivo']
    response = admin.post(f'/api/admin/articles/{article}/action', json={'revision': row['revision'], 'action': 'rollback'})
    assert response.status_code == 200 and response.json()['content_version'] == 3
    with store.session() as db:
        assert db.get(Article, article).prompt_version == '3.0'
        assert bulk.corpus_status(db)['updated'] == 0
        assert bulk.corpus_status(db)['protected'] == 1


def test_ex_vivo_filter_and_missing_values_are_visible(client, store, article, generated):
    with store.session() as db:
        row = db.get(Article, article)
        row.ai_content = json.dumps(dict(generated, study_systems=['ex_vivo'], follow_up=None))
        row.content_version = CONTENT_VERSION; db.commit()
    assert client.get('/api/articles?study_system=ex_vivo').json()['total'] == 1
    assert client.get('/api/articles?study_system=animal').json()['total'] == 0
    page = client.get(f'/compare/?ids={article}').text
    assert 'Not reported in the available source text' in page
    assert 'Isolated tissues / organs ex vivo' in page


def test_quality_checks_reject_both_wrong_tags_and_empty_everything():
    cases = json.loads((Path(__file__).resolve().parents[1] / 'evals/content_cases.json').read_text())
    cilia = next(c for c in cases if c['name'] == 'ex_vivo_cilia')
    failures = evaluate({'methods': ['behavioral_testing']}, cilia['checks'])
    assert any(f.startswith('methods:') for f in failures)
    trial = next(c for c in cases if c['name'] == 'synthetic_human_trial')
    failures = evaluate({}, trial['checks'])
    assert any(f.startswith('sample_size:') for f in failures)
    assert any(f.startswith('methods:') for f in failures)
    assert any(f.startswith('population:') for f in failures)
    # Abstention is allowed for an ambiguous source qualification, but invented
    # present content must still fail. This does not exempt positive controls.
    check = {'when_present_matches': {'limitations': ['human', 'efficacy']}}
    assert evaluate({'limitations': None}, check) == []
    assert evaluate({'limitations': 'Human efficacy remains to be established'}, check) == []
    assert evaluate({'limitations': 'The study was unblinded'}, check)
