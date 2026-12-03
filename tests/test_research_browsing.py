import html
import json
import re
from urllib.parse import parse_qs, urlsplit

from database import Article
from content import CONTENT_VERSION


def removal_url(page, field):
    return html.unescape(re.search(r'data-filter="' + field + r'" href="([^"]+)"', page).group(1))


def test_removing_one_filter_preserves_others_and_resets_pagination(client, store, generated):
    with store.session() as db:
        db.add_all(Article(title=f'Imaging paper {i}', summary='Imaging findings', keywords='imaging',
                           source='PubMed', content_version=CONTENT_VERSION, ai_content=json.dumps(generated)) for i in range(21))
        db.commit()
    response = client.get('/?q=imaging&keyword=imaging&source=PubMed&method=fmri&sort_by=id&order=asc&limit=10&offset=10')
    assert response.status_code == 200
    url = removal_url(response.text, 'method')
    assert urlsplit(url).path == '/'
    assert parse_qs(urlsplit(url).query) == {'q':['imaging'], 'keyword':['imaging'], 'source':['PubMed'], 'sort_by':['id'], 'order':['asc'], 'limit':['10']}
    assert 'Clear all filters' in response.text
    assert 'name="keyword" value="imaging"' in response.text
    assert 'type="hidden" name="limit" value="10"' in response.text
    assert 'data-filter=' not in client.get('/').text


def test_topic_chip_leaves_topic_route_but_other_chips_keep_it(client, published_article):
    page = client.get('/topics/imaging?source=PubMed&method=fmri&order=asc').text
    topic_url = removal_url(page, 'category_id')
    assert urlsplit(topic_url).path == '/'
    assert parse_qs(urlsplit(topic_url).query) == {'source':['PubMed'], 'method':['fmri'], 'order':['asc'], 'limit':['20']}
    method_url = removal_url(page, 'method')
    assert urlsplit(method_url).path == '/topics/imaging'
    assert parse_qs(urlsplit(method_url).query) == {'source':['PubMed'], 'order':['asc'], 'limit':['20']}
    assert 'Topic: Brain imaging' in page


def test_filter_labels_are_escaped_and_remain_removable_when_empty(client):
    value = '<img src=x onerror=alert(1)>'
    page = client.get('/', params={'q':value,'category_id':99999,'keyword':'A&B'}).text
    assert '<img src=x' not in page and '&lt;img' in page
    assert 'Topic #99999' in page
    assert 'No papers found' in page
    assert parse_qs(urlsplit(removal_url(page,'category_id')).query)['q'] == [value]
    assert parse_qs(urlsplit(removal_url(page,'q')).query)['keyword'] == ['A&B']


def test_comparison_has_same_rows_for_all_papers_and_explicit_headers(client, store, published_article, generated):
    with store.session() as db:
        second = Article(title='Mouse study', source='arXiv', content_version=CONTENT_VERSION,
                         ai_content=json.dumps(dict(generated,title='Mouse study',sample_size='24 mice',comparator='Control mice',methods=[])))
        db.add(second); db.commit(); second_id = second.id
    page = client.get(f'/compare/?ids={second_id},{published_article}').text
    assert 'data-papers="2"' in page
    assert page.index(f'id="comparison-column-{second_id}"') < page.index(f'id="comparison-column-{published_article}"')
    rows = dict(re.findall(r'<tr data-characteristic="([^"]+)">(.*?)</tr>',page,re.S))
    assert len(rows) == 14
    for key, row in rows.items():
        cells = re.findall(r'<td headers="([^"]+)">(.*?)</td>',row,re.S)
        assert len(cells) == 2
        for (headers,_), id in zip(cells,[second_id,published_article]):
            assert headers == f'comparison-column-{id} comparison-row-{key}'
        assert f'scope="row" id="comparison-row-{key}"' in row
    assert rows['sample_size'].index('24 mice') < rows['sample_size'].index('40 adults')
    assert 'Control mice' in rows['comparator'] and 'Not available in this summary' in rows['comparator']
    assert 'Not specified in this summary' in rows['methods'] and 'fMRI' in rows['methods']
    assert 'tabindex="0"' in page and 'role="region"' in page


def test_unavailable_comparison_papers_can_be_removed_without_exposing_content(client, store, published_article):
    with store.session() as db:
        hidden = Article(title='Private hidden title', is_hidden=True); db.add(hidden); db.commit(); hidden_id=hidden.id
    page = client.get(f'/compare/?ids={published_article},{hidden_id}').text
    assert 'Private hidden title' not in page
    assert f'data-id="{hidden_id}" data-unavailable="true"' in page
    assert f'Remove unavailable paper #{hidden_id}' in page
    assert 'data-papers="1"' in page
