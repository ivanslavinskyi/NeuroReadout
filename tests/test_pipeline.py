import json
import sqlite3
from datetime import date
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
import pytest
from database import Database, Article, Category, input_digest
from ingestion import upsert_article
from fetch_pubmed import parse_pubmed
from fetch_arxiv import parse_arxiv
from locking import pipeline_lock, AlreadyRunning
from sitemap import build_sitemaps
from pipeline import run_pipeline

PUBMED = '''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID><Article><ArticleTitle>A <i>scientific</i> title</ArticleTitle><Abstract><AbstractText Label="BACKGROUND">First section.</AbstractText><AbstractText Label="RESULTS">Second <b>section</b>.</AbstractText></Abstract><Journal><Title>A Journal</Title><JournalIssue><PubDate><Year>2025</Year><Month>Nov</Month></PubDate></JournalIssue></Journal><AuthorList><Author><LastName>Smith</LastName><ForeName>Jane</ForeName></Author></AuthorList><PublicationTypeList><PublicationType>Retracted Publication</PublicationType></PublicationTypeList></Article></MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType="doi">10.1234/test</ArticleId></ArticleIdList></PubmedData></PubmedArticle></PubmedArticleSet>'''

def test_pubmed_sections_dates_and_identifiers():
    article = parse_pubmed(PUBMED)[0]
    assert article['title'] == 'A scientific title'
    assert article['abstract'] == 'BACKGROUND: First section.\n\nRESULTS: Second section.'
    assert article['source_id'] == '123' and article['doi'] == '10.1234/test'
    assert article['publication_date'] == date(2025, 11, 1) and article['date_precision'] == 'month'
    assert article['source_status'] == 'retracted'
    assert parse_pubmed(PUBMED.replace('<Year>2025</Year>', ''))[0]['publication_date'] is None

def test_arxiv_base_identity_and_https():
    xml = '''<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/2401.12345v3</id><title>A paper</title><summary>Abstract</summary><published>2024-01-01T00:00:00Z</published><updated>2025-01-01T00:00:00Z</updated><author><name>A Researcher</name></author></entry></feed>'''
    record, total = parse_arxiv(xml)
    assert record[0]['source_id'] == '2401.12345'
    assert record[0]['url'] == 'https://arxiv.org/abs/2401.12345'
    assert record[0]['source_status'] == 'preprint'

def test_upsert_unchanged_hidden_and_manual_protection(store):
    record = parse_pubmed(PUBMED)[0]
    with store.session() as db:
        assert upsert_article(db, record, None)
        db.commit()
        row = db.query(Article).one()
        row.summary = 'Keep this'; row.ai_status = 'ready'; row.is_hidden = True
        row.manual_edit = True; row.manual_metadata = True
        db.commit(); revision = row.revision
        assert not upsert_article(db, record, None)
        assert row.revision == revision
        changed = {**record, 'abstract': 'Changed source', 'title': 'New source title', 'source_status': 'correction'}
        assert not upsert_article(db, changed, None)
        db.commit()
        assert row.title == record['title'] and row.summary == 'Keep this' and row.is_hidden
        assert row.source_status == 'correction' and json.loads(row.source_record)['title'] == 'New source title'
        assert db.query(Article).count() == 1

def test_changed_abstract_requeues_without_clearing_summary(store):
    record = parse_pubmed(PUBMED)[0]
    with store.session() as db:
        upsert_article(db, record, None); db.commit()
        row = db.query(Article).one(); row.summary = 'Old usable summary'; row.ai_status = 'ready'; db.commit()
        upsert_article(db, {**record, 'abstract': 'Updated abstract'}, None); db.commit()
        assert row.ai_status == 'pending' and row.summary == 'Old usable summary'

def test_spacing_update_preserves_content_and_does_not_call_model(store, generated):
    from conftest import mock_client
    from summarize_articles import summarize_batch
    record = dict(source='PubMed', source_id='spacing', title='A scientific title',
                  abstract='RESULTS: n\u2009=\u00a040.\n\nNo causal claim.')
    with store.session() as db:
        upsert_article(db, record, None); db.commit()
        row = db.query(Article).one()
        row.summary = 'Keep this'; row.ai_status = 'ready'; row.attempts = 2
        db.commit()
        changed = dict(record, abstract='RESULTS: n = 40.\nNo causal claim.', title=' A  scientific title ')
        assert not upsert_article(db, changed, None)
        db.commit()
        assert row.abstract == changed['abstract']
        assert row.summary == 'Keep this' and row.ai_status == 'ready' and row.attempts == 2
    model = mock_client(generated)
    assert summarize_batch(store, client=model)['generated'] == 0
    model.chat.completions.create.assert_not_called()


@pytest.mark.parametrize('before,after', [('10 7 cells', '10^(7) cells'), ('SOD1G93A', 'SOD1^(G93A)'), ('n = 40', 'n = 41')])
def test_scientific_input_changes_still_require_generation(before, after):
    assert input_digest('Paper', before) != input_digest('Paper', after)


def test_migration_preserves_ids_summaries_and_duplicate_aliases(tmp_path):
    path = tmp_path/'legacy.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE articles (id INTEGER PRIMARY KEY,title TEXT,authors TEXT,abstract TEXT,summary TEXT,source TEXT,publication_date DATE,url TEXT,keywords TEXT,date_added DATE)')
        for id in (1, 7):
            db.execute("INSERT INTO articles(id,title,abstract,summary,source,url) VALUES(?, 'Legacy paper', 'Abstract', 'Do not regenerate', 'PubMed', 'https://pubmed.ncbi.nlm.nih.gov/123/')", (id,))
        db.commit()
    store = Database(path); store.migrate(); store.migrate()
    with store.session() as db:
        rows = db.query(Article).order_by(Article.id).all()
        assert [r.id for r in rows] == [1, 7]
        assert all(r.summary == 'Do not regenerate' and r.ai_status == 'ready' for r in rows)
        assert rows[0].duplicate_of is None and rows[1].duplicate_of == 1
    with store.engine.connect() as db:
        assert db.exec_driver_sql('PRAGMA quick_check').scalar() == 'ok'
        assert db.exec_driver_sql("SELECT count(*) FROM articles_fts WHERE articles_fts MATCH 'Legacy'").scalar() == 2
        assert db.exec_driver_sql('PRAGMA foreign_keys').scalar() == 1
    store.engine.dispose()

def test_worker_lock_is_exclusive_and_released(tmp_path):
    path = tmp_path/'worker.lock'
    with pipeline_lock(path):
        with pytest.raises(AlreadyRunning):
            with pipeline_lock(path): pass
    with pipeline_lock(path): pass

def test_sitemap_keeps_previous_snapshot_on_failure(store, client, article, monkeypatch):
    settings = client.app.state.settings
    build_sitemaps(store, settings)
    previous = (settings.sitemap_dir/'sitemap.xml').read_bytes()
    with store.session() as db:
        db.add(Category(name='new-map-topic', display_name='New map topic'))
        db.commit()
    def fail(*args): raise OSError('Simulated disk failure')
    monkeypatch.setattr('sitemap.os.replace', fail)
    with pytest.raises(OSError): build_sitemaps(store, settings)
    assert (settings.sitemap_dir/'sitemap.xml').read_bytes() == previous

def test_pipeline_records_errors_and_continues_other_source(store, client, monkeypatch):
    monkeypatch.setattr('fetch_pubmed.collect', Mock(side_effect=ValueError('bad response')))
    arxiv = Mock(return_value={'new': 0, 'processed': 0})
    monkeypatch.setattr('fetch_arxiv.collect', arxiv)
    monkeypatch.setattr('pipeline.summarize_batch', Mock(return_value={'generated': 0, 'failed': 0}))
    result = run_pipeline(store, client.app.state.settings)
    assert result['status'] == 'partial' and result['sitemap_chunks'] == 1
    assert arxiv.call_count == 2  # Daily arrivals and independent initial catch-up.
    assert [c.kwargs['mode'] for c in arxiv.call_args_list] == ['new', 'bootstrap']

def test_ingestion_generation_publication_end_to_end(store, client, generated):
    from conftest import mock_client
    from summarize_articles import summarize_batch
    record = parse_pubmed(PUBMED)[0]
    with store.session() as db:
        db.add(Category(name='imaging', display_name='Brain imaging', search_queries='brain imaging'))
        upsert_article(db, record, None); db.commit()
        article_id = db.query(Article.id).scalar()
    before = client.get(f'/api/articles/{article_id}').json()
    assert before['summary'] == ''
    result = summarize_batch(store, client=mock_client(generated))
    assert result['generated'] == 1
    article = client.get(f'/api/articles/{article_id}').json()
    assert article['title'] == generated['title'] and article['original_title'] == record['title']
    page = client.get(article['path'])
    assert generated['seo_title'] in page.text and generated['seo_description'] in page.text
    assert 'og:image' in page.text and record['source_status'] in page.text
    assert record['title'] in client.get(f'/api/articles/{article_id}/citation?format=ris').text
    assert 'AU  - Smith, Jane' in client.get(f'/api/articles/{article_id}/citation?format=ris').text
    assert 'Jane Smith' in page.text
    with store.session() as db:
        upsert_article(db, record, None); db.commit()
    model = mock_client(generated)
    assert summarize_batch(store, client=model)['generated'] == 0
    model.chat.completions.create.assert_not_called()

def test_live_sqlite_snapshot_and_restore(store, article, tmp_path):
    from tools.backup_db import backup_database
    snapshot = backup_database(store.path, tmp_path/'snapshot.db')
    with store.session() as db:
        db.get(Article, article).summary = 'Changed after snapshot'; db.commit()
    restored_path = backup_database(snapshot, tmp_path/'restored.db')
    restored = Database(restored_path)
    restored.check()
    with restored.session() as db:
        assert db.get(Article, article).summary == 'Researchers observed an association in 40 adults.'
    with pytest.raises(ValueError): backup_database(snapshot, restored_path)
    restored.engine.dispose()
