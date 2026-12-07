"""Public query and citation helpers shared by HTML, API and exports."""
from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import text, literal, Integer, Float, func
from sqlalchemy.orm import joinedload, with_expression
from database import Article
from content import citation_authors
from publication_dates import citation_year, publication_sort
from taxonomy import FACETS, FILTER_FACETS
from topics import visibility, category_match
from search import parse_search, normalize_query, identifier_condition
from search_index import SEARCH_WEIGHTS

class Filters(BaseModel):
    q: str = Field('', max_length=200)
    qv: int = Field(1, ge=1, le=2)
    keyword: str = Field('', max_length=100)
    category_id: int | None = Field(None, ge=1)
    source: Literal['', 'PubMed', 'arXiv'] = ''
    order: Literal['desc', 'asc'] = 'desc'
    sort_by: Literal['date', 'id', 'relevance'] = 'date'
    limit: int = Field(20, ge=1, le=250)
    offset: int = Field(0, ge=0, le=1000000)
    study_design: str = ''
    study_system: str = ''
    method: str = ''
    condition: str = ''

    @field_validator('q', mode='before')
    @classmethod
    def normalized_query(cls, value):
        return normalize_query(value) if isinstance(value, str) else value

    @model_validator(mode='after')
    def valid_search(self):
        parse_search(self.q, self.qv)
        return self

    @field_validator('study_design','study_system','method','condition')
    @classmethod
    def allowed_facet(cls,value,info):
        if value and value not in FACETS[FILTER_FACETS[info.field_name]]:
            raise ValueError('Unknown research filter')
        return value


    @field_validator('category_id', mode='before')
    @classmethod
    def empty_category(cls, value):
        return None if value == '' else value


def article_query(db, filters, public=True):
    query = db.query(Article).options(joinedload(Article.category))
    if public:
        query = query.filter(visibility()).options(with_expression(Article.catalog_member, literal(True)))
    parsed = parse_search(filters.q, filters.qv)
    ranked = None
    if parsed.active:
        if parsed.identifier:
            query = query.filter(identifier_condition(parsed.identifier, public=public))
        elif parsed.expression:
            if filters.sort_by == 'relevance':
                weights = ','.join(str(weight) for weight in SEARCH_WEIGHTS)
                ranked = text(f'''SELECT rowid AS article_id,
                    bm25(articles_fts,{weights}) AS search_score FROM articles_fts
                    WHERE articles_fts MATCH :search''').columns(article_id=Integer, search_score=Float).subquery()
                query = query.join(ranked, Article.id == ranked.c.article_id).params(search=parsed.expression)
            else:
                query = query.filter(Article.id.in_(text('SELECT rowid FROM articles_fts WHERE articles_fts MATCH :search'))).params(search=parsed.expression)
        else:
            query = query.filter(Article.id == -1)
    if filters.keyword:
        query = query.filter(Article.keywords.contains(filters.keyword, autoescape=True))
    if filters.category_id:
        query = query.filter(category_match(filters.category_id))
    if filters.source:
        query = query.filter(Article.source == filters.source)
    for key, field in FILTER_FACETS.items():
        value = getattr(filters, key)
        if value:
            if key == 'study_design':
                query = query.filter(text("json_extract(articles.ai_content, '$.study_design') = :facet_design")).params(facet_design=value)
            else:
                query = query.filter(text(f"EXISTS (SELECT 1 FROM json_each(articles.ai_content, '$.{field}') WHERE value = :facet_{key})")).params(**{f'facet_{key}':value})
    if ranked is not None:
        # FTS5 scores are lower for stronger matches. Relevance is always best
        # first; order only controls the date/added sorts, including old URLs.
        return query.order_by(ranked.c.search_score.asc(), Article.id.desc())
    sort = Article.id if filters.sort_by == 'id' else publication_sort(Article.publication_dates, Article.publication_date, Article.date_precision)
    sorting = sort.asc().nullslast() if filters.order == 'asc' else sort.desc().nullslast()
    return query.order_by(sorting, Article.id.asc() if filters.order == 'asc' else Article.id.desc())


def article_count(db, filters, public=True):
    """Count the same matches without BM25, loading rows or paging the result.

    Removing ORDER BY from a relevance query alone leaves its FTS join in place;
    SQLite may then probe MATCH for every public candidate. The ordinary IN
    membership query instead materializes matching IDs once. A copy preserves
    the caller's selected ordering for the actual result page.
    """
    count_filters = filters.model_copy(update={'sort_by': 'id'})
    query = article_query(db, count_filters, public=public).order_by(None)
    return query.with_entities(func.count(Article.id)).scalar()


def articles_by_ids(db, ids):
    """Hydrate only the requested page, retaining cached order and live visibility."""
    if not ids:
        return []
    rows = db.query(Article).options(joinedload(Article.category),
        with_expression(Article.catalog_member, literal(True))).filter(
            Article.id.in_(ids), visibility()).all()
    by_id = {row.id: row for row in rows}
    return [by_id[id] for id in ids if id in by_id]


def single_line(value):
    return ' '.join(str(value or '').split())


def citation(article, kind='text'):
    year = citation_year(article)
    title = single_line(article.title)
    authors = single_line(article.authors)
    author_list = citation_authors(article)
    journal = single_line(article.journal)
    url = single_line(article.url)
    doi = single_line(article.doi)
    if kind == 'ris':
        fields = [('TY', 'JOUR' if article.source == 'PubMed' else 'UNPB'), ('TI', title)]
        fields += [('AU', single_line(author['citation'])) for author in author_list]
        fields += [('JO', journal), ('PY', year), ('DO', doi), ('UR', url)]
        return '\r\n'.join(f'{key}  - {value}' for key, value in fields if value) + '\r\nER  - \r\n'
    if kind == 'bibtex':
        def escape(value):
            mapping = {'\\': r'\textbackslash{}', '{': r'\{', '}': r'\}', '&': r'\&', '%': r'\%', '_': r'\_', '#': r'\#', '$': r'\$', '^': r'\textasciicircum{}', '~': r'\textasciitilde{}'}
            return ''.join(mapping.get(c, c) for c in value)
        fields = dict(title=title, author=' and '.join(single_line(a['citation']) for a in author_list), journal=journal, year=year, doi=doi, url=url)
        return f'@article{{neuro{article.id},\n' + ',\n'.join(f'  {key} = {{{escape(value)}}}' for key, value in fields.items() if value) + '\n}\n'
    return '. '.join(v for v in [authors, f'({year})' if year else None, title, journal, 'https://doi.org/' + doi if doi else url] if v)


def csv_cell(value):
    value = '' if value is None else str(value)
    return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) or value.startswith(('\t', '\r', '\n')) else value
