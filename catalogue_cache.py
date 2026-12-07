"""Bounded, revision-aware discovery cache; never stores article bodies or HTML."""
from collections import OrderedDict
from threading import Lock
from time import monotonic

from sqlalchemy import text, func

from arrival_counts import recent_arrivals
from database import Article
from queries import article_query, article_count
from timeutils import utcnow
from topics import collection_counts


class CatalogueBusy(Exception):
    """Cold catalogue work exceeded the bounded admission wait."""


class CatalogueCache:
    """One cache per application/database, with no checked-out connection while waiting.

    Sitemap triggers already invalidate public membership, DOI peers, dates and
    searchable public content across processes. SQL remains the source of truth.
    Relevance is deliberately uncached: FTS BM25 also depends on nonpublic rows.
    """

    def __init__(self, session_factory, *, max_entries=128, max_ids=500_000,
                 max_entry_ids=100_000, ttl=300, wait_timeout=5):
        self.session_factory = session_factory
        self.max_entries = max_entries
        self.max_ids = max_ids
        self.max_entry_ids = min(max_entry_ids, max_ids)
        self.ttl = ttl
        self.wait_timeout = wait_timeout
        self._lock = Lock()
        self._entries = OrderedDict()
        self._weight = 0
        self._version = None

    def _get(self, key, build, *, ttl=None, cache=True):
        if not self._lock.acquire(timeout=self.wait_timeout):
            raise CatalogueBusy()
        try:
            # The lock precedes checkout. Even a one-connection pool can progress.
            with self.session_factory() as db:
                now = utcnow()
                revision = db.execute(text('SELECT requested_revision FROM sitemap_state WHERE id=1')).scalar_one()
                version = (revision, now.date())
                if version != self._version:
                    self._entries.clear()
                    self._weight = 0
                    self._version = version
                entry = self._entries.pop(key, None)
                if entry is not None:
                    value, expires, weight = entry
                    if cache and expires > monotonic():
                        self._entries[key] = entry
                        return value
                    self._weight -= weight
                value, weight = build(db, now)
                # SELECTs in SQLite's legacy transaction mode can see a writer
                # between statements. Never retain a result spanning revisions.
                after = db.execute(text('SELECT requested_revision FROM sitemap_state WHERE id=1')).scalar_one()
                if cache and after == revision and weight <= self.max_ids:
                    while self._entries and (len(self._entries) >= self.max_entries
                                              or self._weight + weight > self.max_ids):
                        _, (_, _, removed) = self._entries.popitem(last=False)
                        self._weight -= removed
                    self._entries[key] = (value, monotonic() + (self.ttl if ttl is None else ttl), weight)
                    self._weight += weight
                return value
        finally:
            self._lock.release()

    def page(self, filters, *, summary_only=False):
        """Return exact total and ordered page IDs, independent of page size/cookie."""
        key = ('ids', summary_only, tuple(sorted(filters.model_dump(exclude={'offset', 'limit'}).items())))

        def matching_ids(db):
            query = article_query(db, filters).with_entities(Article.id)
            if summary_only:
                query = query.filter(func.length(func.trim(Article.summary)) > 0)
            return query

        def build(db, now):
            query = matching_ids(db)
            ids = tuple(row[0] for row in query.limit(self.max_entry_ids + 1))
            if len(ids) > self.max_entry_ids:
                # Remember the overflow; don't repeat this probe for every page.
                return None, 1
            return ids, max(1, len(ids))

        cacheable = filters.sort_by != 'relevance'
        ids = self._get(key, build, cache=cacheable)
        if ids is not None:
            return len(ids), ids[filters.offset:filters.offset + filters.limit]

        def build_page(db, now):
            query = matching_ids(db)
            page = tuple(row[0] for row in query.offset(filters.offset).limit(filters.limit))
            total = (query.order_by(None).with_entities(func.count(Article.id)).scalar()
                     if summary_only else article_count(db, filters))
            return (total, page), max(1, len(page))
        return self._get(('page', key, filters.offset, filters.limit), build_page, cache=cacheable)

    def topics(self):
        value = self._get(('topics',), lambda db, now: (collection_counts(db), 1))
        return dict(value)

    def arrivals(self):
        value = self._get(('arrivals',), lambda db, now: (recent_arrivals(db, now), 1), ttl=30)
        return dict(value)
