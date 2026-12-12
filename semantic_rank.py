"""Bounded exact pgvector candidates, FTS5 and live SQLite eligibility checks."""
from collections import OrderedDict
from contextlib import contextmanager
import json
from threading import BoundedSemaphore, Lock
from time import monotonic

from sqlalchemy import text
from sqlalchemy.orm import Session

from database import Article
from queries import Filters, article_query
from search import _words, parse_search
from search_index import SEARCH_WEIGHTS
from semantic_index import (ASCII_LOWER, MODEL, STATE, digest, postgres, revision,
                            source_text, vector_literal)

STOP = frozenset('''a an and are as at be been between by can do does did for from had has have
how if in into is it of on or that the their there these this to was were what when whether
which who will with would someone somebody people we you your help about tell know studies
study research papers articles find show me using'''.split())
FILTERS = {'category_id', 'source', 'keyword', 'study_design', 'study_system', 'method', 'condition'}
WEIGHTS = ','.join(map(str, SEARCH_WEIGHTS))
FORECAST = ('seizure prediction', 'seizure forecasting', 'predicting seizures', 'forecasting seizures')


class Unavailable(Exception):
    pass


def terms(value):
    return list(dict.fromkeys(w.casefold() for w in _words(value) if w.casefold() not in STOP))


def intent_phrases(words):
    """Conservative phrase boosts. No change to the original embedding or exact search."""
    tokens = set(words)
    if tokens & {'no', 'not', 'never', 'without', 'except', 'exclude', 'excluding',
                 'avoid', 'vs', 'versus', 'neither', 'non'}:
        return (), ()
    if tokens & {'seizure', 'seizures'}:
        if (tokens & {'stop', 'stopping', 'withdrawal', 'discontinuation'}
                and tokens & {'medication', 'medications', 'drug', 'drugs', 'antiseizure'}):
            return ('antiseizure medication withdrawal', 'antiseizure drug withdrawal',
                    'medication discontinuation', 'medication withdrawal'), ('seizure', 'seizures')
        if (tokens & {'predict', 'predicting', 'prediction', 'forecast', 'forecasting'}
                and not tokens & {'risk', 'recurrence', 'death', 'surgery', 'outcome', 'outcomes',
                                  'diagnosis', 'detection', 'relapse', 'withdrawal', 'first'}):
            return FORECAST, ()
    if (tokens & {'glioblastoma', 'gbm'} and ('survival' in tokens or {'long', 'live'} <= tokens)
            and not tokens & {'progression', 'free', 'cells', 'cell', 'mice'}):
        return ('glioblastoma survival', 'survival in glioblastoma', 'glioblastoma prognosis',
                'survival of patients with glioblastoma', 'survival in patients with glioblastoma'), ()
    if (tokens & {'dementia', 'alzheimer', 'alzheimers'}
            and tokens & {'caregiver', 'caregivers', 'carers', 'caring', 'family'}
            and tokens & {'stress', 'stressed', 'distress', 'burden', 'burnout'}):
        return ('caregiver burden', 'caregiver stress', 'carer burden', 'caregiver distress'), (
            'dementia', 'alzheimer', 'alzheimers')
    if ({'resting', 'state'} <= tokens and tokens & {'connections', 'connectivity'}
            and not tokens & {'task', 'structural'}):
        return ('resting state functional connectivity', 'resting state fmri',
                'resting state functional magnetic resonance imaging'), ('connectivity',)
    return (), ()


def where_clause(filters):
    tags = {}
    for key in FILTERS - {'keyword'}:
        value = getattr(filters, key)
        if value:
            tags[key] = value if key in ('source', 'study_design') else [value]
    sql, values = [], []
    if tags:
        sql.append('tags @> %s::jsonb')
        values.append(json.dumps(tags, sort_keys=True))
    if filters.keyword:
        sql.append("strpos(tags->>'keyword', %s) > 0")
        values.append(filters.keyword.translate(ASCII_LOWER))
    return ' AND '.join(sql) or 'true', tuple(values)


def eligible(db, filters, ids):
    if not ids:
        return {}
    # Reapply every live predicate, including secondary topics and DOI representatives.
    q = article_query(db, filters).filter(Article.id.in_(ids)).order_by(None)
    return {r.id: r for r in q.with_entities(Article.id, Article.title, Article.keywords, Article.doi_key)}


def merge(dense, lexical, similarity, boosted=()):
    score = {}
    for ranking in (dense, lexical):
        for rank, key in enumerate(ranking[:50], 1):
            score[key] = score.get(key, 0) + 1 / (20 + rank)
    for rank, key in enumerate(boosted[:50], 1):
        score[key] = score.get(key, 0) + 2 / (10 + rank)
    return sorted(score, key=lambda k: (score[k], similarity[k], k), reverse=True)


def distinct(rows, ranked, seeds, limit):
    ids = set()
    dois = {r.doi_key for r in seeds.values() if r.doi_key}
    titles = {(r.title or '').strip().casefold() for r in seeds.values()}
    result = []
    for key in ranked:
        if key in ids or key in seeds or key not in rows:
            continue
        row = rows[key]
        title = (row.title or '').strip().casefold()
        if (title and title in titles) or (row.doi_key and row.doi_key in dois):
            continue
        ids.add(key)
        titles.add(title)
        if row.doi_key:
            dois.add(row.doi_key)
        result.append(key)
        if len(result) >= limit:
            break
    return result


class Cache:
    """Process-local bounded cache. Never stores a reader's query or library."""
    def __init__(self, size):
        self.size = size
        self.data = OrderedDict()
        self.lock = Lock()

    def get(self, key, build):
        with self.lock:
            if key in self.data:
                self.data.move_to_end(key)
                return self.data[key]
        value = build()
        with self.lock:
            self.data[key] = value
            if len(self.data) > self.size:
                self.data.popitem(last=False)
        return value


@contextmanager
def reader(engine, deadline):
    with Session(engine) as db:
        raw = db.connection().connection.driver_connection
        raw.set_progress_handler(lambda: monotonic() > deadline, 5000)
        try:
            db.execute(text('BEGIN'))
            yield db, raw
        finally:
            raw.set_progress_handler(None, 0)
            raw.create_function('eligible_id', 1, None)


def lexical_query(raw, allowed, words, anchors=()):
    if not words:
        return []
    raw.create_function('eligible_id', 1, allowed.__contains__)
    expression = ' OR '.join('"' + word + '"' for word in words)
    if anchors:
        expression = '(' + expression + ') AND (' + ' OR '.join(f'"{a}"' for a in anchors) + ')'
    sql = f'''SELECT rowid FROM articles_fts WHERE articles_fts MATCH ? AND eligible_id(rowid)
              ORDER BY bm25(articles_fts,{WEIGHTS}),rowid DESC LIMIT 60'''
    return [row[0] for row in raw.execute(sql, (expression,))]


def supported(raw, words, allowed):
    # A nearest neighbour exists even for junk. Abstain on unrecognised long terms.
    if not words or not any(len(w) > 1 for w in words):
        return False
    raw.create_function('eligible_id', 1, allowed.__contains__)
    for word in words:
        if len(word) >= 6 and raw.execute(
                'SELECT 1 FROM articles_fts WHERE articles_fts MATCH ? AND eligible_id(rowid) LIMIT 1',
                ('"' + word + '"',)).fetchone() is None:
            return False
    return True


class Ranker:
    def __init__(self, engine, dsn, encoder):
        self.engine, self.dsn, self.encoder = engine, dsn, encoder
        self.slots = BoundedSemaphore(2)
        self.membership = Cache(4)
        self.neighbors = Cache(1024)

    def state(self, db, pg):
        live = revision(db)
        status = pg.execute(STATE, (MODEL,)).fetchone()
        if not status or status[1] < 1 or status[0] > live:
            raise Unavailable()
        return dict(revision=live, indexed_revision=status[0], documents=status[1])

    def health(self):
        with Session(self.engine) as db, postgres(self.dsn) as pg:
            return self.state(db, pg)

    def candidates(self, db, raw, pg, status, filters, query, seed=None):
        words = terms(query)
        where, params = where_clause(filters)
        # Eligibility for vocabulary checks is public but independent of a narrow facet.
        def allowed_ids(predicate, bindings):
            return self.membership.get((status['indexed_revision'], predicate, bindings), lambda: frozenset(
                r[0] for r in pg.execute(f'SELECT id FROM semantic_documents WHERE {predicate}', bindings)))
        if seed is None:
            if not supported(raw, words, allowed_ids('true', ())):
                return []
            vector = vector_literal(self.encoder.encode([query])[0])
        else:
            row = pg.execute('SELECT embedding::text,fingerprint FROM semantic_documents WHERE id=%s',
                             (seed.id,)).fetchone()
            if not row or row[1] != digest(query):
                return []
            vector = row[0]
        matches = pg.execute(f'''SELECT id, embedding <=> %s::vector AS distance, fingerprint
                              FROM semantic_documents WHERE {where}
                              ORDER BY distance,id DESC LIMIT 64''', (vector, *params)).fetchall()
        if not matches:
            return []
        similarity = {key: 1 - distance for key, distance, _ in matches}
        best = max(similarity.values())
        if best < 0.46:
            return []
        # Pre-filter the lexical branch using the same projection as the dense branch.
        allowed = allowed_ids(where, params)
        lexical = lexical_query(raw, allowed, words[:32])
        boosted = lexical_query(raw, allowed, *intent_phrases(words)) if seed is None else []
        extra = (set(lexical) | set(boosted)) - similarity.keys()
        if extra:
            additional = pg.execute('''SELECT id, embedding <=> %s::vector, fingerprint
                                        FROM semantic_documents WHERE id=ANY(%s)''',
                                    (vector, list(extra))).fetchall()
            similarity.update({key: 1 - distance for key, distance, _ in additional})
        else:
            additional = []
        rows = eligible(db, filters, list(similarity))
        valid = {k for k, _, fp in matches + additional
                 if k in rows and fp == digest(source_text(rows[k].title, rows[k].keywords))}
        if seed:
            valid.discard(seed.id)
        dense = [k for k, _, _ in matches if k in valid]
        lexical = [k for k in lexical if k in valid]
        boosted = [k for k in boosted if k in valid]
        ranked = merge(dense, lexical, similarity, boosted)
        floor = 0.48 if seed else max(0.42, best - 0.24)
        keep = [k for k in ranked if similarity[k] >= floor or (k in boosted and similarity[k] >= 0.30)]
        return distinct(rows, keep, {seed.id: seed} if seed else {}, 24)

    def rank(self, mode, q, ids, filters, limit, *, background=False):
        # Queue before acquiring either database connection. A warmup may not wait
        # ahead of a reader. The web layer caps the number of outstanding requests.
        if not self.slots.acquire(timeout=0 if background else 1.6):
            raise Unavailable()
        try:
            with reader(self.engine, monotonic() + 3.5) as (db, raw), postgres(self.dsn) as pg:
                status = self.state(db, pg)
                if mode == 'search':
                    parsed = parse_search(q, 2)
                    result = [] if not parsed.expression or '"' in q else self.candidates(
                        db, raw, pg, status, filters, q.strip())[:limit]
                else:
                    seeds = eligible(db, Filters(), ids)
                    lists = []
                    for key in ids:
                        if key not in seeds:
                            continue
                        seed = seeds[key]
                        query = source_text(seed.title, seed.keywords)
                        def build():
                            return self.candidates(db, raw, pg, status, filters, query, seed)
                        if where_clause(filters)[1]:
                            lists.append(build())
                        else:
                            lists.append(self.neighbors.get(
                                (status['indexed_revision'], status['revision'], key), build))
                    # Alternate seeds so that one collection topic cannot fill all slots.
                    interleaved = [items[i] for i in range(24) for items in lists if len(items) > i]
                    rows = eligible(db, filters, interleaved)
                    result = distinct(rows, interleaved, seeds, limit)
                return dict(ids=result, revision=status['revision'])
        finally:
            self.slots.release()
