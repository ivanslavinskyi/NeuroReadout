import json
from unittest.mock import Mock
import pytest
from fetch_pubmed import parse_pubmed
from content import source_text_display, source_text_type_for
from database import Article
from conftest import mock_client
from summarize_articles import generate_content, SYSTEM_PROMPT


def source_xml(primary='', alternative=''):
    return f'<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1234</PMID><Article><ArticleTitle>Imaging and cognition</ArticleTitle><Language>eng</Language>{primary}</Article>{alternative}</MedlineCitation></PubmedArticle></PubmedArticleSet>'


def plain_summary(text='This cohort study investigates monitoring frequency.'):
    return f'<OtherAbstract Type="plain-language-summary" Language="eng"><AbstractText>{text}</AbstractText></OtherAbstract>'


@pytest.mark.parametrize('fallback', [False, True])
def test_scientific_markup_preserves_exponents_indices_and_surrounding_text(fallback):
    text = 'On 10<sup>7</sup> samples, <i>p</i> &lt; 10<sup><b>-6</b></sup>; CO<sub>2</sub> and cm<sup>2</sup>.'
    xml = source_xml(alternative=plain_summary(text)) if fallback else source_xml(
        '<Abstract><AbstractText>' + text + '</AbstractText></Abstract>')
    xml = xml.replace('Imaging and cognition', '10<sup>7</sup>-sample <i>study</i>')
    record = parse_pubmed(xml)[0]
    assert record['title'] == '10^(7)-sample study'
    assert record['abstract'] == 'On 10^(7) samples, p < 10^(-6); CO_(2) and cm^(2).'


def test_standard_abstract_wins_and_alternatives_are_not_concatenated():
    record = parse_pubmed(source_xml('<Abstract><AbstractText Label="RESULTS">Main result.</AbstractText></Abstract>', plain_summary()))[0]
    assert record['abstract'] == 'RESULTS: Main result.'
    assert record['source_text_type'] == 'abstract'


def test_plain_language_summary_is_typed_fallback_not_missing_input():
    record = parse_pubmed(source_xml(alternative=plain_summary()))[0]
    assert record['abstract'] == 'This cohort study investigates monitoring frequency.'
    assert record['source_text_type'] == 'plain_language_summary'
    assert record['source_text_language'] == 'eng'


def test_empty_primary_falls_back_and_english_text_has_priority():
    other = '<OtherAbstract Type="Publisher" Language="fra"><AbstractText>Texte alternatif.</AbstractText></OtherAbstract>'
    record = parse_pubmed(source_xml('<Abstract><AbstractText> </AbstractText></Abstract>', other + plain_summary()))[0]
    assert record['source_text_type'] == 'plain_language_summary'
    empty = parse_pubmed(source_xml())[0]
    assert empty['abstract'] == '' and empty['source_text_type'] == 'missing'


def test_alternative_abstract_preserves_kind_and_language():
    other = '<OtherAbstract Type="Publisher" Language="spa"><AbstractText>Texto alternativo.</AbstractText></OtherAbstract>'
    record = parse_pubmed(source_xml(alternative=other))[0]
    assert record['abstract'] == 'Texto alternativo.'
    assert record['source_text_type'] == 'other_abstract' and record['source_text_language'] == 'spa'


def test_generation_receives_input_kind_without_extra_model_call(generated):
    client = mock_client(generated)
    generate_content('Title', 'Limited source text.', client, source_text_type='plain_language_summary')
    client.chat.completions.create.assert_called_once()
    payload = json.loads(client.chat.completions.create.call_args.kwargs['messages'][1]['content'])
    assert payload['source_text_type'] == 'plain_language_summary'
    assert 'ONLY in topic_reason' in SYSTEM_PROMPT
    assert 'reconstruct missing findings' in SYSTEM_PROMPT


@pytest.mark.parametrize('mode', ['ordinary', 'bulk'])
def test_both_generation_paths_pass_source_kind(store, article, generated, monkeypatch, mode):
    import bulk
    from summarize_articles import summarize_article
    with store.session() as db:
        row = db.get(Article, article)
        row.source_record = json.dumps(dict(source_parser_version=2, source_text_type='plain_language_summary', abstract=row.abstract))
        row.regenerate_requested = mode == 'ordinary'
        db.commit()
    client = mock_client(generated)
    if mode == 'ordinary':
        summarize_article(article, client, store)
    else:
        with store.session() as db:
            job = bulk.create_job(db, 1, 'source-kind-bulk-test')
        bulk.process_one(store, client=client, job_id=job.id)
    payload = json.loads(client.chat.completions.create.call_args.kwargs['messages'][1]['content'])
    assert payload['source_text_type'] == 'plain_language_summary'


def test_source_basis_is_visible_and_manual_text_not_mislabelled(published_article, client, store, article):
    with store.session() as db:
        row = db.get(Article, article)
        row.source_record = json.dumps(dict(source_parser_version=2, source_text_type='plain_language_summary', abstract=row.abstract))
        db.commit()
    data = client.get(f'/api/articles/{article}').json()
    assert data['source_text_type'] == 'plain_language_summary'
    assert data['summary_source_type'] == 'abstract'
    assert data['summary_source_state'] == 'changed'
    page = client.get(f'/articles/{article}-imaging-and-cognition').text
    assert 'BASED ON THE ABSTRACT' in page
    assert 'Current source text: Plain-language summary' in page
    assert 'Source: Plain-language summary' in client.get('/').text
    assert 'plain-language summary' in client.get(f'/compare/?ids={article}').text
    with store.session() as db:
        row = db.get(Article, article); row.manual_metadata = True; row.abstract = 'Manually supplied source.'
        db.commit()
        assert source_text_type_for(row) == 'manual'


def test_bounded_worker_has_no_artificial_delay_after_success(store, article, generated, monkeypatch):
    import bulk
    import worker
    with store.session() as db:
        job = bulk.create_job(db, 1, 'worker-no-delay')
    monkeypatch.setattr(bulk, 'create_client', lambda: mock_client(generated))
    monkeypatch.setattr(worker, 'flush_sitemaps', Mock())
    sleep = Mock(); monkeypatch.setattr(worker.time, 'sleep', sleep)
    from config import Settings
    assert worker.run_worker(store, Settings.from_env(), job_id=job.id) == 'completed'
    sleep.assert_not_called()
