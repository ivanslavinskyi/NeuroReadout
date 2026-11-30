import json
import xml.etree.ElementTree as ET
from types import SimpleNamespace
import pytest
from database import Article, Category
from content import content_for, ArticleContent, RESEARCH_FIELDS, SCHEMA, CONTENT_VERSION
from conftest import mock_client
from summarize_articles import generate_content, InvalidSummaryError
from source_queries import source_query, TOPIC_QUERIES
from topic_colors import topic_styles
from tools.update_topic_queries import update_queries
from init_db import INITIAL


@pytest.mark.parametrize('field,value', [('primary_outcome', 'Memory score'), ('follow_up', 'Six weeks')])
def test_article_renders_new_facts_without_older_fields(client, store, article, generated, field, value):
    generated.update({key: None for key in RESEARCH_FIELDS})
    generated[field] = value
    with store.session() as db:
        row = db.get(Article, article)
        row.ai_content = json.dumps(generated); row.content_version = 3
        db.commit()
    page = client.get(f'/articles/{article}-imaging-and-cognition')
    assert page.status_code == 200 and value in page.text


def test_csv_preserves_all_research_fields_arrays_and_current_version(published_article, client, store, article, generated):
    import csv
    import io
    with store.session() as db:
        row = db.get(Article, article)
        row.ai_content = json.dumps(generated)
        db.commit()
    response = client.get('/api/export/csv?method=fmri')
    row = next(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'))))
    for key in RESEARCH_FIELDS:
        assert row[key] == (generated[key] or '')
    assert json.loads(row['methods']) == ['fmri']
    assert row['content_version'] == str(CONTENT_VERSION)


def test_new_contract_is_one_call_and_legacy_remains_readable(generated):
    client = mock_client(generated)
    result, _ = generate_content('Study', 'Abstract', client)
    client.chat.completions.create.assert_called_once()
    assert result.sample_size == '40 adults'
    assert set(RESEARCH_FIELDS).issubset(SCHEMA['required'])
    old = {k:v for k,v in generated.items() if k not in RESEARCH_FIELDS}
    article = SimpleNamespace(ai_content=json.dumps(old))
    assert all(content_for(article)[k] is None for k in RESEARCH_FIELDS)
    assert ArticleContent.model_validate(old).sample_size is None
    with pytest.raises(InvalidSummaryError): generate_content('Study', 'Abstract', mock_client(old))


def test_rss_filters_visibility_xml_and_stable_identity(published_article, client,store,article):
    with store.session() as db:
        row=db.get(Article,article); row.summary='<script>alert(1)</script> & result\x01'
        row.ai_content=json.dumps(dict(json.loads(row.ai_content),summary=row.summary));db.commit()
    response=client.get('/rss.xml?q=cognition&offset=100&order=asc')
    assert response.status_code==200 and 'application/rss+xml' in response.headers['content-type']
    root=ET.fromstring(response.content);item=root.find('channel/item')
    assert item.findtext('title')=='Imaging and cognition'
    assert item.findtext('guid')==f'http://testserver/articles/{article}'
    assert '&lt;script&gt;' in item.findtext('description') and '<script>' not in item.findtext('description')
    assert 'offset' not in root.find('channel/{http://www.w3.org/2005/Atom}link').attrib['href']
    assert ET.fromstring(client.get('/rss.xml?source=arXiv').content).find('channel/item') is None
    with store.session() as db:db.get(Article,article).is_hidden=True;db.commit()
    assert ET.fromstring(client.get('/rss.xml').content).find('channel/item') is None


def test_rss_is_bounded_and_skips_empty_summaries(client,store,generated):
    with store.session() as db:
        db.add_all([Article(title=f'Paper {i}',summary='Ready' if i<60 else '',slug=f'paper-{i}',content_version=CONTENT_VERSION,ai_content=json.dumps(dict(generated,title=f'Paper {i}',summary='Ready' if i<60 else ''))) for i in range(65)]);db.commit()
    root=ET.fromstring(client.get('/rss.xml?limit=100').content)
    assert len(root.findall('channel/item'))==50
    assert root.findtext('channel/item/title')=='Paper 59'


def test_comparison_is_bounded_visible_and_reads_stored_fields(published_article, client,store,article,generated):
    with store.session() as db:
        row=db.get(Article,article);row.ai_content=json.dumps(generated)
        other=Article(title='Unavailable paper',summary='Secret',slug='hidden',is_hidden=True);db.add(other);db.commit();hidden=other.id
    response=client.get(f'/compare/?ids={article},{hidden}')
    assert response.status_code==200 and '40 adults' in response.text
    assert 'Unavailable paper' not in response.text and 'selected paper(s) are unavailable' in response.text
    assert 'noindex,follow' in response.text
    assert client.get('/compare/?ids=1,2,3,4,5').status_code==422
    assert client.get('/compare/?ids=javascript:alert(1)').status_code==422
    assert client.get('/searches/').status_code==200


def test_structured_fields_edit_and_rollback(admin,store,article,generated):
    before=admin.get(f'/api/admin/articles/{article}').json()
    response=admin.put(f'/api/admin/articles/{article}',json={'revision':before['revision'],'content':generated})
    assert response.status_code==200 and response.json()['content']['sample_size']=='40 adults'
    rollback=admin.post(f'/api/admin/articles/{article}/action',json={'revision':response.json()['revision'],'action':'rollback'})
    assert rollback.status_code==200 and rollback.json()['content']['sample_size'] is None


def test_topic_color_is_used_and_validated(published_article, admin,client,store,article):
    topic=admin.get('/api/admin/categories').json()[0]
    payload={k:topic[k] for k in ('revision','name','display_name','search_queries','color','is_active')}
    payload['color']='#000000'
    assert admin.put(f"/api/admin/categories/{topic['id']}",json=payload).status_code==200
    css=client.get('/topic-colors.css')
    assert f".topic-label.topic-{topic['id']}" in css.text and 'color: #ffffff' in css.text
    assert f"topic-{topic['id']}" in client.get('/').text
    payload['color']='red; background:url(https://evil.example)'
    assert admin.put(f"/api/admin/categories/{topic['id']}",json=payload).status_code==422
    assert 'color: #000000' in topic_styles([SimpleNamespace(id=1,color='#ffffff')])


def test_source_phrases_and_explicit_query_upgrade(store):
    assert source_query('PubMed','amyotrophic lateral sclerosis')=='"amyotrophic lateral sclerosis"[Title/Abstract]'
    assert source_query('arXiv','brain imaging')=='(ti:"brain imaging" OR abs:"brain imaging")'
    assert source_query('PubMed','glioma[Title] OR glioblastoma[Title]')=='glioma[Title] OR glioblastoma[Title]'
    assert source_query('arXiv','ti:glioma AND abs:brain')=='ti:glioma AND abs:brain'
    with store.session() as db:
        for name,display,query,color in INITIAL:db.add(Category(name=name,display_name=display,search_queries=query,color=color))
        db.commit()
        db.query(Category).filter_by(name='epilepsy').one().search_queries='custom epilepsy query';db.commit()
    assert len(update_queries(store))==3
    assert not (store.path.parent/'query-backups').exists()
    assert len(update_queries(store,True))==3 and update_queries(store,True)==[]
    with store.session() as db:
        assert db.query(Category).filter_by(name='epilepsy').one().search_queries=='custom epilepsy query'
        assert db.query(Category).filter_by(name='glioma').one().search_queries==TOPIC_QUERIES['glioma']
