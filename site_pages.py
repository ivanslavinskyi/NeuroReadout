"""Draft/published page lifecycle. Every edit is revision checked under a write lock."""
import json
import re
from sqlalchemy import or_
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from database import SitePage, PageAlias, PageHistory
from page_documents import validate_document, plain_text
from timeutils import utcnow

RESERVED = {'admin', 'api', 'static', 'page-media', 'health', 'articles', 'topics',
            'library', 'searches', 'compare', 'rss', 'sitemap', 'robots', 'favicon'}
SUPPORT_RETURN_SLUGS = frozenset({'support-thank-you', 'support-cancelled'})
PAYPAL_DONATE_URL = 'https://www.paypal.com/donate/?hosted_button_id=F9567KYRA299E'


def page_primary_link(slug):
    if slug == 'support':
        return PAYPAL_DONATE_URL
    if slug == 'support-thank-you':
        return '/'
    return None


class PageDraft(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1, max_length=160)
    slug: str = Field(min_length=1, max_length=80, pattern=r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
    description: str = Field('', max_length=320)
    document: dict = Field(default_factory=lambda: {'type': 'doc', 'content': [{'type': 'paragraph'}]})
    nav_label: str = Field('', max_length=80)
    nav_order: int = Field(0, ge=-1000, le=1000, strict=True)
    show_in_footer: bool = True

    @field_validator('title', 'description', 'nav_label')
    @classmethod
    def trim(cls, value, info):
        value = value.strip()
        if info.field_name == 'title' and not value:
            raise ValueError('Title is required')
        if any(ord(c) < 32 and c not in '\n\t' for c in value):
            raise ValueError('Control characters are not allowed')
        try:
            value.encode('utf-8')
        except UnicodeEncodeError:
            raise ValueError('Invalid Unicode text')
        return value

    @field_validator('document')
    @classmethod
    def document_valid(cls, value):
        return validate_document(value)


class PageEdit(PageDraft):
    revision: int = Field(ge=0, strict=True)


class Revision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=0, strict=True)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def page_data(page):
    draft = json.loads(page.draft)
    published = json.loads(page.published) if page.published else None
    return dict(id=page.id, revision=page.revision, draft=draft, published=published,
        status='trash' if page.is_trashed else ('published' if published else 'draft'),
        has_unpublished_changes=bool(published and draft != published),
        created_at=page.created_at, updated_at=page.updated_at, published_at=page.published_at)


def published_pages(db, footer_only=False, indexable_only=False):
    pages = [dict(json.loads(p.published), id=p.id, published_at=p.published_at)
             for p in db.query(SitePage).filter(SitePage.is_trashed.is_(False), SitePage.published.is_not(None))]
    if footer_only:
        pages = [p for p in pages if p['show_in_footer'] and p['slug'] not in SUPPORT_RETURN_SLUGS]
    if indexable_only:
        pages = [p for p in pages if p['slug'] not in SUPPORT_RETURN_SLUGS]
    return sorted(pages, key=lambda p: (p['nav_order'], p['title'].casefold(), p['id']))


def check_slug(db, slug, page_id=None):
    if slug in RESERVED or slug.startswith('sitemap-'):
        raise HTTPException(409, 'This URL is reserved for the application')
    conflict = db.query(SitePage).filter(or_(SitePage.slug == slug, SitePage.published_slug == slug))
    if page_id is not None:
        conflict = conflict.filter(SitePage.id != page_id)
    alias = db.get(PageAlias, slug)
    if conflict.first() or (alias and alias.page_id != page_id):
        raise HTTPException(409, 'This URL belongs to another page, including its previous URLs')


def locked_page(db, page_id, revision):
    db.connection().exec_driver_sql('BEGIN IMMEDIATE')
    page = db.get(SitePage, page_id)
    if not page:
        raise HTTPException(404, 'Page not found')
    if page.revision != revision:
        raise HTTPException(409, 'This page changed in another session. Reload the saved version before trying again.')
    return page


def record(db, page, action):
    page.revision += 1
    page.updated_at = utcnow()
    db.add(PageHistory(page_id=page.id, action=action, draft=page.draft))
    db.commit()
    return page_data(page)


def create_page(db, form):
    db.connection().exec_driver_sql('BEGIN IMMEDIATE')
    data = form.model_dump()
    check_slug(db, data['slug'])
    page = SitePage(slug=data['slug'], draft=encoded(data))
    db.add(page); db.flush()
    return record(db, page, 'create')


def save_page(db, page_id, form):
    page = locked_page(db, page_id, form.revision)
    if page.is_trashed:
        raise HTTPException(409, 'Restore this page before editing it')
    data = form.model_dump(exclude={'revision'})
    check_slug(db, data['slug'], page.id)
    page.slug, page.draft = data['slug'], encoded(data)
    return record(db, page, 'save')


def page_action(db, page_id, revision, action):
    page = locked_page(db, page_id, revision)
    if action == 'restore':
        if not page.is_trashed:
            raise HTTPException(409, 'This page is not in the trash')
        page.is_trashed = False  # Trash clears the published snapshot; restore stays a draft.
    elif page.is_trashed:
        raise HTTPException(409, 'Restore this page first')
    elif action == 'publish':
        draft = PageDraft.model_validate_json(page.draft).model_dump()
        if not plain_text(draft['document']).strip() and '"type":"image"' not in encoded(draft['document']):
            raise HTTPException(422, 'Add page content before publishing')
        check_slug(db, draft['slug'], page.id)
        if page.published_slug and page.published_slug != draft['slug']:
            prior = db.get(PageAlias, page.published_slug)
            if prior is None:
                db.add(PageAlias(slug=page.published_slug, page_id=page.id))
        page.published, page.published_slug = encoded(draft), draft['slug']
        page.published_at = utcnow()
    elif action in ('unpublish', 'trash'):
        if page.published_slug and db.get(PageAlias, page.published_slug) is None:
            db.add(PageAlias(slug=page.published_slug, page_id=page.id))
        page.published = page.published_slug = None
        page.published_at = None
        if action == 'trash':
            page.is_trashed = True
    else:
        raise HTTPException(404, 'Unknown page action')
    return record(db, page, action)


def restore_history(db, page_id, history_id, revision):
    page = locked_page(db, page_id, revision)
    if page.is_trashed:
        raise HTTPException(409, 'Restore this page before editing it')
    previous = db.get(PageHistory, history_id)
    if not previous or previous.page_id != page.id:
        raise HTTPException(404, 'Page version not found')
    data = PageDraft.model_validate_json(previous.draft).model_dump()
    check_slug(db, data['slug'], page.id)
    page.slug, page.draft = data['slug'], encoded(data)
    return record(db, page, 'restore_version')


def resolve_page(db, slug):
    page = db.query(SitePage).filter_by(published_slug=slug, is_trashed=False).first()
    if page and page.published:
        return page, False
    alias = db.get(PageAlias, slug)
    page = db.get(SitePage, alias.page_id) if alias else None
    if page and page.published and not page.is_trashed:
        return page, True
    raise HTTPException(404, 'Page not found')
