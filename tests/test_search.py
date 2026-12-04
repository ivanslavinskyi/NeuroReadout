"""Search semantics, compatibility and public identity boundaries."""
import json
from datetime import date
import xml.etree.ElementTree as ET

import pytest
from pydantic import ValidationError
from sqlalchemy import event, text

from content import CONTENT_VERSION
from database import Article, Database
from queries import Filters, article_query, article_count
from search import identify, parse_search, search_presentations


@pytest.fixture
def papers(store, generated):
    def add(title='Original study', display_title='Research finding', summary='A study result.',
            abstract='', authors='', journal='', keywords='', source='PubMed', source_id=None,
            doi=None, publication_date=None, **fields):
        with store.session() as db:
            article = Article(title=title, summary=summary, abstract=abstract, authors=authors,
                journal=journal, keywords=keywords, source=source, source_id=source_id, doi=doi,
                publication_date=publication_date, date_precision='day',
                content_version=CONTENT_VERSION, slug='study',
                ai_content=json.dumps(dict(generated, title=display_title, summary=summary)), **fields)
            db.add(article); db.commit()
            return article.id
    return add


def ids(store, **filters):
    with store.session() as db:
        return [row.id for row in article_query(db, Filters(**filters)).all()]


def test_legacy_urls_keep_and_grammar_and_date_sort():
    assert Filters().qv == 1 and Filters().sort_by == 'date'
    assert parse_search('"functional connectivity"').expression == '"functional" AND "connectivity"'
    assert parse_search('glioma OR epilepsy').expression == '"glioma" AND "OR" AND "epilepsy"'
    assert parse_search('epilep*').expression == '"epilep"'
    assert len(parse_search(' '.join('a' for _ in range(21))).expression.split(' AND ')) == 20


def test_new_grammar_is_bounded_and_explicit():
    assert parse_search('brain "functional connectivity"', 2).expression == '"brain" AND "functional connectivity"'
    assert parse_search('T-cell foo_bar', 2).expression == '"T" AND "cell" AND "foo" AND "bar"'
    assert parse_search('"OR"', 2).expression == '"OR"'
    assert parse_search('   ', 2).active is False
    assert parse_search('!!!', 2).active is True and parse_search('!!!', 2).expression is None
    assert Filters(qv='2').qv == 2
    for value in ['"unclosed', '" "', 'glioma OR epilepsy', 'word*', ' '.join('a' for _ in range(21))]:
        with pytest.raises(ValidationError):
            Filters(q=value, qv=2)
    for value in ['a' * 201, '\x00', '\ud800']:
        with pytest.raises(ValidationError):
            Filters(q=value)
    with pytest.raises(ValidationError):
        Filters(qv=3)


@pytest.mark.parametrize('query,kind,value,source', [
    ('10.1234/AbC(x)', 'doi', '10.1234/abc(x)', None),
    ('DOI: 10.1234/ABC', 'doi', '10.1234/abc', None),
    ('https://doi.org/10.1234%2FABC?tracking=yes', 'doi', '10.1234/abc', None),
    ('12345678', 'source', '12345678', 'PubMed'),
    ('PMID: 12345678', 'source', '12345678', 'PubMed'),
    ('https://pubmed.ncbi.nlm.nih.gov/12345678/?foo=bar', 'source', '12345678', 'PubMed'),
    ('2611.39604', 'source', '2611.39604', 'arXiv'),
    ('arXiv: 2611.39604v2', 'source', '2611.39604', 'arXiv'),
    ('https://arxiv.org/pdf/2611.39604v2.pdf', 'source', '2611.39604', 'arXiv'),
    ('https://export.arxiv.org/abs/hep-th/9901001v3', 'source', 'hep-th/9901001', 'arXiv'),
])
def test_scientific_identity_recognition(query, kind, value, source):
    parsed = parse_search(query, 2)
    assert parsed.expression is None
    assert (parsed.identifier.kind, parsed.identifier.value, parsed.identifier.source) == (kind, value, source)


@pytest.mark.parametrize('query', [
    'https://pubmed.ncbi.nlm.nih.gov.evil.test/1234/',
    'https://pubmed.ncbi.nlm.nih.gov@evil.test/1234/',
    'https://user@pubmed.ncbi.nlm.nih.gov/1234/',
    'https://arxiv.org/abs/not-a-paper', 'https://[broken', '123456789012',
])
def test_unknown_or_spoofed_urls_are_not_scientific_identifiers(query):
    assert identify(query) is None


def test_phrase_adjacency_order_and_column_boundaries(store, papers):
    phrase = papers(title='Functional connectivity maps')
    separated = papers(title='Functional brain connectivity')
    reversed_words = papers(title='Connectivity functional')
    split_fields = papers(title='Functional', display_title='Connectivity')
    assert set(ids(store, q='functional connectivity', qv=2)) == {phrase, separated, reversed_words, split_fields}
    assert ids(store, q='"functional connectivity"', qv=2) == [phrase]
    assert set(ids(store, q='"functional connectivity"')) == {phrase, separated, reversed_words, split_fields}


def test_nfc_casefold_and_diacritics_have_identical_results_without_stemming(store, papers):
    naive = papers(title='Naïve seizure observations')
    plural = papers(title='Seizures in adults')
    for query in ('naive', 'NAÏVE', 'nai\u0308ve'):
        for version in (1, 2):
            assert ids(store, q=query, qv=version) == [naive]
    assert ids(store, q='seizure', qv=2) == [naive]
    assert ids(store, q='seizures', qv=2) == [plural]


def test_original_generated_authors_and_journal_are_searchable(store, papers):
    article = papers(title='Hippocampal change', display_title='Memory findings',
                     authors='Azwad Jahin Ifat', journal='Journal of Brain Research')
    for query in ('hippocampal', 'memory', 'Azwad', '"Brain Research"'):
        assert ids(store, q=query, qv=2) == [article]
    assert ids(store, q='Azwad hippocampal journal', qv=2) == [article]


def test_relevance_prefers_title_then_has_stable_ties_and_keeps_date_default(store, papers):
    first = papers(title='Tractography research', publication_date=date(2020, 1, 1))
    second = papers(title='Tractography research', publication_date=date(2020, 1, 1))
    incidental = papers(title='A different question', abstract='The methods included tractography.',
                        publication_date=date(2025, 1, 1))
    papers(title='Tractography private', is_hidden=True)
    assert ids(store, q='tractography') == [incidental, second, first]
    assert ids(store, q='tractography', sort_by='relevance') == [second, first, incidental]
    assert ids(store, q='tractography', sort_by='relevance', order='asc') == [second, first, incidental]
    with store.session() as db:
        query = article_query(db, Filters(q='tractography', sort_by='relevance'))
        assert query.order_by(None).count() == 3
        assert [row.id for row in query.offset(1).limit(1)] == [first]


@pytest.mark.parametrize('extra,expected', [
    ({}, 2), ({'keyword': 'imaging'}, 1), ({'source': 'arXiv'}, 1),
    ({'study_design': 'observational'}, 2), ({'study_system': 'human'}, 1),
    ({'method': 'fmri'}, 1), ({'condition': 'epilepsy'}, 1),
    ({'source': 'PubMed', 'keyword': 'imaging', 'study_design': 'observational',
      'study_system': 'human', 'method': 'fmri', 'condition': 'epilepsy'}, 1),
    ({'source': 'arXiv', 'method': 'fmri'}, 0),
    ({'q': '"functional connectivity"'}, 1),
    ({'q': 'PMID:12345'}, 1), ({'q': '10.1234/count'}, 1),
    ({'q': '2611.39604'}, 1), ({'q': '!!!'}, 0), ({'q': ''}, 2),
])
def test_rank_free_count_agrees_with_results_for_filters_and_exact_identifiers(store, papers, extra, expected):
    first = papers(title='Functional connectivity', keywords='imaging', source_id='12345', doi='10.1234/count')
    second = papers(title='Functional brain connectivity', keywords='other', source='arXiv', source_id='2611.39604')
    papers(title='Functional connectivity', is_hidden=True)
    with store.session() as db:
        a, b = db.get(Article, first), db.get(Article, second)
        first_data, second_data = json.loads(a.ai_content), json.loads(b.ai_content)
        first_data['conditions'] = ['epilepsy']
        second_data.update(study_systems=['animal'], methods=['eeg'])
        a.ai_content, b.ai_content = json.dumps(first_data), json.dumps(second_data)
        db.commit()
        for sort in ('relevance', 'date', 'id'):
            filters = Filters(**dict({'q': 'functional connectivity', 'qv': 2, 'sort_by': sort,
                                      'limit': 1, 'offset': 999, 'order': 'asc'}, **extra))
            before = filters.model_dump()
            assert article_count(db, filters) == expected
            assert article_query(db, filters).order_by(None).count() == expected
            assert filters.model_dump() == before


def test_rank_free_count_keeps_category_and_admin_visibility_semantics(store, papers):
    from database import Category
    with store.session() as db:
        category = Category(name='imaging', display_name='Imaging', search_queries='imaging')
        other = Category(name='epilepsy', display_name='Epilepsy', search_queries='epilepsy')
        db.add_all([category, other]); db.commit()
        category_id, other_id = category.id, other.id
    papers(title='Memory signal', category_id=category_id)
    papers(title='Memory hidden', category_id=category_id, is_hidden=True)
    with store.session() as db:
        filters = Filters(q='memory', qv=2, sort_by='relevance', category_id=category_id)
        assert article_count(db, filters) == 1
        assert article_count(db, filters, public=False) == 2
        assert article_count(db, filters.model_copy(update={'category_id': other_id})) == 0


def test_rank_free_count_uses_one_membership_query_without_ranking(store, papers):
    papers(title='Memory measurement')
    executed = []

    def record(connection, cursor, statement, parameters, context, many):
        executed.append(statement)

    with store.session() as db:
        event.listen(store.engine, 'before_cursor_execute', record)
        try:
            assert article_count(db, Filters(q='memory', sort_by='relevance')) == 1
        finally:
            event.remove(store.engine, 'before_cursor_execute', record)
    assert len(executed) == 1
    assert 'count(articles.id)' in executed[0]
    assert 'bm25' not in executed[0] and ' JOIN ' not in executed[0]
    assert 'articles_fts MATCH' in executed[0]


def test_exact_identifiers_respect_visibility_filters_and_public_representative(store, papers):
    representative = papers(source='PubMed', source_id='12345', doi='10.1234/shared')
    papers(source='arXiv', source_id='2611.39604', doi='10.1234/shared')
    private = papers(source='arXiv', source_id='2611.40000', doi='10.1234/secret', is_hidden=True)
    unrelated_public = papers(source='PubMed', source_id='99999', doi='10.1234/secret')
    for query in ('10.1234/shared', 'https://doi.org/10.1234/shared', 'PMID:12345',
                  '2611.39604v3', 'https://arxiv.org/pdf/2611.39604.pdf'):
        assert ids(store, q=query, qv=2) == [representative]
    assert ids(store, q='2611.40000', qv=2) == []  # Hidden source cannot reveal its public DOI peer.
    assert ids(store, q='10.1234/secret', qv=2) == [unrelated_public]
    assert private not in ids(store, q='10.1234/secret')
    assert ids(store, q='2611.39604', qv=2, source='arXiv') == []
    assert ids(store, q='10.1234/shared', qv=2, keyword='absent') == []


def test_ambiguous_doi_never_maps_to_a_different_paper(store, papers):
    papers(source='PubMed', source_id='111', doi='10.1234/ambiguous')
    papers(source='PubMed', source_id='222', doi='10.1234/ambiguous')
    requested = papers(source='arXiv', source_id='2611.12345', doi='10.1234/ambiguous')
    assert ids(store, q='2611.12345', qv=2) == [requested]


def test_long_page_limit_stays_250():
    assert Filters(limit=250).limit == 250
    with pytest.raises(ValidationError):
        Filters(limit=251)


def presentation(store, article_id, query, qv=2):
    with store.session() as db:
        row = db.get(Article, article_id)
        return search_presentations(db, [row], Filters(q=query, qv=qv))[article_id]


def test_abstract_and_original_only_matches_explain_the_result(store, papers):
    abstract = papers(abstract='Probabilistic tractography maps the number of streamlines.')
    original = papers(title='Perirhinal control of hippocampal seizures')
    for id, query, label in ((abstract, 'tractography', 'Abstract'), (original, 'hippocampal', 'Original title')):
        result = presentation(store, id, query)
        assert not any(segment['matched'] for segment in result['title'] + result['summary'])
        assert result['snippet']['label'] == label
        assert {'text': query, 'matched': True} in result['snippet']['segments']


@pytest.mark.parametrize('field,label', [('authors', 'Authors'), ('journal', 'Journal'), ('keywords', 'Keywords')])
def test_bibliographic_and_keyword_context_is_labeled(store, papers, field, label):
    id = papers(**{field: 'Uniquecontext'})
    result = presentation(store, id, 'uniquecontext')
    assert result['snippet']['label'] == label
    assert {'text': 'Uniquecontext', 'matched': True} in result['snippet']['segments']


def test_phrases_and_unicode_highlight_exact_source_spelling(store, papers):
    id = papers(display_title='Naïve memory research', summary='Functional connectivity was measured.')
    result = presentation(store, id, 'nai\u0308ve "functional connectivity"')
    assert {'text': 'Naïve', 'matched': True} in result['title']
    assert {'text': 'Functional connectivity', 'matched': True} in result['summary']


def test_context_does_not_repeat_visible_matches_but_explains_additional_author_term(store, papers):
    id = papers(title='Cognition and memory', display_title='Cognition finding',
                summary='Cognition was measured.', authors='Jane Smith')
    assert presentation(store, id, 'cognition')['snippet'] is None
    assert presentation(store, id, 'cognition Smith')['snippet']['label'] == 'Authors'


def test_html_and_marker_text_stay_plain_segments_and_ssr_escapes_them(store, papers, client, monkeypatch):
    token = 'a' * 32
    literal_marker = f'\ue000{token}:0:s\ue001'
    monkeypatch.setattr('search.secrets.token_hex', lambda _: token)
    summary = f'<script>memory & "result"</script> {literal_marker}'
    id = papers(display_title='<img src=x onerror=alert(1)> memory', summary=summary)
    result = presentation(store, id, 'memory')
    assert ''.join(part['text'] for part in result['summary']) == summary
    assert [part['text'] for part in result['summary'] if part['matched']] == ['memory']
    response = client.get('/', params={'q': 'memory', 'qv': 2})
    assert response.status_code == 200
    assert '<mark>memory</mark>' in response.text
    assert '<script>memory' not in response.text and '<img src=x onerror' not in response.text
    assert '&lt;script&gt;<mark>memory</mark>' in response.text
    api = client.get('/api/articles', params={'q': 'memory', 'qv': 2}).json()
    assert api['results'][0]['summary'] == summary
    assert 'search' not in api['results'][0]


def test_snippets_are_character_bounded_even_with_long_tokens(store, papers):
    id = papers(abstract='x' * 2000 + ' tractography ' + 'y' * 2000)
    snippet = presentation(store, id, 'tractography')['snippet']
    assert sum(len(part['text']) for part in snippet['segments']) <= 480
    assert {'text': 'tractography', 'matched': True} in snippet['segments']


def test_presentation_is_one_batch_and_rechecks_public_visibility(store, papers):
    first = papers(title='Cognition one')
    second = papers(title='Cognition two')
    papers(title='Cognition hidden', is_hidden=True)
    unrelated = papers(title='Something else')
    executed = []

    def record(connection, cursor, statement, parameters, context, many):
        executed.append(statement)

    with store.session() as db:
        all_rows = db.query(Article).all()
        event.listen(store.engine, 'before_cursor_execute', record)
        try:
            result = search_presentations(db, all_rows, Filters(q='cognition', qv=2))
        finally:
            event.remove(store.engine, 'before_cursor_execute', record)
    assert set(result) == {first, second}
    assert unrelated not in result
    assert len(executed) == 1 and 'articles_fts MATCH' in executed[0]


def test_presentation_follows_250_page_boundary(store, papers, generated):
    with store.session() as db:
        db.add_all(Article(title=f'Cognition page {index}', summary='Study', source='PubMed',
            content_version=CONTENT_VERSION, ai_content=json.dumps(dict(generated, title='Memory', summary='Study')))
            for index in range(251))
        db.commit()
        all_rows = article_query(db, Filters(q='cognition', limit=250)).all()
        page = all_rows[:250]
        result = search_presentations(db, page, Filters(q='cognition', limit=250))
        assert set(result) == {row.id for row in page}
        with pytest.raises(ValueError):
            search_presentations(db, all_rows, Filters(q='cognition', limit=250))


def test_search_contract_shared_by_html_api_rss_and_export(client, papers):
    wanted = papers(title='Functional connectivity findings')
    papers(title='Functional brain connectivity findings')
    papers(title='Functional connectivity hidden', is_hidden=True)
    params = {'q': '"functional connectivity"', 'qv': 2, 'sort_by': 'relevance'}
    page = client.get('/', params=params)
    assert page.status_code == 200
    assert [row['id'] for row in page.context['articles']] == [wanted]
    assert page.context['follow_query'].find('qv=2') >= 0
    assert page.context['saved_query'].find('qv=2') >= 0
    assert [row['id'] for row in client.get('/api/articles', params=params).json()['results']] == [wanted]
    exported = client.get('/api/export/json', params=params).json()
    assert [row['id'] for row in exported] == [wanted] and 'search' not in exported[0]
    rss = ET.fromstring(client.get('/rss.xml', params=params).content)
    assert [item.findtext('guid') for item in rss.findall('channel/item')] == [f'http://testserver/articles/{wanted}']
    assert '<mark>' not in client.get('/api/export/csv', params=params).text


def test_all_public_routes_reject_new_invalid_syntax_without_sql_errors(client):
    for path in ('/', '/api/articles', '/api/export/json', '/rss.xml'):
        for query in ('"unclosed', 'word*', ' '.join('term' for _ in range(21))):
            assert client.get(path, params={'q': query, 'qv': 2}).status_code == 422


def test_exact_identifier_presentation_cannot_disclose_hidden_source(store, papers):
    id = papers(title='Public', source_id='12345', doi='10.1234/shared')
    hidden = papers(title='Hidden', source='arXiv', source_id='2611.12345', doi='10.1234/shared', is_hidden=True)
    with store.session() as db:
        rows = db.query(Article).filter(Article.id.in_([id, hidden])).all()
        assert search_presentations(db, rows, Filters(q='2611.12345', qv=2)) == {}
        result = search_presentations(db, rows, Filters(q='PMID:12345', qv=2))
        assert set(result) == {id} and result[id]['identifier'] == 'PMID: 12345'


def test_every_indexed_field_updates_and_deleted_tokens_disappear(store, papers):
    id = papers(title='Originaltoken', display_title='Generatedtoken', abstract='Abstracttoken',
        summary='Summarytoken', keywords='Keywordtoken', authors='Authortoken', journal='Journaltoken')
    fields = ('title', 'ai_content', 'abstract', 'summary', 'keywords', 'authors', 'journal')
    terms = ('Originaltoken', 'Generatedtoken', 'Abstracttoken', 'Summarytoken', 'Keywordtoken', 'Authortoken', 'Journaltoken')
    for field, term in zip(fields, terms):
        assert ids(store, q=term, qv=2) == [id]
        with store.session() as db:
            row = db.get(Article, id)
            if field == 'ai_content':
                data = json.loads(row.ai_content); data['title'] = 'Replacementgenerated'
                row.ai_content = json.dumps(data)
            else:
                setattr(row, field, 'Replacement' + term)
            db.commit()
        assert ids(store, q=term, qv=2) == []
        assert ids(store, q='Replacementgenerated' if field == 'ai_content' else 'Replacement' + term, qv=2) == [id]
    with store.session() as db:
        db.delete(db.get(Article, id)); db.commit()
        assert db.execute(text("SELECT count(*) FROM articles_fts WHERE articles_fts MATCH 'Replacementgenerated'")).scalar() == 0


def downgrade_search_to_v10(store):
    """Reconstruct the previous committed FTS schema in an isolated test DB."""
    with store.engine.begin() as connection:
        connection.exec_driver_sql('DROP VIEW article_search_content')
        Database._migrate_v3(connection)
        connection.exec_driver_sql('PRAGMA user_version=10')


def test_v10_migration_rebuilds_split_index_preserves_rows_and_is_repeatable(store, papers):
    id = papers(title='Oldoriginal', display_title='Oldgenerated', authors='Newlyindexedauthor', journal='Newlyindexedjournal')
    with store.session() as db:
        before = dict(db.execute(text('SELECT * FROM articles WHERE id=:id'), {'id': id}).mappings().one())
    downgrade_search_to_v10(store)
    with store.session() as db:
        assert db.execute(text("SELECT count(*) FROM articles_fts WHERE articles_fts MATCH 'Newlyindexedauthor'")).scalar() == 0
    store.migrate(); store.migrate()
    with store.session() as db:
        after = dict(db.execute(text('SELECT * FROM articles WHERE id=:id'), {'id': id}).mappings().one())
        assert {key: after[key] for key in before} == before
        assert db.execute(text('PRAGMA user_version')).scalar() == 12
    assert ids(store, q='Oldoriginal') == [id]
    assert ids(store, q='Oldgenerated') == [id]
    assert ids(store, q='Newlyindexedauthor') == [id]
    assert ids(store, q='Newlyindexedjournal') == [id]


def test_failed_rebuild_rolls_back_to_working_old_index(store, papers, monkeypatch):
    from sqlalchemy.engine import Connection
    id = papers(title='Preservedtoken', authors='Authorlater')
    downgrade_search_to_v10(store)
    original = Connection.exec_driver_sql

    def fail_rebuild(self, statement, *args, **kwargs):
        if statement == "INSERT INTO articles_fts(articles_fts) VALUES('rebuild')":
            raise RuntimeError('Simulated disk failure')
        return original(self, statement, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Connection, 'exec_driver_sql', fail_rebuild)
        with pytest.raises(RuntimeError, match='Simulated disk failure'):
            store.migrate()
    with store.session() as db:
        assert db.execute(text('PRAGMA user_version')).scalar() == 10
        assert db.execute(text("SELECT rowid FROM articles_fts WHERE articles_fts MATCH 'Preservedtoken'")).scalar() == id
        assert db.execute(text("SELECT count(*) FROM articles_fts WHERE articles_fts MATCH 'Authorlater'")).scalar() == 0
    store.migrate()
    assert ids(store, q='Authorlater') == [id]
