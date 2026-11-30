import json
import xml.etree.ElementTree as ET
from unittest.mock import Mock
import pytest
from source_markup import text_of, PUBMED_PARSER_VERSION
from fetch_arxiv import parse_arxiv
from fetch_pubmed import parse_pubmed
from source_refresh import refresh_source, needs_source_refresh
from database import Article


@pytest.mark.parametrize('markup, expected', [
    ('<i>TNF</i>-α &amp; β &lt; 0.05; 10⁷, μg/mL', 'TNF-α & β < 0.05; 10⁷, μg/mL'),
    ('&lt;sup&gt;7&lt;/sup&gt; &amp;lt; 107', '<sup>7</sup> &lt; 107'),
    ('A<br/>B<p>C</p><p>D <b>E</b>.</p>F', 'A\nB\nC\n\nD E.\nF'),
    ('x<sub><i>i</i></sub><sup>−2</sup> tail', 'x_(i)^(−2) tail'),
    ('<math><msup><mn>10</mn><mn>7</mn></msup></math> streamlines', '(10)^(7) streamlines'),
    ('<math><mfrac><mn>1</mn><mi>x</mi></mfrac></math>', '(1)/(x)'),
    ('<math><msubsup><mi>x</mi><mi>i</mi><mn>2</mn></msubsup></math>', '(x)_(i)^(2)'),
    ('<math><msqrt><mi>x</mi><mo>+</mo><mn>1</mn></msqrt></math>', 'sqrt(x + 1)'),
    ('<math><mroot><mi>x</mi><mn>3</mn></mroot></math>', 'root(x, 3)'),
    ('<math><mfenced><mi>x</mi><mi>y</mi></mfenced></math>', '(x, y)'),
    ('<math><mfenced open="[" close="]" separators=";"><mn>1</mn><mn>2</mn></mfenced></math>', '[1; 2]'),
    ('<math><semantics><msup><mi>x</mi><mn>2</mn></msup><annotation encoding="application/x-tex">x^2</annotation></semantics></math>', '(x)^(2)'),
    ('<math xmlns="http://www.w3.org/1998/Math/MathML"><msub><mi>CO</mi><mn>2</mn></msub></math>', '(CO)_(2)'),
    ('<math><mn>10</mn><mn>7</mn></math>', '10 7'),
])
def test_scientific_xml(markup, expected):
    assert text_of(ET.fromstring('<text>' + markup + '</text>')) == expected


def test_unsupported_math_preserves_structure_and_tail_once():
    value = text_of(ET.fromstring('<text><math><mover><mi>x</mi><mo>¯</mo></mover></math> &amp; tail</text>'))
    assert '[MathML: <mover>' in value and '<mo>¯</mo>' in value
    assert value.endswith('] & tail') and value.count('tail') == 1


def test_arxiv_preserves_tex_unicode_and_xml_entities():
    records, _ = parse_arxiv(r'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
      <id>http://arxiv.org/abs/2401.00001v1</id><title type="text">$x^{2}$ &amp; α</title>
      <summary type="text">Accuracy $p &lt; 10^{-6}$ and CO₂; $\frac{a}{b}$.</summary>
      </entry></feed>''')
    assert records[0]['title'] == '$x^{2}$ & α'
    assert records[0]['abstract'] == r'Accuracy $p < 10^{-6}$ and CO₂; $\frac{a}{b}$.'


def test_old_cached_pubmed_source_is_refetched_once(store, article, monkeypatch):
    xml = '<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1234</PMID><Article><ArticleTitle>Power 10<sup>7</sup></ArticleTitle><Abstract><AbstractText>Sample 10<sup>7</sup>.</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>'
    response = Mock(content=xml)
    get = Mock(return_value=response)
    monkeypatch.setattr('source_refresh.requests.get', get)
    monkeypatch.setattr('source_refresh.time.sleep', lambda _: None)
    with store.session() as db:
        row = db.get(Article, article)
        row.source_record = json.dumps({'abstract': 'Sample 107.'})
        db.commit()
    refresh_source(article, store, queue_generation=False)
    refresh_source(article, store, queue_generation=False)
    get.assert_called_once()
    with store.session() as db:
        row = db.get(Article, article)
        assert row.abstract == 'Sample 10^(7).'
        assert json.loads(row.source_record)['source_parser_version'] == PUBMED_PARSER_VERSION
        assert row.summary == 'Researchers observed an association in 40 adults.'
        row.manual_metadata = True
        row.source_record = '{}'
        assert not needs_source_refresh(row)


def test_external_entity_is_not_resolved():
    with pytest.raises(ET.ParseError):
        parse_pubmed('<!DOCTYPE x [<!ENTITY secret SYSTEM "file:///private">]><PubmedArticleSet>&secret;</PubmedArticleSet>')


def test_admin_reports_old_parser_and_respects_manual_protection(admin, store, article):
    assert not admin.get(f'/api/admin/articles/{article}').json()['needs_source_refresh']
    with store.session() as db:
        row = db.get(Article, article)
        row.source_record = '{}'
        db.commit()
    assert admin.get(f'/api/admin/articles/{article}').json()['needs_source_refresh']
    with store.session() as db:
        db.get(Article, article).manual_metadata = True
        db.commit()
    assert not admin.get(f'/api/admin/articles/{article}').json()['needs_source_refresh']


@pytest.mark.parametrize('mode', ['ordinary', 'bulk'])
def test_generation_receives_reparsed_cached_input(store, article, generated, monkeypatch, mode):
    from conftest import mock_client
    from summarize_articles import summarize_article
    import bulk
    xml = '<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1234</PMID><Article><ArticleTitle>Imaging</ArticleTitle><Abstract><AbstractText>Study with 10<sup>7</sup> measurements.</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>'
    monkeypatch.setattr('source_refresh.requests.get', Mock(return_value=Mock(content=xml)))
    monkeypatch.setattr('source_refresh.time.sleep', lambda _: None)
    with store.session() as db:
        row = db.get(Article, article)
        row.source_record = '{}'
        row.regenerate_requested = mode == 'ordinary'
        db.commit()
    client = mock_client(generated)
    if mode == 'bulk':
        with store.session() as db:
            job = bulk.create_job(db, 1, 'markup-test')
        bulk.process_one(store, client=client, job_id=job.id)
    else:
        summarize_article(article, client, store)
    client.chat.completions.create.assert_called_once()
    request = json.loads(client.chat.completions.create.call_args.kwargs['messages'][1]['content'])
    assert request['abstract'] == 'Study with 10^(7) measurements.'
