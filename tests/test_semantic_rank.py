"""Independent projection and service contract checks, including optional native PostgreSQL."""
from contextlib import contextmanager, nullcontext
import json
import os
import sqlite3
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from content import CONTENT_VERSION
from database import Article
from queries import Filters
import semantic_index
from semantic_index import changes, digest, payload, source_text, sqlite_engine
import semantic_rank
import semantic_service
from semantic_rank import (Cache, Ranker, distinct, eligible, intent_phrases, lexical_query,
                           merge, supported, terms, where_clause)
from semantic_service import create_service


@pytest.fixture
def readonly(store):
    engine = sqlite_engine(store.path)
    yield engine
    engine.dispose()


@pytest.mark.parametrize('query,phrase', [
    ('Can we predict when someone will have a seizure', 'seizure forecasting'),
    ('How often do seizures come back after people stop taking epilepsy medication',
     'antiseizure medication withdrawal'),
    ('How long do people live with glioblastoma', 'glioblastoma survival'),
    ('What helps family members caring for someone with dementia feel less stressed',
     'caregiver burden'),
    ('resting state functional connectivity', 'resting state fmri'),
])
def test_scientific_intent_is_a_phrase_bonus(query, phrase):
    assert phrase in intent_phrases(terms(query))[0]
    assert intent_phrases(terms('not ' + query)) == ((), ())


@pytest.mark.parametrize('query', [
    'seizure prediction after surgery', 'predict seizure recurrence', 'epilepsy detection',
    'glioblastoma progression free survival', 'predict death after seizure', 'predict first seizure',
    'family dementia care', 'structural resting state connectivity',
])
def test_no_phrase_bonus_for_conflicting_intent(query):
    assert intent_phrases(terms(query)) == ((), ())


def test_allowed_vocabulary_and_lexical_ranking(store, published_article):
    with sqlite3.connect(store.path) as raw:
        assert not supported(raw, [], {published_article})
        assert not supported(raw, terms('imaging unicorns'), {published_article})
        assert not supported(raw, terms('imaging'), set())
        assert supported(raw, terms('can we find imaging'), {published_article})
        assert lexical_query(raw, {published_article}, ['imaging']) == [published_article]
        assert lexical_query(raw, {published_article}, ['imaging'], ['missing']) == []
        assert lexical_query(raw, set(), ['imaging']) == []


def test_projection_uses_public_snapshot_and_detects_precise_changes(store, readonly, published_article):
    rev, count, delta, removed = changes(readonly, {})
    assert rev > 0 and count == 1 and removed == []
    key, fingerprint, meta, tags, value = delta[0]
    assert key == published_article and fingerprint == digest(value)
    assert json.loads(tags)['study_system'] == ['human']
    prior = {key: (fingerprint, meta)}
    assert changes(readonly, prior.copy())[2:] == ([], [])
    with store.session() as db:
        row = db.get(Article, key)
        row.source = 'arXiv'
        db.commit()
    later, _, updates, _ = changes(readonly, prior.copy())
    assert later > rev and updates[0][-1] is None
    with store.session() as db:
        row = db.get(Article, key)
        row.title, row.keywords = 'Changed title', None
        db.commit()
    assert changes(readonly, prior.copy())[2][0][-1] == 'Changed title. '
    with store.session() as db:
        db.get(Article, key).is_hidden = True
        db.commit()
    assert changes(readonly, prior.copy())[1:] == (0, [], [key])
    with readonly.connect() as db, pytest.raises(OperationalError):
        db.execute(text('UPDATE articles SET title=title'))


def test_effective_topics_and_literal_keyword_filters(generated):
    override = dict(topic_ids=['imaging', 'epilepsy'])
    row = SimpleNamespace(ai_content=json.dumps(generated), topic_override=json.dumps(override),
                          source='PubMed', keywords='100%_ÉEG')
    tags = json.loads(payload(row, {'imaging': 3, 'epilepsy': 4}))
    assert tags['category_id'] == [3, 4] and tags['keyword'] == '100%_Éeg'
    predicate, params = where_clause(Filters(source='PubMed', category_id=4, keyword='%_ÉEG',
                                             study_design='observational', study_system='human'))
    assert 'strpos' in predicate and '%_Éeg' not in predicate and params[1] == '%_Éeg'
    assert json.loads(params[0]) == dict(category_id=[4], source='PubMed',
                                         study_design='observational', study_system=['human'])


def test_eligibility_rechecks_public_filter_and_doi(store, readonly, published_article, generated):
    with store.session() as db:
        first = db.get(Article, published_article)
        first.doi = '10.1234/abc'
        other = Article(title='Preprint', doi=first.doi, source='arXiv', ai_content=json.dumps(generated),
                        content_version=CONTENT_VERSION)
        db.add(other)
        db.commit()
        ids = [published_article, other.id]
    with Session(readonly) as db:
        assert set(eligible(db, Filters(), ids)) == {published_article}
        assert not eligible(db, Filters(source='arXiv'), ids)
    with store.session() as db:
        db.get(Article, published_article).is_hidden = True
        db.commit()
    with Session(readonly) as db:
        assert set(eligible(db, Filters(source='arXiv'), ids)) == {ids[1]}


def test_fusion_and_deduplication():
    assert merge([1, 2], [2, 1], {1: .65, 2: .7}) == [2, 1]
    assert merge([1, 2], [1], {1: .65, 2: .7}, [2]) == [2, 1]
    rows = {k: SimpleNamespace(title=t, doi_key=d) for k, t, d in
            [(1, 'Seed', 'A'), (2, 'Other', 'A'), (3, 'SEED ', None), (4, 'New', 'B'),
             (5, 'New', 'C'), (6, 'Copy', 'B'), (7, 'Fresh', None)]}
    assert distinct(rows, [2, 3, 4, 4, 5, 6, 7], {1: rows[1]}, 3) == [4, 7]


def test_cache_bound_and_generation():
    cache = Cache(2)
    assert cache.get((1, 1), lambda: [4]) == [4]
    assert cache.get((1, 1), lambda: [5]) == [4]
    assert cache.get((2, 1), lambda: [5]) == [5]
    cache.get((2, 2), lambda: [])
    assert len(cache.data) == 2 and (1, 1) not in cache.data


def test_admission_precedes_connections_and_warmup_never_queues():
    calls = []
    ranker = Ranker(None, None, None)
    ranker.slots = SimpleNamespace(acquire=lambda timeout: calls.append(timeout))
    for background in (False, True):
        with pytest.raises(semantic_rank.Unavailable):
            ranker.rank('related', '', [1], Filters(), 3, background=background)
    assert calls == [1.6, 0]


def test_precompute_only_once_per_generation(monkeypatch):
    generations = iter([(1, 1), (1, 1), (2, 1), (2, 2)])
    def status():
        rev, indexed = next(generations)
        return dict(revision=rev, indexed_revision=indexed)
    calls = []
    stub = SimpleNamespace(dsn='', health=status,
                           rank=lambda *args, **kwargs: calls.append((args, kwargs)))
    waits = iter([False] * 4 + [True])
    stop = SimpleNamespace(wait=lambda t: False if t == 1 else next(waits))
    monkeypatch.setattr(semantic_service, 'postgres',
                        lambda _: nullcontext(SimpleNamespace(execute=lambda sql: [(4,)])))
    semantic_service.precompute(stub, stop)
    assert len(calls) == 3
    assert all(args[0] == 'related' and args[2] == [4] and opts == {'background': True}
               for args, opts in calls)


def test_encoder_rejects_unverified_artifacts(tmp_path):
    pytest.importorskip('onnxruntime')
    pytest.importorskip('tokenizers')
    (tmp_path / 'model.onnx').write_bytes(b'unverified')
    with pytest.raises(ValueError, match='Unexpected model hash'):
        semantic_index.Encoder(tmp_path)


def test_import_rejects_invalid_vectors(tmp_path):
    np = pytest.importorskip('numpy')
    (tmp_path / 'ids.json').write_text('[1]')
    (tmp_path / 'texts.json').write_text('["test"]')
    np.zeros((1, 384), dtype='<f4').tofile(tmp_path / 'docs.f32')
    with pytest.raises(ValueError, match='Unnormalized'):
        semantic_index.bootstrap(tmp_path)


@pytest.fixture
def service():
    class Stub:
        def health(self):
            return dict(documents=5, revision=2, indexed_revision=1)

        def rank(self, mode, q, ids, filters, limit):
            if q == 'broken':
                raise RuntimeError('private query and DSN')
            return dict(ids=[1], revision=2)

    with TestClient(create_service(Stub())) as client:
        yield client


@pytest.mark.parametrize('body', [
    dict(mode='search', q=''), dict(mode='search', q='PMID:1234'),
    dict(mode='search', q='"quoted request"'), dict(mode='search', q='one OR two'),
    dict(mode='search', q='brain', filters={'sort_by': 'id'}),
    dict(mode='search', q='brain', filters={'study_system': 'fiction'}),
    dict(mode='search', q='brain', ids=[1]), dict(mode='related', ids=[]),
    dict(mode='library', ids=[1, 1]), dict(mode='library', ids=[1, 2, 3, 4]),
    dict(mode='library', ids=[1], q='note'), dict(mode='related', ids=[True]),
    dict(mode='related', ids=[1], limit=21), dict(mode='related', ids=[1, 2]),
])
def test_rejects_non_contract_requests(service, body):
    assert service.post('/rank', json=body).status_code == 422


def test_readiness_and_sanitized_error(service):
    assert service.get('/health').json() == dict(status='ok', documents=5, revision=2, indexed_revision=1)
    assert service.post('/rank', json=dict(mode='library', ids=[1, 2, 3])).json() == dict(ids=[1], revision=2)
    response = service.post('/rank', json=dict(mode='search', q='broken'))
    assert response.status_code == 503 and 'private' not in response.text
    assert service.get('/docs').status_code == 404


@pytest.mark.skipif(not os.environ.get('SEMANTIC_TEST_DSN'), reason='Requires isolated pgvector database')
def test_native_pgvector_round_trip(store, readonly, published_article, generated, monkeypatch, tmp_path):
    """Disposable CI database. Every test runs in its own schema."""
    import numpy as np
    import psycopg
    from psycopg import sql

    dsn = os.environ['SEMANTIC_TEST_DSN']
    schema = sql.Identifier('semantic_test_' + uuid4().hex)
    with psycopg.connect(dsn) as admin:
        if admin.execute("SELECT to_regclass('public.semantic_documents')").fetchone()[0]:
            pytest.fail('Use a disposable test database')
        admin.execute('CREATE EXTENSION IF NOT EXISTS vector')
        admin.execute(sql.SQL('CREATE SCHEMA {}').format(schema))

    connect = semantic_index.postgres

    @contextmanager
    def isolated(dsn, *, writer=False):
        with connect(dsn, writer=writer) as conn:
            conn.execute(sql.SQL('SET LOCAL search_path TO {},public').format(schema))
            yield conn

    class FakeEncoder:
        def __init__(self, _=None):
            pass

        def encode(self, batch):
            result = np.zeros((len(batch), 384), dtype=np.float32)
            result[:, 0] = 1
            return result

    monkeypatch.setattr(semantic_index, 'Encoder', FakeEncoder)
    monkeypatch.setattr(semantic_index, 'postgres', isolated)
    monkeypatch.setattr(semantic_rank, 'postgres', isolated)
    try:
        with store.session() as db:
            other = Article(title='Imaging test', keywords='100%_Test', source='arXiv',
                            content_version=CONTENT_VERSION, ai_content=json.dumps(generated))
            db.add(other)
            db.commit()
            key = other.id
        (tmp_path / 'ids.json').write_text(json.dumps([key]))
        (tmp_path / 'texts.json').write_text(json.dumps([source_text('Imaging test', '100%_Test')]))
        FakeEncoder().encode(['seed']).tofile(tmp_path / 'docs.f32')
        result = semantic_index.refresh(readonly, dsn, tmp_path, tmp_path)
        assert result['encoded'] == result['imported'] == 1
        assert semantic_index.refresh(readonly, dsn, tmp_path)['status'] == 'unchanged'
        ranker = Ranker(readonly, dsn, FakeEncoder())
        assert ranker.health()['documents'] == 2
        filters = Filters(keyword='%_TEST', source='arXiv', study_system='human')
        assert ranker.rank('search', 'imaging', [], filters, 1)['ids'] == [key]
        assert ranker.rank('related', '', [published_article], Filters(), 3)['ids'] == [key]
        assert ranker.rank('library', '', [key, published_article], Filters(), 3)['ids'] == []
        with store.session() as db:
            db.get(Article, key).title = 'Imaging revision'
            db.commit()
        assert not ranker.rank('related', '', [published_article], Filters(), 3)['ids']
        assert semantic_index.refresh(readonly, dsn, tmp_path)['encoded'] == 1
        with store.session() as db:
            row = db.get(Article, key)
            row.ai_content = json.dumps(dict(generated, study_systems=['animal']))
            db.commit()
        assert not ranker.rank('search', 'imaging', [], filters, 1)['ids']
        assert semantic_index.refresh(readonly, dsn, tmp_path)['metadata_only'] == 1
        assert ranker.rank('search', 'imaging', [], Filters(study_system='animal'), 1)['ids'] == [key]
        with store.session() as db:
            db.get(Article, key).is_hidden = True
            db.commit()
        assert not ranker.rank('related', '', [published_article], Filters(), 3)['ids']
        assert not ranker.rank('library', '', [key], Filters(), 3)['ids']
        assert semantic_index.refresh(readonly, dsn, tmp_path)['removed'] == 1
    finally:
        with psycopg.connect(dsn) as admin:
            admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(schema))
