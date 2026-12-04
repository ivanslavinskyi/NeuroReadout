"""SQLite models. Importing this module never migrates or seeds data."""
from timeutils import utcnow
import hashlib
import json
import re
from datetime import date
from urllib.parse import urlsplit
from sqlalchemy import (create_engine, Column, Integer, String, Date, Text, Boolean,
                        DateTime, ForeignKey, event, text, inspect)
from sqlalchemy.orm import declarative_base, sessionmaker, relationship, query_expression
from config import Settings
Base = declarative_base()

class Category(Base):
    __tablename__ = 'categories'
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)
    display_name = Column(String, nullable=False)
    search_queries = Column(Text, default='', nullable=False)
    scope_definition = Column(Text, default='', nullable=False)
    pubmed_queries = Column(Text, default='', nullable=False)
    arxiv_queries = Column(Text, default='', nullable=False)
    color = Column(String, default='#3b82f6', nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    revision = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=utcnow)

class Article(Base):
    __tablename__ = 'articles'
    id = Column(Integer, primary_key=True)
    title = Column(Text)
    authors = Column(Text)
    abstract = Column(Text)
    summary = Column(Text)
    source = Column(String)
    publication_date = Column(Date)
    url = Column(Text)
    keywords = Column(Text)
    date_added = Column(Date, default=date.today)
    discovered_at = Column(DateTime)
    source_created_at = Column(DateTime)
    discovery_lane = Column(String)
    category_id = Column(Integer, ForeignKey('categories.id', ondelete='SET NULL'))
    category = relationship(Category)
    source_id = Column(String)
    doi = Column(String)
    doi_key = Column(String)
    catalog_member = query_expression()
    journal = Column(Text)
    source_status = Column(String)
    date_precision = Column(String)
    publication_dates = Column(Text)
    source_record = Column(Text)
    slug = Column(String)
    duplicate_of = Column(Integer, ForeignKey('articles.id'))
    ai_content = Column(Text)
    previous_content = Column(Text)
    previous_metadata = Column(Text)
    content_version = Column(Integer, default=0, nullable=False)
    ai_status = Column(String, default='pending', nullable=False)
    ai_model = Column(String)
    prompt_version = Column(String)
    input_hash = Column(String)
    generated_at = Column(DateTime)
    content_input_hash = Column(String)
    content_source_text_type = Column(String)
    public_modified_at = Column(DateTime)
    updated_at = Column(DateTime, default=utcnow)
    attempts = Column(Integer, default=0, nullable=False)
    last_error = Column(String)
    manual_edit = Column(Boolean, default=False, nullable=False)
    manual_metadata = Column(Boolean, default=False, nullable=False)
    is_hidden = Column(Boolean, default=False, nullable=False)
    regenerate_requested = Column(Boolean, default=False, nullable=False)
    revision = Column(Integer, default=0, nullable=False)
    topic_override = Column(Text)
    topic_policy_version = Column(String)
    topic_pending = Column(Boolean, default=False, nullable=False)
    discovery_queries = Column(Text)

@event.listens_for(Article, 'before_insert')
@event.listens_for(Article, 'before_update')
def sync_doi_key(mapper, connection, article):
    from work_identity import normalize_doi
    article.doi_key = normalize_doi(article.doi)


class AdminUser(Base):
    __tablename__ = 'admin_users'
    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    password_hash = Column(String, nullable=False)
    created_at = Column(DateTime, default=utcnow)


class SitePage(Base):
    __tablename__ = 'site_pages'
    id = Column(Integer, primary_key=True)
    slug = Column(String, unique=True, nullable=False)
    draft = Column(Text, nullable=False)
    published = Column(Text)
    published_slug = Column(String, unique=True)
    is_trashed = Column(Boolean, default=False, nullable=False)
    revision = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, nullable=False)
    published_at = Column(DateTime)


class PageHistory(Base):
    __tablename__ = 'page_history'
    id = Column(Integer, primary_key=True)
    page_id = Column(Integer, ForeignKey('site_pages.id'), nullable=False, index=True)
    action = Column(String, nullable=False)
    draft = Column(Text, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)


class PageAlias(Base):
    __tablename__ = 'page_aliases'
    slug = Column(String, primary_key=True)
    page_id = Column(Integer, ForeignKey('site_pages.id'), nullable=False)

class AdminSession(Base):
    __tablename__ = 'admin_sessions'
    token_hash = Column(String, primary_key=True)
    user_id = Column(Integer, ForeignKey('admin_users.id', ondelete='CASCADE'), nullable=False)
    expires_at = Column(DateTime, nullable=False)

class LoginAttempt(Base):
    __tablename__ = 'login_attempts'
    key = Column(String, primary_key=True)
    started_at = Column(DateTime, nullable=False)
    count = Column(Integer, nullable=False, default=0)

class PipelineRun(Base):
    __tablename__ = 'pipeline_runs'
    id = Column(Integer, primary_key=True)
    started_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime)
    status = Column(String, default='running')
    detail = Column(Text, default='{}')

class SourceCursor(Base):
    __tablename__ = 'source_cursors'
    key = Column(String, primary_key=True)
    checked_at = Column(DateTime, nullable=False)
    offset = Column(Integer, default=0, nullable=False)
    window_end = Column(DateTime)
    bootstrap_end = Column(DateTime)
    snapshot = Column(Text)
    last_completed_at = Column(DateTime)
    last_total = Column(Integer)
    last_new = Column(Integer)

class AutomationBudget(Base):
    __tablename__ = 'automation_budgets'
    day = Column(Date, primary_key=True)
    used = Column(Integer, default=0, nullable=False)
    updates_used = Column(Integer, default=0, nullable=False)

class AutomationConfig(Base):
    __tablename__ = 'automation_config'
    id = Column(Integer, primary_key=True)
    value = Column(Text, nullable=False)

class UpdateJob(Base):
    __tablename__ = 'update_jobs'
    id = Column(Integer, primary_key=True)
    request_key = Column(String, unique=True, nullable=False)
    status = Column(String, default='queued', nullable=False)
    target_version = Column(Integer, nullable=False)
    prompt_version = Column(String, nullable=False)
    model = Column(String, nullable=False)
    filters = Column(Text, default='{}', nullable=False)
    total = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, nullable=False)
    finished_at = Column(DateTime)
    next_attempt_at = Column(DateTime)
    provider_failures = Column(Integer, default=0, nullable=False)
    last_error = Column(String)
    stage = Column(String)
    current_article_id = Column(Integer)
    sitemap_dirty = Column(Boolean, default=False, nullable=False)
    sitemap_at = Column(DateTime)
    sitemap_error = Column(String)

class UpdateItem(Base):
    __tablename__ = 'update_items'
    job_id = Column(Integer, ForeignKey('update_jobs.id'), primary_key=True)
    article_id = Column(Integer, ForeignKey('articles.id'), primary_key=True)
    position = Column(Integer, nullable=False)
    status = Column(String, default='pending', nullable=False)
    attempts = Column(Integer, default=0, nullable=False)
    last_error = Column(String)
    input_tokens = Column(Integer, default=0, nullable=False)
    output_tokens = Column(Integer, default=0, nullable=False)
    started_at = Column(DateTime)
    finished_at = Column(DateTime)


def slugify(value):
    return re.sub(r'[^a-z0-9]+', '-', (value or '').lower()).strip('-')[:100].rstrip('-') or 'research'

def source_identity(source, url):
    parts = urlsplit(url or '')
    if source == 'PubMed' and parts.hostname == 'pubmed.ncbi.nlm.nih.gov':
        match = re.fullmatch(r'/(\d+)/?', parts.path)
        return match.group(1) if match else None
    if source == 'arXiv' and parts.hostname in ('arxiv.org', 'www.arxiv.org', 'export.arxiv.org'):
        match = re.match(r'^/(?:abs|pdf)/(.+?)(?:\.pdf)?$', parts.path)
        return re.sub(r'v\d+$', '', match.group(1)) if match else None
    return None

def input_digest(title, abstract):
    # Formatting-only source updates must not spend another model request.
    # Keep every non-whitespace character, including exponents and subscripts.
    normalized = [' '.join((value or '').split()) for value in (title, abstract)]
    return hashlib.sha256(json.dumps(normalized, ensure_ascii=False).encode()).hexdigest()

class AnalyticsSettings(Base):
    __tablename__ = 'analytics_settings'
    id = Column(Integer, primary_key=True)
    measurement_id = Column(String(24), default='', nullable=False)
    enabled = Column(Boolean, default=False, nullable=False)
    revision = Column(Integer, default=0, nullable=False)


class Database:
    def __init__(self, path):
        self.path = path
        self.engine = create_engine('sqlite:///' + str(path), connect_args={'check_same_thread': False, 'timeout': 30})
        @event.listens_for(self.engine, 'connect')
        def configure(connection, _):
            connection.execute('PRAGMA foreign_keys=ON')
            connection.execute('PRAGMA busy_timeout=30000')
        self.session = sessionmaker(bind=self.engine, expire_on_commit=False)

    def check(self):
        with self.engine.connect() as connection:
            if connection.exec_driver_sql('PRAGMA user_version').scalar() != 12:
                raise RuntimeError('Run python init_db.py before starting the application')

    def migrate(self):
        """Explicit, transactional and repeatable migrations; no article row deletion."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.engine.connect() as connection:
            connection.exec_driver_sql('PRAGMA journal_mode=WAL')
            connection.commit()
            connection.exec_driver_sql('BEGIN IMMEDIATE')
            try:
                version = connection.exec_driver_sql('PRAGMA user_version').scalar()
                if version > 12:
                    raise RuntimeError('Database is newer than this application')
                if version == 12:
                    connection.rollback()
                    return
                if version in (2, 3, 4, 5, 6, 7, 8, 9, 10, 11):
                    if version == 2:
                        self._migrate_v3(connection)
                    if version < 4:
                        self._migrate_v4(connection)
                    if version < 5:
                        self._migrate_v5(connection)
                    if version < 6:
                        self._migrate_v6(connection)
                    if version < 7:
                        self._migrate_v7(connection)
                    if version < 8:
                        self._migrate_v8(connection)
                    if version < 9:
                        self._migrate_v9(connection)
                    if version < 10:
                        self._migrate_v10(connection)
                    if version < 11:
                        self._migrate_v11(connection)
                    self._migrate_v12(connection)
                    connection.commit()
                    return
                Base.metadata.create_all(connection)
                columns = {c['name'] for c in inspect(connection).get_columns('articles')}
                for column in Article.__table__.columns:
                    if column.name not in columns:
                        sql_type = column.type.compile(dialect=self.engine.dialect)
                        connection.exec_driver_sql(f'ALTER TABLE articles ADD COLUMN {column.name} {sql_type}')
                connection.exec_driver_sql("UPDATE articles SET ai_status=CASE WHEN trim(coalesce(summary,''))<>'' THEN 'ready' ELSE 'pending' END, attempts=0, manual_edit=0, manual_metadata=0, is_hidden=0, regenerate_requested=0, revision=0, updated_at=CURRENT_TIMESTAMP")
                seen = {}
                rows = connection.exec_driver_sql('SELECT id,title,abstract,source,url FROM articles ORDER BY id').fetchall()
                for row in rows:
                    identity = source_identity(row.source, row.url)
                    duplicate = seen.get((row.source, identity)) if identity else None
                    if identity and not duplicate:
                        seen[(row.source, identity)] = row.id
                    connection.execute(text('UPDATE articles SET source_id=:sid, slug=:slug, duplicate_of=:dup, input_hash=:hash WHERE id=:id'),
                                       dict(sid=identity, slug=slugify(row.title), dup=duplicate,
                                            hash=input_digest(row.title, row.abstract), id=row.id))
                connection.exec_driver_sql('UPDATE articles SET category_id=NULL WHERE category_id NOT IN (SELECT id FROM categories)')
                connection.exec_driver_sql("UPDATE categories SET search_queries=coalesce(search_queries,''), color=coalesce(color,'#3b82f6')")
                connection.exec_driver_sql('CREATE UNIQUE INDEX IF NOT EXISTS uq_source_identity ON articles(source,source_id) WHERE duplicate_of IS NULL AND source_id IS NOT NULL')
                connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_public_date ON articles(is_hidden,duplicate_of,publication_date DESC,id DESC)')
                connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_category_date ON articles(category_id,publication_date DESC,id DESC)')
                connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_ai_queue ON articles(ai_status,manual_edit,is_hidden,attempts)')
                connection.exec_driver_sql('PRAGMA user_version=2')
                self._migrate_v3(connection)
                self._migrate_v4(connection)
                self._migrate_v5(connection)
                self._migrate_v6(connection)
                self._migrate_v7(connection)
                self._migrate_v8(connection)
                self._migrate_v9(connection)
                self._migrate_v10(connection)
                self._migrate_v11(connection)
                self._migrate_v12(connection)
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    @staticmethod
    def _migrate_v12(connection):
        AnalyticsSettings.__table__.create(connection, checkfirst=True)
        connection.exec_driver_sql('PRAGMA user_version=12')

    @staticmethod
    def _migrate_v3(connection):
        columns = {c['name'] for c in inspect(connection).get_columns('source_cursors')}
        if 'window_end' not in columns:
            connection.exec_driver_sql('ALTER TABLE source_cursors ADD COLUMN window_end DATETIME')
        # A view keeps the generated headline searchable without another stored copy.
        for trigger in ('articles_ai', 'articles_ad', 'articles_au'):
            connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS {trigger}')
        connection.exec_driver_sql('DROP TABLE IF EXISTS articles_fts')
        connection.exec_driver_sql("CREATE VIEW IF NOT EXISTS article_search_content AS SELECT id, coalesce(title,'') || ' ' || coalesce(json_extract(ai_content,'$.title'),'') AS title, abstract, summary, keywords FROM articles")
        connection.exec_driver_sql("CREATE VIRTUAL TABLE articles_fts USING fts5(title,abstract,summary,keywords,content='article_search_content',content_rowid='id',tokenize='unicode61')")
        new_title = "coalesce(new.title,'') || ' ' || coalesce(json_extract(new.ai_content,'$.title'),'')"
        old_title = "coalesce(old.title,'') || ' ' || coalesce(json_extract(old.ai_content,'$.title'),'')"
        insert = f'INSERT INTO articles_fts(rowid,title,abstract,summary,keywords) VALUES(new.id,{new_title},new.abstract,new.summary,new.keywords);'
        remove = f"INSERT INTO articles_fts(articles_fts,rowid,title,abstract,summary,keywords) VALUES('delete',old.id,{old_title},old.abstract,old.summary,old.keywords);"
        connection.exec_driver_sql(f'CREATE TRIGGER articles_ai AFTER INSERT ON articles BEGIN {insert} END')
        connection.exec_driver_sql(f'CREATE TRIGGER articles_ad AFTER DELETE ON articles BEGIN {remove} END')
        connection.exec_driver_sql(f'CREATE TRIGGER articles_au AFTER UPDATE OF title,ai_content,abstract,summary,keywords ON articles BEGIN {remove} {insert} END')
        connection.exec_driver_sql("INSERT INTO articles_fts(articles_fts) VALUES('rebuild')")
        connection.exec_driver_sql('PRAGMA user_version=3')

    @staticmethod
    def _migrate_v4(connection):
        columns = {c['name'] for c in inspect(connection).get_columns('articles')}
        if 'content_version' not in columns:
            connection.exec_driver_sql('ALTER TABLE articles ADD COLUMN content_version INTEGER NOT NULL DEFAULT 0')
        if 'previous_metadata' not in columns:
            connection.exec_driver_sql('ALTER TABLE articles ADD COLUMN previous_metadata TEXT')
        connection.exec_driver_sql('UPDATE articles SET content_version=0 WHERE content_version IS NULL')
        # Existing stored content is never declared v3 merely because nullable defaults can be read.
        for row in connection.exec_driver_sql('SELECT id,ai_content,previous_content FROM articles WHERE ai_content IS NOT NULL OR previous_content IS NOT NULL').fetchall():
            def version(raw):
                if not raw: return 0
                data = json.loads(raw)
                return 2 if all(k in data for k in ('research_question','population','sample_size','comparator','key_result')) else 1
            connection.execute(text('UPDATE articles SET content_version=:v,previous_metadata=:p WHERE id=:id'),
                {'v':version(row.ai_content),'p':json.dumps({'content_version':version(row.previous_content)}),'id':row.id})
        UpdateJob.__table__.create(connection, checkfirst=True)
        UpdateItem.__table__.create(connection, checkfirst=True)
        connection.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_active_update_job ON update_jobs((1)) WHERE status IN ('queued','running','paused','waiting')")
        connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_update_items_work ON update_items(job_id,status,position)')
        connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_content_version ON articles(content_version,is_hidden,manual_edit)')
        connection.exec_driver_sql('PRAGMA user_version=4')

    @staticmethod
    def _migrate_v5(connection):
        for table, additions in {
            'categories': {'scope_definition': "TEXT NOT NULL DEFAULT ''", 'pubmed_queries': "TEXT NOT NULL DEFAULT ''", 'arxiv_queries': "TEXT NOT NULL DEFAULT ''"},
            'articles': {'topic_override': 'TEXT', 'topic_policy_version': 'VARCHAR', 'topic_pending': 'BOOLEAN NOT NULL DEFAULT 0', 'discovery_queries': 'TEXT'},
        }.items():
            columns = {c['name'] for c in inspect(connection).get_columns(table)}
            for name, declaration in additions.items():
                if name not in columns:
                    connection.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN {name} {declaration}')
        connection.exec_driver_sql('PRAGMA user_version=5')

    @staticmethod
    def _migrate_v6(connection):
        columns = {c['name'] for c in inspect(connection).get_columns('articles')}
        if 'publication_dates' not in columns:
            connection.exec_driver_sql('ALTER TABLE articles ADD COLUMN publication_dates TEXT')
        connection.exec_driver_sql('PRAGMA user_version=6')

    @staticmethod
    def _migrate_v7(connection):
        from work_identity import normalize_doi
        columns = {c['name'] for c in inspect(connection).get_columns('articles')}
        if 'doi_key' not in columns:
            connection.exec_driver_sql('ALTER TABLE articles ADD COLUMN doi_key VARCHAR')
        rows = connection.exec_driver_sql('SELECT id,doi FROM articles WHERE doi IS NOT NULL').fetchall()
        if rows:
            connection.execute(text('UPDATE articles SET doi_key=:key WHERE id=:id'),
                               [{'id': row.id, 'key': normalize_doi(row.doi)} for row in rows])
        connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_article_doi ON articles(doi_key)')
        AutomationBudget.__table__.create(connection, checkfirst=True)
        AutomationConfig.__table__.create(connection, checkfirst=True)
        connection.exec_driver_sql('PRAGMA user_version=7')

    @staticmethod
    def _migrate_v8(connection):
        for table, additions in {
            'articles': {'discovered_at': 'DATETIME', 'source_created_at': 'DATETIME', 'discovery_lane': 'VARCHAR'},
            'source_cursors': {'bootstrap_end': 'DATETIME', 'snapshot': 'TEXT',
                              'last_completed_at': 'DATETIME', 'last_total': 'INTEGER', 'last_new': 'INTEGER'},
        }.items():
            columns = {c['name'] for c in inspect(connection).get_columns(table)}
            for name, declaration in additions.items():
                if name not in columns:
                    connection.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN {name} {declaration}')
        # Old offsets reference live search ordering, not a saved PMID list.
        # Replay those windows idempotently; preserve all imported records.
        connection.exec_driver_sql("UPDATE source_cursors SET checked_at=date(checked_at), window_end=CASE WHEN window_end IS NULL THEN NULL ELSE date(window_end) END, offset=0, snapshot=NULL")
        connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_article_source_created ON articles(source_created_at DESC,id DESC)')
        connection.exec_driver_sql('PRAGMA user_version=8')

    @staticmethod
    def _migrate_v9(connection):
        columns = {c['name'] for c in inspect(connection).get_columns('categories')}
        if 'revision' not in columns:
            connection.exec_driver_sql('ALTER TABLE categories ADD COLUMN revision INTEGER NOT NULL DEFAULT 0')
        connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_canonical_doi_source ON articles(doi_key,source) WHERE duplicate_of IS NULL')
        connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_public_membership ON articles(is_hidden,duplicate_of,json_extract(coalesce(topic_override,ai_content),'$.topic_status'),content_version,doi_key,source) WHERE ai_content IS NOT NULL AND ai_content != ''")
        connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_public_doi ON articles(doi_key,is_hidden,duplicate_of,json_extract(coalesce(topic_override,ai_content),'$.topic_status'),content_version,source) WHERE ai_content IS NOT NULL AND ai_content != ''")
        connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_topic_status ON articles(duplicate_of,coalesce(json_extract(coalesce(topic_override,ai_content),'$.topic_status'),'unassessed'))")
        connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_processing_queue ON articles(is_hidden,duplicate_of,attempts,manual_edit,regenerate_requested,ai_status,doi_key,source)')
        connection.exec_driver_sql('PRAGMA user_version=9')

    @staticmethod
    def _migrate_v10(connection):
        from page_seeds import PAGE_SEEDS
        from page_documents import validate_document
        for table in (SitePage.__table__, PageHistory.__table__, PageAlias.__table__):
            table.create(connection, checkfirst=True)
        for seed in PAGE_SEEDS:
            if connection.execute(text('SELECT id FROM site_pages WHERE slug=:slug'), {'slug': seed['slug']}).first():
                continue
            data = dict(seed, document=validate_document(seed['document']))
            encoded = json.dumps(data, ensure_ascii=False, sort_keys=True)
            now = utcnow()
            result = connection.execute(SitePage.__table__.insert().values(slug=data['slug'], draft=encoded,
                published=encoded, published_slug=data['slug'], created_at=now, updated_at=now, published_at=now))
            connection.execute(PageHistory.__table__.insert().values(page_id=result.inserted_primary_key[0],
                action='import', draft=encoded, created_at=now))
        connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_article_discovered ON articles(discovered_at)')
        connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_article_legacy_added ON articles(date_added) WHERE discovered_at IS NULL')
        connection.exec_driver_sql('PRAGMA user_version=10')

    @staticmethod
    def _migrate_v11(connection):
        from search_index import migrate_search_index
        from sitemap_state import migrate_sitemap_state
        columns = {c['name'] for c in inspect(connection).get_columns('articles')}
        for name in ('content_input_hash', 'content_source_text_type'):
            if name not in columns:
                connection.exec_driver_sql(f'ALTER TABLE articles ADD COLUMN {name} VARCHAR')
        # The current source hash cannot prove the input to an older summary.
        # Leave historical provenance unknown; future generation records it.
        migrate_search_index(connection)
        migrate_sitemap_state(connection)
        connection.exec_driver_sql('PRAGMA user_version=11')

database = Database(Settings.from_env().database_path)
SessionLocal = database.session
engine = database.engine
migrate_db = database.migrate
