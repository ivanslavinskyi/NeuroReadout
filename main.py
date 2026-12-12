"""NeuroReadout 2.0: server-rendered research pages and a small admin API."""
from timeutils import utcnow
from publication_dates import stored_dates, date_entry, DATE_POLICY_VERSION
import csv
import io
import json
import re
import asyncio
from contextlib import asynccontextmanager, nullcontext
from datetime import date, timedelta
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import FastAPI, Request, Depends, Query, HTTPException, BackgroundTasks
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from pydantic import BaseModel, Field, ConfigDict, field_validator
from sqlalchemy import func, delete, or_
from sqlalchemy.exc import IntegrityError

from config import Settings, ROOT
from source_refresh import needs_source_refresh
from database import Database, Article, Category, AdminSession, PipelineRun, UpdateJob, UpdateItem, input_digest
from middleware import RequestBodyLimit
from auth import COOKIE, current_admin, login, csrf_token, token_hash
from content import ArticleContent, RESEARCH_FIELDS, content_for, public_article, path_for, indexable, remember_content, restore_content, update_manual_content_source
from seo import article_seo
from rss import rss_document
from topic_colors import topic_styles
from queries import Filters, article_query, articles_by_ids, citation, csv_cell
from catalogue_cache import CatalogueCache, CatalogueBusy
from search import identify, search_presentations
from discovery import register_discovery
from catalogue_copy import feed_description
from feed_seo import feed_metadata
from site_pages import published_pages, resolve_page, SUPPORT_RETURN_SLUGS, page_primary_link
from page_documents import render_document
from page_routes import register_page_routes

from taxonomy import FACETS, DEFINITIONS, FILTER_FACETS, FOLLOW_FIELDS
import bulk
from topics import policy, policy_version, visibility, effective, validate_topics, sync_category, DEFINITIONS as TOPIC_DEFINITIONS
from source_queries import collection_queries
from automation_config import Options as AutomationOptions, read_options, save_options
from relevance import RELATION_RULES
from analytics_config import AnalyticsForm, read_analytics, save_analytics, public_measurement_id, content_security_policy
from pending_generation import breakdown as pending_breakdown, group_condition as pending_group_condition, linked_version

templates = Jinja2Templates(directory=str(ROOT / 'templates'))

class LoginForm(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=100)

class CategoryForm(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int | None = Field(None, ge=0)
    name: str = Field(min_length=1, max_length=60, pattern=r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
    display_name: str = Field(min_length=1, max_length=120)
    search_queries: str = Field(max_length=2000)
    color: str = Field('#3b82f6', pattern=r'^#[0-9a-fA-F]{6}$')
    is_active: bool = True
    scope_definition: str = Field('', max_length=4000)
    pubmed_queries: str = Field('', max_length=10000)
    arxiv_queries: str = Field('', max_length=10000)

    @field_validator('pubmed_queries', 'arxiv_queries')
    @classmethod
    def source_lines(cls, value):
        if len([line for line in value.splitlines() if line.strip()]) > 20:
            raise ValueError('Use at most 20 queries per source, one per line')
        return value.strip()

    @field_validator('display_name')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('A display name is required')
        return value.strip()

    @field_validator('search_queries')
    @classmethod
    def queries(cls, value):
        if len(value.split(',')) > 20:
            raise ValueError('Use at most 20 queries per topic')
        return value.strip()

class TopicEdit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    topic_status: Literal['matched', 'out_of_scope', 'insufficient_information']
    primary_topic: str | None = None
    topic_ids: list[str] = Field(default_factory=list)
    topic_reason: str = Field(min_length=1, max_length=1000)

class ArticleEdit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=0)
    content: ArticleContent | None = None
    original_title: str | None = Field(None, min_length=1, max_length=4000)
    authors: str | None = Field(None, max_length=20000)
    journal: str | None = Field(None, max_length=1000)
    doi: str | None = Field(None, max_length=300)
    publication_date: date | None = None
    date_precision: Literal['day', 'month', 'year'] | None = None
    abstract: str | None = Field(None, max_length=100000)
    category_id: int | None = Field(None, ge=1)
    topic_override: TopicEdit | None = None

class ActionForm(BaseModel):
    action: Literal['hide', 'restore', 'retry', 'regenerate', 'automatic', 'automatic_metadata', 'rollback']
    revision: int = Field(ge=0)

class UpdateJobForm(BaseModel):
    model_config = ConfigDict(extra='forbid')
    count: int = Field(ge=1, le=1000000)
    request_key: str = Field(min_length=8, max_length=100, pattern=r'^[a-zA-Z0-9_-]+$')
    category_id: int | None = Field(None, ge=1)
    source: Literal['', 'PubMed', 'arXiv'] = ''
    before_id: int | None = Field(None, ge=1, le=2147483647)
    selection_token: str | None = Field(None, pattern=r'^[a-f0-9]{64}$')

class RetrySelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    article_ids: list[Annotated[int, Field(ge=1, le=2147483647)]] = Field(min_length=1, max_length=500)

    @field_validator('article_ids')
    @classmethod
    def distinct_ids(cls, value):
        if len(set(value)) != len(value): raise ValueError('Select distinct article IDs')
        return value

class RetryJobForm(RetrySelection):
    request_key: str = Field(min_length=8, max_length=100, pattern=r'^[a-zA-Z0-9_-]+$')
    selection_token: str = Field(pattern=r'^[a-f0-9]{64}$')

class UpdateControl(BaseModel):
    action: Literal['pause', 'resume', 'cancel']

class RunForm(BaseModel):
    fetch: bool = False


def create_app(settings=None, db_store=None):
    settings = settings or Settings.from_env()
    db_store = db_store or Database(settings.database_path)
    @asynccontextmanager
    async def lifespan(app):
        db_store.check()
        from sitemap_state import ensure_origin, retry_pending, retry_loop
        await asyncio.to_thread(ensure_origin, db_store, settings)
        await asyncio.to_thread(retry_pending, db_store, settings)
        stop = asyncio.Event()
        sitemap_worker = asyncio.create_task(retry_loop(db_store, settings, stop))
        try:
            yield
        finally:
            stop.set()
            await sitemap_worker
    app = FastAPI(title='NeuroReadout', version='2.0.0', lifespan=lifespan,
                  docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.database = db_store
    catalogue = CatalogueCache(db_store.session)
    app.state.catalogue_cache = catalogue
    app.add_middleware(RequestBodyLimit)
    app.mount('/static', StaticFiles(directory=ROOT / 'static'), name='static')

    @app.api_route('/favicon.ico', methods=['GET', 'HEAD'], include_in_schema=False)
    def favicon():
        return FileResponse(ROOT / 'static/favicon.ico', media_type='image/vnd.microsoft.icon')

    @app.middleware('http')
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        response.headers['Content-Security-Policy'] = content_security_policy(bool(getattr(request.state, 'analytics_measurement_id', None)) and response.status_code < 400)
        response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
        response.headers.setdefault('Cache-Control', 'no-store' if '/admin' in request.url.path else 'no-cache')
        if '/admin' in request.url.path or request.url.path.startswith('/api/') or request.url.path == '/openapi.json':
            response.headers['X-Robots-Tag'] = 'noindex, nofollow'
        return response

    def get_db():
        with db_store.session() as db:
            yield db

    def render(request, name, *, db=None, **context):
        context.setdefault('title', 'NeuroReadout — Neuroscience papers')
        context.setdefault('description', 'PubMed and arXiv records on glioma, neurodegeneration, neuroimaging and epilepsy, with AI-generated summaries and links to original sources.')
        context.setdefault('canonical', settings.site_url + request.url.path)
        context.setdefault('share_image', settings.site_url + '/static/social-card.png')
        context.setdefault('noindex', False)
        context.setdefault('facets', FACETS)
        context.setdefault('facet_definitions', DEFINITIONS)
        context.setdefault('filter_facets', FILTER_FACETS)
        context.setdefault('topic_relation_rules', RELATION_RULES)
        context.setdefault('semantic_enabled', settings.semantic_enabled)
        with (nullcontext(db) if db is not None else db_store.session()) as page_db:
            context.setdefault('page_navigation', published_pages(page_db, footer_only=True))
            context.setdefault('navigation_topics', [dict(name=c.name, display_name=c.display_name)
                               for c in page_db.query(Category).filter(Category.is_active.is_(True)).order_by(Category.id)])
            measurement_id = public_measurement_id(page_db, request.url.path) if name not in ('error.html', 'search_error.html') else None
            context['analytics_measurement_id'] = measurement_id
            request.state.analytics_measurement_id = measurement_id
        return templates.TemplateResponse(request=request, name=name, context=context)

    register_page_routes(app, db_store, settings)
    register_discovery(app, db_store, settings)

    @app.exception_handler(CatalogueBusy)
    async def catalogue_busy(request, exc):
        return Response('Catalogue is busy. Please retry shortly.', status_code=503,
                        headers={'Retry-After': '5', 'Cache-Control': 'no-store'})

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        if request.url.path == '/api/discovery':
            return JSONResponse({'message': 'Check the search text, filters or selected papers.'},
                                status_code=422, headers={'Cache-Control': 'private, no-store'})
        # Do not echo submitted content (including malformed Unicode or secrets).
        def safe(value):
            return value.encode('utf-8', errors='replace').decode('utf-8') if isinstance(value, str) else value
        errors = [dict(type=safe(e['type']), loc=[safe(x) for x in e['loc']], msg=safe(e['msg'])) for e in exc.errors()]
        if ('text/html' in request.headers.get('accept', '')
                and (request.url.path == '/' or request.url.path.startswith('/topics/'))):
            response = render(request, 'search_error.html', title='Check your search — NeuroReadout', noindex=True,
                              errors=[error['msg'].removeprefix('Value error, ') for error in errors],
                              search_value=safe(request.query_params.get('q', '')[:200]))
            response.status_code = 422
            return response
        return JSONResponse({'detail': errors}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def browser_error(request, exc):
        # Preserve JSON API errors and status codes; give document navigation the shared design.
        if 'text/html' in request.headers.get('accept', '') and not request.url.path.startswith(('/api/', '/static/')):
            response = render(request, 'error.html', status=exc.status_code,
                              title='Page not found — NeuroReadout' if exc.status_code == 404 else 'Request interrupted — NeuroReadout', noindex=True)
            response.status_code = exc.status_code
            if exc.headers:
                response.headers.update(exc.headers)
            return response
        return await http_exception_handler(request, exc)

    def categories(db, totals=None):
        if totals is None:
            # Release any read transaction before waiting for cache admission.
            db.close()
            totals = catalogue.topics()
        return [dict(id=c.id, name=c.name, display_name=c.display_name, color=c.color,
                     revision=c.revision,
                     is_active=c.is_active, search_queries=c.search_queries,
                     scope_definition=c.scope_definition or TOPIC_DEFINITIONS.get(c.name, c.display_name),
                     pubmed_queries=c.pubmed_queries, arxiv_queries=c.arxiv_queries,
                     effective_pubmed_queries=collection_queries(c,'PubMed'), effective_arxiv_queries=collection_queries(c,'arXiv'),
                     count=totals.get(c.name, 0))
                for c in db.query(Category).order_by(Category.id)]

    def get_public(db, article_id):
        article = db.get(Article, article_id)
        if not article or article.is_hidden:
            raise HTTPException(404, 'Article not found')
        if article.duplicate_of:
            article = db.get(Article, article.duplicate_of)
            if not article or article.is_hidden:
                raise HTTPException(404, 'Article not found')
        return article

    @app.get('/health')
    def health():
        db_store.check()
        return {'status': 'ok', 'version': '2.0.0'}

    @app.get('/', response_class=HTMLResponse)
    def feed(request: Request, filters: Annotated[Filters, Query()], db=Depends(get_db)):
        return feed_response(request, filters, db)

    def feed_response(request, filters, db, topic=None):
        # A browser preference affects HTML only. Explicit links always win,
        # and API clients retain their independent default of 20 records.
        if 'limit' not in request.query_params:
            preferred = request.cookies.get('neuro-page-size', '')
            if re.fullmatch(r'[0-9]{1,3}', preferred) and 1 <= int(preferred) <= 250:
                filters.limit = int(preferred)
        # A topic lookup may already have checked out a connection. Do not keep
        # it while waiting for the shared cold-query gate.
        db.close()
        total, ids = catalogue.page(filters)
        topic_totals = catalogue.topics()
        arrivals = catalogue.arrivals() if not topic else None
        rows = articles_by_ids(db, ids)
        presentations = search_presentations(db, rows, filters)
        cards = [dict(public_article(a), search=presentations.get(a.id)) for a in rows]
        def page_link(offset):
            params = filters.model_dump(exclude_defaults=True, exclude_none=True)
            if topic:
                params.pop('category_id', None)
            params['limit'] = filters.limit
            params['offset'] = offset
            return request.url.path + '?' + urlencode(params)
        if filters.offset and filters.offset >= total:
            return RedirectResponse(page_link(max(0, (max(total, 1) - 1) // filters.limit * filters.limit)), status_code=307,
                                    headers={'Cache-Control': 'private, no-cache'})
        title = f'{topic.display_name} — NeuroReadout' if topic else 'NeuroReadout — Neuroscience papers'
        feed_meta = feed_metadata(request.url.path, filters, request.query_params, settings.site_url, title, topic=topic)
        topic_list = categories(db, topic_totals)
        active_filters = []
        labels = {'q':'Search', 'keyword':'Keyword text', 'category_id':'Topic', 'source':'Source',
                  'study_design':'Study design', 'study_system':'Study system', 'method':'Method', 'condition':'Condition'}
        for key, label in labels.items():
            value = getattr(filters, key)
            if not value: continue
            if key == 'category_id':
                value = next((c['display_name'] for c in topic_list if c['id'] == value), f'Topic #{value}')
            elif key in FILTER_FACETS:
                value = FACETS[FILTER_FACETS[key]][value]
            params = filters.model_dump(exclude_defaults=True, exclude_none=True)
            params.pop(key, None); params.pop('offset', None)
            params['limit'] = filters.limit
            path = request.url.path
            if topic and key == 'category_id': path = '/'
            elif topic: params.pop('category_id', None)
            active_filters.append(dict(key=key, label=label, value=value,
                                       remove_url=path + ('?' + urlencode(params) if params else '')))
        follow_query = urlencode(filters.model_dump(include=FOLLOW_FIELDS, exclude_defaults=True, exclude_none=True))
        saved_query = urlencode(filters.model_dump(include=FOLLOW_FIELDS | {'order', 'sort_by'}, exclude_defaults=True, exclude_none=True))
        page_size_fields = filters.model_dump(exclude={'offset', 'limit'}, exclude_defaults=True, exclude_none=True)
        if topic:
            page_size_fields.pop('category_id', None)
        response = render(request, 'feed.html', db=db, **feed_meta, description=feed_description(topic), topic=topic, filters=filters, total=total,
                      recent_counts=arrivals,
                      exact_identity=identify(filters.q) if settings.semantic_enabled and filters.q and not total else None,
                      active_filters=active_filters,
                      saved_query=saved_query,
                      follow_query=follow_query, follow_name=' · '.join(filter(None, [filters.q or filters.keyword, topic.display_name if topic else next((c['display_name'] for c in topic_list if c['id'] == filters.category_id), ''), filters.source])) or 'All research',
                      articles=cards, categories=topic_list,
                      page_size_options=sorted({20, 50, 100, 150, 200, 250, filters.limit}),
                      page_size_fields=page_size_fields, page_size_action=request.url.path,
                      page_start=filters.offset + 1 if rows else 0,
                      page_end=min(filters.offset + len(rows), total),
                      prev=page_link(max(0, filters.offset-filters.limit)) if filters.offset else None,
                      next=page_link(filters.offset+filters.limit) if filters.offset+filters.limit < total else None,
                      export_query=urlencode(filters.model_dump(exclude_none=True)))
        response.headers['Cache-Control'] = 'private, no-cache'
        return response

    @app.get('/topics/{slug}', response_class=HTMLResponse)
    def topic_page(slug: str, request: Request, filters: Annotated[Filters, Query()], db=Depends(get_db)):
        topic = db.query(Category).filter_by(name=slug).first()
        if not topic:
            raise HTTPException(404, 'Topic not found')
        filters.category_id = topic.id
        return feed_response(request, filters, db, topic)

    @app.get('/api/articles')
    @app.get('/api/articles/', include_in_schema=False)
    def articles(filters: Annotated[Filters, Query()], db=Depends(get_db)):
        total, ids = catalogue.page(filters)
        return dict(total=total, offset=filters.offset, limit=filters.limit,
                    results=[public_article(a) for a in articles_by_ids(db, ids)])

    @app.get('/api/articles/count-today')
    def count_today(db=Depends(get_db)):
        return {'count': catalogue.arrivals()['today']}

    @app.get('/api/categories')
    def public_categories(db=Depends(get_db)):
        return [dict(id=c['id'], name=c['name'], display_name=c['display_name'], color=c['color'], count=c['count']) for c in categories(db)]

    @app.get('/topic-colors.css')
    def colors(db=Depends(get_db)):
        return Response(topic_styles(db.query(Category).all()), media_type='text/css', headers={'X-Robots-Tag': 'noindex'})

    @app.get('/rss.xml')
    def rss(filters: Annotated[Filters, Query()], db=Depends(get_db)):
        # Subscription filters never freeze a reader on a particular page or old-first sort.
        filters.offset = 0; filters.limit = 50; filters.order = 'desc'; filters.sort_by = 'id'
        params = filters.model_dump(include=FOLLOW_FIELDS, exclude_defaults=True, exclude_none=True)
        _, ids = catalogue.page(filters, summary_only=True)
        rows = articles_by_ids(db, ids)
        topic = db.get(Category, filters.category_id) if filters.category_id else None
        label = ' · '.join(filter(None, [filters.q or filters.keyword, topic.display_name if topic else '', filters.source])) or 'Latest research'
        return Response(rss_document(rows, settings.site_url, urlencode(params), label), media_type='application/rss+xml', headers={'X-Robots-Tag': 'noindex'})

    @app.get('/searches/', response_class=HTMLResponse)
    def saved_searches(request: Request, db=Depends(get_db)):
        return render(request, 'searches.html', db=db, title='Saved searches — NeuroReadout', noindex=True,
                      search_topics=db.query(Category).order_by(Category.display_name).all())

    @app.get('/compare/', response_class=HTMLResponse)
    def compare(request: Request, ids: str = Query('', max_length=100), db=Depends(get_db)):
        values = ids.split(',') if ids else []
        if len(values) > 4 or any(not re.fullmatch(r'[1-9][0-9]{0,9}', value) for value in values):
            raise HTTPException(422, 'Select up to four valid article IDs')
        selected = list(dict.fromkeys(map(int, values)))
        rows = {a.id: a for a in article_query(db, Filters()).filter(Article.id.in_(selected)).all()}
        return render(request, 'compare.html', db=db, title='Compare research — NeuroReadout', noindex=True,
                      papers=[public_article(rows[id]) for id in selected if id in rows], unavailable=len(selected)-len(rows),
                      unavailable_ids=[id for id in selected if id not in rows])

    @app.get('/api/articles/{article_id}')
    def article_api(article_id: int, db=Depends(get_db)):
        article = get_public(db, article_id)
        return dict(**public_article(article), citation=citation(article))

    @app.get('/articles/{article_id:int}-{slug}', response_class=HTMLResponse)
    def detail(article_id: int, slug: str, request: Request, db=Depends(get_db)):
        article = get_public(db, article_id)
        if article.id != article_id or slug != article.slug:
            return RedirectResponse(path_for(article), status_code=301)
        data = public_article(article)
        from work_identity import related_versions
        versions = [dict(title=row.title, source=row.source, path=path_for(row)) for row in related_versions(db, article)]
        return render(request, 'article.html', db=db, article=data, **article_seo(article, settings.site_url, data=data),
                      citation=citation(article), noindex=not indexable(article), versions=versions)

    @app.get('/articles/{article_id}', include_in_schema=False)
    def bare_article(article_id: int, db=Depends(get_db)):
        return RedirectResponse(path_for(get_public(db, article_id)), status_code=301)

    @app.get('/api/articles/{article_id}/citation')
    def export_citation(article_id: int, format: Literal['ris', 'bibtex', 'text'] = 'ris', db=Depends(get_db)):
        article = get_public(db, article_id)
        ext = {'ris': 'ris', 'bibtex': 'bib', 'text': 'txt'}[format]
        return Response(citation(article, format), media_type='text/plain; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename="article-{article.id}.{ext}"'})

    @app.get('/api/export/{format}')
    def export(format: str, filters: Annotated[Filters, Query()], db=Depends(get_db)):
        if format == 'weekly-pdf':
            raise HTTPException(410, 'PDF export has been retired. Use CSV, JSON, RIS or BibTeX.')
        if format not in ('csv', 'json'):
            raise HTTPException(404, 'Unknown export format')
        rows = article_query(db, filters).offset(filters.offset).limit(1000).all()
        data = [public_article(a) for a in rows]
        headers = {'Content-Disposition': f'attachment; filename="neuroreadout.{format}"', 'X-Export-Limit': '1000'}
        if format == 'json':
            return JSONResponse(data, headers=headers)
        out = io.StringIO(newline='')
        writer = csv.writer(out)
        fields = ['id', 'original_title', 'authors', 'journal', 'doi', 'source', 'source_status', 'source_text_type',
                  'publication_date', 'date_precision', 'publication_date_kind', 'display_date', 'display_date_kind', 'date_label', 'url', 'summary', 'study_type', 'limitations',
                  *RESEARCH_FIELDS, 'study_design', 'study_systems', 'methods', 'conditions',
                  'topic_status', 'primary_topic', 'topic_ids', 'topic_reason', 'content_version']
        writer.writerow(fields)
        for row in data:
            writer.writerow([csv_cell(json.dumps(row[f], ensure_ascii=False) if isinstance(row.get(f), list) else row.get(f)) for f in fields])
        return Response('\ufeff' + out.getvalue(), media_type='text/csv; charset=utf-8', headers=headers)

    @app.get('/library/', response_class=HTMLResponse)
    def library(request: Request):
        return render(request, 'library.html', title='Your library — NeuroReadout', noindex=True)

    @app.get('/robots.txt')
    def robots():
        return Response(f'User-agent: *\nDisallow: /api/\nSitemap: {settings.site_url}/sitemap.xml\n', media_type='text/plain')

    @app.get('/sitemap.xml')
    def sitemap_index():
        from sitemap import serve_sitemap
        return serve_sitemap(db_store, settings)

    @app.get('/sitemap-catalogue-{chunk}.xml')
    def stable_sitemap_chunk(chunk: int):
        from sitemap import serve_sitemap
        return serve_sitemap(db_store, settings, chunk=chunk)

    @app.get('/sitemap-{generation}-{chunk}.xml')
    def sitemap_chunk(generation: str, chunk: int):
        from sitemap import serve_sitemap
        return serve_sitemap(db_store, settings, generation=generation, chunk=chunk)

    @app.get('/admin', response_class=HTMLResponse)
    @app.get('/admin/', response_class=HTMLResponse, include_in_schema=False)
    def admin_page(request: Request):
        return render(request, 'admin.html', title='Administration — NeuroReadout', noindex=True, max_abstract_chars=settings.max_abstract_chars)

    @app.post('/api/admin/login')
    def sign_in(form: LoginForm, request: Request):
        token = login(request, form.username, form.password)
        response = JSONResponse({'username': form.username, 'csrf_token': csrf_token(token)})
        response.set_cookie(COOKIE, token, max_age=43200, httponly=True, secure=settings.secure_cookie, samesite='strict', path='/')
        return response

    @app.get('/api/admin/session')
    def session(request: Request, username=Depends(current_admin)):
        return {'username': username, 'csrf_token': csrf_token(request.cookies[COOKIE])}

    @app.get('/api/admin/analytics', dependencies=[Depends(current_admin)])
    def analytics_settings(db=Depends(get_db)):
        return read_analytics(db)

    @app.put('/api/admin/analytics', dependencies=[Depends(current_admin)])
    def update_analytics(form: AnalyticsForm, db=Depends(get_db)):
        return save_analytics(db, form)

    @app.post('/api/admin/logout', dependencies=[Depends(current_admin)])
    def logout(request: Request, db=Depends(get_db)):
        db.execute(delete(AdminSession).where(AdminSession.token_hash == token_hash(request.cookies[COOKIE])))
        db.commit()
        response = JSONResponse({'ok': True})
        response.delete_cookie(COOKIE, path='/')
        return response

    @app.get('/api/admin/categories', dependencies=[Depends(current_admin)])
    def admin_categories(db=Depends(get_db)):
        return categories(db)

    def save_category(form, db, category_id=None):
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        category = db.get(Category, category_id) if category_id else Category()
        if not category:
            raise HTTPException(404, 'Topic not found')
        if category_id and form.name != category.name:
            raise HTTPException(422, 'Topic URL is stable; create a new topic to use another slug')
        if category_id and form.revision != category.revision:
            raise HTTPException(409, 'Topic changed. Reload the saved version before saving. Your edits have not been applied.')
        for key, value in form.model_dump(exclude={'revision'}, exclude_unset=bool(category_id)).items():
            setattr(category, key, value)
        category.revision = category.revision + 1 if category_id else 0
        db.add(category)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, 'This topic slug already exists')
        return {'id': category.id, 'revision': category.revision}

    @app.post('/api/admin/categories', dependencies=[Depends(current_admin)])
    def new_category(form: CategoryForm, db=Depends(get_db)):
        return save_category(form, db)

    @app.put('/api/admin/categories/{category_id}', dependencies=[Depends(current_admin)])
    def edit_category(category_id: int, form: CategoryForm, db=Depends(get_db)):
        return save_category(form, db, category_id)

    def admin_article(article):
        return dict(public_article(article), content=content_for(article), abstract=article.abstract,
                    publication_date=article.publication_date.isoformat() if article.publication_date else None,
                    date_precision=article.date_precision,
                    revision=article.revision, ai_status=article.ai_status, attempts=article.attempts,
                    generation_link=linked_version(article),
                    last_error=article.last_error, manual_edit=article.manual_edit, manual_metadata=article.manual_metadata,
                    is_hidden=article.is_hidden, previous_content=bool(article.previous_content),
                    needs_source_refresh=needs_source_refresh(article),
                    ai_model=article.ai_model, prompt_version=article.prompt_version, generated_at=article.generated_at,
                    topic_override=json.loads(article.topic_override) if article.topic_override else None,
                    topic_policy_version=article.topic_policy_version, topic_pending=article.topic_pending,
                    discovery_queries=json.loads(article.discovery_queries or '[]'))

    @app.get('/api/admin/articles', dependencies=[Depends(current_admin)])
    def admin_articles(q: str = Query('', max_length=200), status: Literal['', 'pending', 'ready', 'failed', 'hidden'] = '', topic_status: Literal['','unassessed','matched','out_of_scope','insufficient_information']='',
                       pending_group: Literal['', 'new', 'archive', 'updates', 'linked'] = '',
                       identifier: str = Query('', max_length=300), category_id: int | None = Query(None, ge=1),
                       source: Literal['', 'PubMed', 'arXiv'] = '',
                       publication: Literal['', 'public', 'excluded', 'legacy'] = '',
                       protection: Literal['', 'content', 'metadata', 'topics', 'automatic'] = '',
                       has_error: Literal['', 'yes'] = '',
                       date_from: date | None = None, date_to: date | None = None,
                       offset: int = Query(0, ge=0), db=Depends(get_db)):
        query = article_query(db, Filters(q=q, sort_by='id', category_id=category_id, source=source), public=False).filter(Article.duplicate_of.is_(None))
        if identifier.strip():
            from work_identity import normalize_doi
            value = identifier.strip()
            doi = normalize_doi(value)
            if doi:
                query = query.filter(Article.doi_key == doi)
            elif value.isascii() and value.isdigit() and len(value) <= 10:
                query = query.filter(or_(Article.id == int(value), Article.source_id == value))
            else:
                query = query.filter(Article.source_id == re.sub(r'v\d+$', '', value.removeprefix('arXiv:').strip()))
        if date_from and date_to and date_from > date_to:
            raise HTTPException(422, 'The start date must not be after the end date')
        if date_from: query = query.filter(Article.publication_date >= date_from)
        if date_to: query = query.filter(Article.publication_date <= date_to)
        from content import CONTENT_VERSION
        if publication == 'public': query = query.filter(visibility())
        if publication == 'excluded': query = query.filter(~visibility())
        if publication == 'legacy': query = query.filter(Article.content_version < CONTENT_VERSION)
        if protection == 'content': query = query.filter(Article.manual_edit.is_(True))
        if protection == 'metadata': query = query.filter(Article.manual_metadata.is_(True))
        if protection == 'topics': query = query.filter(Article.topic_override.is_not(None))
        if protection == 'automatic': query = query.filter(Article.manual_edit.is_(False), Article.manual_metadata.is_(False), Article.topic_override.is_(None))
        if has_error: query = query.filter(Article.last_error.is_not(None), Article.last_error != '')
        if status == 'hidden':
            query = query.filter(Article.is_hidden.is_(True))
        elif status:
            query = query.filter(Article.ai_status == status)
        if pending_group:
            query = query.filter(pending_group_condition(pending_group))
        if topic_status:
            from topics import status_expression
            query = query.filter(status_expression() == topic_status)
        return {'total': query.order_by(None).count(), 'results': [admin_article(a) for a in query.offset(offset).limit(20)]}

    @app.get('/api/admin/articles/{article_id}', dependencies=[Depends(current_admin)])
    def admin_detail(article_id: int, db=Depends(get_db)):
        article = db.get(Article, article_id)
        if not article:
            raise HTTPException(404, 'Article not found')
        return admin_article(article)

    def editable(db, article_id, revision):
        # Serialize short admin writes; never hold this transaction over an API call.
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        article = db.get(Article, article_id)
        if not article or article.duplicate_of:
            raise HTTPException(404, 'Article not found')
        if article.revision != revision:
            raise HTTPException(409, 'Article changed. Reload it before saving.')
        return article

    def touch(article):
        article.revision += 1
        article.updated_at = utcnow()

    @app.put('/api/admin/articles/{article_id}', dependencies=[Depends(current_admin)])
    def edit_article(article_id: int, form: ArticleEdit, db=Depends(get_db)):
        article = editable(db, article_id, form.revision)
        previous_input = input_digest(article.title, article.abstract)
        if form.abstract and len(form.abstract) > settings.max_abstract_chars:
            raise HTTPException(422, f'Abstract exceeds the configured {settings.max_abstract_chars}-character limit')
        if form.content:
            # Copy edits cannot erase a thematic decision through an older JSON shape.
            # Classification has its own explicit, independently protected override.
            stored_content = content_for(article)
            for key in ('topic_status', 'primary_topic', 'topic_ids', 'topic_reason'):
                setattr(form.content, key, stored_content[key])
            try: validate_topics(form.content, policy(db))
            except ValueError as exc: raise HTTPException(422,str(exc))
            remember_content(article)
            previous_summary = article.summary
            article.ai_content = form.content.model_dump_json()
            article.summary = form.content.summary
            update_manual_content_source(article, previous_summary)
            article.keywords = ', '.join(form.content.keywords)
            article.manual_edit = True
            article.regenerate_requested = False
            article.ai_status = 'ready'
            article.last_error = None
        fields = form.model_dump(exclude_unset=True, exclude={'content', 'revision', 'topic_override'})
        if 'category_id' in fields and fields['category_id'] and not db.get(Category, fields['category_id']):
            raise HTTPException(422, 'Unknown topic')
        metadata = set(fields) - {'category_id'}
        if 'date_precision' in fields and fields['date_precision'] is None and fields.get('publication_date', article.publication_date):
            raise HTTPException(422, 'Choose day, month or year precision for a publication date')
        original_date = date_entry(article.publication_date, article.date_precision)
        for key, value in fields.items():
            if key == 'original_title':
                if not value or not value.strip():
                    raise HTTPException(422, 'Original title cannot be blank')
                key = 'title'
            setattr(article, key, value)
        if 'topic_override' in form.model_fields_set:
            if form.topic_override:
                try:
                    ArticleContent.topic_consistency(form.topic_override)
                    validate_topics(form.topic_override, policy(db))
                except ValueError as exc: raise HTTPException(422,str(exc))
                article.topic_override = form.topic_override.model_dump_json()
            else:
                article.topic_override = None
        elif 'category_id' in fields:
            category = db.get(Category, fields['category_id']) if fields['category_id'] else None
            article.topic_override = json.dumps(dict(topic_status='matched' if category else 'out_of_scope',
                primary_topic=category.name if category else None, topic_ids=[category.name] if category else [],
                topic_reason='Manual topic assignment.'))
        sync_category(article, db)
        if metadata:
            article.manual_metadata = True
            if {'publication_date', 'date_precision'} & metadata:
                if 'publication_date' in metadata and 'date_precision' not in metadata:
                    article.date_precision = 'day' if article.publication_date else None
                if article.publication_date:
                    article.date_precision = article.date_precision or 'day'
                    if article.date_precision == 'year':
                        article.publication_date = article.publication_date.replace(month=1, day=1)
                    elif article.date_precision == 'month':
                        article.publication_date = article.publication_date.replace(day=1)
                else:
                    article.date_precision = None
                dates = stored_dates(article)
                if 'override' not in dates:
                    dates['original'] = original_date
                dates['version'] = DATE_POLICY_VERSION
                dates['override'] = date_entry(article.publication_date, article.date_precision) if article.publication_date else None
                article.publication_dates = json.dumps(dates, sort_keys=True)
            if input_digest(article.title, article.abstract) != previous_input:
                article.input_hash = input_digest(article.title, article.abstract)
                article.attempts = 0
                article.last_error = None
                if not article.manual_edit:
                    article.ai_status = 'pending'
        touch(article)
        db.commit()
        return admin_article(article)

    @app.post('/api/admin/articles/{article_id}/action', dependencies=[Depends(current_admin)])
    def article_action(article_id: int, form: ActionForm, db=Depends(get_db)):
        article = editable(db, article_id, form.revision)
        if form.action in ('hide', 'restore'):
            article.is_hidden = form.action == 'hide'
        elif form.action == 'rollback':
            if not article.previous_content:
                raise HTTPException(409, 'No previous version')
            restore_content(article)
            article.manual_edit = True
            article.regenerate_requested = False
            article.ai_status = 'ready'
            article.last_error = None
        elif form.action in ('retry', 'regenerate', 'automatic'):
            if form.action == 'retry' and article.manual_edit:
                raise HTTPException(409, 'Manual content is protected. Use Regenerate and replace.')
            article.regenerate_requested = form.action == 'regenerate'
            if form.action == 'automatic':
                if not article.manual_edit:
                    return admin_article(article)
                article.manual_edit = False
            article.ai_status = 'pending'
            article.attempts = 0
            article.last_error = None
        elif form.action == 'automatic_metadata':
            previous_input = input_digest(article.title, article.abstract)
            article.manual_metadata = False
            if article.source_record:
                from ingestion import METADATA
                record = json.loads(article.source_record)
                for key in METADATA:
                    if key not in record:
                        continue
                    value = record.get(key)
                    if key == 'publication_date' and value:
                        value = date.fromisoformat(value)
                    setattr(article, key, value)
                if input_digest(article.title, article.abstract) != previous_input:
                    article.input_hash = input_digest(article.title, article.abstract)
                    article.attempts = 0
                    article.last_error = None
                    if not article.manual_edit:
                        article.ai_status = 'pending'
            # Date-only repairs keep their own source evidence even when there is
            # no full source snapshot. Removing an override must also work there.
            dates = stored_dates(article)
            if 'override' in dates:
                dates.pop('override')
                original = dates.pop('original', None)
                from publication_dates import preferred
                article.publication_date, article.date_precision = preferred(dates)
                if not article.publication_date and original:
                    article.publication_date = date.fromisoformat(original['value']) if original['value'] else None
                    article.date_precision = original['precision']
                article.publication_dates = json.dumps(dates, sort_keys=True) if len(dates) > 1 else None
        touch(article)
        db.commit()
        return admin_article(article)

    @app.get('/api/admin/stats', dependencies=[Depends(current_admin)])
    def stats(db=Depends(get_db)):
        from locking import pipeline_is_running
        from automation import status as automation_status
        # Python's SQLite legacy mode does not begin a transaction for SELECT.
        # Hold one read snapshot across counters while WAL writers keep working.
        connection = db.connection()
        if not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql('BEGIN')
        rows = db.query(PipelineRun).order_by(PipelineRun.id.desc()).limit(10).all()
        automatic = automation_status(db, settings)
        return dict(total=db.query(Article).filter(Article.duplicate_of.is_(None)).count(),
                    aliases=db.query(Article).filter(Article.duplicate_of.is_not(None)).count(),
                    hidden=db.query(Article).filter_by(is_hidden=True, duplicate_of=None).count(),
                    exhausted=db.query(Article).filter(Article.duplicate_of.is_(None), Article.ai_status == 'failed', Article.attempts >= 3).count(),
                    worker_running=pipeline_is_running(db_store.path.with_suffix('.pipeline.lock')),
                    statuses=dict(db.query(Article.ai_status, func.count(Article.id)).filter(Article.duplicate_of.is_(None)).group_by(Article.ai_status).all()),
                    pending_breakdown=pending_breakdown(db),
                    model=settings.model, batch_limit=read_options(db, settings).batch_limit, automation=automatic,
                    topics=automatic['topics'], topic_policy_version=policy_version(policy(db)),
                    runs=[dict(id=r.id, started_at=r.started_at, finished_at=r.finished_at, status=r.status, detail=json.loads(r.detail)) for r in rows])

    @app.get('/api/admin/automation', dependencies=[Depends(current_admin)])
    def automation_options(db=Depends(get_db)):
        return read_options(db, settings).model_dump()

    @app.put('/api/admin/automation', dependencies=[Depends(current_admin)])
    def update_automation_options(form: AutomationOptions, db=Depends(get_db)):
        save_options(db, form)
        return form.model_dump()

    @app.get('/api/admin/updates', dependencies=[Depends(current_admin)])
    def update_status(category_id: int | None = Query(None, ge=1), source: Literal['','PubMed','arXiv']='', before_id: int | None = Query(None, ge=1, le=2147483647), db=Depends(get_db)):
        from locking import pipeline_is_running
        jobs=db.query(UpdateJob).order_by(UpdateJob.id.desc()).limit(10).all()
        return dict(corpus=bulk.corpus_status(db), eligible=bulk.candidates(db,category_id,source,before_id=before_id).count(),
            worker_online=pipeline_is_running(db_store.path.with_suffix('.worker.lock')),
            jobs=[bulk.job_data(db,j) for j in jobs])

    @app.post('/api/admin/updates', status_code=202, dependencies=[Depends(current_admin)])
    def start_update(form: UpdateJobForm, db=Depends(get_db)):
        try:
            job=bulk.create_job(db,form.count,form.request_key,form.category_id,form.source,settings.model,
                                before_id=form.before_id,selection_token=form.selection_token,require_preview=True)
            return bulk.job_data(db,job)
        except bulk.JobConflict as exc: raise HTTPException(409,str(exc))
        except ValueError as exc: raise HTTPException(422,str(exc))

    @app.get('/api/admin/updates/preview', dependencies=[Depends(current_admin)])
    def preview_update(count: int = Query(ge=1, le=1000000), category_id: int | None = Query(None, ge=1),
                       source: Literal['','PubMed','arXiv']='', before_id: int | None = Query(None, ge=1, le=2147483647),
                       offset: int = Query(0, ge=0, le=1000000), db=Depends(get_db)):
        try: return bulk.preview_job(db,count,category_id,source,settings.model,before_id=before_id,offset=offset)
        except ValueError as exc: raise HTTPException(422,str(exc))

    @app.post('/api/admin/updates/{job_id}/retry-preview', dependencies=[Depends(current_admin)])
    def preview_failed(job_id: int, form: RetrySelection, offset: int = Query(0, ge=0, le=500), db=Depends(get_db)):
        try: return bulk.preview_retry(db,job_id,form.article_ids,settings.model,offset)
        except LookupError as exc: raise HTTPException(404,str(exc))
        except bulk.JobConflict as exc: raise HTTPException(409,str(exc))
        except ValueError as exc: raise HTTPException(422,str(exc))

    @app.post('/api/admin/updates/{job_id}/retry', status_code=202, dependencies=[Depends(current_admin)])
    def retry_failed(job_id: int, form: RetryJobForm, db=Depends(get_db)):
        try: return bulk.job_data(db,bulk.retry_failed(db,job_id,form.article_ids,form.request_key,form.selection_token,settings.model))
        except LookupError as exc: raise HTTPException(404,str(exc))
        except bulk.JobConflict as exc: raise HTTPException(409,str(exc))
        except ValueError as exc: raise HTTPException(422,str(exc))

    @app.get('/api/admin/updates/history', dependencies=[Depends(current_admin)])
    def update_history(offset: int = Query(0, ge=0), db=Depends(get_db)):
        query = db.query(UpdateJob).order_by(UpdateJob.id.desc())
        return dict(total=query.order_by(None).count(), offset=offset,
                    results=[bulk.job_data(db, job) for job in query.offset(offset).limit(20)])

    @app.get('/api/admin/updates/{job_id}/items', dependencies=[Depends(current_admin)])
    def update_items(job_id: int, status: Literal['', 'pending', 'running', 'succeeded', 'failed', 'skipped', 'cancelled'] = '',
                     offset: int = Query(0, ge=0), db=Depends(get_db)):
        job = db.get(UpdateJob, job_id)
        if not job: raise HTTPException(404, 'Update job not found')
        query = db.query(UpdateItem).filter_by(job_id=job_id)
        if status: query = query.filter_by(status=status)
        items = query.order_by(UpdateItem.position).offset(offset).limit(50).all()
        retry_ids = set()
        if job.status not in bulk.ACTIVE and not db.query(UpdateItem).filter_by(job_id=job_id,status='running').first():
            retry_ids = {row.id for row in bulk.candidates(db).with_entities(Article.id).filter(
                Article.id.in_([item.article_id for item in items if item.status == 'failed']))}
        return dict(job=bulk.job_data(db, job), total=query.count(), offset=offset,
                    results=[dict(article_id=item.article_id, position=item.position, status=item.status,
                                  retry_eligible=item.article_id in retry_ids,
                                  attempts=item.attempts, error=item.last_error,
                                  input_tokens=item.input_tokens, output_tokens=item.output_tokens,
                                  started_at=item.started_at, finished_at=item.finished_at)
                             for item in items])

    @app.post('/api/admin/updates/{job_id}', dependencies=[Depends(current_admin)])
    def change_update(job_id: int, form: UpdateControl, db=Depends(get_db)):
        try: return bulk.job_data(db,bulk.control_job(db,job_id,form.action,settings.model))
        except LookupError as exc: raise HTTPException(404,str(exc))
        except bulk.JobConflict as exc: raise HTTPException(409,str(exc))

    @app.post('/api/admin/run', status_code=202, dependencies=[Depends(current_admin)])
    def start_run(form: RunForm, tasks: BackgroundTasks, db=Depends(get_db)):
        from pipeline import run_reserved
        from locking import pipeline_lock, AlreadyRunning
        recent = db.query(PipelineRun).filter(PipelineRun.started_at > utcnow()-timedelta(minutes=1)).first()
        if recent:
            raise HTTPException(429, 'A run was started recently. Refresh status in one minute.')
        reservation = pipeline_lock(db_store.path.with_suffix('.pipeline.lock'))
        try:
            reservation.__enter__()
        except AlreadyRunning:
            raise HTTPException(409, 'A worker is already running. Refresh status to follow it.')
        tasks.add_task(run_reserved, reservation, db_store, settings, form.fetch)
        return {'status': 'scheduled'}

    @app.get('/{page}/', response_class=HTMLResponse)
    def information(page: str, request: Request, db=Depends(get_db)):
        row, redirect = resolve_page(db, page)
        if redirect:
            return RedirectResponse('/' + row.published_slug + '/', status_code=301)
        snapshot = json.loads(row.published)
        return render(request, 'page.html', db=db, page=page, heading=snapshot['title'],
                      body_html=render_document(snapshot['document'], primary_link=page_primary_link(page)),
                      title=snapshot['title'] + ' — NeuroReadout', description=snapshot['description'],
                      noindex=page in SUPPORT_RETURN_SLUGS)

    return app

app = create_app()
