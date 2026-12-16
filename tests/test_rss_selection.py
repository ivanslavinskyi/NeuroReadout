"""RSS stays in catalogue order with eligibility checked before the feed limit."""
import json
from urllib.parse import urlencode
from xml.etree import ElementTree as ET

import pytest
from sqlalchemy import event, func

from catalogue_cache import CatalogueCache
from content import CONTENT_VERSION
from database import Article, Category
from queries import Filters, article_query, articles_by_ids
from rss import rss_document
from taxonomy import FOLLOW_FIELDS


def paper(generated, **fields):
    values = dict(title='Seizure prediction', source='PubMed', summary='Observed result',
                  ai_content=json.dumps(generated), content_version=CONTENT_VERSION)
    return Article(**(values | fields))


@pytest.mark.parametrize('query', ['', 'seizure', '"seizure prediction"'])
def test_public_summary_limit_and_cache_invalidation(store, generated, query):
    with store.session() as db:
        rows = [paper(generated) for _ in range(52)]
        db.add_all(rows)
        db.flush()
        db.add_all([
            paper(generated, is_hidden=True), paper(generated, summary='   '),
            paper(generated, summary=None), paper(generated, content_version=0),
            paper(generated, duplicate_of=rows[0].id),
            paper(generated, topic_override=json.dumps(dict(generated, topic_status='excluded'))),
        ])
        db.commit()
        wanted = tuple(r.id for r in reversed(rows))

    filters = Filters(q=query, qv=2, offset=20, limit=1, sort_by='relevance', order='asc')
    cache = CatalogueCache(store.session)
    assert cache.rss_ids(filters) == wanted[:50]
    assert cache._weight == 50
    assert cache.rss_ids(Filters(q=query, qv=2)) == wanted[:50]
    assert cache._weight == 50
    with store.session() as db:
        db.get(Article, wanted[0]).is_hidden = True
        db.commit()
    assert cache.rss_ids(filters) == wanted[1:51]


def test_text_versions_exact_identity_and_doi_preference(store, generated):
    with store.session() as db:
        final = paper(generated, source_id='123456', doi='10.1234/Example')
        preprint = paper(generated, source='arXiv', source_id='2611.12345', doi=final.doi)
        other = paper(generated, title='Seizure risk prediction')
        db.add_all([final, preprint, other])
        db.commit()
        preferred, fallback, separated = final.id, preprint.id, other.id

    cache = CatalogueCache(store.session)
    phrase = '"seizure prediction"'
    assert cache.rss_ids(Filters(q=phrase)) == (separated, preferred)
    assert cache.rss_ids(Filters(q=phrase, qv=2)) == (preferred,)
    assert cache.rss_ids(Filters(q='!!!', qv=2)) == ()
    assert cache.rss_ids(Filters(q='no_such_word', qv=2)) == ()
    for q in ('PMID: 123456', 'arXiv:2611.12345v2', '10.1234/example'):
        assert cache.rss_ids(Filters(q=q)) == (preferred,)
    with store.session() as db:
        db.get(Article, preferred).is_hidden = True
        db.commit()
    assert cache.rss_ids(Filters(q='PMID: 123456')) == ()
    assert cache.rss_ids(Filters(q=phrase, qv=2)) == (fallback,)


def test_filtered_xml_matches_catalogue_including_rare_secondary_topic(client, store, generated):
    with store.session() as db:
        topic = Category(name='epilepsy', display_name='Epilepsy')
        db.add(topic)
        db.flush()
        override = dict(generated, topic_ids=['imaging', 'epilepsy'])
        tagged = dict(generated, conditions=['epilepsy'])
        wanted = paper(tagged, keywords='100%_test', topic_override=json.dumps(override))
        db.add(wanted)
        db.add_all(paper(tagged, keywords='100%_test') for _ in range(56))
        db.add(paper(tagged, keywords='100abcXtest', topic_override=json.dumps(override)))
        db.commit()
        topic_id, wanted_id = topic.id, wanted.id
    params = dict(category_id=topic_id, q='seizure', qv=2, method='fmri', condition='epilepsy',
                  study_design='observational', study_system='human', keyword='100%_test',
                  source='PubMed', limit=1, offset=100, order='asc', sort_by='relevance')
    response = client.get('/rss.xml', params=params)
    assert response.status_code == 200
    filters = Filters(**(params | dict(limit=50, offset=0, order='desc', sort_by='id')))
    with store.session() as db:
        ids = [a.id for a in article_query(db, filters).filter(func.length(func.trim(Article.summary)) > 0)]
        assert ids == [wanted_id]
        query = urlencode(filters.model_dump(include=FOLLOW_FIELDS, exclude_defaults=True, exclude_none=True))
        assert response.content == rss_document(articles_by_ids(db, ids), 'http://testserver',
                                                query, 'seizure · Epilepsy · PubMed')
    for name, value in [('source', 'arXiv'), ('method', 'eeg'), ('study_system', 'animal')]:
        xml = client.get('/rss.xml', params=params | {name: value}).content
        assert ET.fromstring(xml).find('channel/item') is None


@pytest.mark.parametrize('q', ['', 'imaging'])
def test_rss_database_limit_and_no_repeat_selection(store, published_article, q):
    queries = []

    def capture(conn, cursor, statement, params, context, many):
        if 'FROM articles' in statement:
            queries.append((statement, params))

    event.listen(store.engine, 'before_cursor_execute', capture)
    try:
        cache = CatalogueCache(store.session)
        assert cache.rss_ids(Filters(q=q)) == (published_article,)
        assert cache.rss_ids(Filters(q=q, sort_by='relevance', offset=20)) == (published_article,)
        assert len(queries) == 1
        statement, params = queries[0]
        assert 'LIMIT' in statement and params[-2:] == (50, 0)
        assert 'ORDER BY' in statement and 'EXISTS' in statement
        if q:
            assert 'articles_fts MATCH ?' in statement
    finally:
        event.remove(store.engine, 'before_cursor_execute', capture)
