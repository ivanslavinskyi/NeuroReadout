import json
from unittest.mock import Mock
from dataclasses import replace
import pytest
from sqlalchemy import text
from database import Article, PipelineRun
from locking import pipeline_lock
from summarize_articles import summarize_batch
from conftest import mock_client

def test_generated_headline_is_searchable(published_article, admin, article, generated):
    generated['title']='Xenografttractography insight'
    row=admin.get(f'/api/admin/articles/{article}').json()
    assert admin.put(f'/api/admin/articles/{article}',json={'revision':row['revision'],'content':generated}).status_code==200
    assert admin.get('/api/articles?q=Xenografttractography').json()['total']==1

def test_automatic_metadata_without_input_change_avoids_generation(admin, article, store):
    with store.session() as db:
        row=db.get(Article,article); row.manual_metadata=True
        row.source_record=json.dumps({'title':row.title,'abstract':row.abstract,'authors':row.authors,'url':row.url,'journal':'Updated journal'})
        db.commit()
    row=admin.get(f'/api/admin/articles/{article}').json()
    result=admin.post(f'/api/admin/articles/{article}/action',json={'revision':row['revision'],'action':'automatic_metadata'})
    assert result.status_code==200 and result.json()['ai_status']=='ready'

def test_provider_outage_does_not_exhaust_article_attempts(store,article,generated):
    import httpx2 as httpx
    from openai import AuthenticationError
    with store.session() as db:
        row=db.get(Article,article); row.ai_status='pending'; db.commit()
    client=mock_client(generated)
    client.chat.completions.create.side_effect=AuthenticationError('Unavailable',response=httpx.Response(401,request=httpx.Request('POST','https://api.openai.com')),body={})
    for _ in range(4): assert summarize_batch(store,client=client)['error']=='AuthenticationError'
    with store.session() as db:
        row=db.get(Article,article)
        assert row.attempts==0 and row.ai_status=='pending'

def test_busy_worker_rejected_before_acceptance(admin,store):
    with pipeline_lock(store.path.with_suffix('.pipeline.lock')):
        assert admin.post('/api/admin/run',json={'fetch':False}).status_code==409

def test_admin_counts_reconcile_with_duplicate_aliases(admin,store,article):
    with store.session() as db:
        db.add(Article(title='Alias',duplicate_of=article,ai_status='ready')); db.commit()
    stats=admin.get('/api/admin/stats').json()
    assert stats['total']==sum(stats['statuses'].values())

def test_rollback_clears_error(admin,store,article,generated):
    with store.session() as db:
        row=db.get(Article,article); row.previous_content=json.dumps(generated); row.last_error='InvalidSummaryError'; db.commit()
    row=admin.get(f'/api/admin/articles/{article}').json()
    result=admin.post(f'/api/admin/articles/{article}/action',json={'revision':row['revision'],'action':'rollback'})
    assert result.status_code==200 and result.json()['last_error'] is None

def test_filter_variants_are_noindex(client):
    assert 'content="noindex,follow"' in client.get('/?sort_by=id').text

def test_chunked_admin_request_is_bounded(client):
    response=client.post('/api/admin/login',content=iter([b'x'*70000,b'x'*70000]),headers={'content-type':'application/json'})
    assert response.status_code==413

def test_fixed_collection_window_and_query_failure_isolation(store,monkeypatch):
    from collectors import collect_queries
    from database import Category,SourceCursor
    from datetime import datetime,timedelta
    first=datetime(2026,11,1)
    monkeypatch.setattr('collectors.utcnow',lambda:first)
    with store.session() as db:
        db.add(Category(name='test',display_name='Test',search_queries='broken,working'));db.commit()
    seen=[]
    def fetch(db,http,q,category,limit,since,until,offset):
        if q=='broken':raise ValueError('Bad query')
        seen.append((since,until,offset))
        return {'new':0,'processed':1,'offset':offset+1,'complete':offset>0}
    http=Mock()
    result=collect_queries(store,'PubMed',1,fetch,http)
    assert len(result['errors'])==1 and result['backlog_queries']==1
    monkeypatch.setattr('collectors.utcnow',lambda:first+timedelta(days=10))
    result=collect_queries(store,'PubMed',1,fetch,http)
    assert seen[1][1]==first and seen[1][2]==1
    assert result['backlog_queries']==0
    with store.session() as db:
        good=db.query(SourceCursor).filter(SourceCursor.window_end.is_(None)).one()
        assert good.checked_at==first,'Completion skipped the ten-day backlog window'

def test_v2_upgrade_preserves_manual_content_and_index(store,article,generated):
    with store.session() as db:
        row=db.get(Article,article);row.ai_content=json.dumps(generated);row.summary=generated['summary'];row.manual_edit=True;row.is_hidden=True;row.revision=19;db.commit()
    with store.engine.begin() as db:
        db.exec_driver_sql('ALTER TABLE source_cursors DROP COLUMN window_end')
        db.exec_driver_sql('DROP VIEW article_search_content')
        db.exec_driver_sql('PRAGMA user_version=2')
    store.migrate();store.migrate();store.check()
    with store.session() as db:
        row=db.get(Article,article)
        assert row.manual_edit and row.is_hidden and row.revision==19 and json.loads(row.ai_content)==generated
    with store.engine.connect() as db:
        assert db.exec_driver_sql("SELECT count(*) FROM articles_fts WHERE articles_fts MATCH 'adults'").scalar()==1
        assert db.exec_driver_sql('PRAGMA quick_check').scalar()=='ok'

def test_monitor_detects_provider_failure_even_when_sources_work(store,article,tmp_path):
    from tools.check_status import check_status
    from timeutils import utcnow
    with store.session() as db:
        db.get(Article,article).ai_status='pending'
        db.add(PipelineRun(status='partial',finished_at=utcnow(),detail=json.dumps({'PubMed':{'errors':[]},'arXiv':{'errors':[]},'ai':{'error':'AuthenticationError'}})))
        db.commit()
    from sitemap import build_sitemaps
    from config import Settings
    build_sitemaps(store, replace(Settings.from_env(), sitemap_dir=tmp_path/'maps'))
    status=check_status(store)
    assert not status['healthy'] and status['reasons']==['AI processing is stale or failing']

def test_monitor_does_not_count_source_query_errors_as_success(store,tmp_path):
    from tools.check_status import check_status
    from timeutils import utcnow
    with store.session() as db:
        db.add(PipelineRun(status='partial',finished_at=utcnow(),detail=json.dumps({'PubMed':{'errors':[{'error':'HTTPError'}]},'arXiv':{'errors':[]}})));db.commit()
    from sitemap import build_sitemaps
    from config import Settings
    build_sitemaps(store, replace(Settings.from_env(), sitemap_dir=tmp_path/'maps'))
    assert check_status(store)['reasons']==['PubMed collection is stale or failing']

@pytest.mark.parametrize('origin',['https://user:password@example.org','https://example.org?query=1','https://example.org/#fragment','http://example.org'])
def test_invalid_public_origin_rejected(monkeypatch,origin):
    from config import Settings
    monkeypatch.setenv('SITE_URL',origin)
    with pytest.raises(ValueError):Settings.from_env()

def test_legacy_regeneration_refreshes_source_first(store,article,generated,monkeypatch):
    from summarize_articles import summarize_article
    from ingestion import upsert_article
    with store.session() as db:
        row=db.get(Article,article);row.source_record=None;row.regenerate_requested=True;db.commit()
    def refresh(id,db_store):
        with db_store.session() as db:
            upsert_article(db,{'source':'PubMed','source_id':'1234','title':'Complete source title','abstract':'Complete methods and results','url':'https://pubmed.ncbi.nlm.nih.gov/1234/'},None);db.commit()
    monkeypatch.setattr('summarize_articles.refresh_source',refresh)
    client=mock_client(generated)
    assert summarize_article(article,client,store)[0]
    request=json.loads(client.chat.completions.create.call_args.kwargs['messages'][1]['content'])
    assert request['abstract']=='Complete methods and results'

def test_source_refresh_failure_preserves_content_without_model_call(store,article,generated,monkeypatch):
    from summarize_articles import summarize_article
    from source_refresh import SourceRefreshError
    with store.session() as db:
        row=db.get(Article,article);row.source_record=None;row.regenerate_requested=True;db.commit()
    monkeypatch.setattr('summarize_articles.refresh_source',Mock(side_effect=SourceRefreshError('No record')))
    client=mock_client(generated)
    with pytest.raises(SourceRefreshError):summarize_article(article,client,store)
    client.chat.completions.create.assert_not_called()
    with store.session() as db:
        row=db.get(Article,article)
        assert row.summary=='Researchers observed an association in 40 adults.' and row.attempts==1

def test_source_outage_does_not_exhaust_legacy_attempts(store,article,generated,monkeypatch):
    from source_refresh import SourceUnavailableError
    with store.session() as db:
        row=db.get(Article,article);row.source_record=None;row.regenerate_requested=True;db.commit()
    monkeypatch.setattr('summarize_articles.refresh_source',Mock(side_effect=SourceUnavailableError('Offline')))
    client=mock_client(generated)
    for _ in range(4):assert summarize_batch(store,client=client)['error']=='SourceUnavailableError'
    with store.session() as db: assert db.get(Article,article).attempts==0
    client.chat.completions.create.assert_not_called()

def test_manual_abstract_is_never_replaced_by_source_refresh(store,article,generated,monkeypatch):
    from summarize_articles import summarize_article
    with store.session() as db:
        row=db.get(Article,article);row.source_record=None;row.regenerate_requested=True;row.manual_metadata=True;db.commit()
    refresh=Mock();monkeypatch.setattr('summarize_articles.refresh_source',refresh)
    assert summarize_article(article,mock_client(generated),store)[0]
    refresh.assert_not_called()

def test_out_of_range_html_page_returns_to_last_valid_page(client,article):
    response=client.get('/?q=cognition&offset=9999',follow_redirects=False)
    assert response.status_code==307 and 'offset=0' in response.headers['location']
    assert 'q=cognition' in response.headers['location']

def test_source_publication_types_are_distinct_from_ai_design(client,store,article):
    with store.session() as db:
        row=db.get(Article,article);row.source_record=json.dumps({'source_parser_version': 2, 'publication_types':['Randomized Controlled Trial']});db.commit()
    assert client.get(f'/api/articles/{article}').json()['source_types']==['Randomized Controlled Trial']
    assert 'Randomized Controlled Trial' in client.get(f'/articles/{article}-imaging-and-cognition').text

def test_arxiv_does_not_process_updates_newer_than_fixed_window(store,monkeypatch):
    from fetch_arxiv import fetch_query
    from datetime import datetime
    monkeypatch.setattr('fetch_arxiv.time.sleep',lambda _:None)
    def record(id,updated):return {'source':'arXiv','source_id':id,'title':'Study '+id,'abstract':'Abstract','source_updated':updated}
    monkeypatch.setattr('fetch_arxiv.parse_arxiv',lambda xml:([record('new','2026-11-20T00:00:00Z'),record('old','2026-11-05T00:00:00Z')],2))
    http=Mock();result=fetch_query(store,http,'brain',None,10,datetime(2026,11,1),datetime(2026,11,10),0)
    assert result['complete'] and result['new']==1
    with store.session() as db:assert db.query(Article).one().source_id=='old'
