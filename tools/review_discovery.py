"""Offline browser checks for semantic search, related research and library privacy.

Run with Playwright Chromium and WebKit installed. Uses the actual API, synthetic
papers and a deterministic replacement for the local ranking process.
"""
from datetime import date
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit
import uuid

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'test-results' / 'discovery'


def fixture(store):
    from content import ArticleContent, CONTENT_VERSION
    from database import Article, Category
    with store.session() as db:
        topic = Category(name='epilepsy', display_name='Epilepsy', search_queries='seizure')
        db.add(topic)
        db.flush()
        for i in range(1, 17):
            title = f'Seizure forecasting from long-term EEG recordings in adults · Study {i}'
            if i == 3:
                title += ' <img src=x onerror=alert(1)>'
            summary = 'A synthetic study examined EEG signals preceding a seizure. Confirm the methods in the original paper.'
            content = ArticleContent.model_validate(dict(
                topic_status='matched', primary_topic=topic.name, topic_ids=[topic.name],
                topic_reason='Epilepsy is the primary topic of this synthetic study.',
                title=title, summary=summary, seo_title=title, seo_description=summary,
                keywords=['seizure forecasting', 'EEG'], study_type='Observational study',
                study_design='observational', study_systems=['human'], limitations=None,
            )).model_dump()
            db.add(Article(title=title, abstract=summary, summary=summary, keywords='seizure forecasting, EEG',
                           ai_content=json.dumps(content), content_version=CONTENT_VERSION, ai_status='ready',
                           source='arXiv' if i == 4 else 'PubMed', source_id=str(40000000 + i),
                           slug=f'seizure-study-{i}', category_id=topic.id, is_hidden=i == 16,
                           publication_date=date(2026, 11, i), date_precision='day'))
        db.commit()


def exercise(engine, base, name):
    from playwright.sync_api import expect
    browser = engine.launch(headless=True)
    context = browser.new_context(viewport={'width':1440, 'height':1000})
    context.route('**/*', lambda route: route.continue_()
                  if urlsplit(route.request.url).netloc == urlsplit(base).netloc else route.abort())
    page = context.new_page()
    page.set_default_timeout(10000)
    errors, requests = [], []
    page.on('pageerror', lambda err: errors.append(str(err)))
    page.on('request', lambda req: requests.append(req) if req.url == base + '/api/discovery' else None)

    def visit(path):
        response = page.goto(base + path, wait_until='networkidle')
        assert response and response.status == 200, path

    def fits(selector):
        for width in (320, 390, 768, 1440):
            page.set_viewport_size(dict(width=width, height=920))
            page.evaluate("width => document.documentElement.dataset.theme = width === 390 ? 'dark' : 'light'", width)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (name, width, selector)
            if width in (390, 1440):
                page.locator(selector).evaluate("node => node.scrollIntoView({block:'start'})")
                page.screenshot(path=str(OUTPUT / f'{name}-{selector[1:]}-{width}.png'), animations='disabled')

    try:
        visit('/methodology/#semantic-search')
        page.locator('#semantic-search a[href="/#semantic-search"]').click()
        expect(page.locator('#semantic-query')).to_be_in_viewport()
        visit('/topics/epilepsy?source=PubMed&keyword=EEG&study_system=human')
        expect(page.locator('#semantic-search')).to_be_visible()
        page.screenshot(path=str(OUTPUT / f'{name}-default.png'))
        assert not requests
        initial = page.url
        count = page.locator('#feed-grid > article').count()
        page.locator('#semantic-example').click()
        result = page.locator('#semantic-results .discovery-card')
        expect(result).to_have_count(10)
        assert requests[-1].post_data_json['filters'] == dict(category_id=1, source='PubMed',
                                                              keyword='EEG', study_system='human')
        assert page.url == initial and page.locator('#feed-grid > article').count() == count
        expect(page.locator('#semantic-results img[src=x]')).to_have_count(0)
        expect(page.locator('#semantic-results [data-article="4"]')).to_have_count(0)
        expect(result.nth(2)).to_contain_text('<img src=x')
        result.first.locator('summary').click()
        expect(result.first.locator('details p').last).to_be_visible()
        result.first.locator('.save-button').click()
        expect(result.first.locator('.save-button')).to_have_attribute('aria-pressed', 'true')
        result.first.locator('.compare-button').click()
        expect(page.locator('#compare-count')).to_have_text('1')
        fits('#semantic-search')
        page.locator('#semantic-filters').click()
        page.locator('#research-filter-form [name=source]').select_option('arXiv')
        expect(page.locator('#semantic-results')).to_be_hidden()
        page.locator('#semantic-apply').click()
        expect(result).to_have_count(1)
        expect(result.first).to_contain_text('Preprint')
        visit('/?qv=2&q=unlikelyword')
        page.locator('#try-semantic').click()
        expect(result).to_have_count(10)
        assert requests[-1].post_data_json['q'] == 'unlikelyword'
        for query, message in [('empty', 'No close matches'), ('offline', 'unavailable'),
                               ('x ' * 21, '20 words')]:
            page.locator('#semantic-query').fill(query)
            page.locator('#semantic-submit').click()
            expect(page.locator('#semantic-search .discovery-status')).to_contain_text(message)
            expect(result).to_have_count(0)
        page.locator('#semantic-query').fill('slow')
        page.locator('#semantic-submit').click()
        page.locator('#semantic-query').fill('new wording')
        page.wait_for_timeout(600)
        expect(result).to_have_count(0)
        page.locator('#semantic-query').fill('PMID: 40000001')
        page.locator('#semantic-query').press('Enter')
        page.wait_for_url('**/*sort_by=relevance')
        assert parse_qs(urlsplit(page.url).query)['q'] == ['PMID: 40000001']
        expect(page.locator('#feed-grid > article')).to_have_count(1)
        visit('/?qv=2&q=PMID%3A%2099999999')
        expect(page.locator('#try-semantic')).to_have_count(0)
        visit('/articles/1')
        expect(page.locator('#related-results .discovery-card')).to_have_count(3)
        expect(page.locator('#related-results [data-article="1"]')).to_have_count(0)
        expect(page.locator('#related-results')).to_contain_text('Shared concept')
        fits('#related-research')
        page.locator('#compare-related').click()
        expect(page.locator('.comparison-paper')).to_have_count(4)
        prior = len(requests)
        visit('/library/')
        page.evaluate("""window.neuroStore.update(state => {
            state.collections = ['Private group'];
            for (let id=1; id<=8; id++) {
              state.library[id] = {saved:true, collections:['Private group'], note:'Private note'};
            }
            state.library[9] = {read:true};
        })""")
        expect(page.locator('#library-status')).to_contain_text('8 papers in this view')
        page.locator('#library-collection').select_option('Private group')
        expect(page.locator('#library-view-title')).to_have_text('Private group')
        page.locator('#library-discovery > summary').click()
        page.locator('#discovery-filter').fill('Study 7')
        expect(page.locator('#discovery-list input:visible')).to_have_count(1)
        page.locator('#discovery-filter').fill('')
        for i in (1, 2, 3):
            page.locator(f'#discovery-list input[value="{i}"]').check()
        expect(page.locator('#discovery-list input[value="4"]')).to_be_disabled()
        assert len(requests) == prior
        page.locator('#library-discover-submit').click()
        recs = page.locator('#library-discovery-results .discovery-card')
        expect(recs).to_have_count(6)
        assert requests[-1].post_data_json == {'mode':'library', 'ids':[1, 2, 3]}
        assert all(req.method == 'POST' and not req.headers.get('referer') for req in requests)
        assert recs.evaluate_all('nodes => nodes.map(n => +n.dataset.article)') == list(range(10, 16))
        fits('#library-discovery')
        recs.first.locator('.save-button').click()
        expect(recs).to_have_count(5)
        page.locator('#library-history').click()
        expect(page.locator('#library-discovery')).to_be_hidden()
        assert len(requests) == prior + 1
        assert not errors, errors
        print(f'PASS {name}: search, filters, exact lookup, errors, related papers, Compare, Library and privacy',
              flush=True)
    except Exception:
        page.screenshot(path=str(OUTPUT / f'{name}-failure.png'))
        raise
    finally:
        context.close()
        browser.close()


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    run = uuid.uuid4().hex
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    listener.listen(128)
    base = f'http://127.0.0.1:{listener.getsockname()[1]}'
    os.environ.update(DATABASE_PATH=str(OUTPUT / f'fixture-{run}.db'), SITE_URL=base,
                      SITEMAP_DIR=str(OUTPUT / f'sitemaps-{run}'), SEMANTIC_ENABLED='1',
                      OPENAI_API_KEY='', ADMIN_PASSWORD='')
    sys.path.insert(0, str(ROOT))
    import uvicorn
    from playwright.sync_api import sync_playwright
    from sqlalchemy import text
    from config import Settings
    from database import Database
    from main import create_app

    store = Database(Path(os.environ['DATABASE_PATH']))
    store.migrate()
    fixture(store)
    app = create_app(Settings.from_env(), store)

    def rank(payload):
        if payload['q'] == 'slow':
            time.sleep(.4)
        if payload['q'] == 'offline':
            raise OSError('Synthetic interruption')
        with store.session() as db:
            revision = db.scalar(text('SELECT requested_revision FROM sitemap_state WHERE id=1'))
        return dict(ids=[] if payload['q'] == 'empty' else list(range(1, 17)), revision=revision)

    app.state.discovery_rank = rank
    server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
    thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.05)
        assert server.started, 'Isolated server did not start'
        with sync_playwright() as playwright:
            for name in ('chromium', 'webkit'):
                exercise(getattr(playwright, name), base, name)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        store.engine.dispose()


if __name__ == '__main__':
    main()
