import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from config import Settings
from database import Database, Article, Category, AdminUser, slugify, input_digest
from auth import hash_password
from main import create_app

@pytest.fixture
def store(tmp_path):
    db = Database(tmp_path / 'test.db')
    db.migrate()
    yield db
    db.engine.dispose()

@pytest.fixture(scope='session')
def password_hash():
    return hash_password('a-long-test-password')

@pytest.fixture
def client(store, tmp_path, password_hash):
    settings = replace(Settings.from_env(), database_path=store.path, site_url='http://testserver', secure_cookie=False, sitemap_dir=tmp_path/'maps')
    with store.session() as db:
        db.add(AdminUser(username='owner', password_hash=password_hash))
        db.commit()
    with TestClient(create_app(settings, store)) as client:
        yield client

@pytest.fixture
def admin(client):
    response = client.post('/api/admin/login', json={'username': 'owner', 'password': 'a-long-test-password'}, headers={'X-Requested-With': 'NeuroReadout'})
    assert response.status_code == 200
    client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return client

@pytest.fixture
def article(store):
    with store.session() as db:
        topic = Category(name='imaging', display_name='Brain imaging', search_queries='brain imaging')
        db.add(topic); db.flush()
        row = Article(title='Imaging and cognition', abstract='An observational study of 40 adults found an association. No causal claim was made.',
                      summary='Researchers observed an association in 40 adults.', source='PubMed', source_id='1234',
                      url='https://pubmed.ncbi.nlm.nih.gov/1234/', authors='Smith Jane, Jones Alex',
                      category_id=topic.id, ai_status='ready', slug='imaging-and-cognition',
                      source_record=json.dumps({'source_parser_version': 2}),
                      input_hash=input_digest('Imaging and cognition', 'abstract'))
        db.add(row); db.commit()
        return row.id

@pytest.fixture
def published_article(store, article, generated):
    """A current, assessed record; keep the legacy fixture for migration tests."""
    from content import ArticleContent
    from summarize_articles import apply_generated
    from topics import policy, policy_version
    with store.session() as db:
        row = db.get(Article, article)
        payload = dict(generated, title=row.title, summary=row.summary)
        apply_generated(row, ArticleContent.model_validate(payload), 'gpt-6-luna')
        row.topic_policy_version = policy_version(policy(db))
        db.commit()
    return article

@pytest.fixture
def generated():
    return dict(topic_status='matched', primary_topic='imaging', topic_ids=['imaging'], topic_reason='Brain imaging is central to this study.', title='An imaging association in adults', summary='An observational study found an association, without establishing causality.',
                seo_title='Imaging and cognition in adults', seo_description='An observational study explores imaging and cognition in 40 adults.',
                research_question='Is imaging associated with cognition?', population='Adults', sample_size='40 adults', comparator=None, key_result='An association was observed.', primary_outcome='Cognition score', follow_up=None, study_design='observational', study_systems=['human'], methods=['fmri'], conditions=[], keywords=['imaging', 'cognition'], study_type='Observational study', limitations='Causality was not established.')

def mock_client(content, finish='stop', refusal=None):
    from taxonomy import FACETS
    if isinstance(content, dict) and isinstance(content.get('conditions'), list):
        content = dict(content, conditions={key: 'Explicitly studied in this fixture' if key in content['conditions'] else None for key in [*FACETS['conditions'], *content['conditions']]})
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=json.dumps(content), refusal=refusal))],
        usage=SimpleNamespace(prompt_tokens=200, completion_tokens=100))
    return client
