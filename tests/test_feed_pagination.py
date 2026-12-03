"""Public pagination stays explicit, bounded and independent of API preferences."""
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from content import CONTENT_VERSION
from database import Article


@pytest.fixture
def catalogue(store, published_article, generated):
    with store.session() as db:
        category_id = db.get(Article, published_article).category_id
        db.add_all(Article(
            title=f'Imaging pagination paper {index}', summary='Imaging findings',
            keywords='imaging', source='PubMed', source_id=f'pagination-{index}',
            slug=f'imaging-pagination-{index}', category_id=category_id,
            ai_status='ready', content_version=CONTENT_VERSION,
            ai_content=json.dumps(dict(generated, title=f'Imaging pagination paper {index}')),
        ) for index in range(260))
        db.commit()
    return category_id


def query(url):
    return parse_qs(urlsplit(url).query)


def test_page_size_250_returns_250_cards_and_api_records(client, catalogue):
    page = client.get('/?limit=250&sort_by=id&order=asc')
    assert page.status_code == 200
    assert len(page.context['articles']) == 250
    assert page.text.count('class="article-card"') == 250
    assert page.context['page_start'] == 1 and page.context['page_end'] == 250
    assert page.context['total'] == 261
    assert query(page.context['next']) == {'limit':['250'], 'offset':['250'], 'sort_by':['id'], 'order':['asc']}
    api = client.get('/api/articles?limit=250&sort_by=id&order=asc')
    assert api.status_code == 200 and len(api.json()['results']) == 250
    assert api.json()['limit'] == 250


@pytest.mark.parametrize('limit', [0, -1, 251, 10000])
@pytest.mark.parametrize('route', ['/', '/api/articles', '/topics/imaging'])
def test_invalid_page_sizes_are_rejected_before_querying(client, published_article, limit, route):
    assert client.get(route, params={'limit':limit}).status_code == 422


def test_cookie_applies_only_to_html_when_limit_is_not_explicit(client, catalogue):
    client.cookies.set('neuro-page-size', '250')
    page = client.get('/')
    assert page.status_code == 200 and len(page.context['articles']) == 250
    assert page.headers['cache-control'] == 'private, no-cache'
    assert page.context['filters'].limit == 250
    assert query(page.context['next'])['limit'] == ['250']
    topic = client.get('/topics/imaging')
    assert topic.context['filters'].limit == 250
    assert topic.headers['cache-control'] == 'private, no-cache'
    api = client.get('/api/articles')
    assert api.json()['limit'] == 20 and len(api.json()['results']) == 20
    assert api.headers['cache-control'] == 'no-cache'
    explicit = client.get('/?limit=20&source=PubMed')
    assert explicit.context['filters'].limit == 20 and len(explicit.context['articles']) == 20
    assert explicit.headers['cache-control'] == 'private, no-cache'
    assert query(explicit.context['next'])['limit'] == ['20']
    source_chip = next(item for item in explicit.context['active_filters'] if item['key'] == 'source')
    assert query(source_chip['remove_url']) == {'limit':['20']}
    assert 'neuro-page-size=' not in explicit.headers.get('set-cookie', '')


@pytest.mark.parametrize('value', ['0', '251', '-20', '20.5', 'unlimited', '1000000000'])
def test_invalid_cookie_falls_back_to_default_without_validation_error(client, value):
    client.cookies.set('neuro-page-size', value)
    page = client.get('/')
    assert page.status_code == 200
    assert page.context['filters'].limit == 20


def test_links_and_page_size_change_keep_applied_filters_and_sort(client, catalogue):
    params = dict(q='imaging', keyword='imaging', source='PubMed', method='fmri',
                  category_id=catalogue, sort_by='id', order='asc', limit=50, offset=50)
    page = client.get('/', params=params)
    assert page.status_code == 200
    expected = {key:[str(value)] for key,value in params.items()}
    assert query(page.context['prev']) == dict(expected, offset=['0'])
    assert query(page.context['next']) == dict(expected, offset=['100'])
    assert page.context['page_size_action'] == '/'
    assert page.context['page_size_fields'] == {key:value for key,value in params.items() if key not in {'limit','offset'}}
    assert page.context['page_start'] == 51 and page.context['page_end'] == 100
    changed = client.get(page.context['page_size_action'], params={**page.context['page_size_fields'], 'limit':100})
    assert changed.status_code == 200
    assert changed.context['filters'].offset == 0 and changed.context['filters'].limit == 100
    assert changed.context['page_size_fields'] == page.context['page_size_fields']


def test_topic_page_size_fields_keep_topic_route_without_hidden_override(client, catalogue):
    page = client.get('/topics/imaging?source=PubMed&method=fmri&sort_by=id&order=asc&offset=50&limit=50')
    assert page.status_code == 200
    assert page.context['page_size_action'] == '/topics/imaging'
    assert page.context['page_size_fields'] == {'source':'PubMed', 'method':'fmri', 'sort_by':'id', 'order':'asc'}
    assert urlsplit(page.context['next']).path == '/topics/imaging'
    assert 'category_id' not in query(page.context['next'])
    changed = client.get(page.context['page_size_action'], params={**page.context['page_size_fields'], 'limit':250})
    assert changed.context['filters'].category_id == catalogue
    assert changed.context['filters'].offset == 0
    assert len(changed.context['articles']) == 250


def test_custom_page_size_is_preserved_alongside_presets(client):
    page = client.get('/?limit=37')
    assert page.context['page_size_options'] == [20, 37, 50, 100, 150, 200, 250]
    assert page.context['filters'].limit == 37


def test_last_page_uses_actual_rows_and_out_of_range_redirect_keeps_preference(client, catalogue):
    client.cookies.set('neuro-page-size', '100')
    redirect = client.get('/?sort_by=id&order=asc&offset=900', follow_redirects=False)
    assert redirect.status_code == 307
    assert redirect.headers['cache-control'] == 'private, no-cache'
    assert query(redirect.headers['location']) == {'sort_by':['id'], 'order':['asc'], 'limit':['100'], 'offset':['200']}
    page = client.get(redirect.headers['location'])
    assert page.context['page_start'] == 201 and page.context['page_end'] == 261
    assert len(page.context['articles']) == 61 and page.context['next'] is None
    assert query(page.context['prev'])['limit'] == ['100']


def test_empty_results_have_zero_range_and_no_next_page(client):
    client.cookies.set('neuro-page-size', '250')
    page = client.get('/?q=does-not-exist&offset=750')
    assert page.status_code == 200
    assert page.context['filters'].offset == 0 and page.context['filters'].limit == 250
    assert page.context['page_start'] == page.context['page_end'] == 0
    assert page.context['prev'] is None and page.context['next'] is None
