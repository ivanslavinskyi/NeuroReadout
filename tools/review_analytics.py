"""Isolated GA4/admin browser acceptance; every Google request is intercepted.

Run with the project's Python: python tools/review_analytics.py
Uses installed headless Chrome unless BROWSER_CHANNEL=chromium is set. No real
catalogue, browser profile, Google property, worker or paid API is used.
"""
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
OUTPUT = ROOT / 'test-results' / 'analytics'
PASSWORD = 'analytics-browser-fixture-2026'
MEASUREMENT_ID = 'G-TEST123456'


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(('127.0.0.1', 0))
    listener.listen(128)
    base = f'http://127.0.0.1:{listener.getsockname()[1]}'
    os.environ.update(DATABASE_PATH=str(OUTPUT / f'fixture-{run_id}.db'),
                      SITEMAP_DIR=str(OUTPUT / f'sitemaps-{run_id}'),
                      SITE_URL=base, OPENAI_API_KEY='', ADMIN_PASSWORD='')
    sys.path.insert(0, str(ROOT))
    import uvicorn
    from playwright.sync_api import sync_playwright, expect
    from config import Settings
    from database import Database, AdminUser
    from auth import hash_password
    from main import create_app

    store = Database(Path(os.environ['DATABASE_PATH']))
    store.migrate()
    with store.session() as db:
        db.add(AdminUser(username='owner', password_hash=hash_password(PASSWORD)))
        db.commit()
    server = uvicorn.Server(uvicorn.Config(create_app(Settings.from_env(), store), log_level='error'))
    thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(.05)
    assert server.started, 'Disposable fixture server did not start'

    results, errors, console_errors, google_requests, screens, expected_console_errors = [], [], [], [], [], []
    page = None

    def passed(name):
        results.append(name)
        print('PASS', name, flush=True)

    def screenshot(page, name):
        target = OUTPUT / f'{name}.png'
        page.screenshot(path=str(target), full_page=False)
        screens.append(str(target.relative_to(ROOT)))

    def fits(page):
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Horizontal page overflow'
        panel = page.locator('#analytics-consent')
        if panel.count() and panel.is_visible():
            assert panel.evaluate('e => {const r=e.getBoundingClientRect();return r.left>=0 && r.right<=innerWidth && e.scrollWidth<=e.clientWidth;}'), 'Consent panel overflow'

    def attach(page):
        page.set_default_timeout(10000)
        page.on('pageerror', lambda error: errors.append(str(error)))
        def console_message(message):
            if message.type != 'error':
                return
            item = dict(text=message.text, location=message.location)
            path = urlsplit(message.location.get('url', '')).path
            if ((path == '/api/admin/session' and '401' in message.text)
                    or (path == '/api/admin/analytics' and '409' in message.text)):
                expected_console_errors.append(item)
            else:
                console_errors.append(item)
        page.on('console', console_message)
        # Browser-native leave prompts must not stall a failed test or cleanup.
        page.on('dialog', lambda dialog: dialog.accept())

    def goto(page, path):
        response = page.goto(base + path, wait_until='networkidle')
        assert response and response.status == 200, (path, response.status if response else None)

    def route_request(route):
        url = urlsplit(route.request.url)
        if url.netloc == urlsplit(base).netloc:
            return route.continue_()
        if url.hostname == 'www.googletagmanager.com' and url.path == '/gtag/js':
            google_requests.append(route.request.url)
            return route.fulfill(status=200, content_type='application/javascript',
                                 body='window.__gaMockLoads=(window.__gaMockLoads||0)+1;document.documentElement.dataset.gaMockLoads=String(window.__gaMockLoads);')
        # Never send any request to an external service, even on failure.
        google_requests.append('BLOCKED ' + route.request.url)
        return route.abort()

    try:
        with sync_playwright() as p:
            channel = os.getenv('BROWSER_CHANNEL', 'chrome')
            browser = p.chromium.launch(headless=True, **({} if channel == 'chromium' else {'channel': channel}))
            admin_context = browser.new_context(viewport={'width':1440,'height':1000})
            visitor_context = browser.new_context(viewport={'width':1440,'height':1000})
            for context in (admin_context, visitor_context):
                context.route('**/*', route_request)
            admin = admin_context.new_page()
            visitor = visitor_context.new_page()
            attach(admin); attach(visitor)
            page = visitor
            goto(visitor, '/')
            expect(visitor.locator('#analytics-config')).to_have_count(0)
            expect(visitor.locator('#analytics-consent')).to_have_count(0)
            assert not google_requests
            passed('disabled by default: no tag, consent prompt or Google request')

            page = admin
            goto(admin, '/admin#analytics')
            admin.locator('#login-form [name=username]').fill('owner')
            admin.locator('#login-form [name=password]').fill(PASSWORD)
            admin.locator('#login-form button[type=submit]').click()
            expect(admin.locator('#admin-app')).to_be_visible()
            admin.locator('[data-tab=analytics]').click()
            measurement = admin.locator('#analytics-measurement-id')
            enabled = admin.locator('#analytics-enabled')
            save = admin.locator('#analytics-save')
            expect(measurement).to_be_enabled()
            expect(measurement).to_have_value('')
            expect(enabled).not_to_be_checked()
            measurement.fill('GTM-BAD')
            save.click()
            expect(admin.locator('#analytics-error')).to_contain_text('GA4')
            measurement.fill('  g-test123456  ')
            enabled.check()
            save.click()
            expect(admin.locator('#analytics-message')).to_contain_text('Settings saved')
            expect(measurement).to_have_value(MEASUREMENT_ID)
            admin.reload(wait_until='networkidle')
            expect(measurement).to_be_enabled()
            expect(measurement).to_have_value(MEASUREMENT_ID)
            expect(enabled).to_be_checked()
            expect(admin.locator('#analytics-config')).to_have_count(0)
            assert not google_requests
            for width in (1440,390):
                admin.set_viewport_size({'width':width,'height':900})
                admin.locator('#tab-analytics').scroll_into_view_if_needed()
                fits(admin)
                screenshot(admin,f'admin-{width}')
            passed('admin invalid ID, normalized save, reload persistence, excluded tracking and responsive layout')

            # A concurrent update may not silently overwrite unsaved settings.
            admin.evaluate("""async () => {
                const settings=await window.neuroAdmin.api('analytics');
                await window.neuroAdmin.api('analytics','PUT',{...settings,measurement_id:'G-OTHER12345'});
            }""")
            measurement.fill('G-LOCAL12345')
            save.click()
            expect(admin.locator('#analytics-error')).to_contain_text('another tab')
            expect(measurement).to_have_value('G-LOCAL12345')
            expect(save).to_be_disabled()
            admin.locator('#analytics-reload').click()
            expect(measurement).to_have_value('G-OTHER12345')
            measurement.fill(MEASUREMENT_ID)
            save.click()
            expect(admin.locator('#analytics-message')).to_contain_text('Settings saved')
            passed('conflicting admin save keeps edits until explicit reload')

            page = visitor
            goto(visitor, '/?q=private-search#private-fragment')
            expect(visitor.locator('#analytics-consent')).to_be_visible()
            assert not google_requests
            for width in (1440,390):
                visitor.set_viewport_size({'width':width,'height':900})
                fits(visitor)
                screenshot(visitor,f'consent-{width}')
            expect(visitor.locator('#analytics-accept')).to_have_text('Got it')
            expect(visitor.locator('#analytics-decline')).to_be_hidden()
            visitor.locator('#analytics-close').click()
            expect(visitor.locator('#analytics-consent')).to_be_hidden()
            assert not google_requests
            visitor.locator('#analytics-preferences').click()
            expect(visitor.locator('#analytics-decline')).to_have_text('Disable analytics')
            visitor.locator('#analytics-decline').click()
            expect(visitor.locator('#analytics-consent')).to_be_hidden()
            visitor.reload(wait_until='networkidle')
            expect(visitor.locator('#analytics-consent')).to_be_hidden()
            assert not google_requests
            visitor.locator('#analytics-preferences').click()
            expect(visitor.locator('#analytics-consent')).to_be_visible()
            visitor.locator('#analytics-accept').click()
            expect(visitor.locator('html')).to_have_attribute('data-ga-mock-loads','1')
            events = visitor.evaluate('window.dataLayer.map(entry=>Array.from(entry))')
            pageviews = [entry for entry in events if entry[:2] == ['event','page_view']]
            assert len(pageviews) == 1, events
            payload = pageviews[0][2]
            assert payload['page_location'] == base + '/'
            assert payload['page_title'] == 'NeuroReadout'
            assert 'private-search' not in json.dumps(events, default=str) and 'private-fragment' not in json.dumps(events, default=str)
            assert len(google_requests) == 1 and google_requests[0].endswith('id=' + MEASUREMENT_ID)
            passed('decline persists with no Google traffic; acceptance loads one mocked tag and one sanitized page view')

            visitor.locator('#analytics-preferences').click()
            with visitor.expect_navigation(wait_until='networkidle'):
                visitor.locator('#analytics-decline').click()
            expect(visitor.locator('#analytics-consent')).to_be_hidden()
            assert visitor.evaluate('typeof window.gtag') == 'undefined'
            assert len(google_requests) == 1
            passed('withdrawal reloads the page with no analytics tag')

            # A previous acceptance must never load analytics in private routes.
            visitor.locator('#analytics-preferences').click()
            visitor.locator('#analytics-accept').click()
            expect(visitor.locator('html')).to_have_attribute('data-ga-mock-loads','1')
            expected_requests = len(google_requests)
            for path in ('/library/','/searches/','/compare/','/admin'):
                goto(visitor,path)
                expect(visitor.locator('#analytics-config')).to_have_count(0)
                assert visitor.evaluate('typeof window.gtag') == 'undefined'
                assert len(google_requests) == expected_requests
            passed('remembered acceptance does not load analytics on private pages or administration')

            # Administrator disabling survives reload and removes public bootstrap.
            page = admin
            enabled.uncheck()
            save.click()
            expect(admin.locator('#analytics-message')).to_contain_text('Visitor analytics is off')
            admin.reload(wait_until='networkidle')
            expect(enabled).not_to_be_checked()
            page = visitor
            goto(visitor,'/')
            expect(visitor.locator('#analytics-config')).to_have_count(0)
            expect(visitor.locator('#analytics-preferences')).to_have_count(0)
            assert len(google_requests) == expected_requests
            passed('administrator disable persists and removes visitor integration')

            assert not errors, errors
            assert not console_errors, console_errors
            browser.close()
    except Exception:
        if page is not None:
            try:
                screenshot(page,'failure')
            except Exception:
                pass
        raise
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        store.engine.dispose()
        report = dict(passed=results,page_errors=errors,console_errors=console_errors,
                      expected_console_errors=expected_console_errors,
                      google_requests_intercepted=google_requests,screenshots=screens,
                      fixture=str(store.path),base=base)
        (OUTPUT/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()
