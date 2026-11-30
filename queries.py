"""Public query and citation helpers shared by HTML, API and exports."""
import re
from typing import Literal
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text, literal
from sqlalchemy.orm import joinedload, with_expression
from database import Article
from content import citation_authors
from publication_dates import citation_year, publication_sort
from taxonomy import FACETS, FILTER_FACETS
from topics import visibility, category_match

class Filters(BaseModel):
    q: str = Field('', max_length=200)
    keyword: str = Field('', max_length=100)
    category_id: int | None = Field(None, ge=1)
    source: Literal['', 'PubMed', 'arXiv'] = ''
    order: Literal['desc', 'asc'] = 'desc'
    sort_by: Literal['date', 'id'] = 'date'
    limit: int = Field(20, ge=1, le=100)
    offset: int = Field(0, ge=0, le=1000000)
    study_design: str = ''
    study_system: str = ''
    method: str = ''
    condition: str = ''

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
    if filters.q.strip():
        words = re.findall(r'\w+', filters.q, flags=re.UNICODE)[:20]
        if words:
            expression = ' AND '.join('"' + word + '"' for word in words)
            query = query.filter(Article.id.in_(text('SELECT rowid FROM articles_fts WHERE articles_fts MATCH :search'))).params(search=expression)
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
    sort = publication_sort(Article.publication_dates, Article.publication_date, Article.date_precision) if filters.sort_by == 'date' else Article.id
    sorting = sort.asc().nullslast() if filters.order == 'asc' else sort.desc().nullslast()
    return query.order_by(sorting, Article.id.asc() if filters.order == 'asc' else Article.id.desc())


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
