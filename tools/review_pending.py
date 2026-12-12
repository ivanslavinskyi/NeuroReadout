"""Isolated browser acceptance for pending groups; no external requests or model calls."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
import uuid
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'test-results' / 'pending'


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(('127.0.0.1', 0))
    listener.listen(128)
    base = f'http://127.0.0.1:{listener.getsockname()[1]}'
    os.environ.update(DATABASE_PATH=str(OUTPUT / f'fixture-{run_id}.db'),
                      SITEMAP_DIR=str(OUTPUT / f'sitemaps-{run_id}'), SITE_URL=base,
                      OPENAI_API_KEY='', ADMIN_PASSWORD='')
    sys.path.insert(0, str(ROOT))
    import uvicorn
    from playwright.sync_api import sync_playwright, expect
    from config import Settings
    from database import Database, AdminUser, Article
    from content import ArticleContent, CONTENT_VERSION
    from auth import hash_password
    from main import create_app

    password = 'pending-groups-browser-fixture'
    store = Database(Path(os.environ['DATABASE_PATH']))
    store.migrate()
    with store.session() as db:
        db.add(AdminUser(username='owner', password_hash=hash_password(password)))
        for number, (lane, summary, version, status) in enumerate([
            ('new', None, 0, 'pending'), ('updates', None, 0, 'pending'),
            (None, None, 0, 'pending'), ('new', 'Existing summary.', 0, 'pending'),
            ('bootstrap', None, 1, 'pending'), ('new', 'Ready summary.', 0, 'ready'),
            ('new', None, 0, 'failed')
        ], 1):
            db.add(Article(title=f'Queue fixture {number}', abstract='Source abstract for a local browser fixture.',
                           source='PubMed', source_id=str(number), slug=f'queue-fixture-{number}',
                           discovery_lane=lane, summary=summary, content_version=version, ai_status=status))
        content = ArticleContent.model_validate(dict(title='Processed publication',
            summary='Published source summary.', seo_title='Processed publication',
            seo_description='Source summary for browser acceptance.', keywords=[],
            study_type='Observational study', limitations=None)).model_dump()
        peer = Article(title='Processed publication', source='PubMed', source_id='8', slug='processed-publication',
                       doi='10.1234/browser-linked', ai_status='ready', ai_content=json.dumps(content),
                       content_version=CONTENT_VERSION)
        db.add(peer); db.flush()
        peer_id = peer.id
        db.add(Article(title='Covered preprint', source='arXiv', source_id='9', slug='covered-preprint',
                       doi='10.1234/browser-linked', ai_status='pending', discovery_lane='new'))
        db.commit()
    server = uvicorn.Server(uvicorn.Config(create_app(Settings.from_env(), store), log_level='error'))
    thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(.05)
    assert server.started, 'Fixture server did not start'

    errors, passed, screenshots, blocked = [], [], [], []
    success = False
    def check(name):
        passed.append(name)
        print('PASS', name, flush=True)
    def capture(page, name, selector=None):
        target = OUTPUT / f'{name}.png'
        if selector:
            page.locator(selector).screenshot(path=str(target))
        else:
            page.screenshot(path=str(target), full_page=False)
        screenshots.append(str(target.relative_to(ROOT)))
    def local_only(route):
        if urlsplit(route.request.url).netloc == urlsplit(base).netloc:
            return route.continue_()
        blocked.append(route.request.url)
        return route.abort()
    try:
        with sync_playwright() as p:
            channel = os.getenv('BROWSER_CHANNEL', 'chrome')
            browser = p.chromium.launch(headless=True, **({} if channel == 'chromium' else {'channel': channel}))
            context = browser.new_context(viewport={'width':1440,'height':1000})
            context.route('**/*', local_only)
            page = context.new_page()
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(base + '/admin#status', wait_until='networkidle')
            page.locator('#login-form [name=username]').fill('owner')
            page.locator('#login-form [name=password]').fill(password)
            page.locator('#login-form button[type=submit]').click()
            expect(page.locator('#pending-metrics .metric')).to_have_count(4)
            expect(page.locator('#status-metrics .metric')).to_have_count(4)
            expect(page.locator('#pending-total')).to_have_text('5 pending · 1 linked version')
            for group, count in [('new',1), ('archive',2), ('updates',2), ('linked',1)]:
                expect(page.locator(f'[data-pending-group={group}] strong')).to_have_text(str(count))
            check('Status separates linked versions from new arrivals, archive and updates')
            for width in (1440, 390):
                page.set_viewport_size({'width':width,'height':1000})
                page.locator('#pending-heading').scroll_into_view_if_needed()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Horizontal overflow'
                for card in page.locator('#pending-metrics .metric').all():
                    assert card.evaluate('e => e.scrollWidth <= e.clientWidth'), 'Metric overflows'
                capture(page, f'status-{width}')
                capture(page, f'pending-{width}', '#pending-generation')
            check('Pending cards fit at 390 and 1440 pixels')
            page.set_viewport_size({'width':1440,'height':1000})
            for group, count in [('new',1), ('archive',2), ('updates',2), ('linked',1)]:
                page.goto(base + '/admin#status', wait_until='networkidle')
                page.locator(f'[data-pending-group={group}]').click()
                expect(page.locator('#pending-group')).to_have_value(group)
                expect(page.locator('#admin-search [name=status]')).to_have_value('pending')
                expect(page.locator('#admin-results')).to_contain_text(f'{count} articles')
                expect(page.locator('#clear-pending-group')).to_be_visible()
                if group == 'linked':
                    expect(page.locator('#admin-articles')).to_contain_text('Already processed as PubMed')
                    expect(page.locator('#admin-articles .state-label')).to_have_text('covered')
                    expect(page.locator(f'#admin-articles a[href="/admin?article={peer_id}"]')).to_be_visible()
            check('Every pending card opens matching articles with the selected group visible')
            page.goto(base + '/admin?status=pending&pending_group=archive&source=PubMed&q=Queue#articles', wait_until='networkidle')
            expect(page.locator('#admin-results')).to_contain_text('2 articles')
            page.locator('#pending-group').select_option('new')
            expect(page.locator('#admin-results')).to_contain_text('1 articles')
            assert 'source=PubMed' in page.url and 'q=Queue' in page.url and 'pending_group=new' in page.url
            page.reload(wait_until='networkidle')
            expect(page.locator('#pending-group')).to_have_value('new')
            page.locator('#clear-pending-group').click()
            expect(page.locator('#admin-results')).to_contain_text('5 articles')
            assert 'pending_group=' not in page.url and 'source=PubMed' in page.url and 'q=Queue' in page.url
            page.locator('#pending-group').select_option('updates')
            expect(page.locator('#admin-results')).to_contain_text('2 articles')
            page.locator('#admin-search [name=status]').select_option('ready')
            expect(page.locator('#pending-group')).to_have_value('')
            page.locator('#admin-search .search-row button').click()
            expect(page.locator('#admin-results')).to_contain_text('2 articles')
            assert 'status=ready' in page.url and 'pending_group=' not in page.url
            check('Group changes, reload, clear and status changes preserve other filters without hidden restrictions')
            for width in (1440,390):
                page.set_viewport_size({'width':width,'height':1000})
                page.locator('#pending-group').scroll_into_view_if_needed()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Filter overflow'
                capture(page, f'filters-{width}')
            with store.session() as db:
                row = db.query(Article).filter_by(source_id='1').one()
                row.ai_status = 'ready'
                row.summary = 'Newly completed summary.'
                db.commit()
            page.goto(base + '/admin#status', wait_until='networkidle')
            expect(page.locator('[data-pending-group=new] strong')).to_have_text('0')
            expect(page.locator('[data-pending-group=new]')).to_contain_text('No new arrivals waiting.')
            expect(page.locator('#pending-total')).to_have_text('4 pending · 1 linked version')
            page.locator('[data-pending-group=new]').click()
            expect(page.locator('#admin-results')).to_contain_text('0 articles')
            expect(page.locator('#admin-articles')).to_contain_text('No articles match these filters.')
            check('Empty new-arrival queue is explicit and its card opens an empty filtered list')
            assert not errors, errors
            assert not blocked, blocked
            context.close(); browser.close()
            success = True
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        store.engine.dispose()
        (OUTPUT / 'report.json').write_text(json.dumps(dict(success=success, passed=passed,
            page_errors=errors, external_requests=blocked, screenshots=screenshots),indent=2),encoding='utf-8')
    print('PASS pending browser acceptance', flush=True)


if __name__ == '__main__':
    main()
