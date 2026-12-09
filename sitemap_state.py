"""Durable sitemap requests, transactional invalidation and independent retries."""
import asyncio
import hashlib
import logging
from datetime import datetime
from functools import lru_cache
from sqlalchemy import text
from timeutils import utcnow

RETRY_SECONDS = 30
NOW_SQL = "strftime('%Y-%m-%d %H:%M:%f', 'now')"
REQUEST_TIME_SQL = f'CASE WHEN requested_revision = published_revision THEN {NOW_SQL} ELSE coalesce(requested_at, {NOW_SQL}) END'


def migrate_sitemap_state(connection):
    """Called only by the explicit database migration, in its transaction."""
    from content import CONTENT_VERSION
    columns = {row[1] for row in connection.exec_driver_sql('PRAGMA table_info(articles)')}
    if 'public_modified_at' not in columns:
        connection.exec_driver_sql('ALTER TABLE articles ADD COLUMN public_modified_at DATETIME')
    connection.exec_driver_sql('''CREATE TABLE IF NOT EXISTS sitemap_state (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        requested_revision INTEGER NOT NULL DEFAULT 1,
        published_revision INTEGER NOT NULL DEFAULT 0,
        requested_at DATETIME, origin TEXT, directory TEXT, policy_key TEXT,
        published_origin TEXT, published_directory TEXT, published_policy_key TEXT,
        generation TEXT, chunk_count INTEGER NOT NULL DEFAULT 0,
        last_attempt_at DATETIME, last_success_at DATETIME, last_error TEXT
    )''')
    state_columns = {row[1] for row in connection.exec_driver_sql('PRAGMA table_info(sitemap_state)')}
    for name in ('policy_key', 'published_policy_key'):
        if name not in state_columns:
            connection.exec_driver_sql(f'ALTER TABLE sitemap_state ADD COLUMN {name} TEXT')
    connection.exec_driver_sql(f'''INSERT OR IGNORE INTO sitemap_state
        (id, requested_revision, published_revision, requested_at) VALUES (1, 1, 0, {NOW_SQL})''')
    # Older rows have no editorial clock. Preserve their recorded lastmod; future
    # timestamps ignore queue/retry/source-snapshot bookkeeping.
    connection.exec_driver_sql('''UPDATE articles SET public_modified_at =
        coalesce(updated_at, generated_at) WHERE public_modified_at IS NULL''')
    fields = ('title', 'authors', 'abstract', 'summary', 'source', 'publication_date',
        'url', 'keywords', 'category_id', 'source_id', 'doi', 'doi_key', 'journal',
        'source_status', 'date_precision', 'publication_dates', 'date_added', 'discovered_at',
        'source_created_at', 'slug', 'duplicate_of',
        'ai_content', 'content_version', 'ai_model', 'prompt_version', 'generated_at',
        'is_hidden', 'manual_edit', 'topic_override', 'content_source_text_type', 'content_input_hash')
    fields = [field for field in fields if field in columns]
    changed = ' OR '.join(f'OLD.{field} IS NOT NEW.{field}' for field in fields)
    def source_json(prefix):
        return f"CASE WHEN json_valid({prefix}.source_record) THEN {prefix}.source_record ELSE '{{}}' END"
    def source_kind(prefix):
        record = source_json(prefix)
        kind = f"coalesce(json_extract({record}, '$.source_text_type'), 'abstract')"
        return (f"CASE WHEN coalesce({prefix}.source_record, '') = '' THEN 'unknown' "
            f"WHEN {prefix}.manual_metadata = 1 AND json_extract({record}, '$.abstract') IS NOT {prefix}.abstract THEN 'manual' "
            f"WHEN {kind} IN ('abstract', 'plain_language_summary', 'other_abstract', 'missing') THEN {kind} ELSE 'unknown' END")
    # Only rendered source evidence matters, not parser versions/private snapshots.
    changed += f' OR ({source_kind("OLD")}) IS NOT ({source_kind("NEW")})'
    changed += (f" OR coalesce(json_extract({source_json('OLD')}, '$.publication_types'), '[]') IS NOT "
                f"coalesce(json_extract({source_json('NEW')}, '$.publication_types'), '[]')")
    def structured_authors(prefix):
        record = source_json(prefix)
        names = f"json_extract({record}, '$.authors_structured')"
        return f"CASE WHEN json_extract({record}, '$.authors') IS {prefix}.authors AND json_array_length({names}) > 0 THEN {names} ELSE NULL END"
    changed += f' OR ({structured_authors("OLD")}) IS NOT ({structured_authors("NEW")})'
    changed += (" OR coalesce(OLD.topic_pending = 1 AND OLD.last_error = 'NoUsableSource', 0) IS NOT "
                "coalesce(NEW.topic_pending = 1 AND NEW.last_error = 'NoUsableSource', 0)")
    fields += ['source_record', 'manual_metadata', 'topic_pending', 'last_error']
    def public(prefix):
        return (f"{prefix}.is_hidden = 0 AND {prefix}.duplicate_of IS NULL AND "
            f"{prefix}.content_version >= {CONTENT_VERSION} AND {prefix}.ai_content IS NOT NULL "
            f"AND {prefix}.ai_content != '' AND json_extract(CASE WHEN json_valid("
            f"coalesce({prefix}.topic_override, {prefix}.ai_content)) THEN "
            f"coalesce({prefix}.topic_override, {prefix}.ai_content) ELSE '{{}}' END, '$.topic_status') = 'matched'")
    def affected(*prefixes):
        direct = ' OR '.join(f'({public(prefix)})' for prefix in prefixes)
        doi = ' OR '.join(f'p.doi_key = {prefix}.doi_key' for prefix in prefixes)
        # Hidden/unassessed sources can change whether a DOI group is ambiguous.
        return f"({direct}) OR EXISTS (SELECT 1 FROM articles p WHERE ({doi}) AND ({public('p')}))"
    dirty = f'UPDATE sitemap_state SET requested_revision = requested_revision + 1, requested_at = {REQUEST_TIME_SQL} WHERE id = 1;'
    triggers = {
        'sitemap_article_insert': f'''AFTER INSERT ON articles BEGIN
            UPDATE articles SET public_modified_at = coalesce(NEW.public_modified_at, NEW.generated_at, NEW.updated_at, {NOW_SQL}) WHERE id = NEW.id;
            UPDATE sitemap_state SET requested_revision = requested_revision + 1, requested_at = {REQUEST_TIME_SQL}
                WHERE id = 1 AND ({affected('NEW')}); END''',
        'sitemap_article_update': f'''AFTER UPDATE OF {','.join(fields)} ON articles
            WHEN {changed} BEGIN
            UPDATE articles SET public_modified_at = {NOW_SQL} WHERE id = NEW.id;
            UPDATE sitemap_state SET requested_revision = requested_revision + 1, requested_at = {REQUEST_TIME_SQL}
                WHERE id = 1 AND ({affected('OLD', 'NEW')}); END''',
        'sitemap_article_delete': f'''AFTER DELETE ON articles WHEN {affected('OLD')}
            BEGIN {dirty} END''',
        'sitemap_category_insert': f'AFTER INSERT ON categories BEGIN {dirty} END',
        'sitemap_category_delete': f'AFTER DELETE ON categories BEGIN {dirty} END',
        'sitemap_category_update': f'''AFTER UPDATE OF name, display_name, color ON categories
            WHEN OLD.name IS NOT NEW.name OR OLD.display_name IS NOT NEW.display_name OR OLD.color IS NOT NEW.color
            BEGIN {dirty}
            UPDATE articles SET public_modified_at = {NOW_SQL} WHERE category_id = NEW.id;
            END''',
    }
    for name, definition in triggers.items():
        connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS {name}')
        connection.exec_driver_sql(f'CREATE TRIGGER {name} {definition}')


@lru_cache(maxsize=1)
def policy_signature():
    """A new public SQL policy/contract invalidates pre-deployment generations."""
    from sqlalchemy import select, func
    from database import Article
    from topics import visibility
    statement = select(Article.id).where(visibility(), func.trim(func.coalesce(Article.summary, '')) != '')
    source = 'sitemap-v3-stable-urls:' + str(statement.compile(compile_kwargs={'literal_binds': True}))
    return hashlib.sha256(source.encode()).hexdigest()


def status(db, settings=None):
    data = dict(db.execute(text('SELECT * FROM sitemap_state WHERE id = 1')).mappings().one())
    data['pending'] = data['requested_revision'] != data['published_revision']
    data['origin_matches'] = settings is None or (
        data['published_origin'] == settings.site_url and
        data['published_directory'] == str(settings.sitemap_dir.resolve()))
    data['policy_matches'] = data['published_policy_key'] == policy_signature()
    data['ready'] = bool(data['generation'] and not data['pending'] and data['origin_matches'] and data['policy_matches'])
    return data


def ensure_origin(db_store, settings):
    """Invalidate an old origin/directory before serving or generating its URLs."""
    with db_store.session() as db:
        db.execute(text('''UPDATE sitemap_state SET origin=:origin, directory=:directory, policy_key=:policy,
            requested_revision=requested_revision+1,
            requested_at=CASE WHEN requested_revision=published_revision THEN :now ELSE coalesce(requested_at, :now) END
            WHERE id=1 AND (origin IS NOT :origin OR directory IS NOT :directory OR policy_key IS NOT :policy)'''),
            dict(origin=settings.site_url, directory=str(settings.sitemap_dir.resolve()),
                 policy=policy_signature(), now=utcnow().isoformat(sep=' ')))
        db.commit()


def warnings(db, settings=None, now=None):
    data = status(db, settings)
    reasons = []
    if data['last_error']:
        reasons.append('Sitemap refresh failed: ' + data['last_error'])
    if not data['generation']:
        reasons.append('Sitemap has not been published')
    elif not data['origin_matches']:
        reasons.append('Sitemap origin or directory does not match this application')
    elif not data['policy_matches']:
        reasons.append('Sitemap publication policy has changed')
    if data['pending']:
        requested = datetime.fromisoformat(data['requested_at']) if data['requested_at'] else None
        if requested is None or ((now or utcnow()) - requested).total_seconds() > 300:
            reasons.append('Sitemap is awaiting publication for over five minutes')
    return data, reasons


def published_files_present(data, settings):
    """Check the immutable publication, not the optional sitemap.xml export."""
    folder = settings.sitemap_dir
    return bool(data['generation'] and
        (folder / f"index-{data['generation']}.xml").is_file() and
        all((folder / f"sitemap-{data['generation']}-{i}.xml").is_file()
            for i in range(data['chunk_count'])))


def retry_pending(db_store, settings):
    """One retry tick; no pipeline/LLM work and no dependency on an active job."""
    from sitemap import build_sitemaps
    from locking import AlreadyRunning
    with db_store.session() as db:
        data = status(db, settings)
    if data['ready'] and published_files_present(data, settings) and not data['last_error']:
        return False
    try:
        build_sitemaps(db_store, settings)
        return True
    except AlreadyRunning:
        return False
    except Exception:
        logging.getLogger(__name__).exception('Sitemap retry failed; request remains pending')
        return False


async def retry_loop(db_store, settings, stop_event, interval=RETRY_SECONDS):
    """Lifespan runs an initial retry before yield, then starts this delayed loop."""
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            try:
                await asyncio.to_thread(retry_pending, db_store, settings)
            except Exception:
                logging.getLogger(__name__).exception('Sitemap retry tick failed; next tick remains scheduled')
