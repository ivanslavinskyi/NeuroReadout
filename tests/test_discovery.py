"""Web boundary for optional, ID-only ranked suggestions."""
from dataclasses import replace
import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from config import Settings
from content import CONTENT_VERSION
from database import Article
from discovery import Admission, loopback_rank
from main import create_app

PATH = '/api/discovery'


def revision(store):
    with store.session() as db:
        return db.scalar(text('SELECT requested_revision FROM sitemap_state WHERE id=1'))


@pytest.fixture
def web(store, tmp_path):
    settings = replace(Settings.from_env(), database_path=store.path, site_url='http://testserver',
                       secure_cookie=False, semantic_enabled=True, sitemap_dir=tmp_path/'maps')
    app = create_app(settings, store)
    app.state.discovery_rank = Mock(side_effect=lambda _: dict(ids=[], revision=revision(store)))
    with TestClient(app) as client:
        yield client


@pytest.fixture
def papers(store, published_article, generated):
    def add(title, **kwargs):
        values = dict(title=title, summary='Trial summary', ai_content=json.dumps(dict(generated, title=title)),
                      content_version=CONTENT_VERSION, source='arXiv', slug='paper', keywords='imaging, cognition')
        row = Article(**(values | kwargs))
        with store.session() as db:
            db.add(row)
            db.commit()
            return row.id
    with store.session() as db:
        db.get(Article, published_article).doi = '10.1234/seed'
        db.commit()
    return [published_article, add('One'), add('Two'), add('Concealed', is_hidden=True),
            add('Legacy', content_version=0), add('Duplicate', duplicate_of=published_article),
            add('Other source', doi='10.1234/seed'), add('Not matched', topic_override='{"topic_status":"out_of_scope"}')]


def test_disabled_does_not_connect_or_advertise(client, published_article):
    client.app.state.discovery_rank = Mock(side_effect=AssertionError)
    for path in ['/', '/library/', '/methodology/', '/privacy/', f'/articles/{published_article}']:
        assert 'semantic-search' not in client.get(path).text
    assert client.post(PATH, json=dict(mode='search', q='memory')).status_code == 404


def test_discovery_is_separate_from_catalogue_and_cms(web, papers, store):
    orig = revision(store)
    assert 'id="semantic-search"' in web.get('/').text
    assert 'id="related-research"' in web.get(f'/articles/{papers[0]}').text
    assert 'id="library-discovery"' in web.get('/library/').text
    assert 'id="semantic-search"' in web.get('/methodology/').text
    assert 'pgvector' in web.get('/methodology/').text
    assert 'id="discovery-privacy"' in web.get('/privacy/').text
    assert 'semantic-search' not in web.get('/about/').text
    assert web.get('/api/articles?q=missing-phrase').json()['total'] == 0
    assert web.get('/rss.xml?q=missing-phrase').status_code == 200
    assert web.get('/api/export/csv?q=missing-phrase').status_code == 200
    assert revision(store) == orig
    web.app.state.discovery_rank.assert_not_called()


@pytest.mark.parametrize('mode', ['search', 'related', 'library'])
def test_rechecks_visibility_and_order_after_ranking(web, store, papers, mode):
    seed, one, two, *excluded = papers
    rank = web.app.state.discovery_rank = Mock(return_value=dict(
        revision=revision(store), ids=[two, *excluded, 999999, one, two, seed]))
    form = dict(mode=mode, **(dict(q='Do brain scans predict decline?') if mode == 'search' else dict(ids=[seed])))
    response = web.post(PATH, json=form)
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'private, no-store'
    assert 'noindex' in response.headers['x-robots-tag']
    rows = response.json()['papers']
    assert [p['id'] for p in rows] == ([two, one, seed] if mode == 'search' else [two, one])
    assert all(row['in_collection'] and row['reason'] for row in rows)
    assert 'Concealed' not in response.text
    assert rank.call_args.args[0]['limit'] == dict(related=3, library=20, search=10)[mode]
    if mode != 'search':
        assert 'Shared concept' in rows[0]['reason']


@pytest.mark.parametrize('filters,include', [
    ({'source':'PubMed'}, True), ({'source':'arXiv'}, False),
    ({'method':'fmri'}, True), ({'study_system':'animal'}, False),
    ({'study_design':'observational'}, True), ({'study_system':'human'}, True),
    ({'keyword':'%'}, False), ({'keyword':'imaging'}, True), ({'category_id':999}, False)
])
def test_reapplies_hard_filters(web, store, published_article, filters, include):
    web.app.state.discovery_rank = Mock(return_value=dict(ids=[published_article], revision=revision(store)))
    response = web.post(PATH, json=dict(mode='search', q='brain', filters=filters))
    assert response.status_code == 200
    assert bool(response.json()['papers']) == include


@pytest.mark.parametrize('q', ['PMID: 1234', '12345', 'arXiv:2601.12345', '10.1000/abc',
                               'brain "functional connectivity"', '"OR"', 'https://doi.org/10.1000/a?b'])
def test_precise_queries_use_existing_search(web, q):
    response = web.post(PATH, json=dict(mode='search', q=q, filters=dict(source='PubMed')))
    assert response.status_code == 200
    parsed = urlsplit(response.json()['exact_url'])
    assert not parsed.netloc and parsed.path == '/'
    assert parse_qs(parsed.query) == dict(q=[q], qv=['2'], sort_by=['relevance'], source=['PubMed'])
    web.app.state.discovery_rank.assert_not_called()


@pytest.mark.parametrize('body', [
    {}, {'mode':'bad'}, {'mode':'related','ids':[1,2]}, {'mode':'related','ids':[]},
    {'mode':'library','ids':[1,1]}, {'mode':'library','ids':[True]}, {'mode':'library','ids':[1,2,3,4]},
    {'mode':'library','ids':[0]}, {'mode':'related','ids':[1],'q':'hello'},
    {'mode':'search','q':'x','ids':[1]}, {'mode':'search','q':'OR'},
    {'mode':'search','q':'hide','filters':{'q':'abc'}}, {'mode':'search','q':'hello','filters':{'source':'other'}},
    {'mode':'search','q':'test','filters':{'condition':'unknown'}}, {'mode':'search','q':'!!!'},
    {'mode':'search','q':'x ' * 21}, {'mode':'search','q':'a'*201}, {'mode':'search','q':'\x00'},
    {'mode':'library','ids':[1],'notes':'private-note'}, {'mode':'search','q':'hello','endpoint':'external'}
])
def test_malformed_discovery_does_not_call_ranker_or_echo_input(web, body):
    response = web.post(PATH, json=body)
    assert response.status_code == 422
    assert 'message' in response.json() and 'private-note' not in response.text
    web.app.state.discovery_rank.assert_not_called()


def test_size_and_cross_origin(web):
    assert web.post(PATH, content=b'x'*8193).status_code == 413
    response = web.post(PATH, json=dict(mode='related', ids=[42]), headers={'Sec-Fetch-Site':'cross-site'})
    assert response.status_code == 403
    web.app.state.discovery_rank.assert_not_called()


@pytest.mark.parametrize('reply', [TimeoutError(), OSError(), ValueError(), {'ids':[-1], 'revision':1},
                                   {'ids':[True], 'revision':1}, {'ids':list(range(1,22)), 'revision':1}])
def test_failure_of_discovery_leaves_catalogue_usable(web, reply):
    web.app.state.discovery_rank = Mock(side_effect=[reply])
    failed = web.post(PATH, json=dict(mode='search', q='secret query'))
    assert failed.status_code == 503
    assert 'secret query' not in failed.text
    assert web.get('/').status_code == 200


def test_hidden_seed_and_writer_during_rank(web, store, papers):
    seed, one, two, hidden, *_ = papers
    web.app.state.discovery_rank = Mock(return_value=dict(ids=[one], revision=revision(store)))
    assert web.post(PATH, json=dict(mode='related', ids=[hidden])).json()['papers'] == []
    with store.session() as db:
        db.get(Article, one).is_hidden = True
        db.commit()
    assert web.post(PATH, json=dict(mode='related', ids=[seed])).status_code == 503


def test_per_peer_window_and_capacity(monkeypatch):
    current = [0]
    monkeypatch.setattr('discovery.monotonic', lambda: current[0])
    a = Admission()
    assert all(a.admit('a') for _ in range(45))
    assert not a.admit('a') and a.admit('b')
    current[0] = 60
    assert a.admit('a')
    for i in range(4100):
        a.admit(i)
    assert len(a.history) == 4096


@pytest.mark.parametrize('status,body', [(302,b'{}'), (200,b'a'*4097), (503,b''), (200,b'x')])
def test_loopback_never_follows_redirects_or_accepts_oversized_responses(monkeypatch, status, body):
    connection = Mock()
    request = connection.return_value
    request.getresponse.return_value.status = status
    request.getresponse.return_value.read.return_value = body
    monkeypatch.setattr('discovery.HTTPConnection', connection)
    with pytest.raises((OSError, ValueError)):
        loopback_rank({'mode': 'search', 'q': 'brain'})
    connection.assert_called_once_with('127.0.0.1', 3301, timeout=6)
    request.close.assert_called_once()
