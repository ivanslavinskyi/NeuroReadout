"""Public pagination remains discoverable; personal preferences are not canonicals."""
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from content import CONTENT_VERSION
from database import Article


@pytest.fixture
def pages(store, published_article, generated):
    with store.session() as db:
        category = db.get(Article, published_article).category_id
        db.add_all(Article(title=f'Imaging paper {i}', summary=generated['summary'],
                          slug=f'imaging-{i}', category_id=category, source='PubMed',
                          content_version=CONTENT_VERSION, ai_content=json.dumps(generated))
                   for i in range(55))
        db.commit()


@pytest.mark.parametrize('path', ['/', '/topics/imaging'])
def test_each_unfiltered_page_has_indexable_self_canonical(client, pages, path):
    response = client.get(path, params={'offset':20, 'limit':20})
    assert response.status_code == 200
    assert not response.context['noindex']
    assert response.context['canonical'] == f'http://testserver{path}?offset=20'
    assert 'Page 2' in response.context['title']
    assert 'noindex' not in response.text
    assert 'data-page-prev' in response.text and 'data-page-next' in response.text


def test_page_size_preferences_do_not_change_homepage_seo(client, pages):
    plain = client.get('/')
    client.cookies.set('neuro-page-size', '250')
    preferred = client.get('/')
    assert preferred.context['canonical'] == plain.context['canonical'] == 'http://testserver/'
    assert not preferred.context['noindex']
    assert preferred.context['filters'].limit == 250
    explicit = client.get('/?limit=25&offset=25')
    assert explicit.context['canonical'] == 'http://testserver/?limit=25&offset=25'
    assert not explicit.context['noindex']


@pytest.mark.parametrize('params', [dict(q='imaging'), dict(method='fmri'), dict(source='PubMed'),
                                  dict(sort_by='id'), dict(order='asc')])
def test_search_filters_and_other_orders_are_noindex_with_their_own_url(client, pages, params):
    response = client.get('/', params={**params, 'offset':20})
    assert response.status_code == 200
    assert response.context['noindex']
    assert 'content="noindex,follow"' in response.text
    canonical = parse_qs(urlsplit(response.context['canonical']).query)
    assert canonical == {**{k:[v] for k,v in params.items()}, 'offset':['20']}


def test_empty_search_syntax_and_tracking_do_not_pollute_canonical(client, pages):
    response = client.get('/?q=&qv=2&utm_source=reader&offset=0&limit=20')
    assert response.context['canonical'] == 'http://testserver/'
    assert not response.context['noindex']


def test_invalid_search_is_explained_in_html_but_api_keeps_json(client):
    params = {'q': '"unclosed <script>', 'qv': 2}
    response = client.get('/', params=params, headers={'Accept':'text/html'})
    assert response.status_code == 422
    assert '<h1>Check your search</h1>' in response.text
    assert 'quotation marks' in response.text
    assert '<script>' not in response.text
    assert '&lt;script&gt;' in response.text
    api = client.get('/api/articles', params=params, headers={'Accept':'text/html'})
    assert api.status_code == 422 and 'detail' in api.json()
