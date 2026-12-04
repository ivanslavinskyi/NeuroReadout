import pytest
from sqlalchemy import text
from database import Database, Article, AnalyticsSettings
from analytics_config import AnalyticsForm, read_analytics, save_analytics


def config(enabled=True, revision=0, measurement_id='G-TEST123456'):
    return dict(measurement_id=measurement_id, enabled=enabled, revision=revision)


def test_disabled_by_default_and_authenticated_api(client):
    for path in ('/', '/admin', '/library/', '/privacy/'):
        page = client.get(path)
        assert 'id="analytics-config"' not in page.text
        assert 'googletagmanager.com' not in page.headers['content-security-policy']
    assert client.get('/api/admin/analytics').status_code == 401
    assert client.put('/api/admin/analytics', json=config()).status_code == 401


def test_save_normalizes_persists_and_rejects_stale_revision(admin, store):
    assert admin.get('/api/admin/analytics').json() == dict(measurement_id='', enabled=False, revision=0)
    saved = admin.put('/api/admin/analytics', json=config(measurement_id='  g-test123456 '))
    assert saved.status_code == 200 and saved.json() == config(revision=1)
    reopened = Database(store.path)
    try:
        with reopened.session() as db:
            assert read_analytics(db) == config(revision=1)
    finally:
        reopened.engine.dispose()
    assert admin.put('/api/admin/analytics', json=config(False)).status_code == 409
    assert admin.get('/api/admin/analytics').json() == config(revision=1)
    assert admin.put('/api/admin/analytics', json=config(False, 1)).json() == config(False, 2)
    assert 'id="analytics-config"' not in admin.get('/').text


@pytest.mark.parametrize('measurement_id', ['UA-123456-1', 'GTM-123456', '<script>alert(1)</script>', 'https://example.com', 'G-ABC\" onload=alert(1)', 'G-'])
def test_invalid_ids_never_saved(admin, measurement_id):
    assert admin.put('/api/admin/analytics', json=config(measurement_id=measurement_id)).status_code == 422
    assert admin.get('/api/admin/analytics').json()['revision'] == 0


def test_required_id_and_csrf_origin_protection(admin):
    assert admin.put('/api/admin/analytics', json=config(measurement_id='')).status_code == 422
    assert admin.put('/api/admin/analytics', json=config(), headers={'Origin':'https://evil.example'}).status_code == 403
    admin.headers.pop('X-CSRF-Token')
    assert admin.put('/api/admin/analytics', json=config()).status_code == 403


def test_public_bootstrap_and_csp_exclude_private_and_error_routes(admin, published_article):
    assert admin.put('/api/admin/analytics', json=config()).status_code == 200
    for path in ('/', '/?q=private-search', f'/articles/{published_article}', '/privacy/'):
        page = admin.get(path)
        assert page.status_code == 200
        assert 'data-measurement-id="G-TEST123456"' in page.text
        assert 'src="https://www.googletagmanager.com' not in page.text
        assert 'id="analytics-preferences"' in page.text
        csp = page.headers['content-security-policy']
        assert 'https://www.googletagmanager.com' in csp
        assert 'https://*.google-analytics.com' in csp
        assert "'unsafe-inline'" not in csp and "'unsafe-eval'" not in csp
    assert 'Optional analytics' in admin.get('/privacy/').text
    for path in ('/admin', '/admin/', '/library/', '/searches/', '/compare/', '/api/articles', '/api/admin/analytics', '/not-a-page', '/?limit=9999'):
        page = admin.get(path, headers={'Accept':'text/html'})
        assert 'id="analytics-config"' not in page.text, path
        assert 'googletagmanager.com' not in page.headers['content-security-policy'], path


def test_migration_adds_settings_without_changing_existing_article(store, article):
    with store.session() as db:
        before = dict(db.execute(text('SELECT * FROM articles WHERE id=:id'), {'id':article}).mappings().one())
    with store.engine.begin() as connection:
        connection.exec_driver_sql('DROP TABLE analytics_settings')
        connection.exec_driver_sql('PRAGMA user_version=11')
    store.migrate()
    with store.session() as db:
        assert db.execute(text('PRAGMA user_version')).scalar() == 12
        assert dict(db.execute(text('SELECT * FROM articles WHERE id=:id'), {'id':article}).mappings().one()) == before
        assert read_analytics(db) == dict(measurement_id='', enabled=False, revision=0)
        save_analytics(db, AnalyticsForm(**config()))
    store.migrate()
    store.check()
    with store.session() as db:
        assert read_analytics(db) == config(revision=1)


def test_corrupt_id_never_becomes_public_script(admin, store):
    with store.session() as db:
        db.add(AnalyticsSettings(id=1, measurement_id='bad\" onclick=evil', enabled=True, revision=1))
        db.commit()
    response = admin.get('/')
    assert 'id="analytics-config"' not in response.text
    assert 'googletagmanager.com' not in response.headers['content-security-policy']
