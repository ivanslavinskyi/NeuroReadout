"""Offline browser acceptance with disposable fixtures and a mocked worker, not production data."""
import json
import re
import os
import socket
import sys
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import uvicorn
from playwright.sync_api import sync_playwright, expect
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import ROOT, Settings
from database import Database, Article, Category, AdminUser, SourceCursor
from auth import hash_password
from main import create_app
from content import path_for, CONTENT_VERSION, ArticleContent
from datetime import date, datetime
from publication_dates import date_entry
from source_markup import PUBMED_PARSER_VERSION
import pipeline

OUTPUT = ROOT/'test-results/review'
PASSWORD = 'browser-test-password-2026'
CONTENT = dict(topic_status='matched', primary_topic='imaging', topic_ids=['imaging'], topic_reason='Imaging is central to this fixture.', title='A deliberately long research headline about imaging and cognition in adults',
    summary='A study of 40 adults found an association. The abstract does not establish causation.',
    seo_title='Imaging and cognition study', seo_description='Read an observational imaging study of 40 adults.',
    keywords=['brain, imaging', 'cognition'], study_type='Observational study', limitations=None)
CONTENT = ArticleContent.model_validate(CONTENT).model_dump()


def review_workspace(page, context, base, article_id, fits, screenshot):
    # Upgrade existing browser data, then transfer it through a real downloaded file.
    page.evaluate("""id => {
      localStorage.removeItem('neuro-workspace-v2');
      localStorage.removeItem('neuro-workspace-v1');
      localStorage.setItem('neuro-library-v2', JSON.stringify({[id]:{saved:true,read:false}}));
      localStorage.setItem('neuro-searches-v1', JSON.stringify([{name:'Ordered search',query:'method=behavioral_testing&sort_by=id&order=asc'}]));
    }""", str(article_id))
    article = context.request.get(base+f'/api/articles/{article_id}').json()
    page.goto(base+article['path'], wait_until='networkidle')
    state = page.evaluate("window.neuroStore.read()")
    assert not state['library'][str(article_id)]['read'] and state['library'][str(article_id)]['viewed_at']
    page.get_by_role('button', name='Mark read', exact=True).click()
    expect(page.locator('.read-button')).to_have_text('Mark unread')
    expect(page.locator('.read-button')).to_have_attribute('aria-pressed', 'true')
    page.goto(base+'/library/', wait_until='networkidle')
    page.locator(f'.collection-button[data-id="{article_id}"]').click()
    page.locator('#paper-create-collection [name=name]').fill('Thesis review')
    page.get_by_role('button', name='Create and add', exact=True).click()
    page.locator('#paper-collections-dialog [data-dialog-close]').click()
    page.locator(f'.note-button[data-id="{article_id}"]').click()
    page.locator('#paper-note-form [name=note]').fill('Verify the reported effect in the original paper.')
    page.get_by_role('button', name='Save note', exact=True).click()
    page.locator('#library-collection').select_option('Thesis review')
    expect(page.locator('#library-grid .article-card')).to_have_count(1)
    for width in (320,375,390,768,1440):
        page.set_viewport_size({'width':width,'height':780}); fits()
    page.set_viewport_size({'width':320,'height':780})
    page.locator('[data-dialog-open="backup-dialog"]').first.click()
    with page.expect_download() as download: page.locator('#backup-library').click()
    backup = Path(download.value.path()).read_bytes()
    document = json.loads(backup)
    assert document['library'][str(article_id)]['collections'] == ['Thesis review']
    before = page.evaluate("localStorage.getItem(window.neuroStore.key)")
    bad = dict(document, version=999)
    page.locator('#import-library').set_input_files({'name':'invalid.json','mimeType':'application/json','buffer':json.dumps(bad).encode()})
    expect(page.locator('#import-preview')).to_contain_text('Unsupported library version')
    expect(page.locator('#confirm-import')).to_be_hidden()
    assert page.evaluate("localStorage.getItem(window.neuroStore.key)") == before
    page.evaluate("localStorage.clear()")
    page.reload(wait_until='networkidle')
    page.locator('[data-dialog-open="backup-dialog"]').first.click()
    page.locator('#import-library').set_input_files({'name':'library.json','mimeType':'application/json','buffer':backup})
    expect(page.locator('#confirm-import')).to_be_visible()
    expect(page.locator('#library-grid .article-card')).to_have_count(0)
    page.locator('#confirm-import').click()
    expect(page.locator('#library-grid .article-card')).to_have_count(1)
    restored = page.evaluate("window.neuroStore.read()")
    assert restored['library'][str(article_id)] == document['library'][str(article_id)]
    # A repeated import is idempotent and cannot erase an existing note.
    page.evaluate("id => window.neuroStore.update(s => {s.library[id].note='New local note';})", str(article_id))
    page.locator('#import-library').set_input_files({'name':'library.json','mimeType':'application/json','buffer':backup})
    expect(page.locator('#confirm-import')).to_be_visible(); page.locator('#confirm-import').click()
    assert page.evaluate("id => window.neuroStore.read().library[id].note", str(article_id)) == 'New local note'
    expect(page.locator('#library-grid .article-card')).to_have_count(1)
    fits(); screenshot('15-library-transfer')
    page.goto(base+'/searches/', wait_until='networkidle')
    expect(page.locator('.saved-search')).to_have_count(1)
    results = page.get_by_role('link', name='Open results', exact=True).get_attribute('href')
    assert 'sort_by=id' in results and 'order=asc' in results
    rss = page.get_by_role('link', name='RSS feed', exact=True).get_attribute('href')
    assert 'sort_by' not in rss and 'order' not in rss
    page.locator('.saved-search summary').click()
    page.locator('.search-editor [name=name]').fill('My edited search')
    page.locator('.search-editor [name=order]').select_option('desc')
    page.get_by_role('button', name='Save changes', exact=True).click()
    expect(page.locator('.saved-search h2')).to_have_text('My edited search')
    expect(page.get_by_role('link', name='Open results', exact=True)).to_have_attribute('href', re.compile('.*order=desc.*'))
    page.get_by_role('button', name='Duplicate', exact=True).click()
    expect(page.locator('.saved-search')).to_have_count(2)
    page.get_by_role('button', name='Remove', exact=True).last.click()
    expect(page.locator('.saved-search')).to_have_count(1)
    fits(); screenshot('16-search-editor')
    page.goto(base+'/admin', wait_until='networkidle')
    page.locator('[data-tab=topics]').click(); page.locator('#admin-topics button').first.click()
    page.locator('#topic-form [name=display_name]').fill('Unsaved local name')
    result = page.evaluate("""async () => {
      const session=await fetch('/api/admin/session').then(r=>r.json());
      const [topic]=await fetch('/api/admin/categories').then(r=>r.json());
      const payload={revision:topic.revision,name:topic.name,display_name:'Changed in another tab',search_queries:topic.search_queries};
      return (await fetch('/api/admin/categories/'+topic.id,{method:'PUT',headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf_token,'X-Requested-With':'NeuroReadout'},body:JSON.stringify(payload)})).status;
    }""")
    assert result == 200
    page.get_by_role('button', name='Save topic', exact=True).click()
    expect(page.locator('#topic-error')).to_contain_text('Topic changed')
    expect(page.locator('#topic-form [name=display_name]')).to_have_value('Unsaved local name')
    page.locator('#topic-reload').click()
    expect(page.locator('#topic-form [name=display_name]')).to_have_value('Changed in another tab')
    page.locator('[data-close=topic-dialog]').click()
    page.locator('[data-tab=articles]').click()
    page.locator('.admin-filters summary').click()
    page.locator('#admin-search [name=identifier]').fill(str(article_id))
    page.get_by_role('button', name='Apply filters', exact=True).click()
    expect(page.locator('#admin-articles .admin-row')).to_have_count(1)
    fits(); screenshot('17-admin-filters')
    page.locator('[data-tab=updates]').click()
    page.get_by_role('button', name='View all items', exact=True).first.click()
    expect(page.locator('#job-items .admin-row')).to_have_count(1)
    page.locator('#job-item-status').select_option('failed')
    expect(page.locator('#job-item-count')).to_contain_text('0 matching items')
    page.locator('#job-item-status').select_option('succeeded')
    expect(page.locator('#job-items .admin-row')).to_have_count(1)
    fits(); screenshot('18-job-diagnostics')
    page.locator('#job-items a').click()
    expect(page.locator('#article-dialog')).to_be_visible()
    page.locator('[data-close=article-dialog]').click()


def review_browsing(page, browser, base, store, topic_id, fits, screenshot, engine):
    ids = []
    with store.session() as db:
        for i in range(4):
            content = dict(CONTENT, title=f'Browsing fixture {i+1}: a study with a different design and population',
                           summary='A stored research summary with context. ' * (i+3),
                           population='Adults' if i%2 else 'Mice', sample_size=None if i==0 else f'{i*20} participants',
                           key_result='A detailed reported result. ' * (i+1), methods=['fmri'])
            if i == 3: content['title'] += ': ' + 'a long scientific qualifier ' * 18
            row = Article(title=content['title'], abstract='Fixture source', summary=content['summary'], keywords='browsing',
                          ai_content=json.dumps(content), content_version=CONTENT_VERSION, ai_status='ready',
                          source='PubMed', category_id=topic_id)
            db.add(row); db.flush(); ids.append(row.id)
        db.commit()
    nojs = None
    try:
        page.goto(base+'/?q=browsing', wait_until='networkidle')
        expect(page.locator('.article-card')).to_have_count(4)
        page.set_viewport_size({'width':390,'height':780})
        expect(page.locator('#back-to-top')).to_be_hidden()
        page.evaluate('window.scrollTo(0, 1100)')
        expect(page.locator('#back-to-top')).to_be_visible()
        assert abs(page.locator('.site-header').bounding_box()['y']) < 1
        page.evaluate("window.neuroNotice('Navigation acceptance notice')")
        expect(page.locator('#back-to-top')).to_be_hidden()
        page.evaluate("document.querySelector('#notice').hidden=true")
        expect(page.locator('#back-to-top')).to_be_visible()
        page.emulate_media(reduced_motion='reduce')
        page.locator('#back-to-top').click()
        page.wait_for_function('() => scrollY === 0')
        expect(page.locator('.brand')).to_be_focused()
        page.emulate_media(reduced_motion='no-preference')
        for width in (320,375,390,768,1440):
            page.set_viewport_size({'width':width,'height':780})
            expect(page.get_by_role('navigation',name='Main navigation',exact=True)).to_be_visible()
            trigger = page.locator('#desktop-topic-menu > summary' if width >= 1040 else '#site-menu > summary')
            topic_nav = page.get_by_role('navigation',name='Topic navigation' if width >= 1040 else 'Research topics',exact=True)
            trigger.focus()
            page.keyboard.press('Enter')
            expect(topic_nav).to_be_visible()
            fits()
            page.keyboard.press('Tab')
            expect(topic_nav.get_by_role('link',name='All research',exact=True)).to_be_focused()
            page.keyboard.press('Escape')
            expect(trigger).to_be_focused()
            expect(topic_nav).not_to_be_visible()
            page.get_by_role('button',name='Cards',exact=True).click()
            card_height = page.locator('.article-card').first.bounding_box()['height']
            page.get_by_role('button',name='Compact list',exact=True).click()
            expect(page.locator('.article-summary').first).to_be_hidden()
            assert page.locator('.article-card').first.bounding_box()['height'] < card_height
            page.locator('.summary-toggle').first.click()
            expect(page.locator('.summary-toggle').first).to_have_attribute('aria-expanded','true')
            expect(page.locator('.article-summary').first).to_be_visible()
            page.locator('.summary-toggle').first.click(); fits()
        page.reload(wait_until='networkidle')
        expect(page.locator('#research-feed')).to_have_attribute('data-view','compact')
        page.set_viewport_size({'width':320,'height':780})
        page.locator('.article-card').nth(1).scroll_into_view_if_needed(); screenshot('21-compact-feed')
        page.locator('.article-card .save-button').first.click()
        expect(page.locator('.article-card .save-button').first).to_have_attribute('aria-pressed','true')
        page.locator('.article-card .paper-more-actions summary').first.click()
        page.locator('.article-card .read-button').first.click()
        expect(page.locator('.article-card .read-button').first).to_have_attribute('aria-pressed','true')
        page.goto(base+'/topics/imaging?q=browsing&keyword=browsing&source=PubMed&method=fmri&sort_by=id&order=asc',wait_until='networkidle')
        expect(page.locator('.filter-chip')).to_have_count(5)
        page.locator('[data-filter=method]').click(); page.wait_for_load_state('networkidle')
        assert '/topics/imaging?' in page.url and 'method=' not in page.url and 'order=asc' in page.url
        page.locator('#research-explorer > summary').click()
        expect(page.get_by_role('textbox', name='Keyword text', exact=True)).to_have_value('browsing')
        page.locator('[data-filter=category_id]').click(); page.wait_for_load_state('networkidle')
        assert '/topics/' not in page.url and 'category_id=' not in page.url and 'source=PubMed' in page.url
        page.locator('.active-filters').scroll_into_view_if_needed(); fits(); screenshot('22-active-filters')
        page.get_by_role('link',name='Clear all filters',exact=True).click(); page.wait_for_load_state('networkidle')
        expect(page.locator('.filter-chip')).to_have_count(0)
        expect(page.locator('#research-feed')).to_have_attribute('data-view','compact')
        page.goto(base+'/compare/?ids='+','.join(map(str,ids)),wait_until='networkidle')
        expect(page.locator('.comparison-paper')).to_have_count(4)
        for width in (320,375,390,768,1440):
            page.set_viewport_size({'width':width,'height':780}); fits()
            assert page.locator('.comparison-table thead').bounding_box()['height'] < 450
            if width <= 500: assert page.locator('.comparison-table tbody th').first.bounding_box()['width'] < 2
            cells = page.locator('[data-characteristic=key_result] td').evaluate_all('es=>es.map(e=>({top:e.getBoundingClientRect().top,height:e.getBoundingClientRect().height}))')
            assert len(cells)==4 and max(c['top'] for c in cells)-min(c['top'] for c in cells)<1
            assert max(c['height'] for c in cells)-min(c['height'] for c in cells)<1
        page.set_viewport_size({'width':320,'height':780})
        table = page.locator('.comparison-scroll'); table.scroll_into_view_if_needed(); table.focus()
        page.keyboard.press('ArrowRight')
        page.wait_for_function("() => document.querySelector('.comparison-scroll').scrollLeft > 0", timeout=5000)
        fits(); screenshot('23-aligned-comparison')
        page.set_viewport_size({'width':1440,'height':900}); table.scroll_into_view_if_needed(); screenshot('24-comparison-desktop')
        nojs = browser.new_context(java_script_enabled=False, viewport={'width':320,'height':780})
        offline_page = nojs.new_page(); offline_page.goto(base+'/?q=browsing&source=PubMed',wait_until='networkidle')
        offline_page.locator('#site-menu > summary').click()
        expect(offline_page.get_by_role('navigation',name='Research topics',exact=True)).to_be_visible()
        offline_page.locator('#site-menu > summary').click()
        expect(offline_page.locator('.view-switch')).to_be_hidden()
        expect(offline_page.locator('.article-summary').first).to_be_visible()
        offline_page.locator('[data-filter=source]').click(); expect(offline_page.locator('[data-filter=q]')).to_be_visible()
        offline_page.goto(base+'/compare/?ids='+','.join(map(str,ids)),wait_until='networkidle')
        expect(offline_page.locator('[data-characteristic=sample_size] td')).to_have_count(4)
        assert offline_page.locator('html').evaluate('e=>e.scrollWidth<=innerWidth')
        with store.session() as db: db.get(Article,ids[-1]).is_hidden = True; db.commit()
        page.reload(wait_until='networkidle')
        expect(page.locator('.comparison-paper')).to_have_count(3)
        page.get_by_role('button',name=f'Remove unavailable paper #{ids[-1]}',exact=True).click()
        page.wait_for_load_state('networkidle'); expect(page.locator('[data-unavailable]')).to_have_count(0)
        expect(page.locator('#compare-count')).to_have_text('3')
        page.locator('#clear-comparison').click()
        page.goto(base+'/?q=browsing',wait_until='networkidle')
        page.get_by_role('button',name='Cards',exact=True).click()
    finally:
        if nojs: nojs.close()
        with store.session() as db: db.query(Article).filter(Article.id.in_(ids)).delete(synchronize_session=False); db.commit()


def main():
    OUTPUT.mkdir(parents=True,exist_ok=True)
    store=Database(OUTPUT/f'fixtures-{uuid.uuid4().hex}.db');store.migrate()
    with store.session() as db:
        topic=Category(name='imaging',display_name='Brain imaging',search_queries='imaging');db.add(topic);db.flush()
        row=Article(title='Original scientific title',abstract='Source abstract',summary=CONTENT['summary'],
            ai_content=json.dumps(CONTENT),content_version=CONTENT_VERSION,ai_status='ready',source='PubMed',source_id='123',url='https://pubmed.ncbi.nlm.nih.gov/123/',
            slug='original-scientific-title',category_id=topic.id,
            source_record=json.dumps(dict(source_text_type='plain_language_summary',abstract='Source abstract',source_parser_version=PUBMED_PARSER_VERSION)),
            publication_date=date(2025,10,5),date_precision='day',
            publication_dates=json.dumps(dict(version=1,online=date_entry('2025-10-05'),issue=date_entry('2099-01-01','year'))))
        from collectors import cursor_key
        db.add(SourceCursor(key=cursor_key('PubMed',topic.id,'imaging','new'),
            checked_at=datetime(2026,11,28),window_end=datetime(2026,11,29),offset=1,
            snapshot=json.dumps(dict(ids=['123','456','789'],new=1,captured_at='2026-11-29T12:00:00'))))
        db.add(row);db.add(AdminUser(username='reviewer',password_hash=hash_password(PASSWORD)));db.commit();article_id=row.id
    # All worker actions in this harness are offline, bounded and operate on fixtures.
    def fake_batch(*args,**kwargs):
        time.sleep(.25)
        return {'generated':0,'failed':0,'input_tokens':0,'output_tokens':0}
    pipeline.summarize_batch=fake_batch
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    base=f'http://127.0.0.1:{port}'
    settings=replace(Settings.from_env(),database_path=store.path,site_url=base,secure_cookie=False,sitemap_dir=OUTPUT/f'maps-{port}')
    server=uvicorn.Server(uvicorn.Config(create_app(settings,store),host='127.0.0.1',port=port,log_level='error'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    deadline=time.monotonic()+10
    while not server.started and time.monotonic()<deadline: time.sleep(.05)
    assert server.started
    results=[]
    try:
        with sync_playwright() as p:
            for engine in os.getenv('BROWSER_ENGINES', 'chromium,webkit').split(','):
                channel=os.getenv('BROWSER_CHANNEL','chrome')
                browser=p.chromium.launch(**({} if channel=='chromium' else {'channel':channel})) if engine=='chromium' else p.webkit.launch()
                context=browser.new_context(viewport={'width':320,'height':780},has_touch=True,accept_downloads=True)
                page=context.new_page();errors=[]
                def record_error(error):
                    errors.append(str(error))
                    print(f'{engine} page error at {page.url}: {error}\n{error.stack}', flush=True)
                page.on('pageerror',record_error)
                accept_dialog = [False]
                page.on('dialog', lambda d: d.accept() if accept_dialog[0] else d.dismiss())
                def screenshot(name): page.screenshot(path=str(OUTPUT/f'{engine}-{name}.png'),full_page=False)
                def fits(selector='html'):
                    if not page.locator(selector).evaluate('(e)=>e.scrollWidth <= (e===document.documentElement?innerWidth:e.clientWidth)'):
                        overflowing = page.locator('body *').evaluate_all('''elements => elements.map(e => {
                            const r = e.getBoundingClientRect();
                            return {tag: e.tagName, id: e.id, class: e.className, left: r.left, right: r.right,
                                    width: e.clientWidth, scroll: e.scrollWidth};
                        }).filter(r => r.right > innerWidth || r.left < 0 || r.scroll > r.width).slice(0, 20)''')
                        viewport = page.evaluate('({width: innerWidth, scroll: document.documentElement.scrollWidth})')
                        raise AssertionError(f'{engine}: overflow {selector}: {viewport}: {overflowing}')
                def admin_data():
                    return page.evaluate('(id)=>fetch("/api/admin/articles/"+id).then(r=>r.json())',article_id)
                for width in (320,375,390,768,1440):
                    page.set_viewport_size({'width':width,'height':780});page.goto(base,wait_until='networkidle');fits()
                page.set_viewport_size({'width':320,'height':780});page.goto(base,wait_until='networkidle')
                assert page.locator('#search').evaluate('e=>parseFloat(getComputedStyle(e).fontSize)')>=16
                screenshot('01-feed')
                page.locator('#research-explorer > summary').click()
                page.locator('#search').fill('cognition');page.get_by_role('button',name='Search',exact=True).click()
                page.wait_for_url(lambda url: parse_qs(urlsplit(url).query).get('q') == ['cognition'],wait_until='networkidle')
                expect(page.locator('.article-card')).to_have_count(1)
                page.locator('.article-card h2 a').scroll_into_view_if_needed();old_scroll=page.evaluate('scrollY')
                page.locator('.article-card h2 a').click();page.go_back(wait_until='networkidle')
                expect(page.locator('#search')).to_have_value('cognition');expect(page.locator('#search')).to_be_enabled()
                assert abs(page.evaluate('scrollY')-old_scroll)<25,'Back lost the feed scroll position'
                page.get_by_role('button',name='Save',exact=True).click()
                page.locator('.article-card h2 a').click();expect(page.locator('h1')).to_have_text(CONTENT['title']);fits();expect(page.locator('.summary-panel')).to_contain_text('The available source is a plain-language summary.');screenshot('02-detail')
                page.goto(base+'/library/',wait_until='networkidle');expect(page.locator('#library-grid .article-card')).to_have_count(1);fits()
                with page.expect_download() as download: page.locator('#export-library').click()
                assert 'TI  - Original scientific title' in Path(download.value.path()).read_text()
                screenshot('03-library')
                page.goto(base+'/admin',wait_until='networkidle')
                page.locator('[name=username]').fill('reviewer');page.locator('[name=password]').fill(PASSWORD)
                page.get_by_role('button',name='Sign in',exact=True).click()
                expect(page.locator('#admin-articles .admin-row')).to_have_count(1);fits();screenshot('04-admin')
                page.get_by_role('button',name='Search',exact=True).click();expect(page.locator('#admin-results')).to_contain_text('1 articles')
                expect(page.locator('#admin-query')).to_be_enabled()
                page.locator('#admin-query').fill('cognition');page.get_by_role('button',name='Search',exact=True).click()
                expect(page.locator('#admin-articles .admin-row')).to_have_count(1)
                page.locator('#admin-query').fill('');page.locator('#admin-search [name=status]').select_option('failed')
                page.get_by_role('button',name='Search',exact=True).click();expect(page.locator('#admin-articles')).to_contain_text('No articles')
                expect(page.locator('#admin-query')).to_be_enabled()
                page.locator('#admin-search [name=status]').select_option('');page.get_by_role('button',name='Search',exact=True).click()
                expect(page.locator('#admin-articles .admin-row')).to_have_count(1)
                page.locator('#admin-articles button').click();expect(page.locator('#article-dialog')).to_be_visible();fits('#article-dialog')
                before=admin_data();page.get_by_role('button',name='Save changes',exact=True).click()
                expect(page.locator('.dialog-feedback')).to_have_text('No changes to save.')
                assert admin_data()['revision']==before['revision'],'No-op editor save changed the record'
                expect(page.locator('#article-source-basis')).to_contain_text('Plain-language summary')
                expect(page.locator('#article-dates')).to_contain_text('Published online · 5 Oct 2025')
                expect(page.locator('#article-dates')).to_contain_text('Future date reported by source')
                page.get_by_role('tab',name='Metadata',exact=True).click()
                page.locator('#article-form [name=publication_date]').fill('2024-06-17')
                page.locator('#article-form [name=date_precision]').select_option('month')
                page.get_by_role('button',name='Save changes',exact=True).click()
                expect(page.locator('#article-dates')).to_contain_text('Published (edited) · Jun 2024')
                expect(page.locator('#article-form [name=publication_date]')).to_have_value('2024-06-01')
                fits('#article-dialog'); screenshot('04-date-editor')
                page.locator('[data-action=automatic_metadata]').click()
                expect(page.locator('#article-source-basis')).to_contain_text('Plain-language summary')
                expect(page.locator('#article-dates')).to_contain_text('Published online · 5 Oct 2025')
                assert not admin_data()['manual_metadata']
                page.get_by_role('tab',name='Content',exact=True).click()
                page.locator('#article-form [name=title]').fill('Unsaved headline')
                page.locator('[data-action=hide]').click()
                expect(page.locator('#article-error')).to_contain_text('Save your changes')
                assert not admin_data()['is_hidden'],'An action discarded unsaved edits'
                with page.expect_event('dialog'):
                    page.keyboard.press('Escape')
                expect(page.locator('#article-dialog')).to_be_visible()
                accept_dialog[0] = True
                with page.expect_event('dialog'):
                    page.locator('#article-reload').click()
                expect(page.locator('#article-form [name=title]')).to_have_value(CONTENT['title'])
                page.locator('#article-form [name=summary]').fill('A manually corrected summary for browser acceptance.')
                page.get_by_role('tab',name='Study facts',exact=True).click()
                page.locator('#article-form [name=study_design]').select_option('observational')
                page.locator('#article-form [name=study_systems][value=human]').check()
                page.locator('#article-form [name=methods][value=fmri]').check()
                page.locator('#article-form [name=primary_outcome]').fill('Cognition score')
                page.get_by_role('button',name='Save changes',exact=True).click()
                expect(page.locator('.dialog-feedback')).to_have_text('Changes saved.')
                row=admin_data();assert row['manual_edit'] and row['keywords']==CONTENT['keywords'] and not row['manual_metadata']
                assert row['content']['methods']==['fmri'] and row['content']['primary_outcome']=='Cognition score'
                screenshot('05-editor-saved')
                page.locator('[data-action=rollback]').click();expect(page.locator('#article-form [name=summary]')).to_have_value(CONTENT['summary'])
                # Simulate a concurrent edit, then verify visible conflict recovery.
                with store.session() as db: db.get(Article,article_id).revision+=1;db.commit()
                page.get_by_role('tab',name='Content',exact=True).click()
                page.locator('#article-form [name=summary]').fill('A stale browser edit')
                page.get_by_role('button',name='Save changes',exact=True).click()
                expect(page.locator('#article-error')).to_contain_text('Reload');screenshot('06-conflict')
                with page.expect_event('dialog'):
                    page.locator('#article-reload').click()
                expect(page.locator('#article-form [name=summary]')).to_have_value(CONTENT['summary'])
                page.locator('[data-action=hide]').click();expect(page.locator('[data-action=restore]')).to_be_visible()
                assert context.request.get(base+path_for(Article(id=article_id,slug='original-scientific-title'))).status==404
                page.locator('[data-action=restore]').click();expect(page.locator('[data-action=hide]')).to_be_visible()
                page.locator('[data-close=article-dialog]').click()
                page.locator('[data-tab=topics]').click();expect(page.locator('#admin-topics .admin-row')).to_have_count(1)
                page.locator('#admin-topics button').click();page.locator('#topic-form [name=display_name]').fill('Imaging studies')
                page.locator('#topic-form [name=color]').fill('#b45309')
                page.get_by_role('button',name='Save topic',exact=True).click();expect(page.locator('#topic-dialog')).not_to_be_visible()
                expect(page.locator('#admin-topics')).to_contain_text('Imaging studies')
                # A status response slower than the five-second poll must not
                # be perpetually discarded by newer overlapping polls.
                page.evaluate("""() => {
                  const original = window.fetch;
                  window.statusProbe = {active:0, maximum:0, calls:0, restore:() => {window.fetch=original;}};
                  window.fetch = async (...args) => {
                    if (!String(args[0]).startsWith('/api/admin/updates')) return original(...args);
                    const p=window.statusProbe; p.active++; p.calls++; p.maximum=Math.max(p.maximum,p.active);
                    try {const response=await original(...args); await new Promise(r=>setTimeout(r,6000)); return response;}
                    finally {p.active--;}
                  };
                }""")
                page.locator('[data-tab=status]').click()
                expect(page.locator('#status-metrics .metric')).to_have_count(4,timeout=20000)
                expect(page.locator('#pending-metrics .metric')).to_have_count(4)
                for group in ('new', 'archive', 'updates', 'linked'):
                    expect(page.locator(f'[data-pending-group={group}]')).to_have_attribute('href',f'/admin?status=pending&pending_group={group}')
                expect(page.locator('#status-metrics a').filter(has_text='Public collection')).to_have_attribute('href','/admin?publication=public')
                expect(page.locator('#update-corpus')).to_contain_text('current',timeout=20000)
                assert page.evaluate('statusProbe.maximum')==1, 'Overlapping status polls'
                page.evaluate('statusProbe.restore()');fits()
                source_detail=page.locator('details[data-source="PubMed-new"]')
                page.locator('.automation-coverage > summary').click()
                source_detail.locator('summary').click()
                expect(source_detail).to_contain_text('1/3 source matches processed · 2 remaining · 1 new to database')
                fits()
                page.locator('#refresh-status').click()
                expect(source_detail).to_have_attribute('open','')
                # Budget editing must work on mobile and survive status polling/reload.
                budget_form = page.locator('#automation-form')
                budget_form.locator('[name=daily_limit]').fill('12')
                budget_form.locator('[name=update_daily_limit]').fill('0')
                budget_form.locator('[name=batch_limit]').fill('3')
                budget_form.locator('[name=concurrency]').fill('2')
                page.locator('#refresh-status').click()
                expect(budget_form.locator('[name=daily_limit]')).to_have_value('12')
                budget_form.get_by_role('button', name='Save processing limits').click()
                expect(page.locator('#automation-message')).to_contain_text('Saved.')
                options = context.request.get(base+'/api/admin/automation').json()
                assert options['daily_limit'] == 12 and options['update_daily_limit'] == 0 and options['concurrency'] == 2
                page.locator('#automatic-publishing').scroll_into_view_if_needed();fits();screenshot('07-budget')
                # Reset only fixture run records between browser engines.
                with store.session() as db:
                    from database import PipelineRun
                    db.query(PipelineRun).delete();db.commit()
                with page.expect_response(lambda response: response.url == base+'/api/admin/run' and response.request.method == 'POST') as requested_run:
                    page.locator('#run-ai').click()
                assert requested_run.value.status == 202, requested_run.value.text()
                # Wait for the actual background result, not a machine-dependent sleep
                # or a status message left by an earlier polling response.
                deadline = time.monotonic() + 15
                while True:
                    run_stats = context.request.get(base+'/api/admin/stats').json()
                    runs = run_stats.get('runs', [])
                    if runs and runs[0]['status'] != 'running':
                        break
                    assert time.monotonic() < deadline, f'Background run did not complete: {run_stats}'
                    page.wait_for_timeout(100)
                assert runs[0]['status'] == 'success', runs[0]
                page.locator('#refresh-status').click()
                expect(page.locator('#run-list')).to_contain_text('success', timeout=10000);screenshot('07-status')
                page.locator('#theme-toggle').click();fits();screenshot('08-dark')
                page.locator('#logout').click();expect(page.locator('#login-form')).to_be_visible()
                assert context.request.get(base+'/api/admin/stats').status==401

                # Research tools work on stored data, without invoking the worker/model.
                with store.session() as db:
                    extra=Article(title='Mouse memory experiment',abstract='A study in mice',summary='Mouse memory results.',
                        ai_content=json.dumps(dict(CONTENT, title='Mouse memory experiment', research_question='Does training change memory?',
                        population='Mice',sample_size='24 mice',comparator='Untrained mice',key_result='Memory performance improved.')),
                        content_version=CONTENT_VERSION,ai_status='ready',source='PubMed',source_id='456',source_record=json.dumps(dict(source_parser_version=PUBMED_PARSER_VERSION)),slug='mouse-memory',category_id=topic.id)
                    db.add(extra);db.commit();extra_id=extra.id
                page.goto(base+'/?q=cognition',wait_until='networkidle');fits()
                expect(page.locator('#site-menu')).not_to_have_attribute('open','')
                page.locator('#site-menu > summary').click()
                expect(page.get_by_role('navigation',name='Research topics',exact=True)).to_be_visible()
                fits()
                page.keyboard.press('Escape')
                expect(page.get_by_role('navigation',name='Research topics',exact=True)).not_to_be_visible()
                assert page.locator('.topic-label').first.evaluate("e=>getComputedStyle(e).getPropertyValue('--topic-color').trim()") == '#b45309'
                screenshot('09-topics-colors')
                page.locator('.reading-tools > summary').click()
                page.locator('[data-dialog-open=save-search-dialog]').click()
                page.locator('#save-search-form [name=name]').fill('Cognition papers')
                page.locator('#save-search-dialog').get_by_role('button',name='Save search',exact=True).click()
                expect(page.locator('#notice')).to_contain_text('Search saved')
                page.goto(base+'/searches/',wait_until='networkidle');expect(page.locator('.saved-search')).to_have_count(1);fits()
                rss_path=page.get_by_role('link',name='RSS feed',exact=True).get_attribute('href')
                rss_response=context.request.get(base+rss_path)
                assert rss_response.status==200 and 'application/rss+xml' in rss_response.headers['content-type']
                assert 'Mouse memory experiment' not in rss_response.text()
                screenshot('10-saved-search')
                page.get_by_role('link',name='Open results',exact=True).click();page.wait_for_url(lambda url: parse_qs(urlsplit(url).query).get('q') == ['cognition'])
                expect(page.locator('#search')).to_have_value('cognition')
                page.locator('.article-card .compare-button').click()
                page.goto(base,wait_until='networkidle');page.locator(f'.compare-button[data-id="{extra_id}"]').click()
                page.locator('#compare-link').click();page.wait_for_url(re.compile('.*/compare/.*'))
                expect(page.locator('.comparison-paper')).to_have_count(2)
                expect(page.locator('.comparison-grid')).to_contain_text('24 mice')
                expect(page.locator('.comparison-grid')).to_contain_text('Not available in this summary')
                for width in (320,375,390,768,1440):
                    page.set_viewport_size({'width':width,'height':780});fits()
                page.set_viewport_size({'width':320,'height':780});screenshot('11-comparison')
                page.reload(wait_until='networkidle');expect(page.locator('.comparison-paper')).to_have_count(2)
                page.locator('.comparison-paper .compare-button').first.click();expect(page.locator('.comparison-paper')).to_have_count(1)
                page.locator('#clear-comparison').click();expect(page.locator('.comparison-paper')).to_have_count(0)
                page.goto(base+'/searches/',wait_until='networkidle');page.get_by_role('button',name='Remove',exact=True).click()
                expect(page.locator('.saved-search')).to_have_count(0)
                # Durable bulk update UI; process exactly one fixture with a fake model client.
                page.goto(base+'/admin',wait_until='networkidle')
                page.locator('[name=username]').fill('reviewer');page.locator('[name=password]').fill(PASSWORD)
                page.get_by_role('button',name='Sign in',exact=True).click()
                expect(page.locator('#admin-app')).to_be_visible()
                page.locator('[data-tab=updates]').click()
                expect(page.locator('#update-eligible')).to_contain_text('1 papers eligible')
                # Topic choices stay current after edits without reloading the admin page.
                page.locator('[data-tab=topics]').click();page.locator('#new-topic').click()
                page.locator('#topic-form [name=name]').fill('review-extra-'+engine)
                page.locator('#topic-form [name=display_name]').fill('Additional topic')
                page.locator('#topic-form [name=scope_definition]').fill('Research specifically about additional methods.')
                page.get_by_role('button',name='Save topic',exact=True).click()
                expect(page.locator('#topic-dialog')).not_to_be_visible()
                page.locator('[data-tab=updates]').click()
                expect(page.locator('#update-category option').filter(has_text='Additional topic')).to_have_count(1)
                page.locator('#update-category').select_option(label='Additional topic')
                expect(page.locator('#update-eligible')).to_contain_text('0 papers eligible')
                page.locator('#update-category').select_option('')
                expect(page.locator('#update-eligible')).to_contain_text('1 papers eligible')
                boundary = page.locator('#update-form [name=before_id]')
                boundary.fill(str(article_id)); boundary.dispatch_event('change')
                expect(page.locator('#update-eligible')).to_contain_text('0 papers eligible')
                boundary.fill(str(extra_id + 1)); boundary.dispatch_event('change')
                expect(page.locator('#update-eligible')).to_contain_text('1 papers eligible')
                fits(); screenshot('11-bulk-boundary')
                page.locator('#update-form [name=count]').fill('1');page.locator('#start-update').click()
                expect(page.locator('#preview-items')).to_contain_text(f'#{extra_id}')
                fits('#update-preview-dialog'); screenshot('19-bulk-preview')
                from database import UpdateJob
                with store.session() as db: assert db.query(UpdateJob).count() == 0
                page.locator('#confirm-update').click()
                expect(page.locator('#update-jobs')).to_contain_text('queued')
                expect(page.locator('#update-jobs')).to_contain_text(f'Only article IDs below {extra_id + 1}')
                expect(page.locator('#start-update')).to_be_disabled()
                page.get_by_role('button',name='Pause',exact=True).click();expect(page.locator('#update-jobs')).to_contain_text('paused')
                # Polling preserves diagnostics disclosure and keyboard focus, including changed progress.
                from database import UpdateJob, UpdateItem
                with store.session() as db:
                    item=db.query(UpdateItem).first();item.last_error='Interrupted request';db.commit()
                page.locator('#refresh-updates').click()
                page.locator('#update-jobs details summary').click()
                page.get_by_role('button',name='Resume',exact=True).focus()
                with page.expect_response(lambda r:'/api/admin/updates?' in r.url and r.request.method=='GET',timeout=12000):
                    page.wait_for_timeout(5500)
                expect(page.get_by_role('button',name='Resume',exact=True)).to_be_focused()
                expect(page.locator('#update-jobs details')).to_have_attribute('open','')
                with store.session() as db:
                    db.query(UpdateItem).first().last_error='Recovered request';db.commit()
                with page.expect_response(lambda r:'/api/admin/updates?' in r.url and r.request.method=='GET',timeout=12000):
                    page.wait_for_timeout(5500)
                expect(page.locator('#update-jobs details')).to_contain_text('Recovered request')
                expect(page.get_by_role('button',name='Resume',exact=True)).to_be_focused()
                expect(page.locator('#update-jobs details')).to_have_attribute('open','')
                page.get_by_role('button',name='Resume',exact=True).click();expect(page.locator('#update-jobs')).to_contain_text('queued')
                from types import SimpleNamespace
                from unittest.mock import Mock, patch
                from content import ArticleContent
                from bulk import process_one
                from database import UpdateJob, UpdateItem
                fake=Mock(); payload=ArticleContent.model_validate(dict(CONTENT, title='Mouse memory experiment',
                    topic_status='matched',primary_topic='imaging',topic_ids=['imaging'],topic_reason='Imaging is central to this test fixture.',
                    primary_outcome='Memory performance',follow_up='Two weeks',study_design='experimental',study_systems=['animal'],methods=['behavioral_testing'])).model_dump()
                from taxonomy import FACETS
                wire_payload = dict(payload, conditions={key: 'Studied in this fixture' if key in payload['conditions'] else None for key in FACETS['conditions']})
                fake.chat.completions.create.return_value=SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop',message=SimpleNamespace(refusal=None,content=json.dumps(wire_payload)))],usage=SimpleNamespace(prompt_tokens=100,completion_tokens=200))
                with patch('source_refresh.requests.get',side_effect=AssertionError('Browser fixtures must not fetch live sources')):
                    assert process_one(store,settings,fake)=='processed'
                page.locator('#refresh-updates').click();expect(page.locator('#update-jobs')).to_contain_text('1 updated')
                expect(page.locator('#update-corpus')).to_contain_text('1 current')
                page.locator('#bulk-updates').scroll_into_view_if_needed();fits();screenshot('12-bulk-complete')
                page.goto(base+'/?method=behavioral_testing',wait_until='networkidle')
                expect(page.locator('.article-card')).to_have_count(1);fits()
                page.locator('.reading-tools > summary').click()
                page.locator('[data-dialog-open=save-search-dialog]').click();page.locator('#save-search-form [name=name]').fill('Animal behavior')
                page.locator('#save-search-dialog').get_by_role('button',name='Save search',exact=True).click()
                page.goto(base+'/searches/',wait_until='networkidle')
                expect(page.get_by_role('link',name='RSS feed',exact=True)).to_have_attribute('href',re.compile('.*method=behavioral_testing.*'))
                page.get_by_role('button',name='Remove',exact=True).click()
                page.goto(base+f'/compare/?ids={article_id},{extra_id}',wait_until='networkidle')
                expect(page.locator('.comparison-grid')).to_contain_text('Two weeks');fits();screenshot('13-contract-comparison')
                # Topic overrides are independent, reversible and usable on mobile.
                page.goto(base+'/admin',wait_until='networkidle')
                expect(page.locator('#admin-app')).to_be_visible()
                page.locator('#admin-articles .admin-row').filter(has_text='Mouse memory experiment').get_by_role('button',name='Edit',exact=True).click()
                page.get_by_role('tab',name='Topics',exact=True).click()
                page.locator('#article-form [name=topic_status]').select_option('out_of_scope')
                page.locator('#primary-topic').select_option('')
                page.locator('#article-topics [value=imaging]').uncheck()
                page.locator('#article-form [name=topic_reason]').fill('Fixture is outside the current topic scope.')
                expect(page.locator('#article-form [name=topic_mode]')).to_have_value('manual')
                page.locator('#article-form button[type=submit]').click()
                expect(page.locator('#article-form [name=topic_mode]')).to_have_value('manual')
                expect(page.locator('#article-error')).not_to_be_visible()
                page.locator('#topic-assessment-info').scroll_into_view_if_needed();fits();fits('#article-dialog');screenshot('14-topic-override')
                topic_record=page.evaluate('(id)=>fetch("/api/admin/articles/"+id).then(r=>r.json())',extra_id)
                assert topic_record['topic_override'] and not topic_record['manual_edit']
                page.locator('[data-close=article-dialog]').click()
                page.locator('#admin-search [name=topic_status]').select_option('out_of_scope');page.get_by_role('button',name='Search',exact=True).click()
                expect(page.locator('#admin-articles .admin-row')).to_have_count(1)
                page.locator('#admin-articles button').click()
                page.get_by_role('tab',name='Topics',exact=True).click()
                page.locator('#article-form [name=topic_mode]').select_option('automatic')
                page.locator('#article-form button[type=submit]').click()
                expect(page.locator('#article-form [name=topic_status]')).to_have_value('matched')
                page.locator('[data-close=article-dialog]').click()
                page.goto(base+'/?method=behavioral_testing',wait_until='networkidle')
                expect(page.locator('.article-card')).to_have_count(1)
                review_workspace(page, context, base, extra_id, fits, screenshot)
                # Repeat failures as a separate job; no model/source request is made here.
                with store.session() as db:
                    original_job = db.query(UpdateJob).one(); original_job.status = 'completed'; original_job_id = original_job.id
                    item = db.query(UpdateItem).one(); item.status = 'failed'; item.attempts = 3; item.last_error = 'Synthetic retry failure'; item.input_tokens = 987
                    paper = db.get(Article,extra_id); paper.content_version = 0; paper.manual_edit = False; paper.manual_metadata = True
                    db.commit()
                page.goto(base+'/admin',wait_until='networkidle');page.locator('[data-tab=updates]').click()
                page.get_by_role('button',name='View all items',exact=True).click()
                expect(page.locator('.retry-item')).to_have_count(1)
                page.locator('.retry-item').check();page.locator('#preview-retry').click()
                expect(page.locator('#preview-summary')).to_contain_text('1 selected papers')
                fits('#update-preview-dialog')
                page.locator('[data-close=update-preview-dialog]').click()
                with store.session() as db: assert db.query(UpdateJob).count() == 1
                page.locator('#preview-retry').click();expect(page.locator('#confirm-update')).to_be_enabled()
                screenshot('20-retry-preview');page.locator('#confirm-update').click()
                expect(page.locator('#update-jobs')).to_contain_text(f'Retries failed papers from update #{original_job_id}')
                with store.session() as db:
                    assert db.query(UpdateJob).count() == 2
                    old_item = db.get(UpdateItem,(original_job_id,extra_id))
                    assert (old_item.status,old_item.attempts,old_item.input_tokens) == ('failed',3,987)
                page.get_by_role('button',name='Cancel remaining',exact=True).click()
                expect(page.locator('#update-jobs')).to_contain_text('cancelled')
                review_browsing(page, browser, base, store, topic.id, fits, screenshot, engine)
                with store.session() as db:
                    db.query(UpdateItem).delete();db.query(UpdateJob).delete();db.delete(db.get(Article,extra_id));db.commit()
                    db.delete(db.query(Category).filter_by(name='review-extra-'+engine).one());db.commit()


                assert not errors, errors
                results.append({'engine':engine,'widths':[320,375,390,768,1440],'flows':'save, RIS, login, no-op, comma keyword, dirty guard, manual edit, rollback, conflict, hide/restore, topic color, worker, dark, logout, saved search, RSS, comparison, mobile topic menu, controlled filters, bulk queue/pause/resume/progress, library transfer, legacy storage migration, explicit reading, collections and notes, search editing and ordering, topic conflicts, job diagnostics, exact bulk preview and selected-failure retry, compact feed, removable filters, aligned four-paper comparison and no-JS reading','page_errors':errors})
                browser.close()
                # Reset editable fixture fields for the next engine.
                with store.session() as db:
                    row=db.get(Article,article_id);row.ai_content=json.dumps(CONTENT);row.summary=CONTENT['summary'];row.manual_edit=False;row.previous_content=None;db.commit()
        (OUTPUT/'results.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
        print(json.dumps(results))
    finally:
        server.should_exit=True;thread.join(timeout=10);store.engine.dispose()

if __name__=='__main__':main()
