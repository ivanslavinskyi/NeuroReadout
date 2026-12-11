"""Authenticated page management and validated local image uploads."""
import io
import re
import uuid
import warnings
from html import escape
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, tostring
from fastapi import Depends, HTTPException, Request, Query
from fastapi.responses import FileResponse, Response
from PIL import Image, UnidentifiedImageError
from auth import current_admin
from database import SitePage, PageHistory
from page_documents import render_document
from page_seeds import SEED_MEDIA
from site_pages import (PageDraft, PageEdit, Revision, create_page, save_page, page_action,
                        restore_history, page_data, published_pages, page_primary_link)


def register_page_routes(app, db_store, settings):
    def get_db():
        with db_store.session() as db:
            yield db

    prefix = '/api/admin/pages'
    auth = [Depends(current_admin)]
    media_dir = db_store.path.parent / 'page-media'

    @app.get(prefix, dependencies=auth)
    def list_pages(q: str = Query('', max_length=160), status: str = 'all',
                   offset: int = Query(0, ge=0, le=100000), db=Depends(get_db)):
        if status not in ('all', 'draft', 'published', 'trash'):
            raise HTTPException(422, 'Invalid page status')
        query = db.query(SitePage).filter(SitePage.is_trashed.is_(status == 'trash'))
        if status == 'draft':
            query = query.filter(SitePage.published.is_(None))
        if status == 'published':
            query = query.filter(SitePage.published.is_not(None))
        if q.strip():
            from sqlalchemy import func, or_
            query = query.filter(or_(SitePage.slug.contains(q.strip(), autoescape=True),
                func.json_extract(SitePage.draft, '$.title').contains(q.strip(), autoescape=True)))
        total = query.count()
        return dict(results=[page_data(p) for p in query.order_by(SitePage.updated_at.desc(), SitePage.id.desc()).offset(offset).limit(30)],
                    total=total, offset=offset, limit=30)

    @app.post(prefix, status_code=201, dependencies=auth)
    def create(form: PageDraft, db=Depends(get_db)):
        return create_page(db, form)

    @app.post(prefix + '/preview', dependencies=auth)
    def preview(form: PageDraft):
        return {'html': '<article class="prose cms-content"><h1>' + escape(form.title) + '</h1>' + render_document(form.document, primary_link=page_primary_link(form.slug)) + '</article>'}

    @app.post(prefix + '/media', dependencies=auth)
    async def upload(request: Request):
        formats = {'image/png': ('PNG', '.png'), 'image/jpeg': ('JPEG', '.jpg'), 'image/webp': ('WEBP', '.webp')}
        mime = request.headers.get('content-type', '').split(';')[0].strip().lower()
        if mime not in formats:
            raise HTTPException(422, 'Upload a PNG, JPEG or WebP image')
        data = await request.body()
        if not data or len(data) > 5 * 1024 * 1024:
            raise HTTPException(413, 'Image must be between 1 byte and 5 MiB')
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(data)) as source:
                    if source.format != formats[mime][0] or source.width * source.height > 20_000_000 or max(source.size) > 10000:
                        raise ValueError('Invalid format or dimensions')
                    if getattr(source, 'n_frames', 1) != 1:
                        raise ValueError('Animated images are not supported')
                    source.load()
                    from PIL import ImageOps
                    clean = ImageOps.exif_transpose(source).convert('RGBA' if source.mode in ('RGBA','LA','P') and mime != 'image/jpeg' else 'RGB')
                    clean.info.clear()
                    # Re-encode pixels only, discarding EXIF, arbitrary metadata and trailing payloads.
                    output = io.BytesIO()
                    clean.save(output, format=formats[mime][0])
                    width, height = clean.size
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise HTTPException(422, 'Invalid image. Use a single image up to 20 megapixels and 10,000 pixels per side.')
        if output.tell() > 10 * 1024 * 1024:
            raise HTTPException(422, 'Decoded image is too large; resize it before uploading')
        filename = uuid.uuid4().hex + formats[mime][1]
        media_dir.mkdir(parents=True, exist_ok=True)
        with (media_dir / filename).open('xb') as target:
            target.write(output.getvalue())
        return dict(url='/page-media/' + filename, width=width, height=height)

    @app.get('/page-media/{filename}')
    def media(filename: str, request: Request, db=Depends(get_db)):
        if not re.fullmatch(r'[0-9a-f]{32}\.(png|jpg|webp)', filename):
            raise HTTPException(404)
        path = media_dir / filename
        if not path.is_file():
            path = SEED_MEDIA.get(filename)
            if path is None or not path.is_file():
                raise HTTPException(404)
        published = db.query(SitePage.id).filter(SitePage.is_trashed.is_(False),
            SitePage.published.contains('"/page-media/' + filename + '"', autoescape=True)).first()
        if not published:
            try:
                current_admin(request)
            except HTTPException:
                raise HTTPException(404)
        return FileResponse(path, headers={'X-Content-Type-Options': 'nosniff',
            'Cache-Control': 'no-cache' if published else 'private, no-store'})

    @app.get(prefix + '/{page_id}', dependencies=auth)
    def detail(page_id: int, db=Depends(get_db)):
        page = db.get(SitePage, page_id)
        if not page:
            raise HTTPException(404, 'Page not found')
        return page_data(page)

    @app.put(prefix + '/{page_id}', dependencies=auth)
    def save(page_id: int, form: PageEdit, db=Depends(get_db)):
        return save_page(db, page_id, form)

    @app.get(prefix + '/{page_id}/history', dependencies=auth)
    def history(page_id: int, offset: int = Query(0, ge=0), db=Depends(get_db)):
        import json
        if not db.get(SitePage, page_id):
            raise HTTPException(404, 'Page not found')
        query = db.query(PageHistory).filter_by(page_id=page_id)
        return dict(results=[dict(id=r.id, action=r.action, title=json.loads(r.draft)['title'], created_at=r.created_at)
            for r in query.order_by(PageHistory.id.desc()).offset(offset).limit(50)], total=query.count(), offset=offset, limit=50)

    @app.post(prefix + '/{page_id}/history/{history_id}/restore', dependencies=auth)
    def restore_version(page_id: int, history_id: int, form: Revision, db=Depends(get_db)):
        return restore_history(db, page_id, history_id, form.revision)

    @app.post(prefix + '/{page_id}/{action}', dependencies=auth)
    def action(page_id: int, action: str, form: Revision, db=Depends(get_db)):
        return page_action(db, page_id, form.revision, action)

    @app.get('/sitemap-pages.xml')
    def pages_sitemap(db=Depends(get_db)):
        root = Element('urlset', xmlns='http://www.sitemaps.org/schemas/sitemap/0.9')
        for page in published_pages(db, indexable_only=True):
            url = SubElement(root, 'url')
            SubElement(url, 'loc').text = settings.site_url + '/' + page['slug'] + '/'
            SubElement(url, 'lastmod').text = page['published_at'].isoformat(timespec='seconds') + 'Z'
        return Response(tostring(root, encoding='utf-8', xml_declaration=True), media_type='application/xml')
