"""Explicit, revision-checked publication of the approved support-page copy.

Dry-run is the default. Back up the database and page-media before --apply.
Existing drafts must match their publication: never overwrite an editor's work.
Every save/publish uses the ordinary CMS history and concurrency checks. Re-running
against the resulting publications is a no-op, including publication timestamps.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import Settings
from database import Database, SitePage
from page_documents import plain_text
from page_seeds import AUTHOR_PORTRAIT, heading, paragraph, text
from site_pages import (PageDraft, PageEdit, PAYPAL_DONATE_URL, check_slug,
                        create_page, page_action, save_page)

AUTHOR_PARAGRAPHS = (
    'I’m Ivan Slavinskyi, a Ukrainian full-stack developer based in Switzerland. Living with a rare neurological condition for more than twenty years has made neuroscience a deeply personal interest. I built NeuroReadout to make research easier to follow and to contribute through my skills as a developer.',
    'I develop and maintain the project independently. I welcome pull requests, constructive suggestions and opportunities to collaborate or participate in research programmes. I’m also looking for a full-stack developer role.',
)
SUPPORT_PARAGRAPHS = (
    'NeuroReadout is an independent project built and maintained by me, Ivan Slavinskyi. It grew out of my personal experience of living with a rare neurological condition and my interest in making neuroscience research easier to follow.',
    'If you find NeuroReadout useful, you can support its continued development with a voluntary contribution.',
    'Contributions go directly to me through PayPal and help cover hosting, AI processing and my ongoing work on the project.',
)
PRIVACY_COPY = 'Contributions are processed by PayPal under its own privacy policy. If you contribute, I receive transaction details, which may include your name and email address. NeuroReadout does not collect or store your card details.'
GITHUB = 'https://github.com/ivanslavinskyi/NeuroReadout'
PAYPAL_PRIVACY = 'https://www.paypal.com/privacy'
SLUGS = ('about', 'support', 'support-thank-you', 'support-cancelled', 'privacy')


def links(node):
    found = [m['attrs']['href'] for m in node.get('marks', []) if m['type'] == 'link']
    for child in node.get('content', []):
        found.extend(links(child))
    return found


def section_bounds(blocks, names):
    starts = [i for i, node in enumerate(blocks)
              if node['type'] == 'heading' and plain_text({'type': 'doc', 'content': [node]}).strip() in names]
    if len(starts) > 1:
        raise ValueError('Ambiguous duplicate section headings; review the CMS document first')
    if not starts:
        return len(blocks), len(blocks)
    start = starts[0]
    level = blocks[start].get('attrs', {}).get('level', 2)
    end = next((i for i in range(start + 1, len(blocks))
                if blocks[i]['type'] == 'heading' and blocks[i].get('attrs', {}).get('level', 2) <= level), len(blocks))
    return start, end


def update_about(form):
    result = deepcopy(form)
    blocks = result['document']['content']
    start, end = section_bounds(blocks, {'Author', 'Behind NeuroReadout'})
    author = blocks[start:end]
    images = [node for node in author if node['type'] == 'image']
    # Keep author destinations, replacing Contact with PayPal and shortening
    # the repository label so the three profile links fit on mobile.
    # The separate internal support link is added once below the profile row.
    author_links = [node for node in author if links(node) and '/support/' not in links(node)]
    def update_profile_link(node):
        for mark in node.get('marks', []):
            if mark['type'] == 'link' and mark['attrs']['href'] == '/contact/':
                mark['attrs']['href'] = PAYPAL_DONATE_URL
                node['text'] = 'PayPal'
            elif mark['type'] == 'link' and mark['attrs']['href'] == GITHUB:
                node['text'] = 'GitHub'
        for child in node.get('content', []):
            update_profile_link(child)
    for node in author_links:
        update_profile_link(node)
    existing_links = {href for node in author_links for href in links(node)}
    if PAYPAL_DONATE_URL not in existing_links:
        if author_links and author_links[-1]['type'] == 'paragraph':
            author_links[-1]['content'].extend([text(' · '), text('PayPal', PAYPAL_DONATE_URL)])
        else:
            author_links.append(paragraph(text('PayPal', PAYPAL_DONATE_URL)))
    replacement = [heading('Behind NeuroReadout'), *images,
                   *[paragraph(value) for value in AUTHOR_PARAGRAPHS], *author_links,
                   paragraph(text('Support the project →', '/support/'))]
    blocks[start:end] = replacement
    return result


def update_privacy(form):
    result = deepcopy(form)
    blocks = result['document']['content']
    start, end = section_bounds(blocks, {'Voluntary contributions'})
    blocks[start:end] = [heading('Voluntary contributions'), paragraph(PRIVACY_COPY),
                         paragraph(text('PayPal Privacy Statement', PAYPAL_PRIVACY))]
    return result


def new_pages():
    def form(slug, title, description, blocks, *, navigation=False):
        return PageDraft(title=title, slug=slug, description=description,
                         document={'type': 'doc', 'content': blocks},
                         nav_label='Support' if navigation else '', nav_order=35,
                         show_in_footer=navigation).model_dump()
    return {
        'support': form('support', 'Support NeuroReadout',
            'Support independent neuroscience research tools, hosting and continued development of NeuroReadout.',
            [{'type': 'image', 'attrs': {'src': AUTHOR_PORTRAIT, 'alt': 'Ivan Slavinskyi',
                                       'width': 128, 'height': 128, 'align': 'left'}},
             *[paragraph(value) for value in SUPPORT_PARAGRAPHS],
             paragraph(text('Support via PayPal ↗', PAYPAL_DONATE_URL)),
             paragraph('Thank you for supporting NeuroReadout.'),
             paragraph(text('About the project', '/about/'), ' · ', text('GitHub', GITHUB), ' · ', text('Contact', '/contact/'))], navigation=True),
        'support-thank-you': form('support-thank-you', 'Thank you for supporting NeuroReadout',
            'Thank you for supporting this independent project.',
            [paragraph('Your support helps me maintain and improve this independent project. I appreciate it.'),
             paragraph(text('Back to research →', '/'))]),
        'support-cancelled': form('support-cancelled', 'Support is always optional',
            'Keep exploring NeuroReadout or return to the support page whenever you like.',
            [paragraph('Thank you for considering supporting NeuroReadout. You’re welcome to keep exploring or return to the support page whenever you like.'),
             paragraph(text('Back to research →', '/')),
             paragraph(text('Support NeuroReadout →', '/support/'))]),
    }


def build_plan(db_store):
    forms = new_pages()
    plan = []
    with db_store.session() as db:
        for slug in SLUGS:
            row = db.query(SitePage).filter(SitePage.slug == slug).first()
            if row and (row.is_trashed or not row.published or row.published_slug != slug
                        or json.loads(row.draft) != json.loads(row.published)):
                raise ValueError(f'{slug}: unpublished edits, draft, trash or a changed URL require editorial review')
            if slug in ('about', 'privacy'):
                if row is None:
                    raise ValueError(f'{slug}: existing published page is required')
                form = (update_about if slug == 'about' else update_privacy)(json.loads(row.published))
            else:
                form = forms[slug]
            form = PageDraft.model_validate(form).model_dump()
            check_slug(db, slug, row.id if row else None)
            action = 'unchanged' if row and json.loads(row.published) == form else ('update' if row else 'create')
            plan.append(dict(slug=slug, id=row.id if row else None,
                             revision=row.revision if row else None, action=action, form=form))
    return plan


def apply_plan(db_store, plan):
    # Recheck the entire reviewed plan before changing anything. Individual CMS
    # saves and publications still enforce their revisions if an editor races us.
    if build_plan(db_store) != plan:
        raise ValueError('CMS pages changed since the plan was prepared; review a new dry-run')
    results = []
    for item in plan:
        if item['action'] == 'unchanged':
            results.append(dict(slug=item['slug'], action='unchanged', revision=item['revision']))
            continue
        with db_store.session() as db:
            if item['action'] == 'create':
                saved = create_page(db, PageDraft.model_validate(item['form']))
            else:
                saved = save_page(db, item['id'], PageEdit(revision=item['revision'], **item['form']))
            published = page_action(db, saved['id'], saved['revision'], 'publish')
        results.append(dict(slug=item['slug'], action=item['action'], id=published['id'], revision=published['revision']))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=Settings.from_env().database_path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--dry-run', action='store_true', help='Default; print reviewed public page content without writes')
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error('Database does not exist; initialize the application separately')
    store = Database(args.database)
    try:
        plan = build_plan(store)
        result = apply_plan(store, plan) if args.apply else plan
        print(json.dumps(dict(mode='applied' if args.apply else 'dry-run', pages=result), ensure_ascii=False, indent=2))
    finally:
        store.engine.dispose()


if __name__ == '__main__':
    main()
