"""Search previews and separate identities for a page and its source paper."""
import re


_STATUSES = {
    'retracted': ('Retracted', 'Retracted publication.', r'retracted\b'),
    'correction': ('Correction', 'Correction notice.', r'(?:correction|corrigendum|erratum)\b'),
    'retraction notice': ('Retraction notice', 'Retraction notice.', r'(?:retraction(?: notice)?|notice of retraction)\b'),
    'preprint': ('Preprint', 'Preprint.', r'preprint\b'),
}


def status_aware_metadata(title, description, status):
    """Reflect known source status without changing stored model content.

    Only an explicit source status can add a label. Existing introductory labels,
    including ``This erratum ...``, need no duplicate prefix.
    """
    rule = _STATUSES.get(status)
    if not rule:
        return title, description
    label, sentence, pattern = rule
    if not re.match(r'\s*' + pattern, title, re.I):
        title = label + ': ' + title
    if not re.match(r'\s*(?:(?:this|a|an)\s+)?' + pattern, description, re.I):
        description = sentence + ' ' + description
    return title, description


def article_seo(article, site_url, *, data=None):
    """Return render kwargs: title, description and a JSON-LD entity graph.

    Research authors, scientific titles and publication dates describe only the
    original paper. The local WebPage carries the generated search preview.
    No generation or source-fetching happens during rendering.
    """
    from content import citation_authors, path_for, public_article

    data = public_article(article) if data is None else data
    canonical = site_url.rstrip('/') + path_for(article)
    title, description = status_aware_metadata(data['seo_title'], data['seo_description'], article.source_status)
    source_id = canonical + '#original-publication'
    page = {
        '@type': 'WebPage', '@id': canonical + '#webpage', 'url': canonical,
        'name': title, 'description': description, 'inLanguage': 'en',
        'mainEntity': {'@id': source_id},
        'isPartOf': {'@type': 'WebSite', 'name': 'NeuroReadout', 'url': site_url.rstrip('/') + '/'},
    }
    original = {
        '@type': 'ScholarlyArticle', '@id': source_id,
        'name': article.title, 'headline': article.title,
    }
    if data.get('url'):
        original['url'] = data['url']
    if article.doi:
        original['identifier'] = article.doi
    if data.get('exact_publication_date'):
        original['datePublished'] = data['exact_publication_date']
    if article.authors:
        original['author'] = [{'@type': author['type'], 'name': author['name']}
                              for author in citation_authors(article)]
    if article.journal:
        original['isPartOf'] = {'@type': 'Periodical', 'name': article.journal}
    if article.source_status in _STATUSES:
        original['creativeWorkStatus'] = _STATUSES[article.source_status][0]
    return dict(title=title, description=description,
                structured={'@context': 'https://schema.org', '@graph': [page, original]})
