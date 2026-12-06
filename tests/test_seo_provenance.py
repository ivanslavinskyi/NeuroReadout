"""Search metadata and source provenance, using isolated rows and no model calls."""
import json
from datetime import datetime, timedelta
from html.parser import HTMLParser

import pytest

from content import (ArticleContent, content_for, indexable, public_article,
                     restore_content, summary_provenance, update_manual_content_source)
from database import Article, Database, input_digest
from ingestion import upsert_article
from seo import article_seo, status_aware_metadata
from summarize_articles import apply_generated


class Document(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.links = []
        self.main_links = []
        self._in_main = False
        self.meta = {}
        self.title = ''
        self.jsonld = []
        self._field = None
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'main':
            self._in_main = True
        if tag == 'a':
            self.links.append(attrs.get('href'))
            if self._in_main:
                self.main_links.append(attrs.get('href'))
        if tag == 'meta':
            self.meta[attrs.get('name', attrs.get('property'))] = attrs.get('content')
        if tag == 'title':
            self._field = 'title'
        if tag == 'script' and attrs.get('type') == 'application/ld+json':
            self._field = 'jsonld'

    def handle_endtag(self, tag):
        if tag == 'main':
            self._in_main = False
        if tag in ('title', 'script'):
            self._field = None

    def handle_data(self, data):
        if self._field == 'title':
            self.title += data
        elif self._field == 'jsonld':
            self.jsonld.append(json.loads(data))


def source_record(article, **changes):
    return dict(source=article.source, source_id=article.source_id,
                title=article.title, abstract=article.abstract, authors=article.authors,
                journal=article.journal, doi=article.doi, publication_date=article.publication_date,
                date_precision=article.date_precision, publication_dates=article.publication_dates,
                url=article.url, source_parser_version=2, source_text_type='abstract', **changes)


@pytest.mark.parametrize('status,label', [
    ('retracted', 'Retracted'), ('correction', 'Correction'),
    ('retraction notice', 'Retraction notice'), ('preprint', 'Preprint'),
])
def test_known_source_status_is_deterministic_and_idempotent(status, label):
    title, description = status_aware_metadata('Study of cognition', 'A study in adults.', status)
    assert title.startswith(label + ': ')
    assert description.startswith(label)
    assert status_aware_metadata(title, description, status) == (title, description)


@pytest.mark.parametrize('title,description', [
    ('Correction to an imaging study', 'This erratum corrects the DOI.'),
    ('Erratum: an imaging study', 'An erratum updates the authors.'),
    ('Corrigendum to a study', 'This correction updates the methods.'),
])
def test_existing_correction_labels_are_not_duplicated(title, description):
    assert status_aware_metadata(title, description, 'correction') == (title, description)


@pytest.mark.parametrize('status', [None, '', 'unrecognised'])
def test_unknown_status_does_not_infer_retraction_from_words_in_a_title(status):
    title, description = 'Retraction of neural processes', 'Cellular retraction is studied.'
    assert status_aware_metadata(title, description, status) == (title, description)


def test_jsonld_separates_original_authors_title_date_and_url_from_local_preview(store, published_article):
    with store.session() as db:
        article = db.get(Article, published_article)
        article.doi = '10.1234/example'
        article.journal = 'Example journal'
        data = public_article(article)
        data['exact_publication_date'] = '2020-01-02'
        result = article_seo(article, 'https://example.org/', data=data)
        page, original = result['structured']['@graph']
        assert page['@type'] == 'WebPage'
        assert page['name'] == data['seo_title']
        assert page['description'] == data['seo_description']
        assert page['url'] == 'https://example.org' + data['path']
        assert page['mainEntity'] == {'@id': original['@id']}
        assert 'author' not in page and 'datePublished' not in page
        assert 'sameAs' not in page
        assert original['@type'] == 'ScholarlyArticle'
        assert original['name'] == original['headline'] == article.title
        assert original['name'] != data['seo_title']
        assert original['url'] == article.url
        assert original['datePublished'] == '2020-01-02'
        assert original['identifier'] == article.doi
        assert original['author'][0]['name'] == 'Smith Jane'
        assert original['isPartOf']['name'] == article.journal
        assert 'description' not in original
        assert article_seo(article, 'https://example.org')['structured']['@graph'][1].get('datePublished') is None


@pytest.mark.parametrize('status,label', [('retracted', 'Retracted'), ('correction', 'Correction')])
def test_detail_and_social_previews_match_visible_source_status_without_rewriting_content(
        client, store, published_article, status, label):
    with store.session() as db:
        article = db.get(Article, published_article)
        original_json = article.ai_content
        article.source_status = status
        db.commit()
        path = public_article(article)['path']
    response = client.get(path)
    assert response.status_code == 200
    page = Document(response.text)
    assert page.title.startswith(label + ': ')
    assert page.meta['description'].startswith(label)
    assert page.meta['og:title'] == page.title
    assert page.meta['og:description'] == page.meta['description']
    assert page.meta['twitter:title'] == page.title
    assert f'Source status: {status}' in response.text
    assert page.jsonld[0]['@graph'][1]['creativeWorkStatus'] == label
    with store.session() as db:
        article = db.get(Article, published_article)
        assert article.ai_content == original_json
        assert indexable(article)


def test_detail_preserves_library_actions_and_links_to_permanent_topic(client, published_article):
    response = client.get(f'/articles/{published_article}-imaging-and-cognition')
    page = Document(response.text)
    assert page.main_links.count('/topics/imaging') == 2
    assert not any(link and link.startswith('/?category_id=') for link in page.links)
    assert 'data-paper-title=' in response.text
    assert 'Add to collection' in response.text and 'Add note' in response.text
    assert 'Original paper authors:' in response.text


def test_successful_generation_captures_input_and_basis_in_persistent_fields(store, published_article):
    with store.session() as db:
        article = db.get(Article, published_article)
        assert article.content_input_hash == input_digest(article.title, article.abstract)
        assert article.content_source_text_type == 'abstract'
        assert summary_provenance(article)['summary_source_state'] == 'current'
        article.ai_status = 'pending'  # A requested rerun alone does not change its input.
        assert summary_provenance(article)['summary_source_state'] == 'current'


def test_changed_source_keeps_old_public_summary_with_its_original_basis(store, published_article, client):
    with store.session() as db:
        article = db.get(Article, published_article)
        old_hash, old_summary = article.content_input_hash, article.summary
        record = source_record(article)
        record.update(abstract='Revised results from 60 adults.', source_text_type='plain_language_summary')
        upsert_article(db, record, article.category_id)
        db.commit()
    with store.session() as db:
        article = db.get(Article, published_article)
        assert article.summary == old_summary
        assert article.content_input_hash == old_hash != article.input_hash
        assert article.content_source_text_type == 'abstract'
        assert article.ai_status == 'pending'
        assert indexable(article)
        data = public_article(article)
        assert data['summary_source_state'] == 'changed'
        assert data['summary_source_type'] == 'abstract'
        assert data['source_text_type'] == 'plain_language_summary'
        assert 'BASED ON THE ABSTRACT' in data['summary_basis']
    response = client.get(data['path'])
    assert response.status_code == 200
    assert 'data-summary-source-state="changed"' in response.text
    assert 'The source record has changed' in response.text
    assert old_summary in response.text
    assert 'noindex' not in Document(response.text).meta.get('robots', '')


def test_formatting_and_bibliographic_updates_do_not_invent_staleness(store, published_article):
    with store.session() as db:
        article = db.get(Article, published_article)
        record = source_record(article)
        record.update(abstract='  ' + article.abstract.replace(' ', '\n') + '  ', authors='Revised Author')
        upsert_article(db, record, article.category_id)
        db.commit()
        assert article.ai_status == 'ready'
        assert summary_provenance(article)['summary_source_state'] == 'current'


def test_legacy_input_hash_is_not_backfilled_as_verified_content_provenance(store, article, client):
    with store.session() as db:
        row = db.get(Article, article)
        row.input_hash = input_digest(row.title, row.abstract)
        row.generated_at = datetime(2026, 1, 1)
        db.commit()
        assert row.content_input_hash is None and row.content_source_text_type is None
        data = public_article(row)
        assert data['summary_source_state'] == 'unknown'
        assert data['summary_source_type'] is None
        assert data['summary_source_notice'] is None
        assert data['summary_generated_at'] is None
        assert data['summary_basis'] == 'AI-GENERATED SUMMARY'
    response = client.get(data['path'])
    assert 'SOURCE VERSION NOT RECORDED' not in response.text
    assert 'source version used for this summary was not recorded' not in response.text


def test_manual_prose_change_clears_provenance_but_seo_only_change_preserves_it(store, published_article):
    with store.session() as db:
        article = db.get(Article, published_article)
        fingerprint, generated_at = article.content_input_hash, article.generated_at
        original_summary = article.summary
        content = content_for(article)
        content['seo_title'] = 'Edited search title'
        article.ai_content = json.dumps(content)
        article.manual_edit = True
        update_manual_content_source(article, original_summary)
        assert article.content_input_hash == fingerprint
        assert article.generated_at == generated_at
        article.summary = 'A manually rewritten summary.'
        update_manual_content_source(article, original_summary)
        db.commit()
    with store.session() as db:
        article = db.get(Article, published_article)
        assert article.content_input_hash is None and article.content_source_text_type is None
        assert article.generated_at is None
        assert public_article(article)['summary_basis'] == 'EDITED SUMMARY'


def test_rollback_restores_provenance_with_the_old_text_not_the_new_source(store, published_article, generated):
    with store.session() as db:
        article = db.get(Article, published_article)
        first_time = datetime(2026, 1, 1, 12)
        article.generated_at = first_time
        first_hash = article.content_input_hash
        first_summary = article.summary
        article.abstract = 'New source text with different findings.'
        article.source_record = json.dumps({'source_text_type': 'plain_language_summary'})
        apply_generated(article, ArticleContent.model_validate(generated), 'test-model')
        article.generated_at = first_time + timedelta(days=1)
        db.commit()
        restore_content(article)
        db.commit()
        assert article.summary == first_summary
        assert article.content_input_hash == first_hash
        assert article.content_source_text_type == 'abstract'
        assert article.generated_at == first_time
        assert summary_provenance(article)['summary_source_state'] == 'changed'


def test_api_manual_save_and_rollback_preserve_provenance_semantics(admin, store, published_article):
    before = admin.get(f'/api/admin/articles/{published_article}').json()
    edited = dict(before['content'], seo_title='Edited SEO only')
    response = admin.put(f'/api/admin/articles/{published_article}', json={
        'revision': before['revision'], 'content': edited,
    })
    assert response.status_code == 200, response.text
    assert response.json()['summary_source_state'] == 'current'
    rewritten = dict(edited, summary='An editor rewrote this summary.')
    response = admin.put(f'/api/admin/articles/{published_article}', json={
        'revision': response.json()['revision'], 'content': rewritten,
    })
    assert response.status_code == 200, response.text
    assert response.json()['summary_source_state'] == 'unknown'
    response = admin.post(f'/api/admin/articles/{published_article}/action', json={
        'revision': response.json()['revision'], 'action': 'rollback',
    })
    assert response.status_code == 200, response.text
    assert response.json()['summary_source_state'] == 'current'
    with store.session() as db:
        article = db.get(Article, published_article)
        assert article.summary == before['content']['summary']
        assert article.content_input_hash


def test_admin_source_only_edit_preserves_summary_basis_and_restoring_source_clears_staleness(
        admin, store, published_article):
    with store.session() as db:
        article = db.get(Article, published_article)
        article.source_record = json.dumps(source_record(article))
        old_hash, old_summary = article.content_input_hash, article.summary
        db.commit()
    before = admin.get(f'/api/admin/articles/{published_article}').json()
    response = admin.put(f'/api/admin/articles/{published_article}', json={
        'revision': before['revision'], 'abstract': 'New manually supplied source text.',
    })
    assert response.status_code == 200, response.text
    changed = response.json()
    assert changed['source_text_type'] == 'manual'
    assert changed['summary_source_state'] == 'changed'
    assert changed['summary_source_type'] == 'abstract'
    assert changed['summary'] == old_summary
    assert 'BASED ON THE ABSTRACT' in changed['summary_basis']
    with store.session() as db:
        article = db.get(Article, published_article)
        assert article.content_input_hash == old_hash
        assert indexable(article)
    response = admin.post(f'/api/admin/articles/{published_article}/action', json={
        'revision': changed['revision'], 'action': 'automatic_metadata',
    })
    assert response.status_code == 200, response.text
    assert response.json()['source_text_type'] == 'abstract'
    assert response.json()['summary_source_state'] == 'current'


def test_v10_migration_adds_missing_provenance_columns_atomically_without_backfill(
        store, published_article, monkeypatch):
    # Reconstruct the relevant v10 schema rather than changing only its version:
    # a v10 database genuinely lacks both provenance columns and sitemap state.
    with store.engine.begin() as connection:
        before = connection.exec_driver_sql('''SELECT title, abstract, summary,
            ai_content, input_hash, generated_at FROM articles WHERE id=?''',
            (published_article,)).one()
        for name in ('sitemap_article_insert', 'sitemap_article_update', 'sitemap_article_delete',
                     'sitemap_category_insert', 'sitemap_category_update', 'sitemap_category_delete'):
            connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS {name}')
        connection.exec_driver_sql('DROP TABLE sitemap_state')
        for name in ('content_input_hash', 'content_source_text_type', 'public_modified_at'):
            connection.exec_driver_sql(f'ALTER TABLE articles DROP COLUMN {name}')
        connection.exec_driver_sql('DROP VIEW article_search_content')
        Database._migrate_v3(connection)
        connection.exec_driver_sql('PRAGMA user_version=10')

    def fail_rebuild(connection):
        raise RuntimeError('Simulated migration failure')

    with monkeypatch.context() as patch:
        patch.setattr('search_index.migrate_search_index', fail_rebuild)
        with pytest.raises(RuntimeError, match='Simulated migration failure'):
            store.migrate()
    with store.engine.connect() as connection:
        assert connection.exec_driver_sql('PRAGMA user_version').scalar() == 10
        columns = {row[1] for row in connection.exec_driver_sql('PRAGMA table_info(articles)')}
        assert 'content_input_hash' not in columns and 'content_source_text_type' not in columns

    store.migrate()
    store.migrate()
    with store.engine.connect() as connection:
        assert connection.exec_driver_sql('PRAGMA user_version').scalar() == 12
        after = connection.exec_driver_sql('''SELECT title, abstract, summary,
            ai_content, input_hash, generated_at FROM articles WHERE id=?''',
            (published_article,)).one()
        assert after == before
    with store.session() as db:
        article = db.get(Article, published_article)
        assert article.content_input_hash is None and article.content_source_text_type is None
        assert summary_provenance(article)['summary_source_state'] == 'unknown'
        assert indexable(article)
