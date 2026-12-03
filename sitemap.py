"""Build immutable sitemap chunks, then atomically replace the index."""
import os
import uuid
from datetime import datetime
from xml.etree.ElementTree import Element, SubElement, tostring
from sqlalchemy import func
from config import Settings
from content import path_for
from database import Article, Category, database
from topics import visibility
NS = 'http://www.sitemaps.org/schemas/sitemap/0.9'
PAGES = ('/',)

def build_sitemaps(db_store=database, settings=None):
    settings = settings or Settings.from_env()
    folder = settings.sitemap_dir
    folder.mkdir(parents=True, exist_ok=True)
    generation = uuid.uuid4().hex
    filenames = []
    def write_chunk(items):
        root = Element('urlset', xmlns=NS)
        for path, modified in items:
            url = SubElement(root, 'url')
            SubElement(url, 'loc').text = settings.site_url + path
            if modified:
                SubElement(url, 'lastmod').text = modified.isoformat(timespec='seconds') + 'Z'
        filename = f'sitemap-{generation}-{len(filenames)}.xml'
        data = tostring(root, encoding='utf-8', xml_declaration=True)
        if len(data) > 50_000_000:
            raise ValueError('Sitemap chunk exceeds size limit')
        (folder / filename).write_bytes(data)
        filenames.append(filename)
    with db_store.session() as db:
        static = [(p, None) for p in PAGES]
        static += [('/topics/' + c.name, None) for c in db.query(Category).order_by(Category.id)]
        write_chunk(static)
        query = db.query(Article).filter(visibility(),
                                         func.trim(func.coalesce(Article.summary, '')) != '').order_by(Article.id)
        batch = []
        for article in query.yield_per(1000):
            batch.append((path_for(article), article.updated_at))
            if len(batch) == 10000:
                write_chunk(batch)
                batch = []
        if batch:
            write_chunk(batch)
    index = Element('sitemapindex', xmlns=NS)
    # Page state is small and dynamic: draft saves never change this endpoint,
    # and unpublishing takes effect without rebuilding the article sitemap.
    item = SubElement(index, 'sitemap')
    SubElement(item, 'loc').text = settings.site_url + '/sitemap-pages.xml'
    for filename in filenames:
        item = SubElement(index, 'sitemap')
        SubElement(item, 'loc').text = settings.site_url + '/' + filename
    temporary = folder / f'index-{generation}.tmp'
    temporary.write_bytes(tostring(index, encoding='utf-8', xml_declaration=True))
    os.replace(temporary, folder / 'sitemap.xml')
    # Retain old chunks for 7 days so crawlers holding a previous index can finish.
    cutoff = datetime.now().timestamp() - 7 * 86400
    for path in folder.glob('sitemap-*-*.xml'):
        if path.stat().st_mtime < cutoff and path.name not in filenames:
            path.unlink()
    return len(filenames)

if __name__ == '__main__':
    from locking import pipeline_lock
    with pipeline_lock(database.path.with_suffix('.pipeline.lock')):
        print(f'Built {build_sitemaps()} sitemap chunks')
