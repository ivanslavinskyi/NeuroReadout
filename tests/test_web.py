import json
import xml.etree.ElementTree as ET
from dataclasses import replace
import pytest
from database import Article, AdminUser, AdminSession, Category
from content import content_for
from sitemap import build_sitemaps

def test_ssr_metadata_canonical_redirect_and_search(published_article, client, article):
    response = client.get(f'/articles/{article}-imaging-and-cognition')
    assert response.status_code == 200
    assert '<h1>Imaging and cognition</h1>' in response.text
    assert 'application/ld+json' in response.text and 'rel="canonical"' in response.text
    assert client.get(f'/articles/{article}-old', follow_redirects=False).status_code == 301
    assert client.get('/articles/99999-missing').status_code == 404
    assert client.get('/?q=cognition').status_code == 200
    assert client.get('/?category_id=&source=&q=imaging').status_code == 200
    assert client.get('/api/articles?q=cognition').json()['total'] == 1
    assert client.get('/api/articles?q=%22%20OR%20*').status_code == 200
    assert client.get('/api/articles?limit=10000').status_code == 422
    assert client.get('/api/articles?source=invalid').status_code == 422
    for page in ('about', 'methodology', 'privacy', 'terms', 'contact', 'library'):
        assert client.get('/' + page + '/').status_code == 200

def test_login_csrf_logout_and_revocation(client, store):
    assert client.get('/api/admin/stats').status_code == 401
    payload = {'username': 'owner', 'password': 'a-long-test-password'}
    assert client.post('/api/admin/login', json=payload).status_code == 403
    headers = {'X-Requested-With': 'NeuroReadout', 'Origin': 'https://evil.example'}
    assert client.post('/api/admin/login', json=payload, headers=headers).status_code == 403
    response = client.post('/api/admin/login', json=payload, headers={'X-Requested-With': 'NeuroReadout'})
    assert response.status_code == 200 and 'HttpOnly' in response.headers['set-cookie']
    assert 'no-store' == response.headers['cache-control']
    assert client.post('/api/admin/logout', json={}).status_code == 403
    csrf = response.json()['csrf_token']
    assert client.post('/api/admin/logout', json={}, headers={'X-CSRF-Token': csrf}).status_code == 200
    assert client.get('/api/admin/stats').status_code == 401

def test_deleted_user_cannot_use_existing_session(admin, store):
    with store.session() as db:
        db.query(AdminUser).delete(); db.commit()
    assert admin.get('/api/admin/stats').status_code == 401

def test_login_attempt_limit(client):
    for _ in range(10):
        assert client.post('/api/admin/login', json={'username': 'owner', 'password': 'wrong'}, headers={'X-Requested-With': 'NeuroReadout'}).status_code == 401
    assert client.post('/api/admin/login', json={'username': 'owner', 'password': 'wrong'}, headers={'X-Requested-With': 'NeuroReadout'}).status_code == 429

def test_hide_every_surface_and_sitemap(published_article, admin, article, store):
    settings = admin.app.state.settings
    before = admin.get(f'/api/admin/articles/{article}').json()
    result = admin.post(f'/api/admin/articles/{article}/action', json={'action': 'hide', 'revision': before['revision']})
    assert result.status_code == 200
    for path in [f'/api/articles/{article}', f'/articles/{article}-imaging-and-cognition', f'/api/articles/{article}/citation']:
        assert admin.get(path).status_code == 404
    assert admin.get('/api/articles').json()['total'] == 0
    assert admin.get('/api/export/json').json() == []
    build_sitemaps(store, settings)
    assert admin.get('/sitemap.xml').status_code == 200
    index = ET.fromstring(admin.get('/sitemap.xml').text)
    content = ''.join(admin.get(node.text).text for node in index.findall('.//{*}loc'))
    assert f'/articles/{article}-' not in content
    revision = result.json()['revision']
    assert admin.post(f'/api/admin/articles/{article}/action', json={'action': 'restore', 'revision': revision}).status_code == 200
    build_sitemaps(store, settings)
    index = ET.fromstring(admin.get('/sitemap.xml').text)
    locations = [n.text for n in index.findall('.//{*}loc')]
    assert any(f'/articles/{article}-' in admin.get(url).text for url in locations)

def test_manual_edit_rollback_and_conflict(admin, article, generated, store):
    original = admin.get(f'/api/admin/articles/{article}').json()
    result = admin.put(f'/api/admin/articles/{article}', json={'revision': original['revision'], 'content': generated})
    assert result.status_code == 200 and result.json()['manual_edit']
    assert not result.json()['manual_metadata']
    assert admin.put(f'/api/admin/articles/{article}', json={'revision': original['revision'], 'content': generated}).status_code == 409
    assert admin.post(f'/api/admin/articles/{article}/action', json={'action': 'retry', 'revision': result.json()['revision']}).status_code == 409
    result = admin.post(f'/api/admin/articles/{article}/action', json={'action': 'rollback', 'revision': result.json()['revision']})
    assert result.status_code == 200 and result.json()['summary'] == original['summary']
    assert admin.put(f'/api/admin/articles/{article}', json={'revision': result.json()['revision'], 'category_id': 9999}).status_code == 422

def test_xss_safe_rendering_and_exports(published_article, admin, article, store):
    with store.session() as db:
        row = db.get(Article, article)
        row.title = '<img src=x onerror=alert(1)>'
        row.summary = '</script><script>alert(1)</script>'
        row.authors = '=HYPERLINK("https://evil.example")'
        row.url = 'javascript:alert(1)'
        db.commit()
    page = admin.get(f'/articles/{article}-imaging-and-cognition')
    assert '<img src=x' not in page.text and 'href="javascript:' not in page.text
    assert '&lt;img' in page.text and '\\u003c' in page.text
    assert "script-src 'self'" in page.headers['content-security-policy']
    assert "'=HYPERLINK" in admin.get('/api/export/csv').text
    assert admin.get('/api/export/weekly-pdf').status_code == 410
    assert admin.get(f'/api/articles/{article}/citation?format=ris').status_code == 200

def test_topics_validated_no_null_or_duplicate(admin):
    data = dict(name='new-topic', display_name='New Topic', search_queries='brain', is_active=True)
    assert admin.post('/api/admin/categories', json=data).status_code == 200
    assert admin.post('/api/admin/categories', json=data).status_code == 409
    assert admin.post('/api/admin/categories', json={**data, 'name': 'other', 'search_queries': None}).status_code == 422
    assert admin.post('/api/admin/categories', json={**data, 'name': 'other', 'color': 'red; background:url(x)'}).status_code == 422
