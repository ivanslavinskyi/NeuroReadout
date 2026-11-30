import json
from unittest.mock import Mock
import pytest
import bulk
from conftest import mock_client
from database import Article, UpdateItem, UpdateJob
from source_refresh import NoUsableSource, usable_abstract, refresh_source
from summarize_articles import generate_content, apply_generated, summarize_article
from content import ArticleContent, source_text_display
from topics import visibility


@pytest.mark.parametrize('value', ['', '  ', '[Figure: see text]', '[ FIGURE : see  text ].'])
def test_unusable_source_does_not_call_model(value, generated):
    client = mock_client(generated)
    with pytest.raises(NoUsableSource): generate_content('Title', value, client)
    client.chat.completions.create.assert_not_called()


def test_short_text_and_inline_figure_reference_are_preserved():
    assert usable_abstract('An overview of imaging.')
    assert usable_abstract('An association was observed. [Figure: see text]')


def test_new_record_without_source_is_unavailable_not_archived_or_pending(client, store, article, generated, monkeypatch):
    from ingestion import upsert_article
    from source_markup import PUBMED_PARSER_VERSION
    monkeypatch.setattr('source_refresh.requests.get', Mock(return_value=Mock(content='<PubmedArticleSet/>')))
    monkeypatch.setattr('source_refresh.SOURCE_GATES', {'PubMed': Mock()})
    record = dict(source='PubMed', source_id='9876', title='New source-only record',
                  abstract='', source_parser_version=PUBMED_PARSER_VERSION, source_text_type='missing')
    with store.session() as db:
        upsert_article(db, record, None); db.commit()
        id = db.query(Article.id).filter_by(source_id='9876').scalar()
    model = mock_client(generated)
    for _ in range(3):
        with pytest.raises(NoUsableSource):
            summarize_article(id, model, store)
    model.chat.completions.create.assert_not_called()
    data = client.get(f'/api/articles/{id}').json()
    assert data['summary_unavailable'] and data['summary_basis'] == 'SUMMARY UNAVAILABLE'
    assert 'could not be generated' in data['source_text_notice']
    page = client.get(data['path']).text
    assert 'No summary is available' in page and 'noindex' in page
    assert 'being prepared' not in page and 'older summary' not in page
    assert client.get('/api/articles').json()['total'] == 0
    # A later source update reopens normal processing without an editorial action.
    with store.session() as db:
        upsert_article(db, dict(record, abstract='A study of brain imaging in 40 adults.', source_text_type='abstract'), None)
        db.commit()
    assert not client.get(f'/api/articles/{id}').json()['summary_unavailable']
    assert summarize_article(id, model, store)[0]
    model.chat.completions.create.assert_called_once()
    assert client.get('/api/articles').json()['total'] == 1


@pytest.mark.parametrize('protected', ['none', 'generated', 'override', 'metadata'])
def test_source_failure_quarantines_only_unassessed_unprotected_legacy(store, article, generated, monkeypatch, protected):
    monkeypatch.setattr('source_refresh.requests.get', Mock(return_value=Mock(content='<PubmedArticleSet/>')))
    monkeypatch.setattr('source_refresh.SOURCE_GATES', {'PubMed': Mock()})
    with store.session() as db:
        a = db.get(Article, article); a.source_record = None
        if protected == 'generated':
            apply_generated(a, ArticleContent.model_validate(generated), 'gpt-6-sol')
            a.topic_policy_version = 'old'
        if protected == 'override':
            a.topic_override = json.dumps({k: generated[k] for k in ('topic_status','topic_ids','primary_topic','topic_reason')})
        if protected == 'metadata': a.manual_metadata = True; a.abstract = '[Figure: see text]'
        saved = (a.summary, a.ai_content, a.manual_metadata, a.topic_override)
        db.commit(); jid = bulk.create_job(db, 1, 'source-failure').id
    client = mock_client(generated)
    for _ in range(3): assert bulk.process_one(store, client=client, job_id=jid) == 'content_error'
    client.chat.completions.create.assert_not_called()
    with store.session() as db:
        a = db.get(Article, article)
        assert (a.summary, a.ai_content, a.manual_metadata, a.topic_override) == saved
        assert a.topic_pending == (protected == 'none')
        assert db.query(Article).filter(Article.id == article, visibility()).count() == int(protected == 'generated')
        assert db.get(UpdateJob, jid).sitemap_dirty == (protected == 'none')
        assert db.get(UpdateItem, (jid, article)).status == 'failed'
        assert db.get(UpdateItem, (jid, article)).input_tokens == 0
        if protected == 'none':
            assert bulk.corpus_status(db)['unavailable'] == 1
            assert bulk.candidates(db).count() == 0
            assert 'has not been refreshed' in source_text_display(a)['source_text_notice']
            apply_generated(a, ArticleContent.model_validate(generated), 'gpt-6-luna')
            assert not a.topic_pending
            assert source_text_display(a)['source_text_notice'] is None


def test_failed_source_check_does_not_quarantine_concurrent_editor_change(store, article, generated, monkeypatch):
    def changed(*args, **kwargs):
        with store.session() as db:
            a=db.get(Article,article); old=a.revision; a.revision+=1; db.commit()
        exc=NoUsableSource('No usable source');exc.revision=old;raise exc
    monkeypatch.setattr(bulk,'refresh_source',changed)
    with store.session() as db: jid=bulk.create_job(db,1,'concurrent-source').id
    for _ in range(3): bulk.process_one(store,client=mock_client(generated),job_id=jid)
    with store.session() as db: assert not db.get(Article,article).topic_pending


def test_ordinary_placeholder_withholds_legacy_without_model_calls(store,article,generated):
    with store.session() as db:
        a=db.get(Article,article);a.abstract='[Figure: see text]';a.ai_status='pending';db.commit()
    client=mock_client(generated)
    for _ in range(3):
        with pytest.raises(NoUsableSource): summarize_article(article,client,store)
    client.chat.completions.create.assert_not_called()
    with store.session() as db:
        a=db.get(Article,article)
        assert a.topic_pending and a.summary and a.attempts==3


def test_source_recovery_restores_eligibility_but_waits_for_assessment(store,article,monkeypatch):
    with store.session() as db:
        a=db.get(Article,article);a.topic_pending=True;a.last_error='NoUsableSource';a.attempts=3
        text=a.abstract;title=a.title;db.commit()
    from source_markup import PUBMED_PARSER_VERSION
    record=dict(source='PubMed',source_id='1234',title=title,abstract=text,source_parser_version=PUBMED_PARSER_VERSION)
    refresh_source(article,store,prefetched_record=record)
    with store.session() as db:
        a=db.get(Article,article)
        assert a.last_error is None and a.attempts==0 and a.ai_status=='pending'
        assert a.topic_pending and bulk.candidates(db).count()==1
        assert not db.query(Article).filter(Article.id==article,visibility()).count()
