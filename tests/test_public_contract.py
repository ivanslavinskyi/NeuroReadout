"""Public discovery must never reintroduce unconverted archive records."""
import csv
import io
import json
import xml.etree.ElementTree as ET

import pytest

from content import CONTENT_VERSION, indexable
from database import Article
from sitemap import build_sitemaps
from topics import listed, visibility


@pytest.mark.parametrize('version,payload,status,override,expected', [
    (0, False, None, False, False),
    (0, False, None, True, False),
    (CONTENT_VERSION - 1, True, 'matched', True, False),
    (CONTENT_VERSION, False, None, True, False),
    (CONTENT_VERSION, True, None, False, False),
    (CONTENT_VERSION, True, 'out_of_scope', False, False),
    (CONTENT_VERSION, True, 'insufficient_information', False, False),
    (CONTENT_VERSION, True, 'matched', False, True),
    (CONTENT_VERSION, True, 'out_of_scope', True, True),
])
def test_contract_gate_on_every_discovery_surface(client, admin, store, article,
        generated, version, payload, status, override, expected):
    with store.session() as db:
        row = db.get(Article, article)
        row.content_version = version
        data = dict(generated, topic_status=status)
        if status != 'matched':
            data.update(primary_topic=None, topic_ids=[])
        row.ai_content = json.dumps(data) if payload else None
        row.topic_override = json.dumps({k: generated[k] for k in
            ('topic_status', 'primary_topic', 'topic_ids', 'topic_reason')}) if override else None
        row.topic_pending = False  # Old records must not bypass the gate.
        category = row.category_id
        db.commit()
        assert listed(row) is expected
        assert indexable(row) is expected
        assert db.query(Article).filter(visibility()).count() == int(expected)
    for query in ('', '?q=cognition', f'?category_id={category}', '?sort_by=id'):
        assert client.get('/api/articles' + query).json()['total'] == int(expected)
    assert client.get('/api/categories').json()[0]['count'] == int(expected)
    assert client.get('/api/articles/count-today').json()['count'] == int(expected)
    assert len(client.get('/api/export/json').json()) == int(expected)
    exported = csv.DictReader(io.StringIO(client.get('/api/export/csv').text.lstrip('\ufeff')))
    assert len(list(exported)) == int(expected)
    assert len(ET.fromstring(client.get('/rss.xml').text).findall('channel/item')) == int(expected)
    detail = client.get(f'/api/articles/{article}').json()
    assert detail['in_collection'] is expected
    assert ('noindex' in client.get(detail['path']).text) is not expected
    assert ('40 adults' in client.get(f'/compare/?ids={article}').text) is expected
    build_sitemaps(store, client.app.state.settings)
    maps = ''.join(p.read_text() for p in client.app.state.settings.sitemap_dir.glob('*.xml'))
    assert (detail['path'] in maps) is expected
    assert admin.get('/api/admin/articles').json()['total'] == 1


def test_rollback_to_legacy_removes_article_from_catalog(admin, store, article, generated):
    from conftest import mock_client
    from summarize_articles import summarize_article
    with store.session() as db:
        db.get(Article, article).ai_status = 'pending'
        db.commit()
    assert summarize_article(article, mock_client(generated), store)[0]
    assert admin.get('/api/articles').json()['total'] == 1
    current = admin.get(f'/api/admin/articles/{article}').json()
    assert admin.post(f'/api/admin/articles/{article}/action', json={
        'revision': current['revision'], 'action': 'rollback'}).status_code == 200
    assert admin.get('/api/articles').json()['total'] == 0
    assert admin.get(f'/api/articles/{article}').status_code == 200
