"""Serve stable sitemap URLs backed by atomically published immutable files."""
import os
import logging
import re
import uuid
from datetime import datetime
from xml.etree.ElementTree import Element, SubElement, tostring
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import func, text
from config import Settings
from content import path_for
from database import Article, Category, database
from locking import pipeline_lock
from sitemap_state import ensure_origin, policy_signature, published_files_present, status
from timeutils import utcnow
from topics import visibility

NS = 'http://www.sitemaps.org/schemas/sitemap/0.9'
PAGES = ('/',)


class SitemapResponse(Response):
    """Keep the validated immutable bytes, but apply transport backpressure.

    StreamingResponse's synchronous iterator runs in its thread pool, giving the
    event loop a checkpoint between writes and before EOF. This bounds application
    frames; it does not claim to resolve the intermittent native Windows timeouts
    also observed with FileResponse. No path is reopened after validation.
    """
    chunk_size = 64 * 1024

    async def __call__(self, scope, receive, send):
        chunks = (self.body[offset:offset+self.chunk_size]
                  for offset in range(0, len(self.body), self.chunk_size))
        response = StreamingResponse(chunks, status_code=self.status_code,
                                     media_type=self.media_type, background=self.background)
        # Preserve Content-Length computed from all validated bytes, plus any
        # headers/cookies set by callers. StreamingResponse normally omits length.
        response.raw_headers = self.raw_headers
        await response(scope, receive, send)


def _write_chunk(folder, generation, number, items, origin):
    root = Element('urlset', xmlns=NS)
    for path, modified in items:
        url = SubElement(root, 'url')
        SubElement(url, 'loc').text = origin + path
        if modified:
            SubElement(url, 'lastmod').text = modified.isoformat(timespec='seconds') + 'Z'
    filename = f'sitemap-{generation}-{number}.xml'
    data = tostring(root, encoding='utf-8', xml_declaration=True)
    if len(data) > 50_000_000:
        raise ValueError('Sitemap chunk exceeds size limit')
    (folder / filename).write_bytes(data)
    return filename


def build_sitemaps(db_store=database, settings=None):
    """Return published chunk count, reusing unchanged complete publications.

    The separate OS lock serializes admin, CLI, bulk and retry callers. Only the
    short final transaction blocks writers; a changing corpus keeps its durable
    request. Zero means a concurrent edit superseded the candidate snapshot.
    """
    settings = settings or Settings.from_env()
    with pipeline_lock(db_store.path.with_suffix('.sitemap.lock')):
        ensure_origin(db_store, settings)
        try:
            # Check under a short write transaction so a concurrent public edit
            # cannot be accidentally marked settled by an otherwise idle job.
            with db_store.session() as db:
                db.connection().exec_driver_sql('BEGIN IMMEDIATE')
                current = status(db, settings)
                if current['ready'] and published_files_present(current, settings):
                    _settle_jobs(db)
                    db.execute(text('UPDATE sitemap_state SET last_error=NULL WHERE id=1'))
                    db.commit()
                    return current['chunk_count']
            return _build_locked(db_store, settings)
        except Exception as exc:
            with db_store.session() as db:
                db.execute(text('UPDATE sitemap_state SET last_error=:error WHERE id=1'),
                           dict(error=type(exc).__name__))
                db.commit()
            raise


def _settle_jobs(db):
    db.execute(text('''UPDATE update_jobs SET sitemap_dirty=0, sitemap_error=NULL,
        sitemap_at=:now WHERE sitemap_dirty=1 OR sitemap_error IS NOT NULL'''),
        dict(now=utcnow().isoformat(sep=' ')))


def _build_locked(db_store, settings):
    folder = settings.sitemap_dir
    folder.mkdir(parents=True, exist_ok=True)
    generation = uuid.uuid4().hex
    filenames = []
    with db_store.session() as db:
        db.execute(text('UPDATE sitemap_state SET last_attempt_at=:now WHERE id=1'), dict(now=utcnow().isoformat(sep=' ')))
        db.commit()
    # Explicit BEGIN gives category/article/state reads one SQLite WAL snapshot.
    with db_store.session() as db:
        db.connection().exec_driver_sql('BEGIN')
        snapshot = status(db, settings)
        static = [(p, None) for p in PAGES]
        static += [('/topics/' + c.name, None) for c in db.query(Category).order_by(Category.id)]
        for offset in range(0, len(static), 10000):
            filenames.append(_write_chunk(folder, generation, len(filenames), static[offset:offset+10000], settings.site_url))
        query = db.query(Article).filter(visibility(),
            func.trim(func.coalesce(Article.summary, '')) != '').order_by(Article.id)
        batch = []
        for article in query.yield_per(1000):
            batch.append((path_for(article), article.public_modified_at))
            if len(batch) == 10000:
                filenames.append(_write_chunk(folder, generation, len(filenames), batch, settings.site_url))
                batch = []
        if batch:
            filenames.append(_write_chunk(folder, generation, len(filenames), batch, settings.site_url))
    index = Element('sitemapindex', xmlns=NS)
    # Public names never include the storage generation. A crawler can read this
    # index now and fetch its children days later, after any number of rebuilds.
    for filename in ['sitemap-pages.xml', *[f'sitemap-catalogue-{i}.xml' for i in range(len(filenames))]]:
        item = SubElement(index, 'sitemap')
        SubElement(item, 'loc').text = settings.site_url + '/' + filename
    encoded = tostring(index, encoding='utf-8', xml_declaration=True)
    # Readers use the immutable index selected by the committed DB pointer.
    # sitemap.xml is the operational/export copy, never the serving authority.
    (folder / f'index-{generation}.xml').write_bytes(encoded)
    temporary = folder / f'index-{generation}.tmp'
    temporary.write_bytes(encoded)
    with db_store.session() as db:
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        current = status(db, settings)
        if (current['requested_revision'] != snapshot['requested_revision'] or
                current['origin'] != settings.site_url or current['directory'] != str(folder.resolve()) or
                current['policy_key'] != policy_signature()):
            temporary.unlink(missing_ok=True)
            return 0
        os.replace(temporary, folder / 'sitemap.xml')
        db.execute(text('''UPDATE sitemap_state SET published_revision=:revision,
            published_origin=:origin, published_directory=:directory, published_policy_key=:policy, generation=:generation,
            chunk_count=:count, last_success_at=:now, last_error=NULL WHERE id=1'''),
            dict(revision=snapshot['requested_revision'], origin=settings.site_url,
                 directory=str(folder.resolve()), policy=policy_signature(), generation=generation,
                 count=len(filenames), now=utcnow().isoformat(sep=' ')))
        # Independent web retries also settle legacy job diagnostics. The global
        # revision guard proves all committed public changes are in this snapshot.
        _settle_jobs(db)
        db.commit()
    # Public legacy URLs resolve to current chunks, independent of old files.
    # Retention is only for operational rollback and in-flight readers.
    cutoff = datetime.now().timestamp() - 7 * 86400
    for pattern in ('sitemap-*-*.xml', 'index-*.xml', 'index-*.tmp'):
        for path in folder.glob(pattern):
            try:
                if generation not in path.name and path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
            except OSError:
                logging.getLogger(__name__).warning('Could not remove an expired sitemap file')
    return len(filenames)


def serve_sitemap(db_store, settings, generation=None, chunk=None):
    """Stable and legacy URLs read the latest complete publication.

    Keep serving the last complete snapshot while its replacement is pending or
    fails. An origin/policy change still requires a compatible publication.
    Historical URLs alias current data, never resurrecting old article lists.
    """
    from fastapi import HTTPException
    if generation is not None and (not re.fullmatch('[0-9a-f]{32}', generation)
                                   or chunk is None or not 0 <= chunk <= 10000):
        raise HTTPException(404, 'Sitemap not found')
    with db_store.session() as db:
        data = status(db, settings)
    if not (data['generation'] and data['origin_matches'] and data['policy_matches']):
        raise HTTPException(503, 'Sitemap is being prepared', headers={'Retry-After': '30'})
    if chunk is None:
        path = settings.sitemap_dir / f"index-{data['generation']}.xml"
    elif not 0 <= chunk <= 10000:
        raise HTTPException(404, 'Sitemap not found')
    elif chunk >= data['chunk_count']:
        # A crawler may still hold an index from before the catalogue shrank.
        # An empty valid map retires that slice without a fetch error.
        payload = tostring(Element('urlset', xmlns=NS), encoding='utf-8', xml_declaration=True)
        return SitemapResponse(payload, media_type='application/xml', headers={'Cache-Control': 'no-cache'})
    else:
        path = settings.sitemap_dir / f"sitemap-{data['generation']}-{chunk}.xml"
    try:
        payload = path.read_bytes()
    except FileNotFoundError:
        raise HTTPException(503, 'Sitemap is being prepared', headers={'Retry-After': '30'})
    return SitemapResponse(payload, media_type='application/xml', headers={'Cache-Control': 'no-cache'})


if __name__ == '__main__':
    print(f'Sitemap publication ready: {build_sitemaps()} chunks (unchanged publications are reused)')
