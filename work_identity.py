"""Exact DOI links preserve source records; no title similarity or destructive merges."""
import re
from urllib.parse import unquote
from sqlalchemy import and_, or_, case, select, func, literal_column
from sqlalchemy.orm import aliased, object_session


def normalize_doi(value):
    value = unquote((value or '').strip()).lower()
    value = re.sub(r'^(?:https?://(?:dx\.)?doi\.org/|doi\s*:\s*)', '', value)
    # Do not strip punctuation: it can be part of a valid DOI suffix.
    return value if re.fullmatch(r'10\.\d{4,9}/\S+', value) else None


def preferred(peer, article):
    rank = lambda row: case((row.source == 'PubMed', 0), else_=1)
    return or_(rank(peer) < rank(article), and_(rank(peer) == rank(article), peer.id < article.id))


def base_public(row):
    from content import CONTENT_VERSION
    return and_(row.is_hidden.is_(False), row.duplicate_of.is_(None),
                row.content_version >= CONTENT_VERSION, row.ai_content.is_not(None), row.ai_content != '',
                func.json_extract(func.coalesce(row.topic_override, row.ai_content), literal_column("'$.topic_status'")) == 'matched')


def unambiguous_doi():
    # Sources sometimes attach one DOI to distinct papers. Multiple canonical
    # identifiers within a source make the whole DOI group unsafe to collapse.
    from database import Article
    peer = aliased(Article)
    return ~select(peer.source).where(peer.doi_key == Article.doi_key,
        peer.duplicate_of.is_(None)).group_by(peer.source).having(func.count() > 1).correlate(Article).exists()


def public_representative():
    from database import Article
    peer = aliased(Article)
    return or_(Article.doi_key.is_(None), ~unambiguous_doi(), ~select(peer.id).where(peer.doi_key == Article.doi_key,
        peer.source != Article.source, preferred(peer, Article), base_public(peer)).correlate(Article).exists())


def generation_representative():
    """Wait for a viable preferred version; allow fallback after failures or hiding."""
    from database import Article
    from content import CONTENT_VERSION
    peer = aliased(Article)
    generated = and_(peer.content_version >= CONTENT_VERSION, peer.ai_content.is_not(None), peer.ai_content != '')
    pending = and_(peer.attempts < 3, peer.ai_status.in_(['pending', 'failed']),
                   or_(peer.manual_edit.is_(False), peer.regenerate_requested.is_(True)),
                   func.length(func.trim(func.coalesce(peer.abstract, ''))) > 0)
    return or_(Article.regenerate_requested.is_(True), ~unambiguous_doi(), ~select(peer.id).where(peer.doi_key == Article.doi_key,
        peer.source != Article.source, preferred(peer, Article), peer.is_hidden.is_(False),
        peer.duplicate_of.is_(None), or_(generated, pending)).correlate(Article).exists())


def can_generate(db, article):
    from database import Article
    return not article.doi_key or db.query(Article.id).filter(Article.id == article.id, generation_representative()).first() is not None


def is_representative(article):
    if not getattr(article, 'doi_key', None):
        return True
    if getattr(article, 'catalog_member', None) is True:
        return True
    db = object_session(article)
    if db is None:
        return True  # Detached exports must select through the public query first.
    from database import Article
    return db.query(Article.id).filter(Article.id == article.id, public_representative()).first() is not None


def related_versions(db, article):
    from database import Article
    if not article.doi_key:
        return []
    return db.query(Article).filter(Article.doi_key == article.doi_key, Article.id != article.id,
        Article.is_hidden.is_(False), Article.duplicate_of.is_(None)).order_by(Article.id).all()
