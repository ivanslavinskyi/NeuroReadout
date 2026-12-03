"""Bounded public search grammar, exact identities and escaped-by-template segments."""
from dataclasses import dataclass
import json
import re
import secrets
import unicodedata
from urllib.parse import unquote, urlsplit

from sqlalchemy import and_, or_, select, table, column, text, literal_column, func, bindparam
from sqlalchemy.orm import aliased

from database import Article
from search_index import SEARCH_COLUMNS
from topics import visibility
from work_identity import base_public, normalize_doi, unambiguous_doi

MAX_QUERY_CHARS = 200
MAX_TERMS = 20
MAX_PRESENTATIONS = 250
SNIPPET_TOKENS = 32
SOURCE_LABELS = {'original_title': 'Original title', 'abstract': 'Abstract',
                 'keywords': 'Keywords', 'authors': 'Authors', 'journal': 'Journal'}


@dataclass(frozen=True)
class Identifier:
    kind: str
    value: str
    source: str | None = None

    @property
    def label(self):
        prefix = 'DOI' if self.kind == 'doi' else ('PMID' if self.source == 'PubMed' else 'arXiv ID')
        return f'{prefix}: {self.value}'


@dataclass(frozen=True)
class ParsedSearch:
    value: str
    expression: str | None = None
    identifier: Identifier | None = None

    @property
    def active(self):
        return bool(self.value.strip())


def normalize_query(value):
    value = unicodedata.normalize('NFC', value)
    if len(value) > MAX_QUERY_CHARS:
        raise ValueError('Search is limited to 200 characters.')
    if any(unicodedata.category(char) == 'Cs' or char == '\x00' for char in value):
        raise ValueError('Search contains an invalid character.')
    return value


def _arxiv(value):
    match = re.fullmatch(r'(?:(?:[0-9]{4}\.[0-9]{4,5})|(?:[a-z][a-z.\-]*/[0-9]{7}))(?:v[0-9]+)?', value, re.I)
    return re.sub(r'v[0-9]+$', '', value, flags=re.I) if match else None


def identify(value):
    """Recognize complete source identities, never fetch a supplied URL."""
    value = value.strip()
    try:
        parts = urlsplit(value)
    except ValueError:
        parts = None
    if parts and parts.scheme.lower() in ('https', 'http') and not parts.username and not parts.password:
        host = (parts.hostname or '').lower()
        path = unquote(parts.path)
        if host in ('doi.org', 'dx.doi.org'):
            doi = normalize_doi(path.lstrip('/'))
            return Identifier('doi', doi) if doi else None
        if host in ('pubmed.ncbi.nlm.nih.gov', 'www.ncbi.nlm.nih.gov'):
            match = re.fullmatch(r'/(?:pubmed/)?([0-9]{1,10})/?', path)
            if match and int(match[1]):
                return Identifier('source', str(int(match[1])), 'PubMed')
        if host in ('arxiv.org', 'www.arxiv.org', 'export.arxiv.org'):
            match = re.fullmatch(r'/(?:abs|pdf)/(.+?)(?:\.pdf)?/?', path)
            identity = _arxiv(match[1]) if match else None
            if identity:
                return Identifier('source', identity, 'arXiv')
        return None
    doi = normalize_doi(value)
    if doi:
        return Identifier('doi', doi)
    pmid = re.fullmatch(r'(?:(?:pmid|pubmed)\s*:\s*)?([0-9]{1,10})', value, re.I)
    if pmid and int(pmid[1]):
        return Identifier('source', str(int(pmid[1])), 'PubMed')
    identity = _arxiv(re.sub(r'^arxiv\s*:\s*', '', value, flags=re.I))
    return Identifier('source', identity, 'arXiv') if identity else None


def _words(value):
    # Match unicode61's letter/number/private-use token categories. NFC is applied
    # first; punctuation including underscores separates words, never operators.
    words, current = [], []
    for char in value:
        category = unicodedata.category(char)
        if category[0] in ('L', 'N') or category == 'Co':
            current.append(char)
        elif current:
            words.append(''.join(current)); current = []
    if current:
        words.append(''.join(current))
    return words


def parse_search(value, version=1):
    value = normalize_query(value)
    if version not in (1, 2):
        raise ValueError('Unsupported search syntax version.')
    identity = identify(value)
    if identity:
        return ParsedSearch(value, identifier=identity)
    if version == 1:
        words = re.findall(r'\w+', value, flags=re.UNICODE)[:MAX_TERMS]
        expression = ' AND '.join('"' + word + '"' for word in words)
        return ParsedSearch(value, expression or None)
    if '*' in value:
        raise ValueError('Prefix searches are not supported. Enter a complete word.')
    if value.count('"') % 2:
        raise ValueError('Close the quotation marks around the search phrase.')
    clauses, count = [], 0
    for index, chunk in enumerate(value.split('"')):
        words = _words(chunk)
        count += len(words)
        if count > MAX_TERMS:
            raise ValueError('Search is limited to 20 words, including words inside phrases.')
        if index % 2:
            if not words:
                raise ValueError('A quoted phrase must contain at least one word.')
            clauses.append('"' + ' '.join(words) + '"')
        else:
            if any(word in ('AND', 'OR', 'NOT', 'NEAR') for word in words):
                raise ValueError('Boolean operators are not supported. Use words or quoted phrases.')
            clauses.extend('"' + word + '"' for word in words)
    return ParsedSearch(value, ' AND '.join(clauses) or None)


def _identity_condition(row, identifier):
    if identifier.kind == 'doi':
        return row.doi_key == identifier.value
    source_id = (func.lower(row.source_id) == identifier.value.lower()
                 if identifier.source == 'arXiv' else row.source_id == identifier.value)
    return and_(row.source == identifier.source, source_id)


def identifier_condition(identifier, public=True):
    exact = _identity_condition(Article, identifier)
    if not public or identifier.kind == 'doi':
        return exact
    # A visible source version may point to its preferred DOI representative.
    # Hidden, legacy and duplicate records must never disclose a visible peer.
    peer = aliased(Article)
    peer_dois = select(peer.doi_key).where(_identity_condition(peer, identifier),
        base_public(peer), peer.doi_key.is_not(None)).correlate(None)
    return or_(exact, and_(unambiguous_doi(), Article.doi_key.in_(peer_dois)))


def plain_segments(value):
    return [{'text': value, 'matched': False}] if value else []


def _segments(value, start, end):
    """Parse only our delimiters; never interpret the underlying text as HTML."""
    result, position, matched = [], 0, False
    while position < len(value):
        opening, closing = value.find(start, position), value.find(end, position)
        indices = [index for index in (opening, closing) if index >= 0]
        next_index = min(indices) if indices else len(value)
        if next_index > position:
            result.append({'text': value[position:next_index], 'matched': matched})
        if next_index == len(value):
            break
        is_opening = next_index == opening
        if is_opening == matched:
            return None
        matched = is_opening
        position = next_index + len(start if is_opening else end)
    return None if matched else result


def _has_match(segments):
    return any(segment['matched'] for segment in segments or [])


def _matched_words(segments):
    # Only used to avoid repeating an already visible match in a second excerpt;
    # FTS, not this normalization, determines inclusion and highlight positions.
    result = set()
    for segment in segments:
        if segment['matched']:
            value = ''.join(char for char in unicodedata.normalize('NFD', segment['text'])
                            if unicodedata.category(char) != 'Mn').casefold()
            result.update(_words(value))
    return result


def _bounded_snippet(segments, limit=480):
    """The token budget alone does not bound a single unusually long token."""
    size = sum(len(segment['text']) for segment in segments)
    if size <= limit:
        return segments
    position, match_start = 0, 0
    for segment in segments:
        if segment['matched']:
            match_start = position
            break
        position += len(segment['text'])
    start = max(0, match_start - 100)
    stop, position, result = min(size, start + limit - 2), 0, []
    if start:
        result.append({'text': '…', 'matched': False})
    for segment in segments:
        end = position + len(segment['text'])
        if position < stop and end > start:
            result.append({'text': segment['text'][max(0, start-position):stop-position],
                           'matched': segment['matched']})
        position = end
    if stop < size:
        result.append({'text': '…', 'matched': False})
    return result


def search_presentations(db, articles, filters):
    """Return public SSR presentation segments in one batch, at most 250 records.

    Result keys: title/summary segment lists; optional snippet {label, segments};
    optional identifier label. Plain article payloads are never modified here.
    """
    articles = list(articles)
    if len(articles) > MAX_PRESENTATIONS:
        raise ValueError('Search presentation is limited to the current 250-record page.')
    parsed = parse_search(filters.q, filters.qv)
    if not articles or not parsed.active:
        return {}
    by_id = {article.id: article for article in articles}
    expected, display = {}, {}
    for article in articles:
        data = json.loads(article.ai_content or '{}')
        expected[article.id] = dict(zip(SEARCH_COLUMNS, (
            article.title or '', data.get('title') or '', article.abstract or '',
            article.summary or '', article.keywords or '', article.authors or '', article.journal or '')))
        display[article.id] = {'title': data.get('title', article.title) or '',
                               'summary': data.get('summary', article.summary) or ''}
    public_ids = select(Article.id).where(visibility(), Article.id.in_(by_id))
    if parsed.identifier:
        rows = db.execute(public_ids.where(identifier_condition(parsed.identifier))).scalars()
        return {id: dict(title=plain_segments(display[id]['title']),
            summary=plain_segments(display[id]['summary']), snippet=None,
            identifier=parsed.identifier.label) for id in rows}
    if not parsed.expression:
        return {}

    # Delimiters cannot already occur in any source text on this page. The suffix
    # also makes collision handling deterministic under a mocked random source.
    token, suffix = secrets.token_hex(16), 0
    source_values = [value for fields in expected.values() for value in fields.values()]
    while True:
        start, end = f'\ue000{token}:{suffix}:s\ue001', f'\ue000{token}:{suffix}:e\ue001'
        if not any(start in value or end in value for value in source_values):
            break
        suffix += 1
    fts = table('articles_fts', column('rowid'))
    fields = [fts.c.rowid]
    for index, field in enumerate(SEARCH_COLUMNS):
        fields.append(func.highlight(literal_column('articles_fts'), index,
            bindparam('start'), bindparam('end')).label(field))
        if field in SOURCE_LABELS:
            fields.append(func.snippet(literal_column('articles_fts'), index,
                bindparam('start'), bindparam('end'), ' … ', SNIPPET_TOKENS).label(field + '_snippet'))
    statement = select(*fields).select_from(fts).where(
        text('articles_fts MATCH :search'), fts.c.rowid.in_(public_ids))
    result = {}
    for row in db.execute(statement, {'search': parsed.expression, 'start': start, 'end': end}).mappings():
        id = row['rowid']
        highlighted = {}
        for field in SEARCH_COLUMNS:
            segments = _segments(row[field], start, end)
            original = expected[id][field]
            # A concurrent edit cannot substitute another string into the card.
            highlighted[field] = (segments if segments is not None and
                ''.join(segment['text'] for segment in segments) == original else plain_segments(original))
        title_field = 'generated_title' if expected[id]['generated_title'] else 'original_title'
        title = highlighted[title_field]
        summary = highlighted['summary']
        if ''.join(part['text'] for part in title) != display[id]['title']:
            title = plain_segments(display[id]['title'])
        if ''.join(part['text'] for part in summary) != display[id]['summary']:
            summary = plain_segments(display[id]['summary'])
        snippet = None
        visible_words = _matched_words(title + summary)
        # Bibliographic matches are particularly easy to miss in a title/summary.
        for field in ('authors', 'journal', 'original_title', 'abstract', 'keywords'):
            if not _has_match(highlighted[field]):
                continue
            if not (_matched_words(highlighted[field]) - visible_words):
                continue
            if field == 'original_title' and expected[id][field] == display[id]['title']:
                continue
            parts = _segments(row[field + '_snippet'], start, end)
            if parts and _has_match(parts):
                snippet = {'label': SOURCE_LABELS[field], 'segments': _bounded_snippet(parts)}
                break
        result[id] = dict(title=title, summary=summary, snippet=snippet, identifier=None)
    return result
