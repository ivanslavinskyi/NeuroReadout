"""Local Chromium smoke test; screenshots and results stay in ignored test-results/."""
import argparse
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8000')
    parser.add_argument('--channel', default='chrome', help='Installed browser channel, or chromium for Playwright bundled browser')
    args = parser.parse_args()
    output = ROOT / 'test-results'; output.mkdir(exist_ok=True)
    result, errors = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, **({} if args.channel == 'chromium' else {'channel': args.channel}))
        context = browser.new_context()
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('console', lambda message: errors.append(message.text) if message.type == 'error' and 'favicon' not in message.text and '401' not in message.text else None)
        for width in (320, 375, 390, 768, 1280, 1440):
            page.set_viewport_size({'width': width, 'height': 900})
            response = page.goto(args.base_url, wait_until='networkidle')
            assert response.status == 200
            assert page.locator('.article-card').count() > 0
            overflow = page.evaluate('document.documentElement.scrollWidth > window.innerWidth')
            assert not overflow, f'Feed overflow at {width}'
            assert page.locator('.article-card').evaluate_all('(cards) => cards.every(c => c.getBoundingClientRect().left >= 0 && c.getBoundingClientRect().right <= innerWidth)'), f'Card overflow at {width}'
            result.append({'screen': 'feed', 'width': width, 'overflow': overflow})
            if width in (390, 1440): page.screenshot(path=str(output/f'feed-{width}.png'), full_page=False)
        page.set_viewport_size({'width': 320, 'height': 800})
        page.locator('.article-card h2 a').first.evaluate('(node) => node.textContent = "LongScientificIdentifier".repeat(60)')
        assert not page.evaluate('document.documentElement.scrollWidth > innerWidth'), 'Long unbroken title overflow'
        page.goto(args.base_url, wait_until='networkidle')
        page.locator('.save-button').first.click()
        assert page.locator('.save-button').first.get_attribute('aria-pressed') == 'true'
        detail_url = page.locator('.article-card h2 a').first.get_attribute('href')
        page.goto(args.base_url + detail_url, wait_until='networkidle')
        assert page.locator('h1').inner_text()
        assert not page.evaluate('document.documentElement.scrollWidth > innerWidth'), 'Detail overflow'
        page.screenshot(path=str(output/'article-320.png'), full_page=True)
        page.goto(args.base_url + '/library/', wait_until='networkidle')
        page.locator('#library-grid .article-card').first.wait_for()
        assert page.locator('.save-button').first.get_attribute('aria-pressed') == 'true'
        assert not page.evaluate('document.documentElement.scrollWidth > innerWidth'), 'Library overflow'
        if os.getenv('ADMIN_PASSWORD'):
            page.goto(args.base_url + '/admin', wait_until='networkidle')
            page.locator('#login-form [name=username]').fill(os.getenv('ADMIN_USERNAME', 'admin'))
            page.locator('#login-form [name=password]').fill(os.environ['ADMIN_PASSWORD'])
            page.get_by_role('button', name='Sign in', exact=True).click()
            page.locator('#admin-app').wait_for(state='visible')
            page.locator('#admin-articles .admin-row').first.wait_for()
            assert not page.evaluate('document.documentElement.scrollWidth > innerWidth'), 'Admin overflow'
            page.screenshot(path=str(output/'admin-320.png'), full_page=False)
            page.locator('#admin-articles button').first.click()
            page.locator('#article-dialog').wait_for(state='visible')
            assert not page.locator('#article-dialog').evaluate('(node) => node.scrollWidth > node.clientWidth'), 'Editor overflow'
            page.screenshot(path=str(output/'editor-320.png'), full_page=False)
            page.locator('[data-close=article-dialog]').click()
            page.locator('[data-tab=topics]').click()
            page.locator('#admin-topics .admin-row').first.wait_for()
            page.locator('#admin-topics button').first.click()
            page.locator('#topic-dialog').wait_for(state='visible')
            assert not page.locator('#topic-dialog').evaluate('(node) => node.scrollWidth > node.clientWidth')
            page.locator('[data-close=topic-dialog]').click()
            page.locator('[data-tab=status]').click()
            page.locator('#status-metrics .metric').first.wait_for()
            assert not page.evaluate('document.documentElement.scrollWidth > innerWidth'), 'Status overflow'
            page.locator('#logout').click()
            page.locator('#login-form').wait_for(state='visible')
        browser.close()
    assert not errors, errors
    (output/'ui-results.json').write_text(json.dumps({'checks':result,'errors':errors},indent=2),encoding='utf-8')
    print(json.dumps({'responsive_widths':[r['width'] for r in result], 'console_errors':len(errors),'flows':'feed, long title, detail, save, library, admin login/editor/topics/status/logout'}))

if __name__ == '__main__':
    main()
