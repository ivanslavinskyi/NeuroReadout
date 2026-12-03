"""Canonical URLs describe public GET parameters, never browser preferences."""
from urllib.parse import urlencode

from taxonomy import FILTER_FACETS


def feed_metadata(path, filters, query_params, site_url, title, *, topic=None):
    # Cookies may change the number of cards, but must not change the indexing
    # policy or canonical of the same URL. Pagination links include their size.
    page_size = filters.limit if 'limit' in query_params else 20
    params = filters.model_dump(exclude_defaults=True, exclude_none=True)
    if topic:
        params.pop('category_id', None)
    if not filters.q:
        params.pop('qv', None)
    params.pop('limit', None)
    if page_size != 20:
        params['limit'] = page_size
    filtered = bool(filters.q or filters.keyword or filters.source
                    or filters.category_id and not topic
                    or any(getattr(filters, key) for key in FILTER_FACETS)
                    or filters.order != 'desc' or filters.sort_by != 'date')
    canonical = site_url + path + ('?' + urlencode(sorted(params.items())) if params else '')
    if filters.offset:
        title += f' — Page {filters.offset // page_size + 1}'
    return dict(title=title, canonical=canonical, noindex=filtered)
