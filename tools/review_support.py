"""Offline donation acceptance: disposable CMS and research data, no payment requests."""
import json
import os
import socket
import sys
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import ROOT, Settings
from content import ArticleContent, CONTENT_VERSION
from database import Article, Category, Database
from main import create_app
from tools.publish_support_pages import apply_plan, build_plan


OUTPUT = ROOT / 'test-results' / 'support'
PAYPAL = 'https://www.paypal.com/donate/?hosted_button_id=F9567KYRA299E'
WIDTHS = (320, 390, 1440)
THEMES = ('light', 'dark')


def fits(page):
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Page overflows horizontally'


def contrast(colors):
    def luminance(color):
        numbers = [float(c) / 255 for c in color.removeprefix('rgb(').removesuffix(')').split(',')]
        linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in numbers]
        return sum(c * weight for c, weight in zip(linear, (.2126, .7152, .0722)))
    light, dark = sorted((luminance(colors['color']), luminance(colors['backgroundColor'])), reverse=True)
    return (light + .05) / (dark + .05)


def check_button(button):
    expect(button).to_be_visible()
    expect(button).to_have_attribute('href', PAYPAL)
    assert {'nofollow', 'noopener'} <= set(button.get_attribute('rel').split())
    box = button.bounding_box()
    assert box and box['height'] >= 44 and box['width'] >= 44
    colors = button.evaluate('(e) => {const s=getComputedStyle(e);return {color:s.color,backgroundColor:s.backgroundColor};}')
    assert contrast(colors) >= 4.5, colors


def review(page, context, base, article_path, engine):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    # No external request, model, or payment is needed for local acceptance.
    context.route('https://www.paypal.com/**', lambda route: route.fulfill(status=200, content_type='text/html', body='<title>External-link test destination</title>'))
    results = []
    for theme in THEMES:
        for width in WIDTHS:
            page.set_viewport_size({'width': width, 'height': 900 if width == 1440 else 780})
            page.goto(base + article_path, wait_until='networkidle')
            page.evaluate('(theme) => localStorage.setItem("neuro-theme", theme)', theme)
            page.reload(wait_until='networkidle')
            expect(page.locator('html')).to_have_attribute('data-theme', theme)
            fits(page)
            buttons = page.locator('.support-paypal')
            expect(buttons).to_have_count(2)
            top, panel = buttons.nth(0), page.locator('.support-panel')
            check_button(top)
            # Our representative title + citation must leave the action on the first screen.
            assert top.bounding_box()['y'] + top.bounding_box()['height'] <= page.viewport_size['height']
            page.screenshot(path=str(OUTPUT / f'{engine}-{theme}-{width}-article-top.png'))
            panel.scroll_into_view_if_needed()
            check_button(panel.locator('.support-paypal'))
            expect(panel).to_contain_text('Found this useful? Your contribution goes to Ivan Slavinskyi')
            assert panel.evaluate('(e) => !e.closest("article")')
            expect(panel.locator('a[href="/support/"]')).to_be_visible()
            assert 'nofollow' not in (panel.locator('a[href="/support/"]').get_attribute('rel') or '')
            fits(page)
            page.screenshot(path=str(OUTPUT / f'{engine}-{theme}-{width}-article-panel.png'))
            # Chromium traverses links with Tab. WebKit's native link traversal
            # varies with the platform keyboard preference; exercise focus and
            # Enter there without changing site markup to override that preference.
            page.goto(base + article_path, wait_until='networkidle')
            if engine == 'webkit':
                page.locator('.support-paypal').first.focus()
            else:
                for _ in range(70):
                    page.keyboard.press('Tab')
                    if page.evaluate('(url) => document.activeElement?.href === url', PAYPAL):
                        break
                else:
                    raise AssertionError('PayPal action is not reachable by keyboard')
                assert page.evaluate('document.activeElement.matches(":focus-visible")')
            expect(page.locator('.support-paypal').first).to_be_focused()
            with context.expect_page() as opened:
                page.keyboard.press('Enter')
            popup = opened.value
            popup.wait_for_load_state()
            assert popup.url == PAYPAL
            assert popup.evaluate('window.opener === null')
            popup.close()
            page.goto(base + '/support/', wait_until='networkidle')
            expect(page.locator('h1')).to_have_text('Support NeuroReadout')
            portrait = page.locator('.cms-content img[alt="Ivan Slavinskyi"]')
            expect(portrait).to_be_visible()
            assert portrait.evaluate('(e) => e.complete && e.naturalWidth > 0')
            check_button(page.locator(f'.cms-content a.button[href="{PAYPAL}"]'))
            assert page.locator('meta[name="robots"][content*="noindex"]').count() == 0
            fits(page)
            page.screenshot(path=str(OUTPUT / f'{engine}-{theme}-{width}-support.png'))
            page.goto(base + '/about/', wait_until='networkidle')
            profile = page.locator('.cms-content p').filter(has=page.locator('a[href^="https://www.linkedin.com/"]'))
            expect(profile.locator('a')).to_have_count(3)
            expect(profile.locator(f'a[href="{PAYPAL}"]')).to_have_text('PayPal')
            expect(profile.locator('a[href="/contact/"]')).to_have_count(0)
            boxes = [profile.locator('a').nth(i).bounding_box() for i in range(3)]
            assert max(b['y'] for b in boxes) - min(b['y'] for b in boxes) < 3
            icon = profile.locator(f'a[href="{PAYPAL}"]').evaluate('(e) => {const s=getComputedStyle(e,"::before");return {mask:s.maskImage,width:s.width};}')
            assert 'paypal.svg' in icon['mask'] and icon['width'] == '16px'
            fits(page)
            profile.scroll_into_view_if_needed()
            page.screenshot(path=str(OUTPUT / f'{engine}-{theme}-{width}-about-profile.png'))
            results.append({'engine': engine, 'theme': theme, 'width': width,
                            'keyboard': 'focus+Enter' if engine == 'webkit' else 'Tab+Enter', 'contrast': 'passed'})
    for slug, heading in (('support-thank-you', 'Thank you for supporting NeuroReadout'),
                          ('support-cancelled', 'Support is always optional')):
        page.goto(base + '/' + slug + '/', wait_until='networkidle')
        expect(page.locator('h1')).to_have_text(heading)
        expect(page.locator('meta[name="robots"]')).to_have_attribute('content', 'noindex,follow')
        expect(page.locator(f'nav a[href="/{slug}/"]')).to_have_count(0)
        assert 'payment confirmed' not in page.inner_text('main').lower()
        expect(page.locator('.cms-content a[href="/"]')).to_be_visible()
        fits(page)
    maps = context.request.get(base + '/sitemap-pages.xml')
    assert maps.status == 200 and '/support/' in maps.text()
    assert 'support-thank-you' not in maps.text() and 'support-cancelled' not in maps.text()
    page.goto(base + '/', wait_until='networkidle')
    expect(page.locator('.site-footer a[href="/support/"]')).to_have_count(1)
    assert not errors, errors
    return results


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    store = Database(OUTPUT / f'fixtures-{uuid.uuid4().hex}.db')
    store.migrate()
    apply_plan(store, build_plan(store))
    content = ArticleContent.model_validate(dict(topic_status='matched', primary_topic='imaging', topic_ids=['imaging'],
        topic_reason='Imaging is central to this fixture.', title='Imaging and cognition in adults',
        summary='An observational study of 40 adults found an association. The source does not establish causation.',
        seo_title='Imaging and cognition study', seo_description='Read an observational imaging study of 40 adults.',
        keywords=['brain imaging', 'cognition'], study_type='Observational study', limitations='Causality was not established.',
        research_question='Is brain imaging associated with cognition?', population='Adults', sample_size='40 adults')).model_dump()
    with store.session() as db:
        topic = Category(name='imaging', display_name='Brain imaging', search_queries='imaging')
        db.add(topic)
        db.flush()
        row = Article(title='Imaging and cognition in adults', slug='imaging-and-cognition-in-adults',
            authors='Smith Jane, Jones Alex', summary=content['summary'], abstract='Source abstract', ai_status='ready',
            ai_content=json.dumps(content), content_version=CONTENT_VERSION, source='PubMed', source_id='123',
            url='https://pubmed.ncbi.nlm.nih.gov/123/', category_id=topic.id)
        db.add(row)
        db.commit()
        article_path = f'/articles/{row.id}-{row.slug}'
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    settings = replace(Settings.from_env(), database_path=store.path, site_url=base, secure_cookie=False, sitemap_dir=OUTPUT / f'maps-{port}')
    server = uvicorn.Server(uvicorn.Config(create_app(settings, store), host='127.0.0.1', port=port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(.05)
    assert server.started
    results = []
    try:
        with sync_playwright() as p:
            for engine in os.getenv('BROWSER_ENGINES', 'chromium,webkit').split(','):
                channel = os.getenv('BROWSER_CHANNEL', 'chrome')
                browser = p.chromium.launch(**({} if channel == 'chromium' else {'channel': channel})) if engine == 'chromium' else p.webkit.launch()
                context = browser.new_context(viewport={'width': 390, 'height': 780})
                results.extend(review(context.new_page(), context, base, article_path, engine))
                browser.close()
        (OUTPUT / 'results.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
        print(json.dumps(results), flush=True)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        store.engine.dispose()


if __name__ == '__main__':
    main()
