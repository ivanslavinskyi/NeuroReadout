"""Donation CMS publication preserves content and keeps utility URLs out of search."""
import json
from html.parser import HTMLParser

import pytest

from database import PageHistory, SitePage
from page_documents import render_document
from page_seeds import AUTHOR_PORTRAIT, paragraph, text
from site_pages import PAYPAL_DONATE_URL, PageEdit, save_page, page_action
from tools.publish_support_pages import build_plan, apply_plan, AUTHOR_PARAGRAPHS, PRIVACY_COPY


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.links.append(dict(attrs))


def snapshot(store):
    with store.session() as db:
        return [(p.id, p.draft, p.published, p.revision, p.published_at)
                for p in db.query(SitePage).order_by(SitePage.id)], db.query(PageHistory).count()


def test_publish_support_preserves_about_and_privacy_and_is_idempotent(store, client):
    before = snapshot(store)
    plan = build_plan(store)
    assert snapshot(store) == before  # dry-run has no writes
    assert [p['action'] for p in plan] == ['update', 'create', 'create', 'create', 'update']
    apply_plan(store, plan)
    after = snapshot(store)
    assert after[1] == before[1] + 10  # ordinary save/create and publish history
    assert all(p['action'] == 'unchanged' for p in build_plan(store))
    apply_plan(store, build_plan(store))
    assert snapshot(store) == after
    about = client.get('/about/')
    assert about.status_code == 200
    assert 'A searchable catalogue of neuroscience papers from PubMed and arXiv.' in about.text
    assert AUTHOR_PORTRAIT in about.text
    assert 'https://github.com/ivanslavinskyi/NeuroReadout' in about.text
    assert 'https://www.linkedin.com/in/ivan-slavinskyi-41975a213/' in about.text
    assert '/contact/' in about.text and 'Support the project' in about.text
    author_row = next(node for node in next(p['form'] for p in plan if p['slug'] == 'about')['document']['content']
                      if 'https://www.linkedin.com/' in json.dumps(node))
    author_links = Links(render_document({'type': 'doc', 'content': [author_row]})).links
    assert [a['href'] for a in author_links] == [
        'https://github.com/ivanslavinskyi/NeuroReadout',
        'https://www.linkedin.com/in/ivan-slavinskyi-41975a213/', PAYPAL_DONATE_URL]
    assert 'nofollow' in author_links[-1]['rel'].split()
    for value in AUTHOR_PARAGRAPHS:
        assert value in about.text
    privacy = client.get('/privacy/').text
    assert 'Browser storage' in privacy and PRIVACY_COPY in privacy
    paypal = next(a for a in Links(privacy).links if a['href'] == 'https://www.paypal.com/privacy')
    assert 'nofollow' in paypal['rel'].split()
    support = client.get('/support/')
    assert support.status_code == 200
    assert AUTHOR_PORTRAIT in support.text
    assert client.get(AUTHOR_PORTRAIT).status_code == 200
    cta = next(a for a in Links(support.text).links if a['href'] == PAYPAL_DONATE_URL)
    assert cta['class'] == 'button' and 'nofollow' in cta['rel'].split()
    assert 'name="robots" content="noindex' not in support.text
    for a in Links(support.text).links:
        if a['href'].startswith('/'):
            assert 'nofollow' not in a.get('rel', '').split()


def test_return_pages_never_enter_sitemap_or_navigation_even_if_footer_is_enabled(store, client):
    apply_plan(store, build_plan(store))
    for slug in ('support-thank-you', 'support-cancelled'):
        with store.session() as db:
            row = db.query(SitePage).filter_by(slug=slug).one()
            form = json.loads(row.draft)
            page_id, revision = row.id, row.revision
        with store.session() as db:
            saved = save_page(db, page_id, PageEdit(**(form | {'show_in_footer': True}), revision=revision))
            page_action(db, page_id, saved['revision'], 'publish')
        response = client.get('/' + slug + '/')
        assert response.status_code == 200
        assert 'name="robots" content="noindex' in response.text
        assert 'Payment confirmed' not in response.text
        assert '/' + slug + '/' not in client.get('/sitemap-pages.xml').text
        assert not any(a['href'] == '/' + slug + '/' for a in Links(client.get('/').text).links)
    thanks = client.get('/support-thank-you/').text
    assert any(a['href'] == '/' and a.get('class') == 'button' for a in Links(thanks).links)
    sitemap = client.get('/sitemap-pages.xml').text
    assert 'http://testserver/support/' in sitemap
    assert any(a['href'] == '/support/' for a in Links(client.get('/').text).links)


def test_publisher_refuses_existing_draft_and_stale_plan(store):
    plan = build_plan(store)
    with store.session() as db:
        row = db.query(SitePage).filter_by(slug='about').one()
        form, revision, page_id = json.loads(row.draft), row.revision, row.id
    with store.session() as db:
        save_page(db, page_id, PageEdit(**(form | {'description': 'An editor is working here'}), revision=revision))
    before = snapshot(store)
    with pytest.raises(ValueError, match='editorial review'):
        build_plan(store)
    with pytest.raises(ValueError):
        apply_plan(store, plan)
    assert snapshot(store) == before


@pytest.mark.parametrize('url,expected', [
    ('https://www.paypal.com/donate/?hosted_button_id=F9567KYRA299E', True),
    ('https://paypal.com/privacy', True),
    ('https://WWW.PAYPAL.COM/privacy', True),
    ('https://paypal.com.evil.example/', False),
    ('https://notpaypal.com/', False),
    ('/support/', False),
])
def test_paypal_nofollow_applies_to_real_paypal_hosts_only(url, expected):
    doc = {'type': 'doc', 'content': [paragraph(text('Link', url))]}
    anchor = Links(render_document(doc)).links[0]
    assert ('nofollow' in anchor['rel'].split()) is expected


def test_support_preview_has_same_safe_button_rendering(admin, store):
    plan = build_plan(store)
    form = next(p['form'] for p in plan if p['slug'] == 'support')
    result = admin.post('/api/admin/pages/preview', json=form)
    assert result.status_code == 200
    cta = next(a for a in Links(result.json()['html']).links if a['href'] == PAYPAL_DONATE_URL)
    assert cta['class'] == 'button' and 'nofollow' in cta['rel']
