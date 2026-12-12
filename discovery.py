"""Opt-in discovery. The ranker only proposes IDs. SQLite decides what can be shown."""
from collections import OrderedDict, deque
from http.client import HTTPConnection, HTTPException
import json
from threading import BoundedSemaphore, Lock
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text

from content import public_article
from database import Article
from queries import Filters, article_query, articles_by_ids
from search import parse_search, MAX_QUERY_CHARS
from taxonomy import FILTER_FACETS


LIMITS = {'search': 10, 'related': 3, 'library': 20}
FILTERS = {'category_id', 'source', 'keyword', *FILTER_FACETS}
PublicID = Annotated[int, Field(gt=0, le=2_147_483_647)]


class DiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['search', 'related', 'library']
    q: str = Field('', max_length=MAX_QUERY_CHARS)
    ids: list[PublicID] = Field(default_factory=list, max_length=3)
    filters: dict[str, str | int] = Field(default_factory=dict)


class Ranking(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    ids: list[PublicID] = Field(max_length=20)
    revision: int = Field(ge=0)


class Admission:
    """Bound memory and concurrent calls without queuing behind catalogue queries."""
    def __init__(self):
        self.history = OrderedDict()
        self.lock = Lock()
        self.active = BoundedSemaphore(6)

    def admit(self, peer):
        with self.lock:
            now = monotonic()
            times = self.history.pop(peer, deque())
            while times and now - times[0] >= 60:
                times.popleft()
            self.history[peer] = times
            if len(self.history) > 4096:
                self.history.popitem(last=False)
            if len(times) >= 45:
                return False
            times.append(now)
            return True


def loopback_rank(payload):
    # Never send user data through a configured HTTP proxy or follow redirects.
    conn = HTTPConnection('127.0.0.1', 3301, timeout=6)
    try:
        conn.request('POST', '/rank', json.dumps(payload).encode(),
                     {'Content-Type': 'application/json'})
        reply = conn.getresponse()
        if reply.status != 200:
            raise OSError('Discovery unavailable')
        data = reply.read(4097)
        if len(data) > 4096:
            raise ValueError('Invalid ranking')
        return json.loads(data)
    finally:
        conn.close()


def public_filters(values):
    if values.keys() - FILTERS:
        raise ValueError('Unsupported filters')
    filters = Filters(**values)
    if filters.category_id and filters.category_id > 2_147_483_647:
        raise ValueError('Invalid category')
    for value in values.values():
        if isinstance(value, str) and b'\x00' in value.encode('utf-8'):
            raise ValueError('Invalid filter')
    return filters.model_dump(include=FILTERS, exclude_defaults=True, exclude_none=True)


def reason(paper, seeds):
    if not seeds:
        return 'Matched by topic and language'
    shared = {k.casefold() for seed in seeds for k in seed.get('keywords', [])}
    for key in paper.get('keywords', []):
        if key.casefold() in shared:
            return 'Shared concept · ' + key
    for field, label in [('conditions', 'Shared condition'), ('methods', 'Shared method')]:
        common = {v for seed in seeds for v in seed['facet_labels'][field]}
        for value in paper['facet_labels'][field]:
            if value in common:
                return label + ' · ' + value
    return 'Similar title and research concepts'


def hydrate(db, ranked, payload):
    # Explicit snapshot covers revision, seed eligibility, filters and final hydration.
    db.connection().exec_driver_sql('BEGIN')
    if db.scalar(text('SELECT requested_revision FROM sitemap_state WHERE id=1')) != ranked.revision:
        return None
    seeds = articles_by_ids(db, payload['ids'])
    if len(seeds) != len(payload['ids']):
        return []
    blocked = set(payload['ids'])
    dois = {s.doi_key for s in seeds if s.doi_key}
    titles = {(s.title or '').strip().casefold() for s in seeds if s.title}
    candidates = [key for key in dict.fromkeys(ranked.ids) if key not in blocked]
    if not candidates:
        return []
    # Do not reapply a literal FTS expression to semantic matches.
    filters = Filters(sort_by='id', **payload['filters'])
    rows = article_query(db, filters).filter(Article.id.in_(candidates)).all()
    visible = {r.id: r for r in rows}
    source = [public_article(s) for s in seeds]
    papers = []
    for key in candidates:
        row = visible.get(key)
        if row is None or row.doi_key in dois or (row.title or '').strip().casefold() in titles:
            continue
        paper = public_article(row)
        paper['reason'] = reason(paper, source)
        papers.append(paper)
        if len(papers) == payload['limit']:
            break
    return papers


def register_discovery(app, store, settings):
    app.state.discovery_rank = loopback_rank
    admission = Admission()

    def respond(data, status=200):
        headers = {'Cache-Control': 'private, no-store'}
        if status in (503, 429):
            headers['Retry-After'] = '10'
        return JSONResponse(data, status_code=status, headers=headers)

    @app.post('/api/discovery', include_in_schema=False)
    def discover(request: Request, form: DiscoveryRequest):
        if not settings.semantic_enabled:
            return respond({'message': 'Discovery is disabled.'}, 404)
        if request.headers.get('sec-fetch-site') == 'cross-site':
            return respond({'message': 'Open the catalogue to search.'}, 403)
        if not admission.admit(request.client.host if request.client else 'unknown'):
            return respond({'message': 'Too many requests. Please try again shortly.'}, 429)
        try:
            filters = public_filters(form.filters)
            parsed = parse_search(form.q.strip(), 2)
        except (ValueError, ValidationError):
            return respond({'message': 'Check your filters or use up to 20 words without operators.'}, 422)
        if form.mode == 'search':
            if form.ids or not (parsed.identifier or parsed.expression):
                return respond({'message': 'Enter a question or research terms.'}, 422)
            if parsed.identifier or '"' in parsed.value:
                url = '/?' + urlencode(dict(filters, qv=2, q=parsed.value, sort_by='relevance'))
                return respond(dict(mode=form.mode, papers=[], exact_url=url))
        elif (parsed.active or not form.ids or len(set(form.ids)) != len(form.ids)
              or (form.mode == 'related' and len(form.ids) != 1)):
            return respond({'message': 'Check the selected papers.'}, 422)
        payload = dict(mode=form.mode, ids=form.ids, q=parsed.value, filters=filters, limit=LIMITS[form.mode])
        unavailable = {'message': 'Discovery is temporarily unavailable. Try the standard search or retry shortly.'}
        if not admission.active.acquire(blocking=False):
            return respond(unavailable, 503)
        try:
            try:
                ranking = Ranking.model_validate(app.state.discovery_rank(payload))
            except (ValueError, OSError, HTTPException):
                return respond(unavailable, 503)
            with store.session() as db:
                papers = hydrate(db, ranking, payload)
            if papers is None:
                return respond(unavailable, 503)
            return respond(dict(mode=form.mode, papers=papers, exact_url=None))
        finally:
            admission.active.release()
