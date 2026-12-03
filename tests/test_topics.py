import json
import xml.etree.ElementTree as ET
from dataclasses import replace
import pytest
from conftest import mock_client
from content import ArticleContent, CONTENT_VERSION
from database import Article, Category, UpdateJob
from topics import policy, policy_version
from ingestion import upsert_article
from summarize_articles import summarize_article
from config import Settings
from sitemap import build_sitemaps
import bulk


def excluded(generated, status='out_of_scope'):
    return dict(generated, topic_status=status, primary_topic=None, topic_ids=[], topic_reason='The paper is about a different subject.')


@pytest.mark.parametrize('status', ['out_of_scope','insufficient_information'])
def test_exclusion_is_consistent_and_reversible(published_article, client, admin, store, article, generated, tmp_path, status):
    with store.session() as db:
        row=db.get(Article,article); row.ai_status='pending';db.commit()
    model=mock_client(excluded(generated,status))
    assert summarize_article(article,model,store)[0]
    model.chat.completions.create.assert_called_once()
    assert client.get('/api/articles').json()['total']==0
    assert client.get('/api/articles/count-today').json()['count']==0
    assert client.get('/api/categories').json()[0]['count']==0
    assert client.get('/api/export/json').json()==[]
    assert 'Imaging and cognition' not in client.get('/rss.xml').text
    assert 'An imaging association' not in client.get(f'/compare/?ids={article}').text
    detail=client.get(f'/api/articles/{article}').json()
    page=client.get(detail['path']).text
    assert 'noindex' in page and 'outside the current research catalogue' in page
    settings=client.app.state.settings
    build_sitemaps(store,settings)
    index = ET.fromstring(client.get('/sitemap.xml').text)
    assert all(detail['path'] not in client.get(node.text).text for node in index.findall('.//{*}loc'))
    assert admin.get('/api/admin/articles?topic_status='+status).json()['total']==1
    old=admin.get(f'/api/admin/articles/{article}').json()
    result=admin.post(f'/api/admin/articles/{article}/action',json={'revision':old['revision'],'action':'rollback'})
    assert result.status_code==200
    assert client.get('/api/articles').json()['total']==1


def test_secondary_topic_membership_and_counts(client,store,article,generated):
    with store.session() as db:
        second=Category(name='epilepsy',display_name='Epilepsy',search_queries='epilepsy');db.add(second);db.flush();second_id=second.id
        row=db.get(Article,article);row.ai_status='pending';db.commit()
    assert summarize_article(article,mock_client(dict(generated,topic_ids=['imaging','epilepsy'])),store)[0]
    assert client.get(f'/api/articles?category_id={second_id}').json()['total']==1
    assert [t['count'] for t in client.get('/api/categories').json()]==[1,1]
    assert client.get('/api/articles').json()['total']==1


def test_manual_topics_survive_regeneration_and_hidden_is_independent(admin,client,store,article,generated):
    before=admin.get(f'/api/admin/articles/{article}').json()
    override={k:v for k,v in excluded(generated).items() if k.startswith('topic_') or k=='primary_topic'}
    saved=admin.put(f'/api/admin/articles/{article}',json={'revision':before['revision'],'topic_override':override})
    assert saved.status_code==200 and not saved.json()['manual_edit']
    with store.session() as db: db.get(Article,article).ai_status='pending';db.commit()
    assert summarize_article(article,mock_client(generated),store)[0]
    assert client.get('/api/articles').json()['total']==0
    current=admin.get(f'/api/admin/articles/{article}').json()
    cleared=admin.put(f'/api/admin/articles/{article}',json={'revision':current['revision'],'topic_override':None})
    assert cleared.json()['topic_status']=='matched'
    hidden=admin.post(f'/api/admin/articles/{article}/action',json={'revision':cleared.json()['revision'],'action':'hide'})
    assert hidden.status_code==200 and client.get('/api/articles').json()['total']==0


@pytest.mark.parametrize('during', [False,True])
def test_bulk_pins_topic_policy_and_does_not_commit_stale_response(store,article,generated,during):
    with store.session() as db: job_id=bulk.create_job(db,1,'topic-policy-test').id
    def change():
        with store.session() as db: db.query(Category).first().scope_definition='Changed boundary';db.commit()
    model=mock_client(generated)
    if during:
        response=model.chat.completions.create.return_value
        def side_effect(**kwargs): change();return response
        model.chat.completions.create.side_effect=side_effect
    else: change()
    bulk.process_one(store,client=model)
    with store.session() as db:
        assert db.get(UpdateJob,job_id).status=='paused'
        assert db.get(Article,article).content_version==0
        with pytest.raises(bulk.JobConflict): bulk.control_job(db,job_id,'resume')
    assert model.chat.completions.create.call_count==int(during)


def test_new_candidates_and_legacy_wait_for_current_content(client,store,article):
    record=dict(source='PubMed',source_id='999',title='New paper',abstract='New abstract',url='https://pubmed.ncbi.nlm.nih.gov/999/')
    with store.session() as db:
        upsert_article(db,record,None,discovery_query='first');db.commit()
        upsert_article(db,record,None,discovery_query='second');db.commit()
        row=db.query(Article).filter_by(source_id='999').one()
        assert len(json.loads(row.discovery_queries))==2 and row.topic_pending
    assert client.get('/api/articles').json()['total']==0


def test_manual_topics_validate_closed_ids_and_primary(admin,article):
    current=admin.get(f'/api/admin/articles/{article}').json()
    for primary,ids in [('unknown',['unknown']),('imaging',[]),('imaging',['imaging','imaging'])]:
        r=admin.put(f'/api/admin/articles/{article}',json={'revision':current['revision'],'topic_override':dict(topic_status='matched',primary_topic=primary,topic_ids=ids,topic_reason='Manual correction.')})
        assert r.status_code==422


def test_old_editor_payload_cannot_erase_an_exclusion(admin,client,store,article,generated):
    with store.session() as db: db.get(Article,article).ai_status='pending';db.commit()
    assert summarize_article(article,mock_client(excluded(generated)),store)[0]
    row=admin.get(f'/api/admin/articles/{article}').json()
    old_payload={k:v for k,v in generated.items() if not k.startswith('topic_') and k!='primary_topic'}
    r=admin.put(f'/api/admin/articles/{article}',json={'revision':row['revision'],'content':old_payload})
    assert r.status_code==200 and r.json()['topic_status']=='out_of_scope'
    assert client.get('/api/articles').json()['total']==0


def test_releasing_new_candidate_override_does_not_publish_unassessed_content(admin,client,store,article,generated):
    with store.session() as db:
        category=db.query(Category).first()
        upsert_article(db,dict(source='PubMed',source_id='101',title='Candidate',abstract='New abstract'),category.id)
        db.commit(); new_id=db.query(Article.id).filter_by(source_id='101').scalar()
    row=admin.get(f'/api/admin/articles/{new_id}').json()
    override={k:generated[k] for k in ['topic_status','primary_topic','topic_ids','topic_reason']}
    r=admin.put(f'/api/admin/articles/{new_id}',json={'revision':row['revision'],'topic_override':override})
    assert r.status_code==200 and client.get('/api/articles').json()['total']==0
    r=admin.put(f'/api/admin/articles/{new_id}',json={'revision':r.json()['revision'],'topic_override':None})
    assert r.status_code==200 and client.get('/api/articles').json()['total']==0


def test_source_specific_queries_preserve_custom_settings():
    from source_queries import collection_queries, TOPIC_QUERIES
    category=Category(name='epilepsy',search_queries=TOPIC_QUERIES['epilepsy'])
    assert 'Major Topic' in collection_queries(category,'PubMed')[0]
    assert 'abs:epilepsy' in collection_queries(category,'arXiv')[0]
    category.search_queries='custom phrase,other phrase'
    assert collection_queries(category,'PubMed')==['custom phrase','other phrase']
    category.pubmed_queries='first[Title]\nsecond[Title]'
    assert collection_queries(category,'PubMed')==['first[Title]','second[Title]']


def test_v4_migration_preserves_content_without_publishing_it(store,article,generated):
    with store.session() as db:
        row=db.get(Article,article);row.ai_content=json.dumps(generated);row.content_version=4;row.revision=7;db.commit()
    with store.engine.begin() as db:
        for index in ['ix_public_membership','ix_public_doi','ix_topic_status']:
            db.exec_driver_sql(f'DROP INDEX IF EXISTS {index}')
        # A legacy fixture predates the schema-11 publication triggers.
        for (trigger,) in db.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'sitemap_%'").fetchall():
            db.exec_driver_sql(f'DROP TRIGGER {trigger}')
        for name in ['topic_override','topic_policy_version','topic_pending','discovery_queries']:
            db.exec_driver_sql(f'ALTER TABLE articles DROP COLUMN {name}')
        for name in ['scope_definition','pubmed_queries','arxiv_queries']:
            db.exec_driver_sql(f'ALTER TABLE categories DROP COLUMN {name}')
        db.exec_driver_sql('PRAGMA user_version=4')
    store.migrate();store.migrate();store.check()
    with store.session() as db:
        row=db.get(Article,article)
        assert row.content_version==4 and row.revision==7 and not row.topic_pending and json.loads(row.ai_content)==generated
        from topics import listed, visibility
        assert not listed(row) and db.query(Article).filter(visibility()).count()==0


def test_global_relevance_change_invalidates_pinned_job(store,article,generated,monkeypatch):
    import topics
    with store.session() as db: job_id=bulk.create_job(db,1,'global-boundary-change').id
    monkeypatch.setattr(topics,'RELATION_RULES',topics.RELATION_RULES+' Revised global boundary.')
    model=mock_client(generated)
    assert bulk.process_one(store,client=model)=='paused'
    model.chat.completions.create.assert_not_called()
    with store.session() as db:
        assert db.get(Article,article).content_version==0
        assert db.get(UpdateJob,job_id).status=='paused'


def test_treatment_safety_reference_keeps_uncertain_harm_relevant():
    from pathlib import Path
    from tools.evaluate_content import evaluate
    cases=json.loads((Path(__file__).resolve().parents[1]/'evals/topic_cases.json').read_text(encoding='utf-8'))
    case=next(c for c in cases if c['name']=='suspected_epilepsy_harm_competing_causes')
    assert evaluate({'topic_status':'out_of_scope','primary_topic':None,'topic_ids':[],'conditions':[]},case['checks'])
    assert evaluate({'topic_status':'matched','primary_topic':'epilepsy','topic_ids':['epilepsy'],'conditions':['epilepsy']},case['checks'])==[]
    negative=next(c for c in cases if c['name']=='synthetic_incidental_history')
    assert evaluate({'topic_status':'matched','topic_ids':['neurodegenerative'],'conditions':['parkinson'],'summary':'Source','topic_reason':'History'},negative['checks'])
