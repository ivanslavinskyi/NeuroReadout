"""Offline browser acceptance for feed filters, page sizes and progressive loading.

Run from app: python tools/review_feed_pagination.py
Uses installed headless Chrome, synthetic papers and an isolated browser context.
No production data, external requests, account credentials or model calls.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date
import json
import os
from pathlib import Path
import re
import socket
import sys
import threading
import time
from urllib.parse import parse_qs, urljoin, urlsplit
import uuid

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'test-results' / 'feed-pagination'


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(('127.0.0.1', 0)); listener.listen(128)
    base = f'http://127.0.0.1:{listener.getsockname()[1]}'
    os.environ.update(DATABASE_PATH=str(OUTPUT / f'fixture-{run_id}.db'), SITE_URL=base,
                      SITEMAP_DIR=str(OUTPUT / f'sitemaps-{run_id}'), OPENAI_API_KEY='', ADMIN_PASSWORD='')
    sys.path.insert(0, str(ROOT))
    import uvicorn
    from playwright.sync_api import sync_playwright, expect
    from config import Settings
    from content import ArticleContent, CONTENT_VERSION
    from database import Database, Article, Category
    from main import create_app

    store = Database(Path(os.environ['DATABASE_PATH'])); store.migrate()
    with store.session() as db:
        imaging = Category(name='imaging', display_name='Brain imaging', search_queries='imaging')
        epilepsy = Category(name='epilepsy', display_name='Epilepsy', search_queries='epilepsy')
        db.add_all([imaging, epilepsy]); db.flush()
        for index in range(1, 271):
            topic = imaging if index <= 240 else epilepsy
            title = f'Fixture {topic.name} paper {index:03d}'
            summary = 'A synthetic observational study of 40 adults found an association. Causation was not established.'
            content = ArticleContent.model_validate(dict(
                topic_status='matched', primary_topic=topic.name, topic_ids=[topic.name],
                topic_reason='The topic is central to this synthetic acceptance fixture.',
                title=title, summary=summary, seo_title=title, seo_description='Synthetic pagination acceptance example.',
                keywords=[topic.name], study_type='Observational study', study_design='observational',
                study_systems=['human'], methods=['fmri'], conditions=[], population='Adults',
                sample_size='40 adults', limitations='Synthetic fixture only.',
            )).model_dump()
            db.add(Article(title=title, abstract=summary, summary=summary, keywords=topic.name,
                           ai_content=json.dumps(content), content_version=CONTENT_VERSION, ai_status='ready',
                           source='PubMed' if index % 2 else 'arXiv', source_id=f'feed-fixture-{index}',
                           url=f'https://example.org/feed-fixture-{index}', slug=f'feed-fixture-{index}',
                           category_id=topic.id, publication_date=date(2026, 11, 1), date_precision='day',
                           authors='Synthetic Fixture Team', journal='Acceptance Research',
                           source_record=json.dumps({'source_text_type':'abstract', 'abstract':summary})))
        db.commit()

    server = uvicorn.Server(uvicorn.Config(create_app(Settings.from_env(), store), log_level='error'))
    thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True); thread.start()
    deadline = time.monotonic() + 15
    while not server.started and thread.is_alive() and time.monotonic() < deadline: time.sleep(.05)
    assert server.started, 'Isolated fixture server did not start'
    checks, errors, screens = [], [], []
    page = None

    def passed(name):
        checks.append(name); print('PASS ' + name, flush=True)

    @contextmanager
    def browser_session():
        with sync_playwright() as playwright:
            try:
                yield playwright
            except Exception:
                if page is not None:
                    try: page.screenshot(path=str(OUTPUT / 'failure.png'), full_page=False)
                    except Exception: pass
                raise

    try:
        with browser_session() as p:
            channel = os.getenv('BROWSER_CHANNEL', 'chrome')
            browser = p.chromium.launch(headless=True, **({} if channel == 'chromium' else {'channel':channel}))

            def new_context(js=True):
                context = browser.new_context(viewport={'width':1440,'height':1000}, java_script_enabled=js)
                context.route('**/*', lambda route: route.continue_() if urlsplit(route.request.url).netloc == urlsplit(base).netloc else route.abort())
                return context

            context = new_context(); page = context.new_page(); page.set_default_timeout(10000)
            page.on('pageerror', lambda error: errors.append(str(error)))

            def goto(path):
                response = page.goto(base + path, wait_until='networkidle')
                assert response and response.status == 200, (path, response.status if response else None)

            def ids():
                return page.locator('#feed-grid > .article-card').evaluate_all('(cards) => cards.map(c => Number(c.dataset.article))')

            def count(value):
                expect(page.locator('#feed-grid > .article-card')).to_have_count(value)

            def query(): return parse_qs(urlsplit(page.url).query)

            def screenshot(name, locator=None):
                path = OUTPUT / (name + '.png')
                if locator is not None: locator.screenshot(path=str(path))
                else: page.screenshot(path=str(path), full_page=False)
                screens.append(str(path.relative_to(ROOT)))

            def fits():
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Horizontal page overflow'

            def load_more(expected):
                page.locator('#load-more').click(); count(expected)
                expect(page.locator('#load-more')).not_to_be_disabled()

            goto('/?sort_by=id&order=asc&limit=20&offset=40')
            count(20); assert ids() == list(range(41,61))
            page.locator('#research-explorer > summary').click()
            expect(page.locator('#apply-filters')).to_be_visible()
            assert not page.locator('.facet-filters').evaluate('(element) => element.open')
            old_url = page.url
            if not page.locator('#research-explorer').evaluate('e => e.open'):
                page.locator('#research-explorer > summary').click()
            page.locator('#research-filter-form [name=source]').select_option('PubMed')
            assert page.url == old_url and ids() == list(range(41,61))
            page.locator('#apply-filters').click(); page.wait_for_load_state('networkidle')
            count(20); assert ids() == list(range(1,40,2))
            assert query().get('source') == ['PubMed'] and not query().get('offset')
            if not page.locator('#research-explorer').evaluate('e => e.open'):
                page.locator('#research-explorer > summary').click()
            page.locator('#research-filter-form [name=order]').select_option('desc')
            page.locator('#apply-filters').click(); page.wait_for_load_state('networkidle')
            assert ids() == list(range(269,230,-2))
            passed('Filters and sorting apply explicitly and reset pagination')

            goto('/topics/imaging?source=PubMed&method=fmri&sort_by=id&order=asc&limit=20&offset=20')
            page.locator('#page-size').select_option('50')
            page.locator('#page-size-form button[type=submit]').click(); page.wait_for_load_state('networkidle')
            count(50); assert ids() == list(range(1,100,2))
            assert urlsplit(page.url).path == '/topics/imaging'
            assert query().get('source') == ['PubMed'] and query().get('method') == ['fmri'] and not query().get('offset')
            assert any(cookie['name'] == 'neuro-page-size' and cookie['value'] == '50' for cookie in context.cookies())
            goto('/?sort_by=id&order=asc'); count(50)
            goto('/?sort_by=id&order=asc&limit=20'); count(20)
            passed('Page size preserves topic filters, resets offset and persists as an overridable preference')

            # Appending uses the applied query, even when the filter controls have unsaved edits.
            original_url = page.url
            page.evaluate("window.feedAcceptanceMarker = 'same-document'")
            if not page.locator('#research-explorer').evaluate('e => e.open'):
                page.locator('#research-explorer > summary').click()
            page.locator('#research-filter-form [name=source]').select_option('arXiv')
            page.locator('[data-feed-view=compact]').click()
            page.evaluate("window.neuroStore.update(s => {s.library['21']={saved:true,read:true};})")
            page.locator('#load-more').scroll_into_view_if_needed(); page.locator('#load-more').focus()
            scroll_position = page.evaluate('window.scrollY')
            page.evaluate("window.feedAcceptanceFirstCard = document.querySelector('#feed-grid > .article-card')")
            load_more(40); assert ids() == list(range(1,41))
            assert page.url == original_url and page.evaluate('window.feedAcceptanceMarker') == 'same-document'
            assert page.evaluate("window.feedAcceptanceFirstCard === document.querySelector('#feed-grid > .article-card')")
            assert abs(page.evaluate('window.scrollY') - scroll_position) <= 2
            assert page.evaluate("document.activeElement.closest('.article-card')?.dataset.article") == '21'
            next_query = parse_qs(urlsplit(page.locator('[data-page-next]').get_attribute('href')).query)
            assert next_query.get('offset') == ['40'] and next_query.get('order') == ['asc']
            assert not next_query.get('source')
            expect(page.locator('#feed-page-range')).to_contain_text('40')
            new_card = page.locator('#feed-grid [data-article="21"]')
            expect(new_card.locator('.save-button')).to_have_attribute('aria-pressed','true')
            expect(new_card.locator('.article-summary')).not_to_be_visible()
            new_card.locator('.summary-toggle').click(); expect(new_card.locator('.article-summary')).to_be_visible()
            new_card.locator('.paper-more-actions > summary').click()
            expect(new_card.locator('.read-button')).to_have_attribute('aria-pressed','true')
            new_card.locator('.read-button').click()
            assert page.evaluate("window.neuroStore.read().library['21'].read") is False
            new_card.locator('.compare-button').click(); expect(page.locator('#compare-count')).to_have_text('1')
            page.locator('#feed-grid [data-article="22"] .save-button').click()
            assert page.evaluate("window.neuroStore.read().library['22'].saved") is True
            load_more(60); assert ids() == list(range(1,61))
            assert len(ids()) == len(set(ids()))
            assert page.url == original_url and page.evaluate('window.feedAcceptanceMarker') == 'same-document'
            passed('Repeated Load more appends without reload, preserves applied query and initializes all card actions')

            # A failed request keeps existing results and permits the same next page to be retried.
            goto('/?sort_by=id&order=asc&limit=20')
            next_url = urljoin(base, page.locator('#load-more').get_attribute('data-next-url'))
            def fail_page(route): route.fulfill(status=503, content_type='text/html', body='Temporary fixture error')
            page.route(next_url, fail_page)
            page.locator('#load-more').click()
            expect(page.locator('#load-more-status')).to_contain_text(re.compile('retry|try|could|failed|unable', re.I))
            count(20); assert ids() == list(range(1,21))
            expect(page.locator('#load-more')).not_to_be_disabled()
            page.unroute(next_url, fail_page)
            load_more(40); assert ids() == list(range(1,41))
            passed('Load-more failure preserves results and a retry appends the expected next page')

            # Exercise the back/forward lifecycle deterministically with a delayed response.
            goto('/?sort_by=id&order=asc&limit=20')
            next_url = urljoin(base, page.locator('#load-more').get_attribute('data-next-url'))
            delayed_html = context.request.get(next_url).text()
            pending_routes = []
            def delay_page(route): pending_routes.append(route)
            page.route(next_url, delay_page)
            with page.expect_request(next_url): page.locator('#load-more').click()
            expect(page.locator('#load-more')).to_be_disabled()
            expect(page.locator('#load-more-status')).to_contain_text('Loading up to')
            assert len(pending_routes) == 1
            with page.expect_event('requestfailed', predicate=lambda request: request.url == next_url) as cancelled:
                page.evaluate("""() => {
                    window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true}));
                    window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}));
                }""")
                pending_routes[0].fulfill(status=200, content_type='text/html', body=delayed_html)
            assert 'aborted' in cancelled.value.failure.lower()
            expect(page.locator('#load-more')).to_be_enabled()
            expect(page.locator('#load-more')).to_have_text('Load more')
            expect(page.locator('#load-more-status')).to_have_text('Loading was interrupted. Select Load more to continue.')
            count(20); assert ids() == list(range(1,21))
            page.unroute(next_url, delay_page)
            load_more(40); assert ids() == list(range(1,41))
            assert len(ids()) == len(set(ids()))
            passed('Interrupted loading aborts its request, restores usable controls and retries once')

            # A stale/redirected page with the wrong offset is rejected, rather than appended twice.
            goto('/?sort_by=id&order=asc&limit=20')
            original_html = page.content()
            next_url = urljoin(base, page.locator('#load-more').get_attribute('data-next-url'))
            def wrong_page(route): route.fulfill(status=200, content_type='text/html', body=original_html)
            page.route(next_url, wrong_page); page.locator('#load-more').click()
            expect(page.locator('#load-more-status')).to_contain_text(re.compile('refresh|changed', re.I))
            count(20); assert ids() == list(range(1,21))
            page.unroute(next_url, wrong_page)
            passed('A mismatched page response never inserts duplicate results')

            # If the catalogue shifts between requests, append only genuinely new cards.
            goto('/?sort_by=id&order=asc&limit=20')
            next_url = urljoin(base, page.locator('#load-more').get_attribute('data-next-url'))
            def overlapping_page(route):
                response = route.fetch()
                html = response.text().replace('data-article="21"', 'data-article="20"')
                route.fulfill(response=response, body=html)
            page.route(next_url, overlapping_page); load_more(39)
            assert ids() == list(range(1,21)) + list(range(22,41))
            expect(page.locator('#load-more-status')).to_contain_text('Duplicate')
            expect(page.locator('#feed-page-range')).to_contain_text('39 papers shown')
            page.unroute(next_url, overlapping_page)
            load_more(59); assert ids() == list(range(1,21)) + list(range(22,61))
            passed('Overlapping catalogue pages are deduplicated and later loading continues')

            goto('/?sort_by=id&order=asc&limit=20')
            page.locator('#page-size').select_option('250')
            page.locator('#page-size-form button[type=submit]').click(); page.wait_for_load_state('networkidle')
            count(250); assert ids() == list(range(1,251))
            page.locator('#load-more').click(); count(270)
            assert ids() == list(range(1,271))
            expect(page.locator('#load-more')).not_to_be_visible()
            expect(page.locator('[data-page-next]')).not_to_be_visible()
            expect(page.locator('#feed-page-range')).to_contain_text('270')
            passed('250 papers per request is supported and the last appended page ends pagination')

            # Starting on an ordinary later page keeps Previous before that initial page.
            goto('/topics/imaging?source=PubMed&method=fmri&sort_by=id&order=asc&limit=20&offset=20')
            previous = page.locator('[data-page-prev]').get_attribute('href')
            load_more(40); assert ids() == list(range(41,120,2))
            assert page.locator('[data-page-prev]').get_attribute('href') == previous
            next_query = parse_qs(urlsplit(page.locator('[data-page-next]').get_attribute('href')).query)
            assert next_query.get('offset') == ['60'] and next_query.get('source') == ['PubMed'] and next_query.get('method') == ['fmri']
            passed('Topic Load more preserves filters and navigates to the next unshown page')

            goto('/?sort_by=id&order=asc&limit=20')
            page.locator('#research-explorer > summary').click()
            for width in (320,390,1440):
                page.set_viewport_size({'width':width,'height':1000})
                if not page.locator('.facet-filters').evaluate('(element) => element.open'):
                    page.locator('.facet-filters > summary').click()
                page.locator('#apply-filters').scroll_into_view_if_needed(); fits()
                screenshot(f'01-filter-action-{width}')
                page.locator('#feed-navigation').scroll_into_view_if_needed(); fits()
                expect(page.locator('#load-more')).to_be_visible()
                expect(page.locator('#page-size')).to_be_visible()
                screenshot(f'02-pagination-{width}', page.locator('#feed-navigation'))
            passed('Filter action and pagination controls fit 320, 390 and 1440 px')

            # Progressive enhancement: all basic discovery controls still submit without JavaScript.
            nojs = new_context(js=False); nojs_page = nojs.new_page()
            nojs_page.on('pageerror', lambda error: errors.append(str(error)))
            nojs_page.goto(base + '/?sort_by=id&order=asc&limit=20', wait_until='networkidle')
            expect(nojs_page.locator('#load-more')).not_to_be_visible()
            nojs_page.locator('[data-page-next]').click(); nojs_page.wait_for_load_state('networkidle')
            assert parse_qs(urlsplit(nojs_page.url).query)['offset'] == ['20']
            nojs_page.locator('#page-size').select_option('250')
            nojs_page.locator('#page-size-form button[type=submit]').click(); nojs_page.wait_for_load_state('networkidle')
            expect(nojs_page.locator('#feed-grid > .article-card')).to_have_count(250)
            nojs_page.locator('#research-explorer > summary').click()
            nojs_page.locator('#research-filter-form [name=source]').select_option('PubMed')
            nojs_page.locator('#apply-filters').click(); nojs_page.wait_for_load_state('networkidle')
            expect(nojs_page.locator('#feed-grid > .article-card')).to_have_count(135)
            assert parse_qs(urlsplit(nojs_page.url).query)['limit'] == ['250']
            nojs.close(); passed('Without JavaScript, Apply filters, page size and ordinary pagination still work')

            assert not errors, errors
            context.close(); browser.close()
        report = {'passed':len(checks),'checks':checks,'page_errors':errors,'screenshots':screens,
                  'fixture_only':True,'fixture_papers':270,'widths':[320,390,1440]}
        (OUTPUT/'results.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(report),flush=True)
    except Exception as error:
        (OUTPUT/'results.json').write_text(json.dumps({'passed':len(checks),'checks':checks,'error':str(error),
            'page_errors':errors,'screenshots':screens,'fixture_only':True},indent=2)+'\n',encoding='utf-8')
        raise
    finally:
        server.should_exit=True; thread.join(timeout=10); listener.close(); store.engine.dispose()


if __name__ == '__main__':
    main()
