"""CMS lifecycle, publication isolation, safe documents and explicit schema migration."""
import io
import json
from html.parser import HTMLParser
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin

from database import Article, PageAlias, PageHistory, SitePage
from page_seeds import AUTHOR_PORTRAIT


API = '/api/admin/pages'


def document(text='Original page text'):
    return {'type': 'doc', 'content': [
        {'type': 'paragraph', 'content': [{'type': 'text', 'text': text}]},
    ]}


def payload(slug='research-notes', **changes):
    return dict(title='Research notes', slug=slug, description='Published page description',
                document=document(), nav_label='Research notes', nav_order=20,
                show_in_footer=True) | changes


def create(admin, **changes):
    response = admin.post(API, json=payload(**changes))
    assert response.status_code == 201, response.text
    return response.json()


def save(admin, page, **changes):
    response = admin.put(f'{API}/{page["id"]}', json={
        'revision': page['revision'], **page['draft'], **changes,
    })
    assert response.status_code == 200, response.text
    return response.json()


def act(admin, page, action):
    response = admin.post(f'{API}/{page["id"]}/{action}', json={'revision': page['revision']})
    assert response.status_code == 200, response.text
    return response.json()


class PageHTML(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.links = []
        self.images = []
        self.description = None
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'a':
            self.links.append(attributes.get('href'))
        if tag == 'img':
            self.images.append(attributes)
        if tag == 'meta' and attributes.get('name') == 'description':
            self.description = attributes.get('content')


def sitemap_locations(client):
    response = client.get('/sitemap-pages.xml')
    assert response.status_code == 200
    xml = ElementTree.fromstring(response.content)
    return {node.text for node in xml.findall('{*}url/{*}loc')}


@pytest.mark.parametrize('method,path,body', [
    ('get', API, None),
    ('get', API+'/999999', None),
    ('get', API+'/999999/history', None),
    ('post', API, payload()),
    ('put', API+'/999999', dict(payload(), revision=0)),
    ('post', API+'/preview', payload()),
    ('post', API+'/999999/publish', {'revision': 0}),
    ('post', API+'/999999/history/1/restore', {'revision': 0}),
])
def test_page_management_requires_authentication(client, method, path, body):
    response = getattr(client, method)(path, **({'json': body} if body is not None else {}))
    assert response.status_code == 401


def test_page_mutations_require_csrf_and_same_origin(admin):
    for headers in [{'X-CSRF-Token': ''}, {'X-CSRF-Token': 'wrong'}, {'Origin': 'https://other.example'}]:
        assert admin.post(API, json=payload(), headers=headers).status_code == 403
        assert admin.post(API+'/preview', json=payload(), headers=headers).status_code == 403
    assert admin.get(API).json()['total'] == 5


def test_draft_edit_does_not_change_published_body_metadata_or_navigation(admin):
    page = create(admin)
    assert page['published'] is None
    assert admin.get('/research-notes/').status_code == 404
    assert '/research-notes/' not in PageHTML(admin.get('/').text).links
    preview = admin.post(API+'/preview', json=page['draft'])
    assert preview.status_code == 200
    assert 'Original page text' in preview.json()['html']

    page = act(admin, page, 'publish')
    assert page['has_unpublished_changes'] is False
    live = admin.get('/research-notes/')
    assert live.status_code == 200
    assert 'Original page text' in live.text
    assert PageHTML(live.text).description == 'Published page description'
    assert '/research-notes/' in PageHTML(admin.get('/').text).links
    assert 'http://testserver/research-notes/' in sitemap_locations(admin)

    page = save(admin, page, title='Private draft heading', slug='changed-notes',
                description='Private draft description', document=document('Private draft text'),
                nav_label='Private draft navigation', show_in_footer=False)
    assert page['has_unpublished_changes'] is True
    live = admin.get('/research-notes/')
    assert live.status_code == 200
    assert 'Original page text' in live.text
    assert 'Private draft' not in live.text
    assert PageHTML(live.text).description == 'Published page description'
    assert admin.get('/changed-notes/').status_code == 404
    assert '/research-notes/' in PageHTML(admin.get('/').text).links
    assert 'http://testserver/research-notes/' in sitemap_locations(admin)
    assert 'http://testserver/changed-notes/' not in sitemap_locations(admin)

    page = act(admin, page, 'publish')
    redirect = admin.get('/research-notes/', follow_redirects=False)
    assert redirect.status_code == 301
    assert redirect.headers['location'].endswith('/changed-notes/')
    live = admin.get('/changed-notes/')
    assert live.status_code == 200
    assert 'Private draft text' in live.text
    assert PageHTML(live.text).description == 'Private draft description'
    assert '/changed-notes/' not in PageHTML(admin.get('/').text).links
    assert 'http://testserver/changed-notes/' in sitemap_locations(admin)
    assert 'http://testserver/research-notes/' not in sitemap_locations(admin)


def test_stale_save_publish_and_trash_cannot_overwrite_changes(admin):
    page = create(admin)
    stale = page['revision']
    updated = save(admin, page, title='Newer draft heading')
    for path, body in [
        ('', dict(page['draft'], revision=stale)),
        ('/publish', {'revision': stale}),
        ('/trash', {'revision': stale}),
    ]:
        method = admin.put if path == '' else admin.post
        assert method(f'{API}/{page["id"]}'+path, json=body).status_code == 409
    current = admin.get(f'{API}/{page["id"]}').json()
    assert current['draft']['title'] == 'Newer draft heading'
    assert current['revision'] == updated['revision']
    assert current['published'] is None


@pytest.mark.parametrize('slug', ['admin', 'api', 'articles', 'topics', 'static', 'library', 'searches', 'compare', 'health'])
def test_reserved_page_addresses_are_rejected(admin, slug):
    response = admin.post(API, json=payload(slug=slug))
    assert response.status_code in (409, 422)
    assert admin.get(API).json()['total'] == 5


def test_live_draft_and_historical_addresses_cannot_be_taken_by_another_page(admin):
    page = create(admin)
    page = act(admin, page, 'publish')
    page = save(admin, page, slug='new-notes')
    for slug in ['research-notes', 'new-notes', 'about']:
        assert admin.post(API, json=payload(slug=slug)).status_code == 409
    page = act(admin, page, 'publish')
    assert admin.post(API, json=payload(slug='research-notes')).status_code == 409
    # Renaming to a page's own previous published URL is permitted.
    page = save(admin, page, slug='research-notes')
    page = act(admin, page, 'publish')
    assert admin.get('/research-notes/').status_code == 200
    assert admin.get('/new-notes/', follow_redirects=False).status_code == 301


def test_unpublish_trash_restore_never_represents_a_draft_as_public(admin):
    page = act(admin, create(admin), 'publish')
    page = act(admin, page, 'unpublish')
    assert page['published'] is None
    assert admin.get('/research-notes/').status_code == 404
    assert 'http://testserver/research-notes/' not in sitemap_locations(admin)
    page = act(admin, page, 'publish')
    page = act(admin, page, 'trash')
    assert page['status'] == 'trash'
    assert admin.get('/research-notes/').status_code == 404
    assert '/research-notes/' not in PageHTML(admin.get('/').text).links
    listed = admin.get(API+'?status=trash').json()
    assert [row['id'] for row in listed['results']] == [page['id']]
    assert admin.post(f'{API}/{page["id"]}/publish', json={'revision': page['revision']}).status_code in (409, 422)
    page = act(admin, page, 'restore')
    assert page['status'] == 'draft'
    assert page['published'] is None
    assert admin.get('/research-notes/').status_code == 404
    assert act(admin, page, 'publish')['status'] == 'published'


def test_history_restore_changes_draft_only_and_rejects_foreign_history(admin):
    page = create(admin)
    history = admin.get(f'{API}/{page["id"]}/history').json()['results']
    original_id = history[-1]['id']
    page = save(admin, page, document=document('Second version'))
    page = act(admin, page, 'publish')
    response = admin.post(f'{API}/{page["id"]}/history/{original_id}/restore', json={'revision': page['revision']})
    assert response.status_code == 200, response.text
    page = response.json()
    assert page['draft']['document'] == document()
    assert page['has_unpublished_changes'] is True
    assert 'Second version' in admin.get('/research-notes/').text
    other = create(admin, slug='other-notes')
    response = admin.post(f'{API}/{other["id"]}/history/{original_id}/restore', json={'revision': other['revision']})
    assert response.status_code == 404


def test_editor_preview_and_public_output_escape_text_and_reject_unsafe_documents(admin):
    attack = '<script>alert(1)</script><img src=x onerror=alert(2)>'
    page = create(admin, document=document(attack))
    preview = admin.post(API+'/preview', json=page['draft'])
    assert preview.status_code == 200
    html = preview.json()['html']
    assert '<script' not in html and 'onerror=' not in html.replace('&lt;img src=x onerror=alert(2)&gt;', '')
    assert '&lt;script&gt;' in html
    page = act(admin, page, 'publish')
    live = admin.get('/research-notes/').text
    assert '<script>alert(1)' not in live
    assert '&lt;script&gt;' in live

    unsafe = [
        {'type': 'doc', 'content': [{'type': 'script', 'text': 'alert(1)'}]},
        {'type': 'doc', 'content': [{'type': 'paragraph', 'content': [
            {'type': 'text', 'text': 'Click', 'marks': [{'type': 'link', 'attrs': {'href': 'javascript:alert(1)'}}]},
        ]}]},
        {'type': 'doc', 'content': [{'type': 'image', 'attrs': {'src': 'data:image/svg+xml,<svg onload=alert(1)>', 'alt': 'x'}}]},
    ]
    for invalid in unsafe:
        assert admin.post(API+'/preview', json=payload(document=invalid)).status_code == 422
        assert admin.put(f'{API}/{page["id"]}', json={**page['draft'], 'revision': page['revision'], 'document': invalid}).status_code == 422
    assert admin.get(f'{API}/{page["id"]}').json()['revision'] == page['revision']


def test_media_validates_decoded_images_and_requires_authorization(client, admin):
    image = io.BytesIO()
    Image.new('RGB', (2, 3), color=(53, 100, 81)).save(image, format='PNG')
    raw = image.getvalue()
    result = admin.post(API+'/media', content=raw, headers={'Content-Type': 'image/png'})
    assert result.status_code in (200, 201), result.text
    uploaded = result.json()
    assert (uploaded['width'], uploaded['height']) == (2, 3)
    response = client.get(uploaded['url'])
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('image/')
    assert Image.open(io.BytesIO(response.content)).size == (2, 3)
    assert admin.post(API+'/media', content=b'<svg onload="alert(1)"/>', headers={'Content-Type': 'image/svg+xml'}).status_code in (415, 422)
    assert admin.post(API+'/media', content=b'not an image', headers={'Content-Type': 'image/png'}).status_code in (415, 422)
    assert admin.post(API+'/media', content=b'x'*(5*1024*1024+1), headers={'Content-Type': 'image/png'}).status_code == 413
    assert admin.post(API+'/media', content=raw, headers={'Content-Type': 'image/png', 'X-CSRF-Token': ''}).status_code == 403
    client.cookies.clear()
    assert client.post(API+'/media', content=raw, headers={'Content-Type': 'image/png'}).status_code == 401


@pytest.mark.parametrize('field', ['title', 'description', 'nav_label'])
def test_page_metadata_rejects_lone_surrogates_with_validation_error(admin, field):
    # Send a legal JSON escape: HTTPX's JSON encoder rejects raw surrogate strings
    # before transmission, so that would not exercise the application's boundary.
    data = payload(**{field: 'Invalid \ud800 text'})
    encoded = json.dumps(data, ensure_ascii=True).encode('ascii')
    for path in [API, API+'/preview']:
        response = admin.post(path, content=encoded, headers={'Content-Type': 'application/json'})
        assert response.status_code == 422, response.text
    assert admin.get(API).json()['total'] == 5


def test_image_long_side_limit_and_private_metadata_removal(admin):
    oversized = io.BytesIO()
    Image.new('RGB', (12000, 1)).save(oversized, format='PNG')
    # Few pixels and a tiny compressed body must not bypass the per-side bound.
    assert admin.post(API+'/media', content=oversized.getvalue(),
                      headers={'Content-Type': 'image/png'}).status_code == 422

    raw = io.BytesIO()
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text('Comment', 'private image metadata')
    Image.new('RGB', (2, 3)).save(raw, format='PNG', pnginfo=metadata,
                                 icc_profile=b'private ICC profile marker')
    assert Image.open(io.BytesIO(raw.getvalue())).info['icc_profile'] == b'private ICC profile marker'
    uploaded = admin.post(API+'/media', content=raw.getvalue(), headers={'Content-Type': 'image/png'})
    assert uploaded.status_code in (200, 201), uploaded.text
    downloaded = admin.get(uploaded.json()['url'])
    assert downloaded.status_code == 200
    with Image.open(io.BytesIO(downloaded.content)) as clean:
        clean.load()
        assert clean.size == (2, 3)
        assert 'icc_profile' not in clean.info
        assert 'Comment' not in clean.info


def test_media_visibility_follows_published_references_not_drafts(admin):
    raw = io.BytesIO()
    Image.new('RGB', (2, 3)).save(raw, format='PNG')
    response = admin.post(API+'/media', content=raw.getvalue(), headers={'Content-Type': 'image/png'})
    assert response.status_code in (200, 201), response.text
    url = response.json()['url']
    rich = {'type': 'doc', 'content': [
        {'type': 'image', 'attrs': {'src': url, 'alt': 'Example image'}},
    ]}
    first = create(admin, document=rich)
    with TestClient(admin.app) as anonymous:
        assert anonymous.get(url).status_code == 404
        private = admin.get(url)
        assert private.status_code == 200
        assert private.headers['cache-control'] == 'private, no-store'

        first = act(admin, first, 'publish')
        public = anonymous.get(url)
        assert public.status_code == 200
        assert public.headers['cache-control'] == 'no-cache'

        first = act(admin, first, 'unpublish')
        assert anonymous.get(url).status_code == 404
        assert admin.get(url).headers['cache-control'] == 'private, no-store'

        first = act(admin, first, 'publish')
        second = act(admin, create(admin, slug='shared-image', document=rich), 'publish')
        first = act(admin, first, 'unpublish')
        assert anonymous.get(url).status_code == 200
        second = act(admin, second, 'trash')
        assert anonymous.get(url).status_code == 404
        assert admin.get(url).status_code == 200


def test_fresh_about_seed_publishes_author_links_and_bundled_portrait(client, store):
    # A fresh database has no uploaded copy: the route must use the bundled asset.
    assert not (store.path.parent / 'page-media' / AUTHOR_PORTRAIT.rsplit('/', 1)[1]).exists()
    response = client.get('/about/')
    assert response.status_code == 200
    page = PageHTML(response.text)
    assert 'https://github.com/ivanslavinskyi/NeuroReadout' in page.links
    assert 'https://www.linkedin.com/in/ivan-slavinskyi-41975a213/' in page.links
    portrait = next(image for image in page.images if image.get('src') == AUTHOR_PORTRAIT)
    assert portrait['data-align'] == 'left'
    assert (portrait['width'], portrait['height']) == ('128', '128')
    response = client.get(AUTHOR_PORTRAIT)
    assert response.status_code == 200
    assert response.headers['content-type'] == 'image/jpeg'
    assert response.headers['cache-control'] == 'no-cache'
    with Image.open(io.BytesIO(response.content)) as image:
        image.verify()
        assert image.format == 'JPEG'


def test_draft_removing_author_portrait_keeps_published_image_until_publish(admin):
    about = next(page for page in admin.get(API).json()['results'] if page['draft']['slug'] == 'about')
    with TestClient(admin.app) as anonymous:
        about = save(admin, about, document=document('About without a portrait'))
        assert about['has_unpublished_changes'] is True
        assert anonymous.get(AUTHOR_PORTRAIT).status_code == 200
        assert AUTHOR_PORTRAIT in anonymous.get('/about/').text
        about = act(admin, about, 'publish')
        assert AUTHOR_PORTRAIT not in anonymous.get('/about/').text
        assert anonymous.get(AUTHOR_PORTRAIT).status_code == 404
        assert admin.get(AUTHOR_PORTRAIT).status_code == 200


@pytest.mark.parametrize('action', ['unpublish', 'trash'])
def test_author_portrait_is_private_after_unpublish_or_trash_and_restore(admin, action):
    about = next(page for page in admin.get(API).json()['results'] if page['draft']['slug'] == 'about')
    history = admin.get(f'{API}/{about["id"]}/history').json()['results']
    original_id = history[-1]['id']
    with TestClient(admin.app) as anonymous:
        assert anonymous.get(AUTHOR_PORTRAIT).status_code == 200
        about = act(admin, about, action)
        assert anonymous.get('/about/').status_code == 404
        assert anonymous.get(AUTHOR_PORTRAIT).status_code == 404
        private = admin.get(AUTHOR_PORTRAIT)
        assert private.status_code == 200
        assert private.headers['cache-control'] == 'private, no-store'

        if action == 'trash':
            restored = act(admin, about, 'restore')
        else:
            response = admin.post(f'{API}/{about["id"]}/history/{original_id}/restore',
                                  json={'revision': about['revision']})
            assert response.status_code == 200, response.text
            restored = response.json()
        assert restored['status'] == 'draft'
        assert restored['published'] is None
        assert anonymous.get('/about/').status_code == 404
        assert anonymous.get(AUTHOR_PORTRAIT).status_code == 404
        assert admin.get(AUTHOR_PORTRAIT).status_code == 200


def test_v9_migration_imports_five_pages_and_preserves_articles_and_edits(store, article):
    with store.session() as db:
        before = db.get(Article, article)
        original = (before.title, before.summary, before.abstract, before.revision)
    with store.engine.begin() as connection:
        PageAlias.__table__.drop(connection)
        PageHistory.__table__.drop(connection)
        SitePage.__table__.drop(connection)
        connection.exec_driver_sql('PRAGMA user_version=9')
    store.migrate()
    with store.session() as db:
        pages = db.query(SitePage).all()
        assert {p.slug for p in pages} == {'about', 'methodology', 'contact', 'privacy', 'terms'}
        assert all(p.published and p.draft == p.published for p in pages)
        assert db.query(PageHistory).count() == 5
        current = db.get(Article, article)
        assert (current.title, current.summary, current.abstract, current.revision) == original
        about = db.query(SitePage).filter_by(slug='about').one()
        saved = json.loads(about.draft)
        saved['title'] = 'An editorial change after import'
        about.draft = json.dumps(saved)
        db.commit()
    store.migrate()
    with store.session() as db:
        assert db.query(SitePage).count() == 5
        assert db.query(PageHistory).count() == 5
        assert json.loads(db.query(SitePage).filter_by(slug='about').one().draft)['title'] == saved['title']
    with store.engine.connect() as connection:
        assert connection.exec_driver_sql('PRAGMA user_version').scalar() == 12
